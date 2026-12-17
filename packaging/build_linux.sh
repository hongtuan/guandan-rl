#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 打包 Linux 独立运行版 / Build a standalone Linux release of Guandan AI.
#
# 目标：目标服务器上什么都不用装（没有 Python、没有 pip、没有虚拟环境），
#       解压出来就能跑。
# Goal: the target server installs nothing (no Python, no pip, no virtualenv) —
#       unpack and run.
#
# 做法：Rust 引擎编成 Python 扩展 -> PyInstaller 把解释器 + 扩展 + 依赖 + 网页
#       + 内置模型全部冻进一个目录 -> 连同启动脚本和 systemd 单元打成 tar 包。
# How:  the Rust engine is built as a Python extension, then PyInstaller freezes
#       the interpreter + extension + dependencies + web UI + built-in model
#       into one directory, which is tarred together with the launcher scripts
#       and the systemd unit.
#
# 用法 / Usage:
#   packaging/build_linux.sh                 # 默认 x86_64，目录版
#   packaging/build_linux.sh --onefile       # 单文件版
#   packaging/build_linux.sh --with-torch    # 连 PyTorch 一起打（能训练，包很大）
#   packaging/build_linux.sh --clean         # 连构建缓存一起清掉重来
#
# 产物 / Output:
#   dist/linux/guandan-linux-<arch>-v<version>.tar.gz
# ---------------------------------------------------------------------------
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

# ---------------------------------------------------------------- 参数 / args
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64 | amd64)  ARCH=x86_64 ;;
  aarch64 | arm64) ARCH=aarch64 ;;
esac
OUT="$REPO_ROOT/dist/linux"
BUILD="$REPO_ROOT/build/linux"
# 内部红线：包里要求的 glibc 不能高于它，否则我们自己的机器装不上。
# lh135 的 glibc 是 2.39（最老的一台），lh226 / svHost 是 2.41。
# 超过这个数时打包会红字提示（可以用 GLIBC_MAX=2.31 之类覆盖）。
GLIBC_MAX="${GLIBC_MAX:-2.39}"
PYTHON_BIN="auto"
# 发布用的版本号：命令行 --version 或环境变量 GUANDAN_VERSION 优先，
# 否则用仓库里 pyproject.toml 的版本（那是「本地开发版」的默认版本）。
# **仓库文件一个字都不改**：这一版的号写进发布目录里的 VERSION 文件，
# 程序启动时读它（python/guandan/__init__.py 的 _version()）。
VERSION_OVERRIDE="${GUANDAN_VERSION:-}"
ONEFILE=0
WITH_TORCH=0
RUN_SMOKE=1
CLEAN=0
PREBUILT_ENGINE=0
PYINSTALLER_LOG_LEVEL="WARN"

usage() {
  # 打印文件头的注释块（跳过 shebang 和空行） / print the header comment block
  awk 'NR==1{next} /^#/{sub(/^# ?/,""); print; next} {exit}' "$0"
  cat <<'EOF'

选项 / Options:
  --out DIR          输出目录（默认 dist/linux）
  --version X.Y.Z    这次打包的版本号（默认用仓库里 pyproject.toml 的版本）。
                     这一版的号写进发布目录里的 VERSION 文件（程序读它），
                     **仓库文件一个字都不改** ⇒ 发版不会把仓库弄脏。
  --python VER       用来建构建环境的 python：版本号（3.12）或可执行文件路径
                     （默认 auto：有 uv 就用 uv 的独立 Python 3.12 —— 它的 libpython
                       只要 glibc 2.17；libstdc++ 仍然跟着打包机器）
  --arch NAME        架构名，写进包名（默认按 uname -m 自动判断）
  --onefile          打单文件版（一个可执行文件）而不是目录版
  --with-torch       把 PyTorch 也打进去（能训练，包会大到几个 GB）
  --no-smoke         跳过打包后的自检和冒烟测试
  --prebuilt-engine  不编 Rust 引擎，直接用 python/guandan/_core.abi3.so 那个已经编好的
                     （机器上没有 cargo 时用；那个 .so 必须和 src/ 对得上）
  --clean            清掉构建缓存（虚拟环境、cargo 产物）重新来过
  -h, --help         显示这个帮助
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --out)          OUT="${2:?--out 需要目录}"; shift 2 ;;
    --out=*)        OUT="${1#*=}"; shift ;;
    --python)       PYTHON_BIN="${2:?--python 需要版本号或可执行文件路径}"; shift 2 ;;
    --python=*)     PYTHON_BIN="${1#*=}"; shift ;;
    --arch)         ARCH="${2:?--arch 需要名字}"; shift 2 ;;
    --arch=*)       ARCH="${1#*=}"; shift ;;
    --onefile)      ONEFILE=1; shift ;;
    --with-torch)   WITH_TORCH=1; shift ;;
    --no-smoke)     RUN_SMOKE=0; shift ;;
    --version)      VERSION_OVERRIDE="${2:?--version 需要版本号 / needs a version}"; shift 2 ;;
    --prebuilt-engine) PREBUILT_ENGINE=1; shift ;;
    --clean)        CLEAN=1; shift ;;
    -h | --help)    usage; exit 0 ;;
    *)              echo "不认识的选项 / unknown option: $1" >&2; usage >&2; exit 2 ;;
  esac
