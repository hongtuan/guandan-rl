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

# 这一版的号（发布目录里的 VERSION 文件）。程序自己也会读那个文件，
# 这里再放进环境变量，是为了子进程（比如训练脚本）也能看到。
if [ -f "$ROOT/VERSION" ]; then
  export GUANDAN_VERSION="$(cat "$ROOT/VERSION")"
fi

mkdir -p "$GUANDAN_HOME" "$ROOT/logs" "$ROOT/playHistory"
cd "$ROOT"

# exec：让 python 直接接管这个进程，systemd 的停止信号才能直接送到它身上
exec "$ROOT/guandan" --host="$HOST" --port="$PORT" --no-browser
