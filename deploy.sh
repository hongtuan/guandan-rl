#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 掼蛋 AI 发布脚本 / Deploy script for Guandan AI.
#
# 一条命令走完：改版本号 -> 打包 -> 上传 -> 部署到 lh226 -> 只验证「版本上线」。
# One command: bump the version -> build -> upload -> deploy to lh226 ->
#              verify only that the new version is up.
#
# 用法 / Usage:
#   ./deploy.sh                      # 全流程（版本号自动 +1，部署前会问一次）
#   ./deploy.sh patch                # 版本号 +1（1.16.12 -> 1.16.13）
#   ./deploy.sh minor                # 次版本号 +1（1.16.12 -> 1.17.0）
#   ./deploy.sh release 1.17.0       # 指定版本号
#   ./deploy.sh build                # 只打包
#   ./deploy.sh upload               # 只上传（用已经打好的包）
#   ./deploy.sh deploy               # 只部署（用已经上传好的包）
#   ./deploy.sh rollback             # 回滚到上一个版本
#   ./deploy.sh status               # 看服务器上现在跑的是哪个版本
#   ./deploy.sh --dry-run <命令>     # 只演练，不真做
#
# 选项 / Options:
#   --yes            不问，直接做（给 CI 用）
#   --host NAME      服务器（默认 lh226）
#   --no-build       跳过打包（用已有的包）
#
# ⚠️ 部署后**只确认新版本上线**（版本号、端口、静态文件），**不做功能测试** ——
#    那台机器只有 2 核，跑冒烟必超时，功能测试由人来做。
# ---------------------------------------------------------------------------
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$REPO_ROOT"

HOST="lh226"
REMOTE_HOME=""
REMOTE_PLAY=""
PKG_DIR="$REPO_ROOT/dist/linux"
ARCH="$(uname -m)"
case "$ARCH" in
  x86_64 | amd64) ARCH="x86_64" ;;
  aarch64 | arm64) ARCH="aarch64" ;;
esac

DRY=0
ASSUME_YES=0
SKIP_BUILD=0
VERSION_ARG=""
ACTION=""

# ---------------------------------------------------------------- 日志 / logs
if [ -t 1 ]; then
  C_B=$'\033[1m'; C_C=$'\033[36m'; C_G=$'\033[32m'; C_Y=$'\033[33m'; C_R=$'\033[31m'; C_0=$'\033[0m'
else
  C_B=""; C_C=""; C_G=""; C_Y=""; C_Y=""; C_R=""; C_0=""
fi
log()  { printf '%s==>%s %s%s%s\n' "$C_C" "$C_0" "$C_B" "$*" "$C_0"; }
ok()   { printf '%s  ok%s %s\n' "$C_G" "$C_0" "$*"; }
warn() { printf '%s warn%s %s\n' "$C_Y" "$C_0" "$*" >&2; }
die()  { printf '%s fail%s %s\n' "$C_R" "$C_0" "$*" >&2; exit 1; }

# ---------------------------------------------------------------- 参数 / args
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) DRY=1; shift ;;
    --yes | -y) ASSUME_YES=1; shift ;;
    --host) HOST="${2:?--host 需要主机名}"; shift 2 ;;
    --no-build) SKIP_BUILD=1; shift ;;
    patch | minor | major | build | upload | deploy | rollback | status | release)
      ACTION="$1"; shift ;;
    --help | -h) sed -n '2,30p' "$0"; exit 0 ;;
    -*) die "不认识的选项 / unknown option: $1" ;;
    *) VERSION_ARG="$1"; shift ;;
  esac
done
[ "$ACTION" ] || ACTION="all"

run() {   # 演练模式下只打印，不真做
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s %s\n' "$C_Y" "$C_0" "$*"
  else
    "$@"
  fi
}

ssh_run() {   # 演练模式下只打印，不真做
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s ssh %s %s\n' "$C_Y" "$C_0" "$HOST" "$*"
    return 0
  fi
  ssh -o BatchMode=yes "$HOST" "$@"
}

