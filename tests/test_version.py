"""版本号从哪儿来：发布版本记在 **git tag** 里，程序运行时自己找它 ——
发布时不改仓库里的任何文件（pyproject.toml / __init__.py 一个字都不动）。

三处找得到：环境变量 GUANDAN_VERSION、VERSION 文件（发布目录里 / 打进包里的那份）、
装好的发行版的包元数据。源码树里用文件里的默认版本。
"""
import os
import sys

import pytest

import guandan

pkg = guandan

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_the_environment_variable_wins(monkeypatch):
    monkeypatch.setenv("GUANDAN_VERSION", "9.9.9")
    assert pkg._version() == "9.9.9"


def test_the_source_tree_uses_the_default(monkeypatch):
    monkeypatch.delenv("GUANDAN_VERSION", raising=False)
    assert pkg._in_source_tree() is True, "the tests run in the source tree"
    assert pkg._version() == pkg._DEV_VERSION


def test_the_version_file_next_to_the_program_is_used(monkeypatch, tmp_path):
    """冻包：发布目录里的 VERSION 文件写着这一版的号。"""
    monkeypatch.delenv("GUANDAN_VERSION", raising=False)
    (tmp_path / "VERSION").write_text("1.16.99\n", encoding="utf-8")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "guandan"))
    assert pkg._version() == "1.16.99"


def test_a_frozen_program_without_a_version_file_falls_back(monkeypatch, tmp_path):
    monkeypatch.delenv("GUANDAN_VERSION", raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "guandan"))
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "none"), raising=False)
    assert pkg._version() == pkg._DEV_VERSION


def test_the_packaging_does_not_write_into_the_repository():
    """打包不改仓库里的任何文件 —— 版本号在发布目录的 VERSION 文件里。"""
    with open(os.path.join(REPO, "packaging", "build_linux.sh"), encoding="utf-8") as f:
        src = f.read()
    assert "set_version.sh" not in src, "the build still writes into the repository"
    # 那一版的号是写进发布目录的 VERSION 文件的
    assert '"$RELEASE/VERSION"' in src, "the release has no VERSION file"
    with open(os.path.join(REPO, "packaging", "set_version.sh"), encoding="utf-8") as f:
        setter = f.read()
    assert "INIT=" not in setter, "the CI must not rewrite __init__.py either"