done

# ------------------------------------------------------------ 日志工具 / logs
if [ -t 1 ]; then
  C_B=$'\033[1m'; C_C=$'\033[36m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31m'; C_0=$'\033[0m'
else
  C_B=""; C_C=""; C_G=""; C_Y=""; C_R=""; C_0=""
fi
log()  { printf '%s==>%s %s%s%s\n' "$C_C" "$C_0" "$C_B" "$*" "$C_0"; }
ok()   { printf '%s  ok%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%s warn%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%s fail%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

REPO_VERSION="$(sed -nE 's/^version[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' pyproject.toml | head -1)"
[ -n "$REPO_VERSION" ] || die "读不到版本号 / cannot read the version from pyproject.toml"
VERSION="${VERSION_OVERRIDE:-$REPO_VERSION}"
[ -n "$VERSION" ] || die "版本号为空 / empty version"

# ------------------------------------------------- 版本号 / the version
# 发布版本号记在 **git tag** 里（vX.Y.Z），仓库文件**一个字都不改**：
#   · 冻包里的版本号 = 发布目录里的 VERSION 文件（程序启动时读它，见
#     python/guandan/__init__.py 的 _version()）
#   · 包里的 wheel 用仓库里的版本号（那个只是构建产物里的元数据，不影响运行）
# 所以这里不需要（也不应该）动 pyproject.toml —— 改了就得还原，中途被杀还会留脏。
RELEASE_NAME="guandan-linux-$ARCH-v$VERSION"
VENV="$BUILD/venv"
WHEELS="$BUILD/wheels"
RELEASE="$BUILD/release/$RELEASE_NAME"

# ------------------------------------------------------------ 预检 / preflight
log "预检 / preflight"

# cargo 不在默认 PATH 里（rustup 装的） / cargo is often not on the PATH (rustup)
# 用现成的引擎（--prebuilt-engine）时不需要 cargo / no cargo needed with --prebuilt-engine
if [ "$PREBUILT_ENGINE" = 0 ]; then
  if ! command -v cargo >/dev/null 2>&1; then
    for d in "$HOME/.cargo/bin" /usr/local/cargo/bin /opt/rust/bin; do
      if [ -x "$d/cargo" ]; then PATH="$d:$PATH"; export PATH; break; fi
    done
  fi
  command -v cargo >/dev/null 2>&1 || die "找不到 cargo，先装 Rust：https://rustup.rs / cargo not found, install Rust first"
fi

# 选一个用来建构建环境的 Python：
#   auto -> 有 uv 就用 uv 的独立 Python（**libpython** 的 glibc 基线 2.17），
#           没有 uv 就用系统的 python3
#   其它 -> 当作版本号（3.12）或者可执行文件路径
#
# ⚠️ 注意：uv 的独立 Python 只降低**包里 libpython 的**要求；libstdc++ / libgcc_s 仍然是
#    从打包机器带进包的（numpy 的扩展要 libstdc++）⇒ **整包门槛由打包机器的 glibc 决定**。
#    要整包能跑老系统（CentOS 7 等），得在同样老的系统上打包（见 packaging/linux/README.txt）。
if [ "$PYTHON_BIN" = "auto" ]; then
  if command -v uv >/dev/null 2>&1; then
    PYTHON_BIN="3.12"
    log "用 uv 的独立 Python 3.12 建构建环境（libpython 的 glibc 基线 2.17；libstdc++ 仍跟着打包机器）/ using uv's standalone Python 3.12 (libpython's glibc baseline is 2.17; libstdc++ still follows the build machine)"
  else
    PYTHON_BIN="$(command -v python3 || true)"
    [ -n "$PYTHON_BIN" ] || die "找不到 python3 / python3 not found"
  fi
fi

if [ "$CLEAN" = 1 ]; then
  log "清掉构建缓存 / cleaning the build cache"
  rm -rf "$BUILD"
fi
mkdir -p "$BUILD" "$WHEELS"

# ------------------------------------------------- 构建用的虚拟环境 / build venv
# 换了构建用的 Python（或者虚拟环境是旧的、没有标记）就把旧的扔掉重建
# A different build python (or an old venv without the marker) means a fresh venv
if [ -x "$VENV/bin/python" ]; then
  if [ ! -f "$VENV/.python-spec" ] || [ "$(cat "$VENV/.python-spec")" != "$PYTHON_BIN" ]; then
    log "重建构建虚拟环境 / recreating the build venv ($PYTHON_BIN)"
    rm -rf "$VENV"
  fi
fi
if [ ! -x "$VENV/bin/python" ]; then
  log "建构建虚拟环境 / creating the build venv ($VENV)"
  if command -v uv >/dev/null 2>&1; then
    uv venv --python "$PYTHON_BIN" "$VENV" >/dev/null
  else
    PY="$(command -v "$PYTHON_BIN" || true)"
    [ -n "$PY" ] || die "找不到 python：$PYTHON_BIN（没装 uv 时只能给可执行文件路径）/ python not found: $PYTHON_BIN"
    "$PY" -m venv "$VENV"
  fi
  printf '%s' "$PYTHON_BIN" > "$VENV/.python-spec"
fi
if command -v uv >/dev/null 2>&1; then
  PIP=(uv pip install --python "$VENV/bin/python")
else
  PIP=("$VENV/bin/python" -m pip install)
fi
VENV_PY="$VENV/bin/python"

PY_VER="$("$VENV_PY" -c 'import sys; print("%d.%d" % sys.version_info[:2])')"
case "$PY_VER" in
  3.[0-9] | 3.1[0-9]) ;;
  *) die "python 版本要 3.9 ~ 3.19（当前 $PY_VER） / needs python 3.9-3.19 (got $PY_VER)" ;;