ssh_read() {  # 只读的查询 —— 演练时也照常跑，好让演练反映真实情况
  ssh -o BatchMode=yes "$HOST" "$@"
}

ssh_do() {   # 跑一条远端命令**并把它的输出收回来**；演练模式只打印
             # （提示写到 stderr —— 免得被 $(...) 收走）
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s ssh %s %s\n' "$C_Y" "$C_0" "$HOST" "$1" >&2
    return 0
  fi
  ssh -o BatchMode=yes "$HOST" "$1"
}

# 服务器上的发布目录。**必须解析成绝对路径** —— `cd '~/play'` 里的 ~ 被单引号
# 挡住，远端 shell 不会展开它（会报 "cd: ~/play: No such file or directory"）。
remote_play() {
  if [ -z "$REMOTE_PLAY" ]; then
    REMOTE_HOME="$(ssh_read 'echo $HOME')"
    [ -n "$REMOTE_HOME" ] || die "连不上 $HOST，或者拿不到它的家目录"
    REMOTE_PLAY="$REMOTE_HOME/play"
  fi
  echo "$REMOTE_PLAY"
}

confirm() {   # 动生产机之前问一句
  if [ "$ASSUME_YES" = 1 ] || [ "$DRY" = 1 ]; then
    return 0
  fi
  printf '%s要动 %s 了，继续？%s [y/N] ' "$C_Y" "$HOST" "$C_0"
  read -r ans
  case "$ans" in
    y | Y | yes | YES) return 0 ;;
    *) die "已取消 / cancelled" ;;
  esac
}

# ---------------------------------------------------------------- 版本号 / version
cur_version() {
  # 已发布的版本以 **git tag** 为准（v1.16.20 这种）；还没有 tag 时退回仓库里的版本号。
  # 仓库里的 pyproject.toml 版本是「本地开发版」的默认值，发布流程不会去改它。
  local t
  t="$(git describe --tags --abbrev=0 2>/dev/null || true)"
  if [ -n "$t" ]; then
    echo "${t#v}"
    return
  fi
  sed -nE 's/^version[[:space:]]*=[[:space:]]*"([^"]+)".*/\1/p' pyproject.toml | head -1
}

next_version() {   # patch: 1.16.12 -> 1.16.13   minor: -> 1.17.0
  local cur="$1" kind="$2"
  local a b c
  IFS=. read -r a b c <<< "$cur"
  case "$kind" in
    patch) echo "$a.$b.$((c + 1))" ;;
    minor) echo "$a.$((b + 1)).0" ;;
    major) echo "$((a + 1)).0.0" ;;
  esac
}

pkg_name() { echo "guandan-linux-$ARCH-v$1.tar.gz"; }
pkg_path() { echo "$PKG_DIR/$(pkg_name "$1")"; }

# ---------------------------------------------------------------- 服务器上的现状
remote_running_version() {
  # 多个版本同时在跑时 ⇒ 取**最新的**那个（版本号比大小，不看目录名的字母顺序）
  ssh_read 'for d in $(ls -1d ~/play/guandan-linux-*-v*/ 2>/dev/null | grep -v tar | sort -Vr); do
             [ -f "$d/run/guandan.pid" ] || continue
             p=$(cat "$d/run/guandan.pid" 2>/dev/null)
             if [ -n "$p" ] && kill -0 "$p" 2>/dev/null; then
               basename "$d" | sed "s/.*-v//"; exit 0
             fi
           done'
}

