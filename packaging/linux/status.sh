#!/usr/bin/env bash
# 看一眼服务状态：进程在不在、接口返回什么。
# 只用 bash 自带的东西，不依赖目标机装 curl。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="${PORT:-8000}"
PIDFILE="$ROOT/run/guandan.pid"

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "运行中 / Running (pid $(cat "$PIDFILE"), port $PORT)"
  if command -v curl >/dev/null 2>&1; then
    curl -fsS --max-time 5 "http://127.0.0.1:$PORT/api/info" 2>/dev/null && echo \
      || echo "（接口没响应 / no answer from /api/info）"
  else
    echo "（没装 curl，跳过接口检查 / curl is not installed, skipping the API check）"
  fi
else
  echo "没有运行 / Not running."
fi
echo "数据目录 / Data folder: $ROOT/guandan_data"
echo "牌局记录 / Saved rounds: $ROOT/playHistory"