esac
ok "构建用的 python / build python: $VENV_PY (Python $PY_VER)"

log "装构建依赖 / installing the build dependencies (maturin, pyinstaller, runtime libs)"
DEPS=("pyinstaller>=6.0" numpy fastapi "uvicorn[standard]" qrcode)
[ "$PREBUILT_ENGINE" = 0 ] && DEPS+=(maturin)
"${PIP[@]}" "${DEPS[@]}" >/dev/null
ok "构建依赖就绪 / build dependencies ready"

# ------------------------------------------------------- Rust 引擎 / the engine
if [ "$PREBUILT_ENGINE" = 1 ]; then
  # 机器上没有 cargo：用 python/guandan/ 里那个已经编好的扩展（必须和 src/ 对得上）
  # No cargo on this machine: use the extension that is already built (it must match src/)
  log "用现成的 Rust 引擎 / using the prebuilt Rust engine"
  SO="$REPO_ROOT/python/guandan/_core.abi3.so"
  [ -f "$SO" ] || die "没有 $SO，先在有 cargo 的机器上 maturin build 一次 / no prebuilt engine at $SO"
  SITE="$("$VENV_PY" -c 'import site; print(site.getsitepackages()[0])')"
  rm -rf "$SITE/guandan"
  mkdir -p "$SITE/guandan"
  ( cd "$REPO_ROOT/python/guandan" && find . -name '__pycache__' -prune -o -type f -print0 \
      | while IFS= read -r -d '' f; do
          mkdir -p "$SITE/guandan/$(dirname "$f")"
          cp -a "$f" "$SITE/guandan/$f"
        done )
  [ -f "$SITE/guandan/_core.abi3.so" ] || die "引擎没装进构建环境 / the engine did not make it into the build venv"
  ok "引擎就位 / engine in place: $SO"
