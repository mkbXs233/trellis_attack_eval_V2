#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

PORT="${PORT:-8721}"
DATA_FILE="${DATA_FILE:-$PROJECT_ROOT/data/submissions.jsonl}"
LOG_DIR="${LOG_DIR:-$PROJECT_ROOT/logs}"
WEB_SCREEN_NAME="${WEB_SCREEN_NAME:-trellis_dashboard_web}"
CLOUDFLARE_SCREEN_NAME="${CLOUDFLARE_SCREEN_NAME:-trellis_dashboard_cloudflare}"
WEB_LOG="$LOG_DIR/dashboard_web.log"
CLOUDFLARE_LOG="$LOG_DIR/dashboard_cloudflared.log"
LOCAL_URL="http://127.0.0.1:$PORT"

info() {
  printf '[trellis-dashboard] %s\n' "$*" >&2
}

fail() {
  printf '[trellis-dashboard] ERROR: %s\n' "$*" >&2
  exit 1
}

require_command() {
  command -v "$1" >/dev/null 2>&1 || fail "缺少必要命令: $1"
}

screen_is_running() {
  screen -ls 2>/dev/null | grep -Eq "[.]$1[[:space:]]"
}

stop_screen() {
  local name="$1"
  if screen_is_running "$name"; then
    info "停止已有 screen 会话: $name"
    screen -S "$name" -X quit >/dev/null 2>&1 || true
  fi
}

port_pids() {
  ss -ltnp "sport = :$PORT" 2>/dev/null \
    | sed -nE 's/.*pid=([0-9]+).*/\1/p' \
    | sort -nu
}

wait_for_port_release() {
  local pids=""
  for _ in $(seq 1 20); do
    pids="$(port_pids | xargs || true)"
    [[ -z "$pids" ]] && return 0
    sleep 0.5
  done
  fail "端口 $PORT 未释放，监听 PID: $pids"
}

release_dashboard_listener() {
  local pid=""
  local command=""
  local pids=""
  pids="$(port_pids | xargs || true)"
  [[ -z "$pids" ]] && return 0

  for pid in $pids; do
    command="$(ps -o args= -p "$pid" 2>/dev/null || true)"
    if [[ "$command" == *"dashboard_server.py"* ]]; then
      info "停止端口 $PORT 上的旧看板进程 PID $pid"
      kill "$pid" 2>/dev/null || true
    else
      fail "端口 $PORT 已被非看板进程占用: PID $pid ($command)"
    fi
  done
  wait_for_port_release
}

stop_stale_dashboard_tunnel() {
  local pid=""
  while read -r pid; do
    [[ -n "$pid" ]] || continue
    info "停止指向 $LOCAL_URL 的旧 Cloudflare 进程 PID $pid"
    kill "$pid" 2>/dev/null || true
  done < <(
    ps -eo pid=,comm=,args= | awk -v url="$LOCAL_URL" '
      $2 == "cloudflared" && index($0, "tunnel --url") > 0 && index($0, url) > 0 { print $1 }
    '
  )
}

wait_for_web() {
  for _ in $(seq 1 60); do
    if curl --noproxy '*' -fsS "$LOCAL_URL/api/health" >/dev/null 2>&1; then
      return 0
    fi
    if ! screen_is_running "$WEB_SCREEN_NAME"; then
      tail -n 80 "$WEB_LOG" >&2 || true
      fail "网站 screen 会话提前退出"
    fi
    sleep 1
  done
  tail -n 80 "$WEB_LOG" >&2 || true
  fail "网站健康检查超时: $LOCAL_URL/api/health"
}

cloudflare_url() {
  grep -Eo 'https://[A-Za-z0-9.-]+\.trycloudflare\.com' "$CLOUDFLARE_LOG" 2>/dev/null \
    | tail -n 1 || true
}

wait_for_cloudflare_url() {
  local public_url=""
  for _ in $(seq 1 90); do
    public_url="$(cloudflare_url)"
    if [[ -n "$public_url" ]]; then
      printf '%s' "$public_url"
      return 0
    fi
    if ! screen_is_running "$CLOUDFLARE_SCREEN_NAME"; then
      tail -n 100 "$CLOUDFLARE_LOG" >&2 || true
      fail "Cloudflare screen 会话提前退出"
    fi
    sleep 1
  done
  tail -n 100 "$CLOUDFLARE_LOG" >&2 || true
  fail "未能从日志获得 Cloudflare 公网地址"
}

detect_lan_ip() {
  local address=""
  if command -v ip >/dev/null 2>&1; then
    address="$(ip -4 route get 1.1.1.1 2>/dev/null | awk '{for (i=1; i<=NF; i++) if ($i == "src") {print $(i+1); exit}}')"
  fi
  if [[ -z "$address" ]]; then
    address="$(hostname -I 2>/dev/null | awk '{print $1}')"
  fi
  printf '%s' "${address:-127.0.0.1}"
}

require_command python3
require_command screen
require_command cloudflared
require_command curl
require_command ss

[[ "$PORT" =~ ^[0-9]+$ ]] || fail "PORT 必须是数字"
[[ "$PORT" != "8720" ]] || fail "8720 是旧端口，请使用新的看板端口（默认 8721）"
[[ -f "$DATA_FILE" ]] || fail "数据文件不存在: $DATA_FILE"
[[ -f "$PROJECT_ROOT/scripts/dashboard_server.py" ]] || fail "看板服务脚本不存在"
[[ -f "$PROJECT_ROOT/scripts/dashboard.html" ]] || fail "看板页面不存在"

mkdir -p "$LOG_DIR"
stop_screen "$CLOUDFLARE_SCREEN_NAME"
stop_screen "$WEB_SCREEN_NAME"
stop_stale_dashboard_tunnel
release_dashboard_listener

: > "$WEB_LOG"
: > "$CLOUDFLARE_LOG"

info "在 screen 中启动看板: $WEB_SCREEN_NAME ($LOCAL_URL)"
screen -dmS "$WEB_SCREEN_NAME" bash -c '
  cd "$1"
  exec python3 -B scripts/dashboard_server.py \
    --file "$2" --host 0.0.0.0 --port "$3" >>"$4" 2>&1
' _ "$PROJECT_ROOT" "$DATA_FILE" "$PORT" "$WEB_LOG"
wait_for_web

info "在 screen 中启动 Cloudflare: $CLOUDFLARE_SCREEN_NAME"
screen -dmS "$CLOUDFLARE_SCREEN_NAME" bash -c '
  exec cloudflared tunnel --url "$1" >>"$2" 2>&1
' _ "$LOCAL_URL" "$CLOUDFLARE_LOG"
PUBLIC_URL="$(wait_for_cloudflare_url)"
LAN_IP="$(detect_lan_ip)"

cat <<EOF

TRELLIS 主观评测分析看板已启动

Local access:  $LOCAL_URL
LAN access:    http://$LAN_IP:$PORT
Public access: $PUBLIC_URL

后台会话:
  screen -r $WEB_SCREEN_NAME
  screen -r $CLOUDFLARE_SCREEN_NAME

日志:
  $WEB_LOG
  $CLOUDFLARE_LOG

停止服务:
  screen -S $WEB_SCREEN_NAME -X quit
  screen -S $CLOUDFLARE_SCREEN_NAME -X quit

EOF
