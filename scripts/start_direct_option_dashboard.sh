#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"

PORT="${PORT:-8732}"
HOST="${HOST:-0.0.0.0}"
DATA_FILE="${DATA_FILE:-$PROJECT_ROOT/data/submissions.jsonl}"
OUTPUT_DIR="${OUTPUT_DIR:-$PROJECT_ROOT/analysis/direct_option_statistics}"
LOG_DIR="${LOG_DIR:-$PROJECT_ROOT/logs}"
PID_FILE="$LOG_DIR/direct_option_dashboard.pid"
LOG_FILE="$LOG_DIR/direct_option_dashboard.log"
LOCAL_URL="http://127.0.0.1:$PORT"

fail() {
  printf '[direct-option-dashboard] ERROR: %s\n' "$*" >&2
  exit 1
}

listener_pid() {
  ss -ltnp "sport = :$PORT" 2>/dev/null | sed -nE 's/.*pid=([0-9]+).*/\1/p' | head -n 1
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

command -v python3 >/dev/null 2>&1 || fail "缺少 python3"
command -v curl >/dev/null 2>&1 || fail "缺少 curl"
command -v ss >/dev/null 2>&1 || fail "缺少 ss"
[[ "$PORT" =~ ^[0-9]+$ ]] || fail "PORT 必须是数字"
[[ -f "$DATA_FILE" ]] || fail "数据文件不存在: $DATA_FILE"
[[ -f "$PROJECT_ROOT/scripts/direct_option_dashboard.py" ]] || fail "网站服务脚本不存在"
[[ -f "$PROJECT_ROOT/scripts/direct_option_dashboard.html" ]] || fail "网站页面不存在"

mkdir -p "$LOG_DIR" "$OUTPUT_DIR"

if [[ -f "$PID_FILE" ]]; then
  OLD_PID="$(tr -dc '0-9' < "$PID_FILE")"
  if [[ -n "$OLD_PID" ]] && kill -0 "$OLD_PID" 2>/dev/null; then
    OLD_COMMAND="$(ps -o args= -p "$OLD_PID" 2>/dev/null || true)"
    if [[ "$OLD_COMMAND" == *"direct_option_dashboard.py"* ]]; then
      kill "$OLD_PID"
      for _ in $(seq 1 30); do
        kill -0 "$OLD_PID" 2>/dev/null || break
        sleep 0.2
      done
    else
      fail "PID 文件指向其他进程: $OLD_PID ($OLD_COMMAND)"
    fi
  fi
  rm -f "$PID_FILE"
fi

OCCUPIED_PID="$(listener_pid || true)"
[[ -z "$OCCUPIED_PID" ]] || fail "端口 $PORT 已被 PID $OCCUPIED_PID 占用"

: > "$LOG_FILE"
nohup python3 -B "$PROJECT_ROOT/scripts/direct_option_dashboard.py" \
  --file "$DATA_FILE" \
  --output-dir "$OUTPUT_DIR" \
  --host "$HOST" \
  --port "$PORT" \
  >> "$LOG_FILE" 2>&1 &
NEW_PID=$!
printf '%s\n' "$NEW_PID" > "$PID_FILE"

for _ in $(seq 1 80); do
  if curl --noproxy '*' -fsS "$LOCAL_URL/api/health" >/dev/null 2>&1; then
    LAN_IP="$(detect_lan_ip)"
    cat <<EOF
TRELLIS 直接选项统计网站已启动

本机地址: $LOCAL_URL
内网地址: http://$LAN_IP:$PORT
进程 PID: $NEW_PID
日志文件: $LOG_FILE

停止命令:
  kill \$(cat "$PID_FILE")
EOF
    exit 0
  fi
  if ! kill -0 "$NEW_PID" 2>/dev/null; then
    tail -n 80 "$LOG_FILE" >&2 || true
    fail "网站进程提前退出"
  fi
  sleep 0.25
done

tail -n 80 "$LOG_FILE" >&2 || true
fail "健康检查超时: $LOCAL_URL/api/health"
