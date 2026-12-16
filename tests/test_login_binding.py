"""牌桌和微信账号的绑定。

这是「微信登录之后能回到自己那张桌」这件事本身：座位归谁、名字从哪来、
换台设备还能不能管自己开的桌、服务重启之后桌子还在不在。

这些用例直接调路由函数（不需要 httpx），但走的是真的代码路径。
"""
import urllib.parse

import pytest


class FakeRequest:
    """Just enough of a Request for the route functions."""

    def __init__(self, wx_token=None, device="dev-1"):
        self.cookies = {"gd_wx": wx_token} if wx_token else {}
        self.client = None
        self.headers = {"x-guandan-device": device}
        self.query_params = {}
        self.url = type("U", (), {"scheme": "http"})()
        self.base_url = "https://gd.timdev.cn/"


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path))
    from guandan.server import app
    app.STATE["rooms"].clear()
    yield tmp_path
    app.STATE["rooms"].clear()


def new_room():
    from guandan.server.room import Room
    seats = [{"kind": "human", "name": ""}, {"kind": "ai", "name": "AI 东"},
             {"kind": "ai", "name": "AI 北"}, {"kind": "ai", "name": "AI 西"}]
    return Room("real", seats, hint_model=None, timeout=0)


def _setup_wx(home):
    """把微信配好（含回调域名 —— 公网判断要用）。"""
    import json
    (home / "wechat.json").write_text(json.dumps({
        "appid": "wx-test", "secret": "secret",
        "redirect_uri": "https://gd.timdev.cn/api/wechat/callback"}), encoding="utf-8")
    return home / "wechat.json"


def _join(app, body, request):
    """The seat and the seat token the join route answered with."""
    r = app.api_room_join(body, request)
    return r["seat"], r["token"]


def test_joining_binds_the_seat_to_the_account(home):
    from guandan.server import accounts, app
    u = accounts.upsert("openid-1", "", "张三", "")
    token = accounts.new_session(u["uid"])
    r = new_room()
    app.STATE["rooms"][r.id] = r

    seat, seat_token = _join(app, {"room": r.id, "seat": 0, "name": "冒出来的名字"},
                              FakeRequest(token))
    assert seat == 0
    assert r.seats[0].user == u["uid"]
    # 名字是账号上的，不是浏览器里填的 ⇒ 别人看到的名字不能乱填
    assert r.seats[0].name == "张三"
    # 这个座位也记在账号里
    rows = accounts.tables_of(u["uid"])
    assert rows[0]["room"] == r.id
    assert rows[0]["seat"] == 0


def test_logging_in_again_finds_the_same_seat(home):
    """换一台手机、浏览器缓存也清了 —— 再登录还是原来那个座位。"""
    from guandan.server import accounts, app
    u = accounts.upsert("openid-2", "", "李四", "")
    token = accounts.new_session(u["uid"])
    r = new_room()
    app.STATE["rooms"][r.id] = r

    seat1, tok1 = _join(app, {"room": r.id, "seat": 0}, FakeRequest(token, device="phone-a"))
    # 另一台设备：没有座位 token，只有微信登录状态
    seat2, tok2 = _join(app, {"room": r.id}, FakeRequest(token, device="phone-b"))
    assert seat1 == seat2 == 0
    assert tok1 == tok2


def test_a_guest_gets_a_random_token(home):
    """没登录的还是老样子：随机 token，座位不记在任何账号上。"""
    from guandan.server import app
    r = new_room()
    app.STATE["rooms"][r.id] = r
    seat, tok = _join(app, {"room": r.id, "seat": 0, "name": "游客"}, FakeRequest())
    assert seat == 0
    assert r.seats[0].user is None
    assert r.seats[0].name == "游客"
    assert tok


