"""系统管理员能关闭「玩家都离开了」的牌桌 —— 兜底措施。

牌桌在没人时**不会自己消失**：玩家回来还要从原处接着打，这是设计好的。
但总有些桌子没人回来了，一直占着位子（最多 8 桌）⇒ 兜底的办法就是让
系统管理员（微信登录的那一套）能主动把它关掉。

不需要 PyTorch：直接用规则引擎。
"""
import asyncio
import os

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """The settings (who is an administrator) and the table list in a temporary folder."""
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path / "home"))
    from guandan.server import app
    app.STATE["rooms"].clear()
    yield tmp_path
    app.STATE["rooms"].clear()


def _room():
    from guandan.server.room import Room
    seats = [{"kind": "human", "name": "玩家"}, {"kind": "ai", "name": "AI 东"},
             {"kind": "ai", "name": "AI 北"}, {"kind": "ai", "name": "AI 西"}]
    return Room("real", seats, hint_model=None, timeout=0)


def _ident(wx_admin=False, admin=False, device="dev-1"):
    """Who is asking: a WeChat system administrator, the host, or a guest."""
    return {"user": {"uid": "o:boss", "nickname": "阿团哥", "wx_nickname": "阿团哥"} if wx_admin else None,
            "admin": admin, "device": device, "public": True, "host": "1.2.3.4",
            "token": None, "local": False, "wx_admin": wx_admin}


class FakeWS:
    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


class FakeRequest:
    """Just enough of a request for the endpoints (who is asking)."""

    def __init__(self, host="203.0.113.7"):
        self.client = type("C", (), {"host": host})()
        self.headers = {}
        self.query_params = {}
        self.cookies = {}


def patch_ident(monkeypatch, **kw):
    """Make the endpoints see this person."""
    from guandan.server import app as app_mod

    monkeypatch.setattr(app_mod, "ident", lambda request: _ident(**kw))


# ------------------------------------------------------------------ 谁有权关
def test_the_system_administrator_is_not_the_host_but_may_close(home):
    """系统管理员**不是**这张桌的房主（房主是开桌的那台设备），但他能关。"""
    r = _room()
    r.owner = "dev-host"
    ident = _ident(wx_admin=True)
    assert r.can_manage(ident) is False, "the administrator became the host of this table"
    assert r.can_admin(ident) is True
    assert r.can_close(ident) is True


def test_a_guest_may_not_close(home):
    """游客既不是房主也不是系统管理员 ⇒ 关不了。"""
    r = _room()
    r.owner = "dev-host"
    ident = _ident(device="dev-guest")
    assert r.can_close(ident) is False


def test_the_host_may_still_close(home):
    """房主（还有开桌的那台设备）照旧能关 —— 别把这个口子堵死。"""
    r = _room()
    r.owner = "dev-host"
    assert r.can_close(_ident(admin=True)) is True
    assert r.can_close(_ident(device="dev-host")) is True


# ------------------------------------------------------------------ 牌桌上的动作
def test_the_system_administrator_can_end_the_table(home):
    """牌桌上的「结束牌桌」：系统管理员也能按。"""
    r = _room()
    r.owner = "dev-host"
    ws = FakeWS()
    r.idents[ws] = _ident(wx_admin=True)
    asyncio.run(r.handle(-1, ws, {"action": "end"}))
    assert r.closed is True
    assert not any(m.get("type") == "error" for m in ws.sent), ws.sent


def test_a_guest_cannot_end_the_table(home):
    r = _room()
    r.owner = "dev-host"
    ws = FakeWS()
    r.idents[ws] = _ident(device="dev-guest")
    asyncio.run(r.handle(-1, ws, {"action": "end"}))
    assert r.closed is False
    assert any("系统管理员" in m.get("message", "") for m in ws.sent), ws.sent


