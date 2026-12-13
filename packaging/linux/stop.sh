#!/usr/bin/env bash
# 停止掼蛋 AI 服务（后台启动的那个）。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PIDFILE="$ROOT/run/guandan.pid"

if [ ! -f "$PIDFILE" ]; then
  echo "没有在运行（没有 pid 文件）。 / Not running (no pid file)."
  exit 0
fi
PID="$(cat "$PIDFILE")"
if ! kill -0 "$PID" 2>/dev/null; then
  rm -f "$PIDFILE"
  echo "没有在运行（清理了过期的 pid 文件）。 / Not running (stale pid file removed)."
  exit 0
fi

kill "$PID" 2>/dev/null || true
for _ in $(seq 1 60); do
  if ! kill -0 "$PID" 2>/dev/null; then
    rm -f "$PIDFILE"
    echo "已停止。 / Stopped."
    exit 0
  fi
  sleep 0.25
done

kill -9 "$PID" 2>/dev/null || true
rm -f "$PIDFILE"
echo "已强制停止。 / Stopped (forced)."
