#!/usr/bin/env bash
# 在前台运行掼蛋 AI 服务（systemd 的 ExecStart 用这个；手工调试也可以直接跑）。
#
#   PORT=8000 HOST=0.0.0.0 ./bin/run.sh
#
# 不需要 Python：guandan 里已经打包了解释器、Rust 引擎和全部依赖。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

export GUANDAN_HOME="${GUANDAN_HOME:-$ROOT/guandan_data}"
PORT="${PORT:-8000}"
HOST="${HOST:-0.0.0.0}"

mkdir -p "$GUANDAN_HOME" "$ROOT/logs" "$ROOT/playHistory"
cd "$ROOT"

# exec：让 python 直接接管这个进程，systemd 的停止信号才能直接送到它身上
exec "$ROOT/guandan" --host="$HOST" --port="$PORT" --no-browser