# ------------------------------------------------------------------ HTTP 关闭
def test_the_system_administrator_can_close_a_table_over_http(home, monkeypatch):
    """POST /api/room/close —— 系统管理员关得掉，桌子也从登记表里没了。"""
    from guandan.server import app as app_mod

    r = _room()
    r.owner = "dev-host"
    app_mod.STATE["rooms"][r.id] = r

    patch_ident(monkeypatch, wx_admin=True)
    out = asyncio.run(app_mod.api_room_close(FakeRequest(), {"room": r.id}))
    assert out["ok"] is True
    assert r.closed is True
    assert r.id not in app_mod.STATE["rooms"], "the closed table is still in the list"


def test_a_guest_cannot_close_a_table_over_http(home, monkeypatch):
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    r = _room()
    r.owner = "dev-host"
    app_mod.STATE["rooms"][r.id] = r

    patch_ident(monkeypatch)
    with pytest.raises(HTTPException) as e:
        asyncio.run(app_mod.api_room_close(FakeRequest(), {"room": r.id}))
    assert e.value.status_code == 403
    assert r.closed is False, "the table was closed anyway"


# ------------------------------------------------------------------ 浏览器看得见吗
def test_the_table_list_tells_the_browser_who_may_close(home, monkeypatch):
    """首页的牌桌列表：系统管理员看得到「关闭」，普通游客看不到。"""
    from guandan.server import app as app_mod

    r = _room()
    r.owner = "dev-host"
    app_mod.STATE["rooms"][r.id] = r

    patch_ident(monkeypatch, wx_admin=True)
    row = app_mod.api_rooms(FakeRequest())["rooms"][0]
    assert row["can_close"] is True
    assert row["can_manage"] is False

    patch_ident(monkeypatch)                    # 一个游客
    row = app_mod.api_rooms(FakeRequest())["rooms"][0]
    assert row["can_close"] is False


def test_the_table_page_knows_whether_it_may_be_closed(home, monkeypatch):
    """牌桌页面：/api/room 也要告诉前端「你能不能关」。"""
    from guandan.server import app as app_mod

    r = _room()
    r.owner = "dev-host"
    app_mod.STATE["rooms"][r.id] = r

    patch_ident(monkeypatch, wx_admin=True)
    info = app_mod.api_room(FakeRequest(), id=r.id)
    assert info["can_close"] is True
    assert info["can_manage"] is False


def test_the_table_page_has_a_close_button():
    """牌桌顶栏上那个「关闭牌桌」—— 谁能关由服务端说了算。"""
    src = open(os.path.join(JS_DIR, "table.js"), encoding="utf-8").read()
    assert "T('关闭牌桌')" in src, "the table has no close button"
    assert "closeBtn.style.display = S.canClose ? '' : 'none';" in src, "the button ignores the permission"
    assert "r.can_close" in src, "the page does not ask who may close"
    assert "api.post('/api/room/close'" in src, "the button does nothing"
    # the home page list: the administrator gets a 关闭 button on the stuck table too
    main = open(os.path.join(JS_DIR, "main.js"), encoding="utf-8").read()
    assert "r.can_close" in main, "the table list has no close button for the administrator"


# ------------------------------------------------------------------ 端到端
def test_the_wechat_cookie_makes_a_system_administrator(home):
    """不打补丁：微信登录的 cookie ⇒ 服务端认出他是系统管理员 ⇒ 他能关牌桌。

    走的是真的 ident()（cookie → 账号 → 管理员名单），不是替身。
    """
    from guandan.server import accounts, app as app_mod, perm

    user = accounts.upsert("openid-boss", "", "老板", "")   # 昵称不是默认那个管理员
    uid = user["uid"]
    perm.update(admins=[uid])                              # 按 uid 认（昵称会改，uid 不会）
    token = accounts.new_session(uid)
    assert token

    r = _room()
    r.owner = "dev-host"
    app_mod.STATE["rooms"][r.id] = r

    req = FakeRequest(host="203.0.113.7")   # 公网上的地址 ⇒ 不是这台机器的房主
    req.cookies = {"gd_wx": token}
    me = app_mod.api_me(req)
    assert me["wx_admin"] is True
    assert me["admin"] is False, "the administrator must not be the host of this machine"

    out = asyncio.run(app_mod.api_room_close(req, {"room": r.id}))
    assert out["ok"] is True
    assert r.closed is True
