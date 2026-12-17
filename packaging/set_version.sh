#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 写入 / 还原「构建用的版本号」。
#
# 构建期的版本号要出现在两个地方：
#   pyproject.toml 的 [project].version      -> maturin 读它（wheel 的文件名与元数据）
#   python/guandan/__init__.py 的 __version__ -> 冻进包里（服务器 /api/info 报的就是它）
#
# 发布的版本号记在 **git tag** 里（v1.16.21），发布流程不想因此把仓库改脏
# ⇒ 只在构建期间写进去，打完（无论成功失败）用 --restore 还原。
#
# 用法 / Usage:
#   packaging/set_version.sh <version>    写入（先备份到 build/linux/version-backup）
#   packaging/set_version.sh --restore    还原（没有备份就什么都不做）
#
# CI 里也可以用（工作区是一次性的，不必还原）：写完就是最终状态。
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP="$ROOT/build/linux/version-backup"
PYPROJECT="$ROOT/pyproject.toml"
INIT="$ROOT/python/guandan/__init__.py"

restore() {
  [ -f "$BACKUP/pyproject.toml" ] || return 0
  cp -p "$BACKUP/pyproject.toml" "$PYPROJECT"
  cp -p "$BACKUP/__init__.py" "$INIT"
  rm -rf "$BACKUP"
  printf '版本号已还原，仓库保持干净 / version restored, the repo stays clean\n'
}

case "${1:-}" in
  --restore) restore; exit 0 ;;
  -h | --help) sed -n '2,20p' "$0"; exit 0 ;;
esac

v="${1:?用法 / usage: set_version.sh <version> | --restore}"
case "$v" in
  *[!0-9.]* | "" ) echo "版本号不对 / bad version: $v" >&2; exit 1 ;;
esac

# 上一次构建被强杀可能留下没还原的版本，先还原再写新的
restore
mkdir -p "$BACKUP"
cp -p "$PYPROJECT" "$BACKUP/pyproject.toml"
cp -p "$INIT" "$BACKUP/__init__.py"

sed -i -E "s|^version[[:space:]]*=[[:space:]]*\"[^\"]*\"|version = \"$v\"|" "$PYPROJECT"
sed -i -E "s|^__version__[[:space:]]*=[[:space:]]*\"[^\"]*\"|__version__ = \"$v\"|" "$INIT"

grep -q "^version = \"$v\"\$" "$PYPROJECT" || { echo "写不进 pyproject.toml / cannot write the version" >&2; exit 1; }
grep -q "^__version__ = \"$v\"\$" "$INIT" || { echo "写不进 __init__.py / cannot write the version" >&2; exit 1; }
printf '版本号已写入：%s\n' "$v"
