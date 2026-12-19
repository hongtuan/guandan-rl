#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 本地开发启动 / Run the dev server from this checkout.
#
# 干三件事：
#   1. 把上一次跑着的实例杀掉（按端口找 + 按命令行找，只杀本仓库这个 venv 起的）
#   2. 确认用的是 .venv 里的 python（不是系统的）
#   3. 起服务：guandan serve --port 8000 --no-browser
#
# 用法 / Usage:
#   ./rundev.sh                 # 前台跑（Ctrl+C 退出）
#   ./rundev.sh --daemon        # 后台跑（pid 写 .rundev.pid，日志写 rundev.log）
#   ./rundev.sh --stop          # 把跑着的实例停掉（前台/后台都管）
#   ./rundev.sh --port 8001     # 换个端口（默认 8000）
#   ./rundev.sh --build         # 启动前先重编 Rust 扩展（改了 src/*.rs 之后要）
#   ./rundev.sh --help          # 看这份说明
#
# ⚠️ 前台跑：Ctrl+C 就是停服务；后台跑：用 ./rundev.sh --stop 停。
# ⚠️ 改了 src/*.rs 的话，Python 侧跑的还是旧的 .so ⇒ 要先 --build（或自己跑
#    .venv/bin/python -m maturin develop --release）。脚本只在 .so 比 .rs 旧时提醒。
# ⚠️ 改了 python/guandan/web/ 里的前端：刷新浏览器就行（服务是直接读磁盘的），
#    但浏览器缓存要硬刷新（Ctrl+F5）。
# ---------------------------------------------------------------------------
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

VENV="$REPO_ROOT/.venv"
PORT=8000
DAEMON=0
STOP_ONLY=0
BUILD=0
PIDFILE="$REPO_ROOT/.rundev.pid"
LOGFILE="$REPO_ROOT/rundev.log"

# ---------------------------------------------------------------- 日志 / logs
if [ -t 1 ]; then
  C_B=$'\033[1m'; C_C=$'\033[36m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31m'; C_0=$'\033[0m'
else
  C_B=""; C_C=""; C_G=""; C_Y=""; C_R=""; C_0=""
fi
log()  { printf '%s==>%s %s%s%s\n' "$C_C" "$C_0" "$C_B" "$*" "$C_0"; }
ok()   { printf '%s  ok%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%swarn%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%sfail%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

usage() { sed -n '2,22p' "$0" | sed 's/^# \{0,1\}//'; }

# ---------------------------------------------------------------- 参数 / args
while [ $# -gt 0 ]; do
  case "$1" in
    -d | --daemon) DAEMON=1 ;;
    --stop) STOP_ONLY=1 ;;
    --build) BUILD=1 ;;
    -p | --port)
      [ $# -ge 2 ] || die "--port 后面要跟端口号"
      PORT="$2"; shift ;;
    -h | --help) usage; exit 0 ;;
    *) die "不认识的参数：$1（./rundev.sh --help 看用法）" ;;
  esac
  shift
done

# ---------------------------------------------------------------- 找进程 / find the old ones
# 占着端口的进程（谁占着都算 —— 开发端口就是给它用的）
pids_on_port() {
  local pids=""
  if command -v ss >/dev/null 2>&1; then
    pids="$(ss -ltnpH "sport = :$PORT" 2>/dev/null |
            grep -o 'pid=[0-9]\+' | cut -d= -f2 | sort -u)"
  fi
  if [ -z "$pids" ] && command -v lsof >/dev/null 2>&1; then
    pids="$(lsof -ti "tcp:$PORT" -sTCP:LISTEN 2>/dev/null | sort -u)"
  fi
  [ -n "$pids" ] && printf '%s\n' "$pids" || true
}