def test_the_owner_manages_the_table_from_another_device(home):
    """桌主是账号，不是浏览器：换了手机登录也还能管这张桌。"""
    from guandan.server import accounts, app
    u = accounts.upsert("openid-3", "", "王五", "")
    token = accounts.new_session(u["uid"])
    body = {"mode": "real", "length": "full", "seats": [{"kind": "human"}, {"kind": "ai"},
             {"kind": "ai"}, {"kind": "ai"}], "host_plays": True, "name": "房主"}
    made = app.api_room_create(body, FakeRequest(token, device="phone-a"))
    room = app.STATE["rooms"][made["room"]]
    assert room.owner_user == u["uid"]

    from_other = app.ident(FakeRequest(token, device="phone-b"))
    assert room.can_manage(from_other) is True
    # 别人管不了
    assert room.can_manage(app.ident(FakeRequest(device="phone-c"))) is False


def test_the_callback_creates_the_account_and_the_cookie(home, monkeypatch):
    """微信把玩家送回来：建账号、发 Cookie、跳回他原来在的那张桌。"""
    from guandan.server import accounts, app, wechat
    monkeypatch.setenv("GUANDAN_WX_APPID", "wx-test")
    monkeypatch.setenv("GUANDAN_WX_SECRET", "secret")
    monkeypatch.setattr(wechat, "exchange", lambda code: {"openid": "o-cb", "unionid": "",
                                                          "nickname": "陈六", "avatar": ""})
    state = wechat.new_state("#/table/xyz")
    resp = app.api_wechat_callback(FakeRequest(), "the-code", state)

    assert resp.status_code == 302
    assert resp.headers["location"] == "/#/table/xyz"
    cookie = resp.headers["set-cookie"]
    assert "gd_wx=" in cookie
    assert "HttpOnly" in cookie and "samesite=lax" in cookie.lower()
    # 这个 Cookie 就是那个账号
    token = cookie.split("gd_wx=")[1].split(";")[0]
    user = accounts.user_of(token)
    assert user["nickname"] == "陈六"
    assert accounts.display_name(user) == "陈六"


def test_a_forged_callback_is_refused(home, monkeypatch):
    from guandan.server import app, wechat
    monkeypatch.setenv("GUANDAN_WX_APPID", "wx-test")
    monkeypatch.setenv("GUANDAN_WX_SECRET", "secret")
    with pytest.raises(Exception) as e:
        app.api_wechat_callback(FakeRequest(), "the-code", "forged.state")
    assert "过期" in str(e.value.detail)


def test_the_tables_and_the_seats_survive_a_restart(home):
    from guandan.server import accounts, app
    u = accounts.upsert("openid-4", "", "钱九", "")
    token = accounts.new_session(u["uid"])
    body = {"mode": "real", "length": "full", "seats": [{"kind": "human"}, {"kind": "ai"},
             {"kind": "ai"}, {"kind": "ai"}], "host_plays": True, "name": "房主"}
    made = app.api_room_create(body, FakeRequest(token))
    room_id = made["room"]

    # 重启：内存里的牌桌没了，登记表还在
    app.STATE["rooms"].clear()
    assert app.STATE["rooms"] == {}
    app.restore_tables()
    assert room_id in app.STATE["rooms"]
    room = app.STATE["rooms"][room_id]
    assert room.seats[0].user == u["uid"]
    assert room.seats[0].name == "钱九"

    # 登录之后直接回到原来的座位
    seat, seat_token = _join(app, {"room": room_id}, FakeRequest(token, device="phone-new"))
    assert seat == 0
    assert room.seats[0].token == seat_token


def test_the_wechat_domain_check_file_is_served(home):
    """公众平台后台要能拿到 MP_verify_xxx.txt —— 放在数据目录里就行。"""
    from guandan.server import app
    (home / "MP_verify_abc123.txt").write_text("check-file-content", encoding="utf-8")
    resp = app.api_mp_verify("abc123")
    assert resp.media_type == "text/plain"
    assert resp.path.endswith("MP_verify_abc123.txt")
    # 没有的文件就是 404
    with pytest.raises(Exception):
        app.api_mp_verify("nosuch")
    # 路径穿越不许过
    with pytest.raises(Exception):
        app.api_mp_verify("..%2F..%2Fetc")


