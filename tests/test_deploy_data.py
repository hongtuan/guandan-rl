"""发版时**数据搬不搬**（deploy.sh）—— 微信配置/玩家账号/密钥/权限设置丢不起。

2026-12-19 踩的坑：生产服务器（lh226）上跑的 v1.21.1 **没有** `wechat.json`
⇒ 公网上的微信登录入口整个没了（`/api/me` 里的 `wx.configured` 是假的），
而 `settings.json` 也一起丢了 ⇒ 游客限制按默认值开着 ⇒ 公网上的游客
既不能用明牌/重玩这局，又没法登录来解锁。

根因：deploy.sh 搬数据的条件是「**旧实例正在跑**」（`remote_running_version`）。
服务器刚好停着、旧 pid 文件没了 ⇒ 那一整段不搬 ⇒ 数据只剩包里那点。
⇒ 数据源改成「跑着的版本，没有就找**最新的、带着 guandan_data 的**版本」，
那几个丢不起的文件再单独兜一次底。

这些用例只跑 shell（不联网、不碰真服务器）：把 deploy.sh 里的那几个函数
抠出来，在一棵假的 ~/play 目录树上跑。
"""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

DEPLOY = pathlib.Path(__file__).resolve().parents[1] / "deploy.sh"
bash = shutil.which("bash")
pytestmark = pytest.mark.skipif(not bash, reason="bash is not installed")


def function_src(name: str) -> str:
    """The body of a shell function of deploy.sh."""
    src = DEPLOY.read_text(encoding="utf-8")
    m = re.search(rf"^{re.escape(name)}\(\) \{{\n.*?^\}}", src, re.S | re.M)
    assert m, f"{name} is not in deploy.sh"
    return m.group(0)


def run_in_a_fake_home(fn: str, call: str, home: pathlib.Path) -> str:
    """Run one function of deploy.sh with `ssh_read` replaced by a local shell.

    The function talks to the server through `ssh_read '<script>'`; here the
    script is simply run locally, against the fake ~/play of `home`."""
    script = 'ssh_read() { eval "$1"; }\n' + fn + "\n" + call
    path = home / "run.sh"
    path.write_text(script, encoding="utf-8")
    env = {**os.environ, "HOME": str(home)}
    res = subprocess.run([bash, str(path)], capture_output=True, text=True, timeout=30, env=env)
    assert res.returncode == 0, res.stdout + res.stderr
    return res.stdout.strip()


def a_fake_play(home: pathlib.Path) -> None:
    """A ~/play with a few deployed versions — the newest one has the data."""
    play = home / "play"
    for v in ("1.16.1", "1.20.1", "1.21.1"):
        (play / f"guandan-linux-x86_64-v{v}" / "guandan_data").mkdir(parents=True)
    # the newest version has the players' data
    (play / "guandan-linux-x86_64-v1.21.1" / "guandan_data" / "wechat.json").write_text("{}")
    (play / "guandan-linux-x86_64-v1.21.1" / "guandan_data" / "secret.key").write_text("00")
    # the uploaded package is a file, not a directory: it must not be picked up
    (play / "guandan-linux-x86_64-v1.21.1.tar.gz").write_bytes(b"x")


def test_the_data_comes_from_the_newest_version_with_data(tmp_path):
    """数据源：**最新的、带着 guandan_data 的**版本（不靠「旧实例在不在跑」）。"""
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    out = run_in_a_fake_home(function_src("remote_data_source"), "remote_data_source", home)
    assert out == "1.21.1", out


def test_the_uploaded_package_is_not_mistaken_for_a_version(tmp_path):
    """上传的 .tar.gz 是个文件 ⇒ 不能当成一个版本（它的数据是空的）。"""
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    out = run_in_a_fake_home(function_src("remote_data_source"), "remote_data_source", home)
    assert "tar" not in out, out


def test_the_files_that_cannot_be_lost_are_found_wherever_they_are(tmp_path):
    """丢不起的文件：从**任何一个还带着它们的版本**里捞回来（最新的那个）。"""
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    # the newest version lost the WeChat config, an older one still has it
    (home / "play" / "guandan-linux-x86_64-v1.21.1" / "guandan_data" / "wechat.json").unlink()
    (home / "play" / "guandan-linux-x86_64-v1.20.1" / "guandan_data").mkdir(parents=True,
                                                                           exist_ok=True)
    (home / "play" / "guandan-linux-x86_64-v1.20.1" / "guandan_data" / "wechat.json").write_text("{}")

    out = run_in_a_fake_home(function_src("remote_critical_files"), "remote_critical_files", home)
    lines = [l.split() for l in out.splitlines() if l.strip()]
    found = {f: src for f, src in lines}
    assert "wechat.json" in found, out
    assert found["wechat.json"] == "guandan-linux-x86_64-v1.20.1/", found
    # the ones the newest version still has come from the newest version
    assert found.get("secret.key") == "guandan-linux-x86_64-v1.21.1/", found


