"""微信登录这一半：授权链接、state、换用户信息。

网络是假的（把 _get 换掉），所以这个文件不联网也能跑。
"""
import json

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path))
    monkeypatch.setenv("GUANDAN_WX_APPID", "wx-test-appid")
    monkeypatch.setenv("GUANDAN_WX_SECRET", "test-secret")
    return tmp_path


def test_without_a_configuration_there_is_no_login(home, monkeypatch):
    from guandan.server import wechat
    monkeypatch.delenv("GUANDAN_WX_APPID", raising=False)
    monkeypatch.delenv("GUANDAN_WX_SECRET", raising=False)
    assert wechat.configured() is False


def test_the_authorization_url(home):
    from guandan.server import wechat
    state = wechat.new_state()
    url = wechat.auth_url("https://gd.timdev.cn/api/wechat/callback", state)
    assert url.startswith("https://open.weixin.qq.com/connect/oauth2/authorize?")
    assert "appid=wx-test-appid" in url
    assert "response_type=code" in url
    assert "scope=snsapi_userinfo" in url          # 要能拿到昵称
    assert "state=" + state.replace(".", "%2E") in url or "state=" in url
    assert url.endswith("#wechat_redirect")
    # 回调地址是编码过的
    assert "redirect_uri=https%3A%2F%2Fgd.timdev.cn%2Fapi%2Fwechat%2Fcallback" in url


def test_a_state_is_only_good_once(home):
    from guandan.server import wechat
    state = wechat.new_state()
    assert wechat.check_state(state) is True
    assert wechat.check_state(state) is False     # 重放：不行
    assert wechat.check_state("forged.state") is False
    assert wechat.check_state("") is False
    assert wechat.check_state(None) is False


def test_where_to_go_after_the_login(home):
    from guandan.server import wechat
    state = wechat.new_state("#/table/abc123")
    assert wechat.check_state(state)
    assert wechat.take_next(state) == "/#/table/abc123"
    # 只能是站内的地址
    state = wechat.new_state("https://evil.example/")
    assert wechat.check_state(state)
    assert wechat.take_next(state) == "/#/"


def test_exchanging_the_code_for_the_profile(home, monkeypatch):
    from guandan.server import wechat

    def fake_get(url, params, timeout=10.0):
        if "oauth2/access_token" in url:
            return {"access_token": "AT", "expires_in": 7200, "openid": "oAbc", "unionid": "uAbc"}
        return {"openid": "oAbc", "nickname": "张三", "headimgurl": "https://avatar/x", "unionid": "uAbc"}

    monkeypatch.setattr(wechat, "_get", fake_get)
    info = wechat.exchange("the-code")
    assert info["openid"] == "oAbc"
    assert info["unionid"] == "uAbc"
    assert info["nickname"] == "张三"
    assert info["avatar"] == "https://avatar/x"


def test_a_snapshot_user_is_refused(home, monkeypatch):
    """网页快照页模式拿到的不是真人，不能拿来当身份。"""
    from guandan.server import wechat

    def fake_get(url, params, timeout=10.0):
        return {"access_token": "AT", "openid": "oAbc", "is_snapshotuser": 1}

    monkeypatch.setattr(wechat, "_get", fake_get)
    with pytest.raises(wechat.WeChatError) as e:
        wechat.exchange("the-code")
    assert "快照" in str(e.value)


def test_the_wechat_error_codes_are_translated(home, monkeypatch):
    from guandan.server import wechat

    def fake_get(url, params, timeout=10.0):
        return {"errcode": 40029, "errmsg": "invalid code"}

    monkeypatch.setattr(wechat, "_get", fake_get)
    with pytest.raises(wechat.WeChatError) as e:
        wechat.exchange("the-code")
    assert "授权码无效" in str(e.value)

    def fake_get2(url, params, timeout=10.0):
        return {"errcode": 48001, "errmsg": "api unauthorized"}

    monkeypatch.setattr(wechat, "_get", fake_get2)
    with pytest.raises(wechat.WeChatError) as e:
        wechat.exchange("the-code")
    assert "用户信息" in str(e.value)


def test_the_secret_never_leaves_the_server(home):
    """配置文件里有 AppSecret —— 它不能出现在任何给浏览器的回答里。"""
    from guandan.server import wechat
    assert wechat.config()["secret"] == "test-secret"
    url = wechat.auth_url("https://gd.timdev.cn/api/wechat/callback", wechat.new_state())
    assert "test-secret" not in url