# 这个仓库的 venv 起的 guandan serve（哪怕它没占着端口，也一起收拾掉）
pids_of_ours() {
  local pid exe
  for pid in $(pgrep -f "guandan serve" 2>/dev/null || true); do
    exe="$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)"
    case "$exe" in
      "$VENV"/*) printf '%s\n' "$pid" ;;
    esac
  done
}

stop_pid() {
  local pid="$1"
  kill -0 "$pid" 2>/dev/null || return 0
  kill -TERM "$pid" 2>/dev/null || true
  local i
  for i in $(seq 1 30); do          # 最多等 6 秒
    kill -0 "$pid" 2>/dev/null || return 0
    sleep 0.2
  done
  warn "pid $pid 不理 SIGTERM ⇒ 直接 KILL"
  kill -KILL "$pid" 2>/dev/null || true
}

stop_all() {
  local pids pid
  pids="$( { pids_on_port; pids_of_ours; [ -f "$PIDFILE" ] && cat "$PIDFILE" 2>/dev/null || true; } |
           grep -E '^[0-9]+$' | sort -u || true)"
  if [ -z "$pids" ]; then
    ok "没有跑着的实例"
    rm -f "$PIDFILE"
    return 0
  fi
  for pid in $pids; do
    [ "$pid" = "$$" ] && continue          # 别杀自己
    log "停掉 pid $pid（$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null | cut -c1-70)）"
    stop_pid "$pid"
  done
  rm -f "$PIDFILE"
  ok "旧实例都停了"
}

# ---------------------------------------------------------------- 虚拟环境 / venv
if [ ! -x "$VENV/bin/python" ]; then
  die "这个仓库里没有 .venv —— 先建一个：
    python3 -m venv .venv
    .venv/bin/pip install -e '.[dev]'"
fi
# 激活虚拟环境：后面的 python / pip / guandan 都从 .venv 里出
# shellcheck source=/dev/null
source "$VENV/bin/activate"
# 确认真的换过去了（别用系统的 python 跑出一堆奇怪的错）
PY_NOW="$(command -v python || true)"
[ "$PY_NOW" = "$VENV/bin/python" ] || die "python 不是 .venv 里那个（现在是 $PY_NOW）"
command -v guandan >/dev/null 2>&1 ||
  die ".venv 里没有 guandan 这个命令 —— 装一下：.venv/bin/pip install -e '.[dev]'"

# ---------------------------------------------------------------- 停旧 / stop the old one
if [ "$STOP_ONLY" = 1 ]; then
  stop_all
  exit 0
fi
stop_all

# ---------------------------------------------------------------- Rust 扩展 / the engine
SO="$REPO_ROOT/python/guandan/_core.abi3.so"
NEWEST_RS="$(ls -t "$REPO_ROOT"/src/*.rs 2>/dev/null | head -1 || true)"
if [ "$BUILD" = 1 ]; then
  log "重编 Rust 扩展（maturin develop --release，要几分钟）"
  python -m maturin develop --release || die "重编失败"
  ok "Rust 扩展重编好了"
elif [ -n "$NEWEST_RS" ] && [ -f "$SO" ] && [ "$NEWEST_RS" -nt "$SO" ]; then
  warn "src/ 里的 Rust 比 _core.abi3.so 新（$(basename "$NEWEST_RS")）"
  warn "  ⇒ Python 侧跑的还是旧引擎；要重编：./rundev.sh --build"
fi

# ---------------------------------------------------------------- 起服务 / serve
log "python  = $(command -v python)"
log "guandan = $(command -v guandan)"
log "端口    = $PORT"

if [ "$DAEMON" = 1 ]; then
  nohup guandan serve --port "$PORT" --no-browser > "$LOGFILE" 2>&1 &
  echo $! > "$PIDFILE"
  log "等端口起来…"
  i=0
  while [ $i -lt 60 ]; do
    if ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q .; then break; fi
    kill -0 "$(cat "$PIDFILE")" 2>/dev/null || break
    sleep 0.25
    i=$((i + 1))
  done
  if kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
    ok "服务在后台跑着（pid $(cat "$PIDFILE")）"
    log "本机  http://127.0.0.1:$PORT/"
    log "日志  $LOGFILE"
    log "停掉  ./rundev.sh --stop"
  else
    warn "服务起不来，日志在 $LOGFILE："
    tail -20 "$LOGFILE" >&2 || true
    exit 1
  fi
else
  log "本机  http://127.0.0.1:$PORT/   （Ctrl+C 退出）"
  exec guandan serve --port "$PORT" --no-browser
fi