else
  log "编 Rust 引擎 / building the Rust engine (maturin build --release)"
  rm -f "$WHEELS"/*.whl
  "$VENV_PY" -m maturin build --release --interpreter "$VENV_PY" --out "$WHEELS" 2>&1 | tail -5
  WHEEL="$(ls -1 "$WHEELS"/*.whl 2>/dev/null | head -1)"
  [ -n "$WHEEL" ] || die "maturin 没产出 wheel / maturin produced no wheel"
  ok "引擎编好了 / engine built: $(basename "$WHEEL")"
  # 这个 wheel 是**中间产物**（它把引擎和 python 源码带进构建环境，冻包时用）。
  # 它的版本号来自 pyproject.toml（仓库里的默认版，**发版不改那个文件**）——
  # 程序自己的版本在发布目录的 VERSION 文件里（见 python/guandan/__init__.py）。
  log "（wheel 是中间产物，版本号是仓库里的默认版；程序自己的版本是发布目录的 VERSION 文件里的 $VERSION）"

  log "把引擎装进构建环境 / installing the engine into the build venv"
  "${PIP[@]}" --no-deps "$WHEEL" >/dev/null
fi

if [ "$WITH_TORCH" = 1 ]; then
  log "装 PyTorch（包会大到几个 GB） / installing PyTorch (the package will be huge)"
  "${PIP[@]}" torch --index-url https://download.pytorch.org/whl/cpu >/dev/null \
    || "${PIP[@]}" torch >/dev/null
  ok "PyTorch 就绪 / PyTorch ready"
fi

# ------------------------------------------------------ PyInstaller 冻包 / freeze
log "冻包 / freezing the app with PyInstaller"
rm -rf "$BUILD/dist" "$BUILD/work" "$BUILD/spec"
mkdir -p "$BUILD/work" "$BUILD/spec"

EXCLUDES=(--exclude-module tkinter --exclude-module pytest --exclude-module IPython --exclude-module pip --exclude-module setuptools)
# 不带 PyTorch 时把它排除掉（省几百 MB）；带了就别排除
[ "$WITH_TORCH" = 0 ] && EXCLUDES+=(--exclude-module torch)

FREEZE_MODE=(--onedir)
[ "$ONEFILE" = 1 ] && FREEZE_MODE=(--onefile)

# 这一版的号写在这里，**打进包里**（程序启动时读它，见 python/guandan/__init__.py）：
# 单文件版（用户只下载一个 exe）也得知道自己是谁。
printf '%s\n' "$VERSION" > "$BUILD/VERSION"

"$VENV_PY" -m PyInstaller \
  --noconfirm \
  "${FREEZE_MODE[@]}" \
  --console \
  --name guandan \
  --log-level "$PYINSTALLER_LOG_LEVEL" \
  --collect-all guandan \
  --collect-submodules uvicorn \
  --collect-submodules websockets \
  --hidden-import qrcode.image.svg \
  --add-data "$BUILD/VERSION:." \
  "${EXCLUDES[@]}" \
  --distpath "$BUILD/dist" \
  --workpath "$BUILD/work" \
  --specpath "$BUILD/spec" \
  "$REPO_ROOT/packaging/portable.py"

[ -x "$BUILD/dist/guandan" ] || die "PyInstaller 没产出可执行文件 / PyInstaller produced no executable"
ok "冻好了 / frozen"

# ---------------------------------------------------------- 组装发布目录 / stage
log "组装发布目录 / assembling the release directory"
rm -rf "$RELEASE"
mkdir -p "$RELEASE"
# PyInstaller 6：目录版产物在 dist/<name>/ 里面（可执行文件 + _internal/）；
# 单文件版产物就是 dist/<name> 这一个文件。
if [ -d "$BUILD/dist/guandan" ]; then
  cp -a "$BUILD/dist/guandan/." "$RELEASE/"
else
  cp -a "$BUILD/dist/guandan" "$RELEASE/guandan"
fi
[ -f "$RELEASE/guandan" ] || die "没有产出可执行文件 / no executable was produced"
if [ "$ONEFILE" = 0 ]; then
  [ -d "$RELEASE/_internal" ] || die "目录版缺少 _internal / the onedir build has no _internal"
fi
chmod 0755 "$RELEASE/guandan"

mkdir -p "$RELEASE/guandan_data" "$RELEASE/playHistory" "$RELEASE/logs" "$RELEASE/run" "$RELEASE/bin" "$RELEASE/etc"
for f in run.sh start.sh stop.sh status.sh; do
  install -m 0755 "$REPO_ROOT/packaging/linux/$f" "$RELEASE/bin/$f"
done
install -m 0644 "$REPO_ROOT/packaging/linux/guandan.service" "$RELEASE/etc/guandan.service"
install -m 0644 "$REPO_ROOT/packaging/linux/README.txt" "$RELEASE/README.txt"
install -m 0644 "$REPO_ROOT/LICENSE" "$RELEASE/LICENSE"
printf '%s\n' "$VERSION" > "$RELEASE/VERSION"

# ------------------------------------------------------------ 自检 / self test
if [ "$RUN_SMOKE" = 1 ]; then
  log "自检（在没有 Python 环境变量的干净环境里跑） / self test (clean env, no Python on the PATH)"
  ( cd "$RELEASE" && env -i HOME="$RELEASE" TMPDIR=/tmp ./guandan --selftest ) \
    || die "自检没过 / the self test failed"
  ok "自检通过 / self test passed"

  log "冒烟测试（起服务 + 真的打一桌 AI 对局） / smoke test (start the server, play a real AI table)"
  TEST_PORT=$(( 18000 + RANDOM % 2000 ))
  # exec：让服务进程顶替这个子进程，$! 才是服务真正的 pid
  ( cd "$RELEASE" && exec env -i HOME="$RELEASE" TMPDIR=/tmp ./guandan --port="$TEST_PORT" --no-browser ) \
      > "$BUILD/server.log" 2>&1 &
  echo $! > "$BUILD/server.pid"
  SMOKE_RC=0
  if [ "$WITH_TORCH" = 1 ]; then
    GUANDAN_EXPECT_PORTABLE=0 "$VENV_PY" "$REPO_ROOT/packaging/ci_smoke.py" "$TEST_PORT" || SMOKE_RC=$?
  else
    "$VENV_PY" "$REPO_ROOT/packaging/ci_smoke.py" "$TEST_PORT" || SMOKE_RC=$?
  fi
  if [ -f "$BUILD/server.pid" ]; then kill "$(cat "$BUILD/server.pid")" 2>/dev/null || true; fi
  if [ "$SMOKE_RC" != 0 ]; then
    warn "冒烟测试没过，服务日志 / smoke test failed, server log:"
    tail -n 40 "$BUILD/server.log" >&2 || true
    die "冒烟测试没过 / smoke test failed"
  fi
  ok "冒烟测试通过 / smoke test passed"
else
  warn "跳过了自检和冒烟测试 / skipped the self test and the smoke test"
fi

# ---------------------------------------------------------------- 打包 / tar it
log "打包 / packing"
mkdir -p "$OUT"
TARBALL="$OUT/$RELEASE_NAME.tar.gz"
rm -f "$TARBALL" "$TARBALL.sha256"
tar -czf "$TARBALL" -C "$BUILD/release" "$RELEASE_NAME"
( cd "$OUT" && sha256sum "$(basename "$TARBALL")" > "$(basename "$TARBALL").sha256" )

# ---------------------------------------------------------------- 报告 / report
# 包里所有 ELF 文件用到的最高 glibc 版本 —— 目标机的 glibc 不能比它低
# The highest glibc version any bundled ELF file needs; the target must be at least this.
# 除了直接扫文件，还顺着 DT_NEEDED 追一层：PyInstaller 会把依赖的系统库（比如
# libstdc++）一起打进去，那些库不在 site-packages 里，只扫目录是找不到的。
# 输出两行：版本号，和是哪个文件带来的（多半是打包机器的 libstdc++）。
glibc_requirement() {
  local max="" who="" f v needed path dir i=0
  local -A seen=()
  local -a queue=()

  for dir in "$@"; do
    [ -d "$dir" ] || continue
    while IFS= read -r f; do queue+=("$f"); done \
      < <(find "$dir" -type f \( -name '*.so' -o -name '*.so.*' -o -name 'guandan' \) 2>/dev/null)
  done

  while [ "$i" -lt "${#queue[@]}" ]; do
    f="${queue[$i]}"; i=$((i + 1))
    [ -f "$f" ] || continue
    [ "${seen[$f]:-}" = 1 ] && continue
    seen[$f]=1
    v="$( { objdump -T "$f" 2>/dev/null || true; } \
         | grep -o 'GLIBC_[0-9][0-9.]*' | cut -d_ -f2 | sort -V | tail -1 || true )"
    if [ -n "$v" ] && { [ -z "$max" ] || [ "$(printf '%s\n%s\n' "$max" "$v" | sort -V | tail -1)" = "$v" ]; }; then
      max="$v"; who="$f"
    fi
    # libc 这些是目标机自带的，PyInstaller 不会打包，忽略
    while IFS= read -r needed; do
      case "$needed" in
        libc.so.* | libm.so.* | libdl.so.* | libpthread.so.* | librt.so.* | \
        libresolv.so.* | libutil.so.* | ld-linux* | linux-vdso*) continue ;;
      esac
      path="$(resolve_lib "$needed")"
      [ -n "$path" ] && queue+=("$path")
    done < <(objdump -p "$f" 2>/dev/null | awk '/NEEDED/{print $2}')
  done
  printf '%s\n%s' "${max:-unknown}" "${who##*/}"
}