# 数据搬给哪一版：**正在跑的那一版**；没有在跑的 ⇒ 找**最新的、带着真数据的**
# 那一版（版本号比大小，不看目录名的字母顺序）。
# 少了这一步，服务器刚好停着的时候发版 ⇒ 数据不搬 ⇒ 微信配置/玩家账号全丢。
#
# ⚠️ **要排除正在部署的那一版**（$1，2026-12-20 修）：
#   **包里自带一个 `guandan_data/`**（打包冒烟留下的 tables.json）和一个**空的**
#   `playHistory/` ⇒ 刚解压完的那一版就是「最新的、带着 guandan_data 的」那一版
#   ⇒ 数据源 = 它自己 ⇒ `cp -a x/playHistory/. x/playHistory/` 报
#   「are the same file」⇒ 脚本（set -e）**死在那儿** ⇒ 新版本起不来、
#   旧的也已经停了 ⇒ 整个服务器停摆。
#
# ⚠️ 还要看**有没有真数据**（2026-12-20 修）：光有 `guandan_data/` 这个目录
#   不算数（那是包里带的）—— 之前解压上去、部署失败的那些目录就是这样：
#   它们「最新」，但里面是空的 ⇒ 拿它当数据源 ⇒ **牌局记录全丢**。
#   真数据 = 牌局记录不空，或者微信配置/密钥/账号/权限设置在。
remote_data_source() {
  local exclude="${1:-}"
  ssh_read "exclude='$exclude'
             for d in \$(ls -1d ~/play/guandan-linux-*-v*/ 2>/dev/null | grep -v tar | sort -Vr); do
               v=\$(basename \"\$d\" | sed 's/.*-v//')
               [ \"\$v\" = \"\$exclude\" ] && continue
               [ -d \"\$d/guandan_data\" ] || continue
               real=0
               ls -A \"\$d/playHistory\" 2>/dev/null | grep -q . && real=1
               for f in wechat.json users.json secret.key settings.json; do
                 [ -f \"\$d/guandan_data/\$f\" ] && real=1
               done
               [ \"\$real\" = 1 ] || continue
               echo \"\$v\"; exit 0
             done
             exit 0"
}

# 那些**丢不起的文件**（微信配置 / 本机密钥 / 玩家账号 / 权限设置）：
# 从服务器上**任何一个还带着它们的版本**里捞回来 —— 一行一个「文件 源目录」。
# 丢一个就少一个功能：微信配置没了 ⇒ 公网上的登录入口直接消失；
# 密钥没了 ⇒ 登录玩家的座位 token 算不出来（回不去原来的座位）。
remote_critical_files() {
  ssh_read 'cd ~/play || exit 1
             for f in wechat.json secret.key users.json settings.json; do
               src=$(ls -1d guandan-linux-*-v*/ 2>/dev/null | grep -v tar | sort -Vr | \
                     while read d; do [ -f "$d/guandan_data/$f" ] && echo "$d" && break; done)
               if [ -n "$src" ]; then echo "$f $src"; fi
             done
             exit 0'
}

# ================================================================ 各个动作 / steps
do_status() {
  log "服务器 $HOST 上的情况"
  local v
  v="$(remote_running_version || true)"
  if [ -n "$v" ]; then
    ok "正在运行 v$v"
  else
    warn "没有在运行的实例"
  fi
  echo "  已上传的版本 / uploaded:"
  ssh_read 'ls -1d ~/play/guandan-linux-*-v* 2>/dev/null | sed "s|.*/||" | sort -V | tail -8' | sed 's/^/    /'
}

do_tag() {
  # 版本号不再写进仓库文件，而是**记在 git tag 里**（v1.16.21）：发布完仓库一个字都不改，
  # 不用再补一次「版本号提交」。构建时由 build_linux.sh 临时写进去、打完还原。
  local cur new
  cur="$(cur_version)"
  if [ -n "$VERSION_ARG" ]; then
    new="$VERSION_ARG"
  else
    case "$ACTION" in
      all | patch) new="$(next_version "$cur" patch)" ;;
      minor) new="$(next_version "$cur" minor)" ;;
      major) new="$(next_version "$cur" major)" ;;
      *) die "改版本号请用：./deploy.sh patch | minor | release <版本号>" ;;
    esac
  fi
  [ "$new" != "$cur" ] || die "版本号没变（$cur）"
  log "版本 $cur -> $new（记在 git tag v$new 里，仓库文件一个字都不改）"
  VERSION="$new"
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s 打 tag v%s（当前 commit）\n' "$C_Y" "$C_0" "$new"
    return 0
  fi
  if git rev-parse -q --verify "refs/tags/v$new" >/dev/null 2>&1; then
    warn "tag v$new 已经存在，沿用它"
  else
    git tag -a "v$new" -m "release v$new" HEAD
    ok "打了 tag v$new（当前 commit $(git rev-parse --short HEAD)）"
  fi
}

do_build() {
  VERSION="${VERSION:-$(cur_version)}"
  local pkg
  pkg="$(pkg_path "$VERSION")"
  log "打包 v$VERSION"
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s 打包 v%s\n' "$C_Y" "$C_0" "$VERSION"
    return 0
  fi
  export PATH="$HOME/.cargo/bin:$PATH"    # cargo 不在默认 PATH 里
  bash packaging/build_linux.sh --out "$PKG_DIR" --version "$VERSION"
  [ -f "$pkg" ] || die "包没生成 / package missing: $pkg"
  ok "包 / package: $pkg"
  sha256sum "$pkg" | sed 's/^/  /'
}

do_upload() {
  VERSION="${VERSION:-$(cur_version)}"
  local pkg
  pkg="$(pkg_path "$VERSION")"
  log "上传 v$VERSION 到 $HOST"
  if [ "$DRY" = 1 ]; then
    # 演练时先打印再返回：包还没打出来也不该在这里把演练打断
    printf '%s dry-run%s scp %s %s\n' "$C_Y" "$C_0" "$pkg" "$HOST:$(remote_play)/"
    return 0
  fi
  [ -f "$pkg" ] || die "本机没有这个包，先 build：$pkg"
  scp -o BatchMode=yes "$pkg" "$HOST:$(remote_play)/"
  ok "已上传 / uploaded"
}

do_deploy() {
  VERSION="${VERSION:-$(cur_version)}"
  local pkg dir old olddir play stopped=0
  pkg="$(pkg_name "$VERSION")"
  dir="guandan-linux-$ARCH-v$VERSION"
  play="$(remote_play)"

  log "在 $HOST 上部署 v$VERSION"
  confirm

  old="$(remote_running_version || true)"
  olddir=""
  [ -n "$old" ] && olddir="guandan-linux-$ARCH-v$old"

  # 重部同一个版本时，先停 —— 不然 rm -rf 会把正在跑的进程的文件抽走
  if [ -n "$old" ] && [ "$old" = "$VERSION" ]; then
    ssh_run "'$play/$olddir/bin/stop.sh' || true"
    sleep 2
    stopped=1
  fi

  # 解压（失败就把刚才停掉的旧实例拉起来 —— 别把服务器留在「停着的」状态）
  if ! ssh_run "cd '$play' && rm -rf '$dir' && tar -xzf '$pkg'"; then
    if [ "$stopped" = 1 ]; then
      warn "解压失败，把 v$old 拉起来"
      ssh_run "'$play/$olddir/bin/start.sh' || true"
      sleep 3
    fi
    die "解压失败 / unpack failed: $pkg"
  fi
  ok "解压 / unpacked"

  # 搬上一版的数据：牌局记录 + 数据目录（玩家账号、微信配置、密钥都在里面）
  #
  # ⚠️ **数据源不能只看「正在跑的那一版」**（2026-12-19 修）：
  # 以前是「旧实例没被认出来（服务器刚好停着 / 旧 pid 文件没了）⇒ 整段不搬」，
  # 于是微信配置、玩家账号、本机密钥、权限设置全丢了 —— 公网上的微信登录入口
  # 直接消失，游客限制还开着（游客没法登录来解锁）。
  # ⇒ 数据源改成：**跑着的版本，没有就找最新的、带着真数据的版本**；
  # 而且那几个**丢不起的文件**再单独兜一次底（从任何一个还带着它们的版本里捞回来）。
  #
  # ⚠️ **数据源不能是正在部署的这一版**（2026-12-20 修）：
  # 包里自带一个 `guandan_data/` 和一个空的 `playHistory/` ⇒ 刚解压完的那一版
  # 就是「最新的、带着 guandan_data 的」⇒ 数据源 = 它自己 ⇒
  # `cp -a x/playHistory/. x/playHistory/` 报「are the same file」
  # ⇒ 脚本（set -e）**死在这儿**，新版本起不来、旧的也已经停了。
  datasrc=""
  if [ -n "$old" ] && [ "$old" != "$VERSION" ]; then
    datasrc="$olddir"
  else
    datasrc="$(remote_data_source "$VERSION" || true)"
    [ -n "$datasrc" ] && datasrc="guandan-linux-$ARCH-v$datasrc"
  fi
  if [ -n "$datasrc" ] && [ "$datasrc" != "$dir" ]; then
    for d in playHistory guandan_data; do
      # 只搬**真的有内容**的目录；搬失败**不打断部署** ——
      # 数据搬坏了顶多丢牌局记录，不能把服务器留在「停着的」状态。
      out="$(ssh_do "cd '$play' && if [ -d '$datasrc/$d' ] && \
                        [ -n \"\$(ls -A '$datasrc/$d' 2>/dev/null)\" ]; then \
                 mkdir -p '$dir/$d' && cp -a '$datasrc/$d/.' '$dir/$d/' && echo copied \
                   || echo failed; \
               else echo empty; fi; true" || true)"
      [ "$DRY" = 1 ] && continue
      case "$out" in
        copied) ok "搬了 $datasrc 的 $d/" ;;
        failed) warn "$d 搬失败了（$datasrc -> $dir）" ;;
        *)      warn "$datasrc 里没有 $d，跳过" ;;
      esac
    done
  else
    warn "没找到带着数据的旧版本，数据不搬（第一次部署？）"
  fi

  # 兜底：微信配置 / 本机密钥 / 玩家账号 / 权限设置 —— 丢一个就少一个功能，
  # 从**任何一个还带着它们的版本**里捞回来（新目录里没有才捞）。
  remote_critical_files | while read -r f src; do
    [ -n "$f" ] && [ -n "$src" ] || continue
    ssh_run "cd '$play' && if [ ! -f '$dir/guandan_data/$f' ] && [ -f '$src/guandan_data/$f' ]; then \
               mkdir -p '$dir/guandan_data' && cp -a '$src/guandan_data/$f' '$dir/guandan_data/$f' && \
               echo '捞回了 $f（来自 $src）'; fi" || true
  done

  # 包里那个 tables.json 是打包冒烟留下的（里面是打包机的绝对路径）⇒ 删掉
  ssh_run "rm -f '$play/$dir/guandan_data/tables.json'" || true
  ssh_run "chmod 600 '$play/$dir/guandan_data/wechat.json' 2>/dev/null || true"
  ssh_run "chmod 600 '$play/$dir/guandan_data/secret.key' 2>/dev/null || true"
  ssh_run "chmod 600 '$play/$dir/guandan_data/users.json' 2>/dev/null || true"

  # 停旧起新
  if [ -n "$old" ] && [ "$old" != "$VERSION" ]; then
    ssh_run "'$play/$olddir/bin/stop.sh' || true"
    sleep 2
  fi
  # 起不来 ⇒ 把旧的那版拉回去（别让服务器就这么停着）
  if ! ssh_run "cd '$play/$dir' && ./bin/start.sh"; then
    if [ -n "$old" ] && [ "$old" != "$VERSION" ]; then
      warn "新版本起不来，把 v$old 拉回去"
      ssh_run "'$play/$olddir/bin/start.sh' || true"
      sleep 3
    fi
    die "新版本起不来 / start failed: $dir"
  fi
  sleep 5
  ok "起来了 / started"
}

