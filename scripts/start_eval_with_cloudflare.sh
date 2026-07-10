#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

PORT="${PORT:-8787}"
DATASET_ROOT="${DATASET_ROOT:-$PROJECT_ROOT/data}"
DATA_DIR="${DATA_DIR:-$PROJECT_ROOT/data}"
DATASET_ASSET_BASE_URL="${DATASET_ASSET_BASE_URL:-}"
LOG_DIR="${LOG_DIR:-$PROJECT_ROOT/logs}"

WEB_LOG="$LOG_DIR/web.log"
CLOUDFLARE_LOG="$LOG_DIR/cloudflared.log"
WEB_PID="$LOG_DIR/web.pid"
CLOUDFLARE_PID="$LOG_DIR/cloudflared.pid"
LOCAL_URL="http://127.0.0.1:$PORT"

info() {
  printf '[trellis-eval] %s\n' "$*" >&2
}

fail() {
  printf '[trellis-eval] ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "missing required command: $1"
}

pid_file_is_running() {
  local file="$1"
  local pid=""
  [[ -f "$file" ]] && pid="$(cat "$file" 2>/dev/null || true)"
  [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1
}

get_port_pids() {
  local pids=""

  if command -v fuser >/dev/null 2>&1; then
    pids="$(fuser -n tcp "$PORT" 2>/dev/null | tr ' ' '\n' | awk 'NF' | sort -nu | xargs || true)"
  fi

  if [[ -z "$pids" ]] && command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -nP -tiTCP:"$PORT" -sTCP:LISTEN 2>/dev/null | sort -nu | xargs || true)"
  fi

  if [[ -z "$pids" ]] && command -v ss >/dev/null 2>&1; then
    pids="$(ss -ltnp "sport = :$PORT" 2>/dev/null | sed -nE 's/.*pid=([0-9]+).*/\1/p' | sort -nu | xargs || true)"
  fi

  printf '%s' "$pids"
}

get_pid_file_value() {
  local file="$1"
  [[ -f "$file" ]] && cat "$file" 2>/dev/null || true
}

get_cloudflare_pids() {
  local pid=""
  pid="$(get_pid_file_value "$CLOUDFLARE_PID")"
  if [[ -n "$pid" ]] && ps -p "$pid" >/dev/null 2>&1; then
    printf '%s' "$pid"
    return
  fi

  ps -eo pid=,comm=,args= | awk -v url="$LOCAL_URL" '
    $2 == "cloudflared" && index($0, "tunnel --url") > 0 && index($0, url) > 0 { print $1 }
  ' | sort -nu | xargs || true
}

sync_web_pid_file() {
  local pids="$1"
  local count
  count="$(printf '%s\n' "$pids" | awk 'NF { count += 1 } END { print count + 0 }')"
  if [[ "$count" -eq 1 ]]; then
    printf '%s\n' "$pids" > "$WEB_PID"
  fi
}

web_is_ready() {
  curl -fsS "$LOCAL_URL/api/health" >/dev/null 2>&1
}

web_pid_is_running() {
  pid_file_is_running "$WEB_PID"
}

wait_for_web() {
  for _ in $(seq 1 60); do
    web_is_ready && return 0
    if [[ -f "$WEB_PID" ]] && ! web_pid_is_running; then
      tail -n 80 "$WEB_LOG" >&2 || true
      fail "web service process exited before becoming healthy. Check $WEB_LOG"
    fi
    sleep 1
  done
  tail -n 80 "$WEB_LOG" >&2 || true
  fail "web service did not become healthy: $LOCAL_URL/api/health"
}

get_cloudflare_url() {
  grep -Eo 'https://[A-Za-z0-9.-]+\.trycloudflare\.com' "$CLOUDFLARE_LOG" 2>/dev/null | tail -n 1 || true
}

wait_for_cloudflare_url() {
  local public_url=""
  for _ in $(seq 1 90); do
    public_url="$(get_cloudflare_url)"
    if [[ -n "$public_url" ]]; then
      printf '%s' "$public_url"
      return 0
    fi
    sleep 1
  done
  tail -n 80 "$CLOUDFLARE_LOG" >&2 || true
  fail "Cloudflare public URL was not found in logs"
}

require_command node
require_command cloudflared
require_command curl

[[ -f "$PROJECT_ROOT/dist/index.html" ]] || fail "dist/index.html not found. Run 'npm run build' first."
[[ -d "$DATASET_ROOT" ]] || fail "DATASET_ROOT does not exist: $DATASET_ROOT"

mkdir -p "$LOG_DIR"

if [[ -z "$DATASET_ASSET_BASE_URL" ]]; then
  info "DATASET_ASSET_BASE_URL is not set; dataset assets will use same-origin /dataset-assets."
else
  info "dataset assets will use: $DATASET_ASSET_BASE_URL"
fi

if web_is_ready; then
  WEB_PIDS="$(get_port_pids)"
  sync_web_pid_file "$WEB_PIDS"
  info "web service is already running on $LOCAL_URL"
  info "current web PID(s): ${WEB_PIDS:-unknown}"
else
  : > "$WEB_LOG"
  info "starting web service on $LOCAL_URL"
  (
    cd "$PROJECT_ROOT"
    export PORT DATASET_ROOT DATA_DIR DATASET_ASSET_BASE_URL
    exec nohup node server/index.js
  ) > "$WEB_LOG" 2>&1 &
  echo $! > "$WEB_PID"
fi

wait_for_web
WEB_PIDS="$(get_port_pids)"
sync_web_pid_file "$WEB_PIDS"
info "current web PID(s): ${WEB_PIDS:-unknown}"

PUBLIC_URL="$(get_cloudflare_url)"
if pid_file_is_running "$CLOUDFLARE_PID" && [[ -n "$PUBLIC_URL" ]]; then
  info "Cloudflare quick tunnel is already running"
else
  : > "$CLOUDFLARE_LOG"
  info "starting Cloudflare quick tunnel"
  cloudflared tunnel --url "$LOCAL_URL" > "$CLOUDFLARE_LOG" 2>&1 &
  echo $! > "$CLOUDFLARE_PID"
  PUBLIC_URL="$(wait_for_cloudflare_url)"
fi
CLOUDFLARE_PIDS="$(get_cloudflare_pids)"

cat <<EOF

Trellis Attack Eval is running.

Local:
  $LOCAL_URL
  Web PID(s): ${WEB_PIDS:-unknown}

Cloudflare:
  $PUBLIC_URL
  Cloudflare PID(s): ${CLOUDFLARE_PIDS:-unknown}

Logs:
  $WEB_LOG
  $CLOUDFLARE_LOG

PID files:
  $WEB_PID
  $CLOUDFLARE_PID

EOF