# 找一个系统库在哪 / where a system library lives
resolve_lib() {
  local n="$1" p=""
  if command -v ldconfig >/dev/null 2>&1; then
    p="$(ldconfig -p 2>/dev/null | awk -v n="$n" '$1==n {print $NF; exit}')"
  fi
  if [ -z "$p" ]; then
    for d in /lib/x86_64-linux-gnu /usr/lib/x86_64-linux-gnu /usr/lib64 /lib64 /usr/lib /lib; do
      if [ -f "$d/$n" ]; then p="$d/$n"; break; fi
    done
  fi
  printf '%s' "$p"
}

# 目录版：直接扫发布目录（里面就是全部依赖）
# 单文件版：依赖都压在可执行文件里，先把它们解出来再扫
SCAN_DIRS=("$RELEASE")
if [ "$ONEFILE" = 1 ]; then
  EXTRACT_DIR="$BUILD/onefile-libs"
  rm -rf "$EXTRACT_DIR"
  "$VENV_PY" "$REPO_ROOT/packaging/onefile_extract.py" "$RELEASE/guandan" "$EXTRACT_DIR" >/dev/null
  SCAN_DIRS=("$EXTRACT_DIR")
fi

GLIBC_INFO="$(glibc_requirement "${SCAN_DIRS[@]}")"
GLIBC_REQ="$(printf '%s' "$GLIBC_INFO" | head -1)"
GLIBC_WHO="$(printf '%s' "$GLIBC_INFO" | tail -1)"
# 门槛检查：包里要求的 glibc 高于红线 ⇒ 我们的机器（或客户的老机器）装不上
GLIBC_TOO_HIGH=0
if [ "$GLIBC_REQ" != "unknown" ] && [ "$(printf '%s\n%s\n' "$GLIBC_MAX" "$GLIBC_REQ" | sort -V | tail -1)" = "$GLIBC_REQ" ] \
   && [ "$GLIBC_REQ" != "$GLIBC_MAX" ]; then
  GLIBC_TOO_HIGH=1