do_verify() {   # 只确认「版本上线」—— 不做功能测试
  VERSION="${VERSION:-$(cur_version)}"
  log "验证上线 / verify (version only, no functional test)"
  if [ "$DRY" = 1 ]; then
    printf '%s dry-run%s 读服务器上的版本号、8000 端口和静态文件（只读，不改）\n' "$C_Y" "$C_0"
    return 0
  fi
  local v
  v="$(ssh_read 'curl -s --max-time 10 http://127.0.0.1:8000/api/info' \
        | grep -o '"version":"[^"]*"' | head -1 | cut -d'"' -f4 || true)"
  [ "$v" = "$VERSION" ] || die "服务器上的版本是 '$v'，不是 $VERSION"
  ok "版本 / version: $v"

  ssh_read 'ss -lnt 2>/dev/null | grep -q ":8000" && echo "8000 在听 / listening" || echo "8000 没在听"' \
    | sed 's/^/  /'
  local bad=0 code
  for p in / /static/js/main.js /static/css/app.css; do
    code="$(ssh_read "curl -s -o /dev/null -w '%{http_code}' --max-time 10 http://127.0.0.1:8000$p" || echo 000)"
    printf '  %-24s %s\n' "$p" "$code"
    [ "$code" = "200" ] || bad=1
  done
  [ "$bad" = 0 ] || die "有静态文件没返回 200"
  ok "静态文件都正常 / static files ok"
}

do_rollback() {
  log "回滚 / rollback"
  confirm
  local prev cur play
  play="$(remote_play)"
  prev="$(ssh_read 'ls -1d ~/play/guandan-linux-*-v* 2>/dev/null | sed "s|.*/||;s|.*-v||" | sort -V | tail -2 | head -1' || true)"
  [ -n "$prev" ] || die "服务器上只有一个版本，没法回滚"
  cur="$(remote_running_version || true)"
  [ "$prev" != "$cur" ] || die "上一个版本就是 $cur，没有别的可回滚"
  log "回滚到 v$prev（当前 v${cur:-?}）"
  ssh_run "'$play/guandan-linux-$ARCH-v$cur/bin/stop.sh' || true"
  sleep 2
  ssh_run "cd '$play/guandan-linux-$ARCH-v$prev' && ./bin/start.sh"
  sleep 5
  VERSION="$prev"
  do_verify
}

# ================================================================ 主流程 / main
case "$ACTION" in
  status) do_status ;;
  build)
    VERSION="${VERSION:-$(cur_version)}"
    do_build ;;
  upload)
    VERSION="${VERSION:-$(cur_version)}"
    do_upload ;;
  deploy)
    VERSION="${VERSION:-$(cur_version)}"
    do_deploy
    do_verify ;;
  rollback) do_rollback ;;
  release)
    [ -n "$VERSION_ARG" ] || die "release 要给版本号：./deploy.sh release 1.17.0"
    if [ "$SKIP_BUILD" = 1 ]; then
      VERSION="$VERSION_ARG"
      warn "跳过打包和上传（--no-build）"
    else
      do_tag
      do_build
      do_upload
    fi
    do_deploy
    do_verify ;;
  patch | minor | major | all)
    if [ "$SKIP_BUILD" = 1 ]; then
      # 不打包 ⇒ 不改版本：用当前版本重新部署服务器上已经有的那个包
      VERSION="$(cur_version)"
      warn "跳过打包和上传（--no-build）：用当前版本 v$VERSION 重新部署"
    else
      do_tag
      do_build
      do_upload
    fi
    do_deploy
    do_verify ;;
  *)
    die "不认识的动作 / unknown action: $ACTION"
esac

log "完成 / done"
if [ "$DRY" = 0 ] && [ -n "${VERSION:-}" ]; then
  echo "  发 GitHub Release 需要推这个 tag：git push origin v$VERSION"
fi