# ---------------------------------------------------------------- 消息接口
def test_the_token_check(home, monkeypatch):
    """微信提交「接口配置信息」时会先 GET 一次，签名对不上就不给配。"""
    import hashlib
    from guandan.server import wechat
    monkeypatch.setenv("GUANDAN_WX_TOKEN", "the-token")
    ts, nonce = "1700000000", "abc123"
    sig = hashlib.sha1("".join(sorted(["the-token", ts, nonce])).encode()).hexdigest()
    assert wechat.check_signature(sig, ts, nonce) is True
    assert wechat.check_signature("deadbeef", ts, nonce) is False
    assert wechat.check_signature("", ts, nonce) is False
    # 换掉 token 就不认了
    monkeypatch.setenv("GUANDAN_WX_TOKEN", "another")
    assert wechat.check_signature(sig, ts, nonce) is False


def test_reading_the_message_a_player_sent(home):
    from guandan.server import wechat
    xml = ("<xml><ToUserName><![CDATA[gh_test]]></ToUserName>"
           "<FromUserName><![CDATA[oPlayerOpenId001]]></FromUserName>"
           "<CreateTime>1700000001</CreateTime><MsgType><![CDATA[text]]></MsgType>"
           "<Content><![CDATA[你好]]></Content><MsgId>1</MsgId></xml>")
    msg = wechat.parse_message(xml)
    assert msg["from"] == "oPlayerOpenId001"
    assert msg["to"] == "gh_test"
    assert msg["type"] == "text"
    assert msg["content"] == "你好"
    # 乱七八糟的东西不能把服务器弄崩
    assert wechat.parse_message("not xml at all") == {}


def test_the_reply_we_send_back(home):
    from guandan.server import wechat
    xml = wechat.reply_text("gh_test", "oPlayerOpenId001", "你好 <掼蛋> & 大家")
    assert "<![CDATA[你好 <掼蛋> & 大家]]>" in xml
    assert "oPlayerOpenId001" in xml


# ---------------------------------------------------------------- 备用登录（发消息）
def test_the_code_is_claimed_by_the_message(home):
    """玩家把 6 位码发给测试号 —— 服务器据此认出他。"""
    from guandan.server import wechat
    code = wechat.new_code()
    assert len(code) == 6 and code.isdigit()
    # 还没发出去的时候，网页问不到人
    assert wechat.peek_code(code) == ""
    # 玩家发了
    assert wechat.claim_code("你好 " + code, "oPlayer001") is True
    assert wechat.peek_code(code) == "oPlayer001"
    # 同一个码不能被第二个人冒领
    assert wechat.claim_code(code, "oOther") is False
    # 领走之后作废
    wechat.drop_code(code)
    assert wechat.peek_code(code) == ""


def test_a_message_without_a_code_claims_nothing(home):
    from guandan.server import wechat
    code = wechat.new_code()
    assert wechat.claim_code("你好啊", "oPlayer001") is False
    assert wechat.claim_code("12345", "oPlayer001") is False      # 5 位不够
    assert wechat.claim_code("1234567", "oPlayer001") is False    # 7 位也不行
    assert wechat.peek_code(code) == ""


def test_the_message_login_gives_a_session(home):
    """码对上 → 网页拿到会话 Cookie，账号就是那个微信。"""
    from guandan.server import accounts, app, wechat
    monkey = pytest.MonkeyPatch()
    monkey.setenv("GUANDAN_WX_APPID", "wx-test")
    monkey.setenv("GUANDAN_WX_SECRET", "secret")
    monkey.setenv("GUANDAN_WX_TOKEN", "tok")
    try:
        code = wechat.new_code()
        # 玩家给测试号发了消息
        wechat.claim_code(code, "oPlayer001")
        # 消息接口那边先把人记上
        accounts.upsert("oPlayer001", "", "赵六", "")
        r = app.api_wxlogin_check(code, _FakeReq())
        assert r.body and b'"ok":true' in r.body.lower()
        assert "gd_wx=" in r.headers["set-cookie"]
        # 码用掉了，不能再用
        again = app.api_wxlogin_check(code, _FakeReq())
        assert (again.get("ok") if isinstance(again, dict)
                else b'"ok":true' in again.body.lower()) is False
    finally:
        monkey.undo()


class _FakeReq:
    def __init__(self):
        self.cookies = {}
        self.client = None
        self.headers = {}
        self.query_params = {}
        self.url = type("U", (), {"scheme": "https"})()


def test_a_silent_token_without_profile_permission_still_gives_the_openid(home, monkeypatch):
    """snsapi_base 的 token 调 userinfo 会报 10005 —— 那就只要 openid，别把整件事搞挂。"""
    from guandan.server import wechat

    def fake_get(url, params, timeout=10.0):
        if "oauth2/access_token" in url:
            return {"access_token": "AT", "openid": "oQuiet", "scope": "snsapi_base"}
        return {"errcode": 10005, "errmsg": "scope is not snsapi_userinfo"}

    monkeypatch.setattr(wechat, "_get", fake_get)
    info = wechat.exchange("the-code")
    assert info["openid"] == "oQuiet"
    assert info["nickname"] == ""      # 拿不到昵称，但身份是有的
