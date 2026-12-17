"""Guandan (掼蛋) reinforcement-learning AI and LAN battle platform."""
import os
import sys

# 这里的版本号是**源码树里的本地开发版**的默认版本（和 pyproject.toml 里那个一致）。
# 发布的版本号记在 **git tag** 里（vX.Y.Z），它在三个地方找得到 ——
# **一个仓库文件都不用改**：
#   1. 环境变量 GUANDAN_VERSION（构建和自检时带上）
#   2. VERSION 文件（发布目录里挨着可执行文件的那份，或打进单文件包里的那份）
#   3. 装好的发行版的包元数据（pip 装的那份：pip install guandan-rl==X.Y.Z）
# 都找不到就退回这里的默认值。
_DEV_VERSION = "1.16.20"


def _in_source_tree() -> bool:
    """是不是在源码树里跑（python/guandan/ 的上面两级有 pyproject.toml）。

    源码树里用的是文件里的默认版本；装好的发行版用的是它自己的包元数据
    （那个才是发布时写进 wheel 的版本号）。"""
    here = os.path.dirname(os.path.abspath(__file__))
    root = os.path.dirname(os.path.dirname(here))
    return os.path.isfile(os.path.join(root, "pyproject.toml"))


def _version() -> str:
    """The version of this build (see the note above)."""
    v = (os.environ.get("GUANDAN_VERSION") or "").strip()
    if v:
        return v
    if getattr(sys, "frozen", False):
        # 冻包：VERSION 文件写着这一版的号
        #   · 目录版：发布目录里，和可执行文件挨着
        #   · 单文件版：打进了包里（sys._MEIPASS），用户只下载一个 exe 也有
        for base in (os.path.dirname(os.path.abspath(sys.executable)),
                     getattr(sys, "_MEIPASS", "")):
            if not base:
                continue
            try:
                with open(os.path.join(base, "VERSION"), encoding="utf-8") as f:
                    v = f.read().strip()
                if v:
                    return v
            except OSError:
                continue
    if _in_source_tree():
        return _DEV_VERSION
    try:
        from importlib.metadata import version as _pkg_version
        return _pkg_version("guandan-rl")
    except Exception:
        pass
    return _DEV_VERSION


__version__ = _version()
