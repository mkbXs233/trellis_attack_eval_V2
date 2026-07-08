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

web_is_ready() {
  curl -fsS "$LOCAL_URL/api/health" >/dev/null 2>&1
}

wait_for_web() {
  for _ in $(seq 1 60); do
    web_is_ready && return 0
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
  info "web service is already running on $LOCAL_URL"
else
  : > "$WEB_LOG"
  info "starting web service on $LOCAL_URL"
  (
    cd "$PROJECT_ROOT"
    export PORT DATASET_ROOT DATA_DIR DATASET_ASSET_BASE_URL
    exec node server/index.js
  ) > "$WEB_LOG" 2>&1 &
  echo $! > "$WEB_PID"
fi

wait_for_web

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

cat <<EOF

Trellis Attack Eval is running.

Local:
  $LOCAL_URL

Cloudflare:
  $PUBLIC_URL

Logs:
  $WEB_LOG
  $CLOUDFLARE_LOG

PID files:
  $WEB_PID
  $CLOUDFLARE_PID

EOF
