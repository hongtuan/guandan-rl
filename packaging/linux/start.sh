#!/usr/bin/env bash
# 后台启动掼蛋 AI 服务。
#
#   PORT=8000 ./bin/start.sh
#
# 日志：logs/guandan.log    进程号：run/guandan.pid
#
# 只用 bash 自带的东西（/dev/tcp），不依赖目标机装 curl。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"
PIDFILE="$ROOT/run/guandan.pid"
LOG="$ROOT/logs/guandan.log"

mkdir -p "$ROOT/run" "$ROOT/logs"

port_open() { (exec 3<>"/dev/tcp/127.0.0.1/$PORT") 2>/dev/null; }

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "已经在运行了（pid $(cat "$PIDFILE")）。 / Already running (pid $(cat "$PIDFILE"))."
  exit 0
fi
rm -f "$PIDFILE"

nohup env PORT="$PORT" HOST="$HOST" "$ROOT/bin/run.sh" >>"$LOG" 2>&1 &
PID=$!
echo "$PID" > "$PIDFILE"

# 等服务把端口开起来，最多等 30 秒
for _ in $(seq 1 60); do
  if port_open; then
    LAN="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
    echo "已启动（pid $PID）。 / Started (pid $PID)."
    echo "  本机 / This device: http://127.0.0.1:$PORT/"
    [ -n "$LAN" ] && echo "  局域网 / LAN:       http://$LAN:$PORT/"
    echo "  日志 / log:         $LOG"
    exit 0
  fi
  kill -0 "$PID" 2>/dev/null || break
  sleep 0.5
done

echo "服务 30 秒内没有响应，日志末尾： / The server did not answer within 30 s; last log lines:" >&2
tail -n 30 "$LOG" >&2 || true
exit 1
