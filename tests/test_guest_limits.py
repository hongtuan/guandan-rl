"""游客限制：没微信登录的人不能用记牌器、出牌统计、重新发牌、重玩这局、明牌。

这是一条**产品策略**，不是安全边界 —— 目的是给微信登录一个看得见的好处。
真正拦住它的是服务端：那些数据根本不下发，那几个动作服务端也拒收。

不受限的三种人：登录了微信的、房主/开桌的那台设备、局域网的地址
（微信登录在局域网里用不了，限制没有意义）。
"""
import asyncio
import json

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path))
    from guandan.server import app
    app.STATE["rooms"].clear()
    yield tmp_path
    app.STATE["rooms"].clear()


def _wx(home, **kw):
    """配好微信（含回调域名 —— 判断公网入口要用）。"""
    cfg = {"appid": "wx-test", "secret": "secret",
           "redirect_uri": "https://gd.timdev.cn/api/wechat/callback"}
    cfg.update(kw)
    (home / "wechat.json").write_text(json.dumps(cfg), encoding="utf-8")


def _ident(user=None, admin=False, device="dev-1", public=True):
    return {"user": user, "admin": admin, "device": device, "public": public,
            "host": "1.2.3.4", "token": None, "local": False}


def _room():
    from guandan.server.room import Room
    seats = [{"kind": "human", "name": "玩家"}, {"kind": "ai", "name": "AI 东"},
             {"kind": "ai", "name": "AI 北"}, {"kind": "ai", "name": "AI 西"}]
    return Room("real", seats, hint_model=None, timeout=0)


# ---------------------------------------------------------------- 谁受限
def test_a_guest_on_the_public_site_is_restricted(home):
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    assert r.guest_restricted(_ident()) is True


def test_a_logged_in_player_is_not_restricted(home):
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    user = {"uid": "o:someone", "nickname": "张三"}
    assert r.guest_restricted(_ident(user=user)) is False


def test_the_owner_is_never_restricted(home):
    """房主（admin）不能被自己的策略挡在门外。"""
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    r.owner = "dev-host"
    assert r.guest_restricted(_ident(admin=True)) is False          # 房主


def test_the_device_that_opened_the_table_is_a_guest_too(home):
    """⚠️ 开桌的那台设备**也是游客**。

    之前把它豁免了，结果「自己开一桌的人」全都看不到限制 —— 功能等于没做。
    """
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    r.owner = "dev-host"
    assert r.guest_restricted(_ident(device="dev-host")) is True    # 开桌的设备
    assert r.guest_restricted(_ident(device="dev-other")) is True    # 别的游客


def test_the_lan_is_not_restricted(home):
    """局域网里没法微信登录，限制没有意义。"""
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    assert r.guest_restricted(_ident(public=False)) is False


def test_the_whole_policy_can_be_switched_off(home):
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=False)
    _wx(home)
    r = _room()
    assert r.guest_restricted(_ident()) is False


# ---------------------------------------------------------------- 数据不给
def test_a_restricted_guest_gets_no_counter_or_stats_data(home):
    """记牌器和出牌统计的数据**根本不下发** —— 不是藏按钮，是没有数据。"""
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    limited = r.view(0, limited=True)
    assert "played" not in limited
    assert "leads" not in limited
    assert "kind_counts" not in limited
    assert limited["limited"] is True
    # 登录的人拿得到
    full = r.view(0, limited=False)
    assert "played" in full and "leads" in full and "kind_counts" in full


def test_a_restricted_guest_never_gets_the_other_hands(home):
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)
    r = _room()
    # 就算明牌模式打开了，受限的游客也拿不到别人的手牌
    st = r.view(0, all_hands=True, limited=True)
    assert st["hands"] == {}
    # 登录的人拿得到
    assert r.view(0, all_hands=True, limited=False)["hands"]


# ---------------------------------------------------------------- 动作被拒
def test_the_server_refuses_the_guest_actions(home):
    """重新发牌 / 重玩这局 / 明牌 —— 服务端直接拒收。"""
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, msg):
            self.sent.append(msg)

    async def run():
        r = _room()
        r.owner = "dev-host"                     # 游客不是开桌的人 ⇒ 连管理权都没有
        ws = FakeWS()
        r.idents[ws] = _ident(device="dev-guest")
        await r.handle(0, ws, {"action": "redeal"})
        await r.handle(0, ws, {"action": "replay"})
        await r.handle(0, ws, {"action": "reveal", "on": True})
        return r, ws

    r, ws = asyncio.run(run())
    msgs = [m.get("message", "") for m in ws.sent]
    assert any("微信登录" in m for m in msgs), msgs
    assert r.pending_redeal is False
    assert r.pending_replay is False
    assert not r.reveal


def test_the_guest_who_opened_the_table_cannot_redeal_either(home):
    """游客开桌 ⇒ 也不能重新发牌、重玩这局（它们也是操纵牌局）。

    放行的只有房主（admin）。
    """
    from guandan.server import perm
    from guandan.server.room import Room
    perm.update(guest_restrict=True)
    _wx(home)

    class FakeWS:
        def __init__(self):
            self.sent = []

        async def send_json(self, msg):
            self.sent.append(msg)

    async def run(device, admin=False):
        r = _room()
        r.owner = "dev-host"
        ws = FakeWS()
        r.idents[ws] = _ident(device=device, admin=admin)
        await r.handle(0, ws, {"action": "redeal"})
        await r.handle(0, ws, {"action": "replay"})
        return r, ws

    # 游客开桌的设备 ⇒ 拒
    r, ws = asyncio.run(run("dev-host"))
    assert r.pending_redeal is False and r.pending_replay is False
    assert any("微信登录" in m.get("message", "") for m in ws.sent)

    # 房主 ⇒ 照常
    r, ws = asyncio.run(run("dev-host", admin=True))
    assert r.pending_redeal is True


def test_the_policy_is_exposed_to_the_browser(home):
    """/api/me 里的 guest_restrict —— 前端用它显示开关。"""
    from guandan.server import app, perm
    perm.update(guest_restrict=True)

    class Req:
        client = None
        headers = {"host": "gd.timdev.cn"}
        cookies = {}
        query_params = {}

        class _C:
            host = "1.2.3.4"
        client = _C()

    me = app.api_me(Req())
    assert me["guest_restrict"] is True
    perm.update(guest_restrict=False)
    assert app.api_me(Req())["guest_restrict"] is False
