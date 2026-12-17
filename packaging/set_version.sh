#!/usr/bin/env bash
# ---------------------------------------------------------------------------
# 写入「构建用的版本号」—— 只写 **pyproject.toml** 一个文件。
#
# 为什么只有它：maturin 从 pyproject.toml 读版本号，它决定 wheel / sdist 的
# 文件名和元数据（CI 发布的发行版就靠它）。
#
# 发布版本号的真相源是 **git tag**（vX.Y.Z），它到程序里有两条路，**都不用改仓库文件**：
#   · 冻出来的程序读**发布目录里的 VERSION 文件**（见
#     python/guandan/__init__.py 的 _version()）；
#   · pip 装上的发行版读**它自己的包元数据**（也就是这里写进去的版本号）。
#
# ⇒ **本地打包（packaging/build_linux.sh）不需要这个脚本**：仓库文件一个字都不用改
#   （改了就得还原，中途被杀还会留下脏文件）。
#   CI 里用得上：那里要发布 wheel / sdist，版本号得进到包里 —— 工作区是一次性的，
#   写完就是最终状态，不用还原。
#
# 用法 / Usage:
#   packaging/set_version.sh <version>    写入（先备份到 build/linux/version-backup）
#   packaging/set_version.sh --restore    还原（没有备份就什么都不做）
# ---------------------------------------------------------------------------
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BACKUP="$ROOT/build/linux/version-backup"
PYPROJECT="$ROOT/pyproject.toml"

restore() {
  [ -f "$BACKUP/pyproject.toml" ] || return 0
  cp -p "$BACKUP/pyproject.toml" "$PYPROJECT"
  rm -rf "$BACKUP"
  printf '版本号已还原，仓库保持干净 / version restored, the repo stays clean\n'
}

case "${1:-}" in
  --restore) restore; exit 0 ;;
  -h | --help) sed -n '2,27p' "$0"; exit 0 ;;
esac

v="${1:?用法 / usage: set_version.sh <version> | --restore}"
case "$v" in
  *[!0-9.]* | "" ) echo "版本号不对 / bad version: $v" >&2; exit 1 ;;
esac

# 上一次构建被强杀可能留下没还原的版本，先还原再写新的
restore
mkdir -p "$BACKUP"
cp -p "$PYPROJECT" "$BACKUP/pyproject.toml"

sed -i -E "s|^version[[:space:]]*=[[:space:]]*\"[^\"]*\"|version = \"$v\"|" "$PYPROJECT"

grep -q "^version = \"$v\"\$" "$PYPROJECT" || { echo "写不进 pyproject.toml / cannot write the version" >&2; exit 1; }
printf '版本号已写入：%s\n' "$v"