# ---------------------------------------------------------------- 扫码回传（电脑端）
class HostRequest(FakeRequest):
    """带 Host 头的请求（判断是不是公网域名要用）。"""

    def __init__(self, wx_token=None, device="dev-1", host="gd.timdev.cn"):
        super().__init__(wx_token, device)
        self.headers["host"] = host


def test_the_scan_handoff_binds_the_code(home, monkeypatch):
    """电脑出码 → 手机微信里静默授权 → 身份绑到码上 → 电脑登录成功。"""
    from guandan.server import accounts, app, wechat
    _setup_wx(home)
    monkeypatch.setattr(wechat, "exchange", lambda code: {"openid": "oScan1", "unionid": "",
                                                          "nickname": "扫码的人", "avatar": ""})
    code = wechat.new_code()
    # 手机扫了那个二维码 —— 拿到一页带按钮的页面（授权得玩家自己点，服务器别代劳）
    resp = app.api_wechat_handoff(FakeRequest(), code=code)
    assert resp.status_code == 200
    html = resp.body.decode()
    assert "snsapi_userinfo" in html
    assert "handoff_cb" in urllib.parse.unquote(html)
    # ⚠️ 我那个 6 位码必须叫 sid —— 微信回调会再追加一个 code=（它自己的授权码）
    assert "sid%3D" + code in html or "sid=" + code in html
    # 手机那边授权完了（code 是微信的授权码，sid 是我们那个 6 位码）
    page = app.api_wechat_handoff_cb(FakeRequest(), code="WX_AUTH_CODE",
                                     state=wechat.new_state(), sid=code)
    assert accounts.by_openid("oScan1") is not None
    # 电脑轮询：拿到身份了
    r = app.api_wxlogin_check(code, FakeRequest())
    assert r.body and b'"ok":true' in r.body.lower()
    assert "gd_wx=" in r.headers["set-cookie"]


def test_an_expired_code_is_refused(home, monkeypatch):
    from guandan.server import app, wechat
    _setup_wx(home)
    with pytest.raises(Exception):
        app.api_wechat_handoff(FakeRequest(), code="999999")


# ---------------------------------------------------------------- 必须微信登录才能玩
def test_login_is_not_required_by_default(home):
    from guandan.server import app
    app.need_login(HostRequest())          # 默认开着游客 ⇒ 不拦


def test_login_is_required_on_the_public_domain(home, monkeypatch):
    from guandan.server import app, perm
    perm.update(require_login=True)
    _setup_wx(home)
    with pytest.raises(Exception) as e:
        app.need_login(HostRequest(host="gd.timdev.cn"))
    assert "微信登录" in str(e.value.detail)
    # 登录了就放行
    from guandan.server import accounts
    u = accounts.upsert("o-x", "", "某人", "")
    tok = accounts.new_session(u["uid"])
    app.need_login(HostRequest(wx_token=tok, host="gd.timdev.cn"))      # 不抛 ⇒ 通过


def test_the_lan_is_exempt_from_the_login_requirement(home, monkeypatch):
    """局域网地址上微信登录根本用不了 ⇒ 不能把家里人挡在外面。"""
    from guandan.server import app, perm
    perm.update(require_login=True)
    _setup_wx(home)
    app.need_login(HostRequest(host="192.168.1.7"))     # 不抛 ⇒ 通过


def test_login_is_not_required_without_a_wechat_setup(home, monkeypatch):
    """没配微信就别强制 —— 否则谁也进不来。"""
    from guandan.server import app, perm
    perm.update(require_login=True)
    monkeypatch.delenv("GUANDAN_WX_APPID", raising=False)
    monkeypatch.delenv("GUANDAN_WX_SECRET", raising=False)
    (home / "wechat.json").unlink(missing_ok=True)
    app.need_login(HostRequest(host="gd.timdev.cn"))    # 不抛 ⇒ 通过