fi
PKG_SIZE="$(du -sh "$TARBALL" | cut -f1)"
REL_SIZE="$(du -sh "$RELEASE" | cut -f1)"
FILE_COUNT="$(find "$RELEASE" -type f | wc -l | tr -d ' ')"

echo
ok "打包完成 / done"
printf '   包 / package      : %s\n' "$TARBALL"
printf '   大小 / size       : %s (解包后 %s，%s 个文件)\n' "$PKG_SIZE" "$REL_SIZE" "$FILE_COUNT"
printf '   架构 / arch       : %s\n' "$ARCH"
printf '   版本 / version    : %s\n' "$VERSION"
printf '   glibc 要求 / needs: %s (目标机的 glibc 不能比它低；来自 %s)\n' "$GLIBC_REQ" "$GLIBC_WHO"
if [ "$GLIBC_TOO_HIGH" = 1 ]; then
  printf '\n'
  warn "这个包要求的 glibc 高于红线 $GLIBC_MAX —— 我们的机器（lh135 = 2.39）和客户的老机器装不上！"
  warn "原因多半是打包机器太新：libstdc++ / libgcc_s 是从打包机器带进包的。"
  warn "要支持老系统：在同样老的系统上打包（见 packaging/linux/README.txt），或把 GLIBC_MAX 调高等于它。"
fi
printf '   校验和 / sha256   : %s\n' "$(cut -d' ' -f1 < "$TARBALL.sha256")"
echo
echo "   部署 / deploy:"
echo "     tar -xzf $(basename "$TARBALL") && cd $RELEASE_NAME && ./bin/start.sh"
echo
