"""微信登录（登录方式的一种）。

走公众号「网页授权」这一条（scope=snsapi_userinfo）：能拿到昵称和头像，
够当玩家名用。接口测试号（mp.weixin.qq.com/debug）就有这个权限 ——
免认证、免费、回调域名不校验备案；以后有了企业资质，同一段代码换个配置
就能切到认证服务号，或者切到开放平台的扫码登录（qrconnect）。

配置在 GUANDAN_HOME/wechat.json：

    {"appid": "wx...", "secret": "...", "redirect_uri": "https://gd.timdev.cn/api/wechat/callback"}

环境变量 GUANDAN_WX_APPID / GUANDAN_WX_SECRET 优先（测试和 CI 用）。
secret 只留在这台机器上，绝不能发到浏览器。

只用标准库（这个项目没有 httpx / requests），免安装版打包不受影响。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request

from ..paths import home

CONFIG_FILE = "wechat.json"
AUTHORIZE = "https://open.weixin.qq.com/connect/oauth2/authorize"
TOKEN_URL = "https://api.weixin.qq.com/sns/oauth2/access_token"
USERINFO_URL = "https://api.weixin.qq.com/sns/userinfo"
# 下面两个是「消息接口」用的（测试号后台的「接口配置信息」那一栏）
CGI_TOKEN_URL = "https://api.weixin.qq.com/cgi-bin/token"
CGI_USERINFO_URL = "https://api.weixin.qq.com/cgi-bin/user/info"

STATE_TTL = 600      # state 有效期：10 分钟
_NONCES: dict = {}   # 用过的 state（防重放）
_NEXT: dict = {}     # state → 登录完回到哪个页面
_ACCESS: dict = {"token": "", "at": 0.0}   # 公众号的 access_token（2 小时有效）

# 备用登录：玩家把一个 6 位码发给测试号，服务器据此认出他（不需要授权域名）
CODE_TTL = 900       # 码的有效期：15 分钟
_PENDING: dict = {}  # 6 位码 -> {"openid": "", "created": t}
CODE_RE = re.compile(r"(?<!\d)(\d{6})(?!\d)")


class WeChatError(Exception):
    """微信那边出的问题，带一句能直接显示给玩家的话。"""


# 微信的错误码 → 能看懂的说法
_ERRORS = {
    40029: "授权码无效，请重新登录一次",
    40163: "授权码已经用过了，请重新登录一次",
    40003: "微信没有认出这个用户，请重新登录一次",
    41002: "缺少 access_token，请重新登录一次",
    42001: "登录已经过期，请重新登录一次",
    48001: "这个公众号没有开通「用户信息」权限，请在公众号后台开通后重试",
    40125: "微信 AppID 和 AppSecret 对不上，请检查服务器上的配置",
    45009: "微信接口调用太频繁，请稍后再试",
}


def config() -> dict:
    """微信的配置。没配就是没配，登录入口整个不出现。"""
    d = {}
    try:
        with open(os.path.join(home(), CONFIG_FILE), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    appid = os.environ.get("GUANDAN_WX_APPID") or d.get("appid") or ""
    secret = os.environ.get("GUANDAN_WX_SECRET") or d.get("secret") or ""
    token = os.environ.get("GUANDAN_WX_TOKEN") or d.get("token") or ""
    return {"appid": str(appid).strip(), "secret": str(secret).strip(),
            "redirect_uri": str(d.get("redirect_uri") or "").strip(),
            "token": str(token).strip(),   # 消息接口的 Token（可空）
            "wxid": str(d.get("wxid") or "").strip()}   # 测试号的微信号（备用登录时告诉玩家搜谁）


def configured() -> bool:
    c = config()
    return bool(c["appid"] and c["secret"])


# ---------------------------------------------------------------- state（防伪造、防重放）
def _secret() -> bytes:
    from . import accounts
    return accounts.secret()


def _sign(nonce: str) -> str:
    mac = hmac.new(_secret(), nonce.encode("utf-8"), hashlib.sha256).hexdigest()[:16]
    return f"{nonce}.{mac}"


def new_state(next_url: str = "") -> str:
    """一次授权的凭据：随机串 + 签名。"""
    nonce = secrets.token_urlsafe(12)
    now = time.time()
    for k in [k for k, t in _NONCES.items() if now - t > STATE_TTL]:
        del _NONCES[k]
    _NONCES[nonce] = now
    if next_url:
        _NEXT[nonce] = str(next_url)[:200]
    return _sign(nonce)


def check_state(state: str | None) -> bool:
    """签名对得上、还没用过、没过期 —— 才让这次回调继续。"""
    if not state or "." not in state:
        return False
    nonce = state.split(".", 1)[0]
    if not hmac.compare_digest(_sign(nonce), state):
        return False
    t = _NONCES.pop(nonce, None)
    return t is not None and time.time() - t <= STATE_TTL


def take_next(state: str | None) -> str:
    """登录完回到哪儿（只能是站内的地址，别拿它当跳板）。"""
    nonce = state.split(".", 1)[0] if state and "." in state else ""
    nxt = _NEXT.pop(nonce, "") or ""
    if nxt.startswith("#"):
        nxt = "/" + nxt          # "#/table/x" → "/#/table/x"
    if not nxt.startswith("/") or nxt.startswith("//"):
        return "/#/"
    return nxt


# ---------------------------------------------------------------- 授权链接
def auth_url(redirect_uri: str, state: str, scope: str = "snsapi_userinfo") -> str:
    """微信授权页的地址。前端拿到以后自己跳过去（不要用服务端的 302 转发 ——
    微信 2022 年 7 月起把「不是玩家主动点出来的」 snsapi_userinfo 降级成网页快照页模式，
    那样拿到的昵称不是真人）。

    scope=snsapi_base 是**静默**授权（用户无感知，只给 openid）—— 扫码回传用它。"""
    c = config()
    q = {"appid": c["appid"], "redirect_uri": redirect_uri, "response_type": "code",
         "scope": scope, "state": state}
    return AUTHORIZE + "?" + urllib.parse.urlencode(q) + "#wechat_redirect"


# ---------------------------------------------------------------- 换用户信息
def _get(url: str, params: dict, timeout: float = 10.0) -> dict:
    full = url + "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(full, headers={"User-Agent": "guandan"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
    except Exception as e:
        raise WeChatError(f"连不上微信服务器：{e}")
    try:
        d = json.loads(raw)
    except ValueError:
        raise WeChatError("微信服务器回了个看不懂的答案")
    if not isinstance(d, dict):
        raise WeChatError("微信服务器回了个看不懂的答案")
    return d


def exchange(code: str) -> dict:
    """用回调带回来的 code 换用户信息：openid、昵称、头像。

    拿到的就是微信给的那个名字 —— 玩家没设过微信昵称的话是「微信用户」，
    那种名字要靠 accounts.display_name() 过滤掉。
    """
    c = config()
    d = _get(TOKEN_URL, {"appid": c["appid"], "secret": c["secret"], "code": code,
                          "grant_type": "authorization_code"})
    err = d.get("errcode")
    if err:
        raise WeChatError(_ERRORS.get(err, f"微信授权失败（错误码 {err}）"))
    if d.get("is_snapshotuser"):
        # 网页快照页模式：拿到的不是真人，不能拿来当身份
        raise WeChatError("这次授权是「网页快照」模式，拿不到真实身份，请点「微信登录」重新授权一次")
    access_token = d.get("access_token") or ""
    openid = d.get("openid") or ""
    if not access_token or not openid:
        raise WeChatError("微信没有返回用户信息，请重新登录一次")
    u = _get(USERINFO_URL, {"access_token": access_token, "openid": openid, "lang": "zh_CN"})
    if u.get("errcode"):
        # 10005: 这个 token 的 scope 不是 snsapi_userinfo（静默授权就是这样）⇒ 只要 openid
        if u["errcode"] == 10005:
            return {"openid": openid, "unionid": d.get("unionid") or "",
                    "nickname": "", "avatar": ""}
        raise WeChatError(_ERRORS.get(u["errcode"], f"取微信昵称失败（错误码 {u['errcode']}）"))
    return {"openid": openid, "unionid": u.get("unionid") or d.get("unionid") or "",
            "nickname": u.get("nickname") or "", "avatar": u.get("headimgurl") or ""}


# ---------------------------------------------------------------- 消息接口（可选）
# 玩家给公众号发一条消息，微信就把他的 openid 推过来 —— 这是一条不依赖
# 「网页授权」弹窗的认人途径：拒绝了授权弹窗的人，关注一下、发条消息，
# 服务器照样知道他是谁。
def check_signature(signature: str, timestamp: str, nonce: str) -> bool:
    """微信的 Token 校验：把 token、timestamp、nonce 排序拼起来做 SHA1。"""
    tok = config().get("token") or ""
    if not tok or not signature:
        return False
    s = hashlib.sha1("".join(sorted([tok, str(timestamp), str(nonce)])).encode("utf-8")).hexdigest()
    return hmac.compare_digest(s, str(signature))


def parse_message(body: str) -> dict:
    """玩家发给公众号的那条消息 —— 我们只要他的 openid。"""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(body)
    except Exception:
        return {}

    def g(tag: str) -> str:
        el = root.find(tag)
        return (el.text or "").strip() if el is not None else ""

    return {"from": g("FromUserName"), "to": g("ToUserName"), "type": g("MsgType"),
            "content": g("Content")}


def access_token() -> str:
    """公众号的 access_token（2 小时有效，缓存起来，别每次都问微信要）。"""
    now = time.time()
    if _ACCESS["token"] and now < _ACCESS["at"]:
        return _ACCESS["token"]
    c = config()
    d = _get(CGI_TOKEN_URL, {"grant_type": "client_credential", "appid": c["appid"],
                              "secret": c["secret"]})
    if not d.get("access_token"):
        raise WeChatError("取公众号 access_token 失败")
    _ACCESS["token"] = d["access_token"]
    _ACCESS["at"] = now + max(60, int(d.get("expires_in") or 7200)) - 300
    return _ACCESS["token"]


def follower_name(openid: str) -> str:
    """关注了公众号的人的名字。

    老号才有真名；2021 年 9 月之后注册的新号，微信给的就是「微信用户」。
    """
    try:
        d = _get(CGI_USERINFO_URL, {"access_token": access_token(), "openid": openid,
                                    "lang": "zh_CN"})
    except WeChatError:
        return ""
    if d.get("errcode"):
        return ""
    return d.get("nickname") or ""


def reply_text(to: str, from_: str, content: str) -> str:
    """被动回复：把这段 XML 直接返回回去，微信就把它发给玩家了。"""
    def cdata(s: str) -> str:
        # CDATA 里不用转义 & < >，但内容里的 ]]> 会把 CDATA 提前关掉
        return str(s).replace("]]>", "]]]]><![CDATA[>")

    return ("<xml><ToUserName><![CDATA[%s]]></ToUserName>"
            "<FromUserName><![CDATA[%s]]></FromUserName>"
            "<CreateTime>%d</CreateTime><MsgType><![CDATA[text]]></MsgType>"
            "<Content><![CDATA[%s]]></Content></xml>") % (
        cdata(to), cdata(from_), int(time.time()), cdata(content))


# ---------------------------------------------------------------- 备用登录（发消息）
# 网页授权要求在后台配「网页授权域名」；那一步没配好的时候，这条路照样能进：
# 网页给一个 6 位码 → 玩家在微信里把它发给测试号 → 微信把消息推过来（消息接口
# 只需要一个 Token，不用域名）→ 服务器对上了号，把这个微信身份放进来。
def new_code() -> str:
    """一个 6 位的一次性码。"""
    now = time.time()
    for k in [k for k, v in _PENDING.items() if now - v["created"] > CODE_TTL]:
        del _PENDING[k]
    code = "".join(secrets.choice("0123456789") for _ in range(6))
    _PENDING[code] = {"openid": "", "created": now}
    return code


def claim_code(content: str, openid: str) -> bool:
    """玩家把码发给测试号时，微信把消息推过来 —— 在这里对号。"""
    m = CODE_RE.search(content or "")
    if not m:
        return False
    v = _PENDING.get(m.group(1))
    if v is None or v["openid"]:
        return False
    v["openid"] = openid
    return True


def bind_code(code: str, openid: str) -> bool:
    """扫码回传：手机在微信里静默授权拿到 openid，把它绑到这个码上。

    电脑上的二维码就是这个码 —— 手机扫了、电脑就能认出来。
    """
    v = _PENDING.get((code or "").strip())
    if v is None or v["openid"]:
        return False
    if time.time() - v["created"] > CODE_TTL:
        return False
    v["openid"] = openid
    return True


def peek_code(code: str) -> str:
    """网页来问：这个码对上了哪个微信账号（还没领走）。"""
    v = _PENDING.get((code or "").strip())
    if not v or not v["openid"]:
        return ""
    if time.time() - v["created"] > CODE_TTL:
        return ""
    return v["openid"]


def code_exists(code: str) -> bool:
    """这个码还在（还没被人领走、也没过期）。"""
    v = _PENDING.get((code or "").strip())
    return bool(v) and time.time() - v["created"] <= CODE_TTL


def drop_code(code: str):
    """会话已经发出去，这个码作废。"""
    _PENDING.pop((code or "").strip(), None)
