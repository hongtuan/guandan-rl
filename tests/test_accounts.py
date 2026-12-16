"""服务端账号：会话、牌桌绑定、座位 token。

不碰网络，也不碰 torch。
"""
import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path))
    return tmp_path


def test_a_new_account_takes_its_name_from_wechat(home):
    from guandan.server import accounts
    u = accounts.upsert("openid-1", "", "张三", "https://avatar/1")
    assert u["uid"] == "o:openid-1"
    assert u["nickname"] == "张三"
    assert accounts.display_name(u) == "张三"
    # 同一个微信再登录一次：还是同一个账号
    again = accounts.upsert("openid-1", "", "张三", "https://avatar/1")
    assert again["uid"] == u["uid"]
    assert len(accounts.tables_of(u["uid"])) == 0


def test_the_placeholder_wechat_name_is_not_used(home):
    """2021 年 9 月起新注册的微信，昵称就是「微信用户」三个字。"""
    from guandan.server import accounts
    u = accounts.upsert("openid-2", "", "微信用户", "")
    assert u["wx_nickname"] == "微信用户"
    assert u["nickname"] == ""              # 不能拿它当玩家名
    assert accounts.display_name(u) == ""   # ⇒ 首次登录要玩家自己填一个


def test_a_name_the_player_chose_wins_over_the_wechat_one(home):
    from guandan.server import accounts
    u = accounts.upsert("openid-3", "", "微信用户", "")
    accounts.set_nickname(u["uid"], "老王")
    u = accounts.upsert("openid-3", "", "微信用户", "")   # 又登录了一次
    assert accounts.display_name(u) == "老王"


def test_unionid_finds_the_same_account(home):
    """测试号和正式服务号的 openid 不一样，unionid 一样 ⇒ 还是同一个人。"""
    from guandan.server import accounts
    a = accounts.upsert("openid-old", "unionid-1", "张三", "")
    b = accounts.upsert("openid-new", "unionid-1", "张三", "")
    assert a["uid"] == b["uid"]
    assert accounts.uid_for("openid-new", "unionid-1") == "u:unionid-1"


def test_a_session_token_finds_the_account_and_logout_ends_it(home):
    from guandan.server import accounts
    u = accounts.upsert("openid-4", "", "李四", "")
    token = accounts.new_session(u["uid"])
    assert token
    assert accounts.user_of(token)["uid"] == u["uid"]
    assert accounts.user_of("") is None
    assert accounts.user_of("nonsense") is None
    accounts.logout(token)
    assert accounts.user_of(token) is None


def test_the_tables_of_an_account(home):
    from guandan.server import accounts
    u = accounts.upsert("openid-5", "", "王五", "")
    accounts.bind_table(u["uid"], "abc123", seat=1, role="player", name="王五")
    accounts.bind_table(u["uid"], "def456", role="owner", name="王五")
    rows = accounts.tables_of(u["uid"])
    assert {r["room"] for r in rows} == {"abc123", "def456"}
    seat = [r for r in rows if r["room"] == "abc123"][0]
    assert seat["seat"] == 1
    assert seat["role"] == "player"
    accounts.unbind_table(u["uid"], "abc123")
    assert [r["room"] for r in accounts.tables_of(u["uid"])] == ["def456"]


def test_the_seat_token_is_the_same_every_time(home):
    """座位 token 是算出来的：服务重启后还能重算，玩家回得来。"""
    from guandan.server import accounts
    t1 = accounts.seat_token("o:openid-6", "abc123", 0)
    t2 = accounts.seat_token("o:openid-6", "abc123", 0)
    assert t1 == t2
    assert t1 != accounts.seat_token("o:openid-6", "abc123", 1)   # 别的座位
    assert t1 != accounts.seat_token("o:openid-6", "other", 0)     # 别的桌
    assert t1 != accounts.seat_token("o:someone-else", "abc123", 0)  # 别人
    assert accounts.seat_token_matches("o:openid-6", "abc123", 0, t1)
    assert not accounts.seat_token_matches("o:openid-6", "abc123", 0, "wrong")


def test_the_key_file_is_written_and_reused(home):
    from guandan.server import accounts
    key = accounts.secret()
    assert len(key) >= 32
    assert (home / "secret.key").exists()
    accounts._SECRET["path"] = None       # 忘掉缓存，重新读一遍
    assert accounts.secret() == key


def test_the_key_is_read_back_exactly(home):
    """密钥存的是十六进制文本 —— 读回来必须一模一样。

    （直接存二进制的话，随机密钥首尾碰上空白字节（0x09/0x0a/…）会被 strip 吃掉，
    重启前后算出来的座位 token 就不一样了。）
    """
    from guandan.server import accounts
    raw = bytes(range(32))          # 里面就有制表符、换行、空格这些空白字节
    (home / "secret.key").write_text(raw.hex(), encoding="utf-8")
    accounts._SECRET["path"] = None
    accounts._SECRET["key"] = None
    assert accounts.secret() == raw