def test_the_deploy_carries_the_data_even_when_the_old_instance_is_not_running():
    """发版脚本里：数据源不是只看「正在跑的那一版」—— 旧的没在跑也要搬。"""
    src = DEPLOY.read_text(encoding="utf-8")
    assert "remote_data_source" in src, "the data source does not fall back to the newest version"
    # the fallback is used when the running version is not known
    assert 'remote_data_source "$VERSION" || true' in src, \
        "the newest version is never used as the data source"
    # and the files that cannot be lost are fetched one by one
    assert "remote_critical_files" in src
    for f in ("wechat.json", "secret.key", "users.json", "settings.json"):
        assert f in src, f"{f} is not carried over"


def test_the_version_being_deployed_is_not_the_data_source(tmp_path):
    """⚠️ **正在部署的这一版不能当数据源**（2026-12-20 修）。

    包里**自带**一个 `guandan_data/`（打包冒烟留下的 tables.json）和一个**空的**
    `playHistory/` ⇒ 刚解压完的那一版就是「最新的、带着 guandan_data 的」那一版
    ⇒ 数据源 = 它自己 ⇒ `cp -a x/playHistory/. x/playHistory/` 报
    「are the same file」⇒ 脚本（set -e）死在那儿 ⇒ **服务器停摆**。
    """
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    # v1.22.0 is the one being deployed: just unpacked, only what the package carries
    new = home / "play" / "guandan-linux-x86_64-v1.22.0"
    (new / "guandan_data").mkdir(parents=True)
    (new / "guandan_data" / "tables.json").write_text("{}")
    (new / "playHistory").mkdir()

    out = run_in_a_fake_home(function_src("remote_data_source"),
                             "remote_data_source 1.22.0", home)
    assert out == "1.21.1", out


def test_a_version_with_only_the_packaged_data_is_not_the_data_source(tmp_path):
    """⚠️ **光有 `guandan_data/` 这个目录不算数**（2026-12-20 修）。

    之前部署失败、只解压上去的那些目录是「最新的」⇒ 会被当成数据源 ⇒
    里面是空的 ⇒ **牌局记录全丢**。真数据 = 牌局记录不空，或者那几个丢不起的文件在。
    """
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    # v1.22.0: unpacked, but empty —— only what the package carries
    empty = home / "play" / "guandan-linux-x86_64-v1.22.0"
    (empty / "guandan_data").mkdir(parents=True)
    (empty / "guandan_data" / "tables.json").write_text("{}")
    (empty / "playHistory").mkdir()

    out = run_in_a_fake_home(function_src("remote_data_source"), "remote_data_source", home)
    assert out == "1.21.1", out


def test_the_records_are_the_data_source_when_there_are_no_other_files(tmp_path):
    """只有牌局记录（没有微信配置）的那一版，也算数 —— 记录丢不起。"""
    home = tmp_path / "home"
    home.mkdir()
    a_fake_play(home)
    old = home / "play" / "guandan-linux-x86_64-v1.21.1"
    (old / "guandan_data" / "wechat.json").unlink()
    (old / "guandan_data" / "secret.key").unlink()
    (old / "playHistory").mkdir(parents=True)
    (old / "playHistory" / "gdh_2026_12_20_16_32_10.json").write_text("{}")

    out = run_in_a_fake_home(function_src("remote_data_source"), "remote_data_source", home)
    assert out == "1.21.1", out


def test_the_deploy_never_copies_a_directory_onto_itself():
    """搬数据的源和目标不能是同一个目录（那会让 cp 报错、脚本死掉）。"""
    src = DEPLOY.read_text(encoding="utf-8")
    assert 'remote_data_source "$VERSION"' in src, \
        "the version being deployed is not excluded from the data source"
    assert '[ "$datasrc" != "$dir" ]' in src, \
        "the data source may be the directory being deployed"


def test_the_carried_files_are_only_readable_by_the_owner():
    """微信配置、密钥、玩家账号：权限是 600（只有本机读得到）。"""
    src = DEPLOY.read_text(encoding="utf-8")
    for f in ("wechat.json", "secret.key", "users.json"):
        assert f"chmod 600 '$play/$dir/guandan_data/{f}'" in src, \
            f"{f} is not chmod'ed after the deploy"
