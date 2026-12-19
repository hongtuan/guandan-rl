"""FastAPI application: static web UI, REST API for training / rooms, WebSocket for play."""
from __future__ import annotations

import io
import os
import socket
import time
import urllib.parse

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .. import __version__
from ..paths import list_models, resolve_model, default_model, home, set_model_entry
from . import trainer
from . import perm
from . import history
from . import accounts
from . import tables as tables_mod
from . import wechat
from ..proc import resource_limits
from ..scoring import PRESETS as scoring_presets
from .room import Room
from . import room as room_mod

WEB_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "web")

app = FastAPI(title="Guandan Mate", version=__version__)
app.mount("/static", StaticFiles(directory=WEB_DIR), name="static")


@app.middleware("http")
async def no_stale_ui(request, call_next):
    # always revalidate the web UI so that an upgrade is picked up without a hard refresh
    resp = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp

STATE = {"rooms": {}, "port": 8000}

try:  # keep the battle server light: training (if any) needs the cores
    import torch as _torch
    _torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 4)))
except Exception:
    pass


def lan_ips():
    ips = set()
    primary = None
    try:  # the address of the interface that holds the default route (normally the Wi-Fi card)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        primary = s.getsockname()[0]
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    ips = [ip for ip in ips if not ip.startswith("127.")]

    def score(ip):  # default-route address first, then typical home Wi-Fi ranges
        return (0 if ip == primary else 1 if ip.startswith("192.168.") else 2 if ip.startswith("10.") else 3, ip)
    if primary and not primary.startswith("127.") and primary not in ips:
        ips.append(primary)
    return sorted(ips, key=score)


_own = {"t": 0.0, "ips": ()}


def own_ips():
    """This computer's own addresses: opening the LAN address on the host still counts as the host."""
    if time.time() - _own["t"] > 60:
        _own["ips"], _own["t"] = tuple(lan_ips()), time.time()
    return _own["ips"]


def ident(conn) -> dict:
    """Who is asking (an HTTP request or a WebSocket): host or guest, and the browser's device id."""
    host = conn.client.host if conn.client else None
    token = conn.headers.get("x-guandan-admin") or conn.query_params.get("admin")
    device = (conn.headers.get("x-guandan-device") or conn.query_params.get("device") or "")[:64]
    user = wx_user(conn)
    return {"admin": perm.is_admin(host, token, own_ips()), "local": perm.is_local(host, own_ips()),
            "device": device, "host": host, "token": token, "user": user,
            "wx_admin": perm.is_wx_admin(user),   # 微信登录的系统管理员
            "public": is_public_host(conn)}


def is_public_host(conn) -> bool:
    """这个请求是不是走公网入口（微信登录能用的那个域名）。

    局域网地址（http://192.168.x.x:8000）微信登录根本用不了 —— 回调只能落在
    配置的公网域名上 —— 所以「必须微信登录」和「游客限制」在那儿都不生效。
    """
    cfg = wechat.config()
    if not cfg.get("redirect_uri"):
        return False
    try:
        host = (conn.headers.get("host") or "").split(":")[0].lower()
    except Exception:
        return False
    pub = urllib.parse.urlparse(cfg["redirect_uri"]).netloc.split(":")[0].lower()
    return bool(pub) and host == pub


def wx_token(conn) -> str | None:
    """The WeChat session cookie, if this browser has one."""
    try:
        return conn.cookies.get("gd_wx")
    except Exception:
        return None


def wx_user(conn) -> dict | None:
    """The WeChat account this browser is logged in as (None when not logged in)."""
    return accounts.user_of(wx_token(conn))


def need_admin(request: Request, what: str):
    if not ident(request)["admin"]:
        raise HTTPException(403, f"只有房主可以{what}")


def need_train(request: Request):
    if not (ident(request)["admin"] or perm.load()["guest_train"]):
        raise HTTPException(403, "训练中心只有房主可以使用")


def need_login(request: Request):
    """要求先微信登录才能开桌、入座（房主和已经登录的人放行）。

    只在**微信登录能用的地方**强制 —— 也就是配置的回调域名（公网 https）。
    局域网地址（http://192.168.x.x:8000）微信登录根本用不了，所以放行，
    不然一家人用手机联机就全被挡住了。
    """
    st = perm.load()
    if not st.get("require_login"):
        return
    if not wechat.configured():
        return                      # 没配微信就别强制，不然谁也进不来
    if ident(request)["admin"] or wx_user(request):
        return
    host = (request.headers.get("host") or "").split(":")[0].lower()
    pub = urllib.parse.urlparse(wechat.config()["redirect_uri"]).netloc.split(":")[0].lower()
    if not pub or host != pub:
        return                      # 局域网（或没配回调域名）：微信登录在这儿用不了，放行
    raise HTTPException(401, "请先微信登录")


def device_info():
    info = {"cuda": False, "gpu": None, "cpu_count": os.cpu_count(), "torch": None}
    try:
        import torch
        info["torch"] = torch.__version__
        if torch.cuda.is_available():
            info["cuda"] = True
            info["gpu"] = torch.cuda.get_device_name(0)
            info["gpu_mem_gb"] = round(torch.cuda.get_device_properties(0).total_memory / 1e9, 1)
    except Exception:
        pass
    return info


@app.get("/")
def index():
    return FileResponse(os.path.join(WEB_DIR, "index.html"))


@app.get("/api/me")
def api_me(request: Request):
    i = ident(request)
    st = perm.load()
    user = i["user"]
    uid = user.get("uid") if user else None
    return {"admin": i["admin"], "local": i["local"], "wx_admin": i.get("wx_admin", False),
            "pin_set": bool(st["pin_hash"]),
            "guest_create": st["guest_create"], "guest_train": st["guest_train"],
            "record_history": st["record_history"], "require_login": st.get("require_login", False),
            "guest_restrict": st.get("guest_restrict", True),
            # 管理员名单（uid）只给管理员看
            "admins": st.get("admins", []) if (i.get("admin") or i.get("wx_admin")) else [],
            "wx": {"configured": wechat.configured(), "logged_in": bool(user),
                   "nickname": accounts.display_name(user), "avatar": (user or {}).get("avatar") or "",
                   "wx_nickname": (user or {}).get("wx_nickname") or ""},
            "tables": accounts.tables_of(uid) if uid else []}


@app.post("/api/perm/login")
def api_perm_login(body: dict, request: Request):
    try:
        token = perm.login(str(body.get("pin") or ""), request.client.host if request.client else "?")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"token": token}


@app.post("/api/perm/logout")
def api_perm_logout(request: Request):
    perm.logout(ident(request)["token"])
    return {"ok": True}


@app.post("/api/perm/settings")
def api_perm_settings(body: dict, request: Request):
    # 房主和系统管理员（微信登录的那一套）都能改
    i = ident(request)
    if not (i.get("admin") or i.get("wx_admin")):
        raise HTTPException(403, "只有房主和系统管理员可以修改权限设置")
    perm.update(body.get("guest_create"), body.get("guest_train"), body.get("record_history"),
                body.get("require_login"), body.get("guest_restrict"),
                admins=body.get("admins"), admin_names=body.get("admin_names"))
    if "pin" in body:
        pin = str(body.get("pin") or "").strip()
        if pin and len(pin) < 4:
            raise HTTPException(400, "房主密码至少 4 位")
        perm.set_pin(pin)
    return api_me(request)


@app.get("/api/accounts")
def api_accounts(request: Request):
    """登录过的人（管理员在权限设置里挑管理员时用）。"""
    i = ident(request)
    if not (i.get("admin") or i.get("wx_admin")):
        raise HTTPException(403, "只有系统管理员可以看这些")
    return {"users": accounts.all_users()}


# ------------------------------------------------------------------ 微信登录
# 玩家用微信登录：服务器拿他的微信身份（openid + 昵称），记住他开的牌桌。
# 没配微信的时候这一整块不存在，界面上的登录入口也不出现。
def _redirect_uri(request: Request) -> str:
    """微信授权完把玩家送回哪里。

    配置里写了地址就用它 —— 按请求里的 Host 头拼出来的地址是可以被人指向
    任意地方的，不能拿它当回调地址。
    """
    cfg = wechat.config()
    if cfg["redirect_uri"]:
        return cfg["redirect_uri"]
    return urllib.parse.urljoin(request.base_url, "/api/wechat/callback")


@app.get("/api/wechat/auth_url")
def api_wechat_auth_url(request: Request):
    """微信授权页的地址。浏览器自己跳过去 —— 微信只认玩家点了按钮之后
    才开始的那次授权，服务器中间转一下手就变成「快照页模式」了。"""
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    state = wechat.new_state(request.query_params.get("next") or "")
    return {"url": wechat.auth_url(_redirect_uri(request), state), "configured": True}


@app.get("/api/wechat/qr")
def api_wechat_qr(request: Request):
    """授权页的二维码：手机扫一下就能在微信里登录（电脑上看更方便）。"""
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    import qrcode
    import qrcode.image.svg
    state = wechat.new_state(request.query_params.get("next") or "")
    url = wechat.auth_url(_redirect_uri(request), state)
    img = qrcode.make(url, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=1)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/api/wechat/callback")
def api_wechat_callback(request: Request, code: str = "", state: str = ""):
    """微信把玩家送回这里，带着一个授权码。"""
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    if not wechat.check_state(state):
        raise HTTPException(400, "登录请求已经过期，请重新登录一次")
    if not code:
        raise HTTPException(400, "微信没有返回授权码，请重新登录一次")
    try:
        info = wechat.exchange(code)
    except wechat.WeChatError as e:
        raise HTTPException(400, str(e))
    user = accounts.upsert(info["openid"], info["unionid"], info["nickname"], info["avatar"])
    perm.remember_admin(user)     # 按昵称认的管理员：登录这一次就把 uid 记下来
    token = accounts.new_session(user["uid"])
    resp = RedirectResponse(wechat.take_next(state) or "/#/", status_code=302)
    # nginx 在前面终结了 https ⇒ 看 X-Forwarded-Proto，别看请求自己的 scheme
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    resp.set_cookie("gd_wx", token, httponly=True, samesite="lax", secure=proto == "https",
                    max_age=accounts.SESSION_DAYS * 86400)
    return resp


@app.post("/api/wechat/logout")
def api_wechat_logout(request: Request):
    """退出微信登录（牌桌和昵称留着，下次登录还是同一个人）。"""
    accounts.logout(wx_token(request))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("gd_wx")
    return resp


# 备用登录：网页授权要在后台配「网页授权域名」，那一步没配好的时候这条路照样能进 ——
# 网页给一个 6 位码，玩家在微信里把它发给测试号，微信把消息推过来（消息接口只要
# 一个 Token，不用域名），服务器对上了号就把这个微信身份放进来。
@app.post("/api/wxlogin/code")
def api_wxlogin_code():
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    return {"code": wechat.new_code(), "wxid": wechat.config().get("wxid") or ""}


@app.get("/api/wxlogin/check/{code}")
def api_wxlogin_check(code: str, request: Request):
    """网页在这里等：玩家把码发给测试号了没有。"""
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    openid = wechat.peek_code(code)
    if not openid:
        return {"ok": False}
    user = accounts.by_openid(openid)
    if user is None:
        return {"ok": False}
    token = accounts.new_session(user["uid"])
    wechat.drop_code(code)
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    resp = JSONResponse({"ok": True, "nickname": accounts.display_name(user)})
    resp.set_cookie("gd_wx", token, httponly=True, samesite="lax", secure=proto == "https",
                    max_age=accounts.SESSION_DAYS * 86400)
    return resp


# 扫码回传：电脑上的二维码 → 手机微信里扫 → 手机静默授权（snsapi_base，用户无感知）
# → 身份绑到这个码 → 电脑轮询到身份，电脑自己就登录好了。
# （网页授权只能在微信客户端里打开，所以电脑端不能靠点链接，必须走这条「手机确认、
# 电脑接手」的路。）
@app.get("/api/wechat/handoff")
def api_wechat_handoff(request: Request, code: str = ""):
    """手机扫了这个二维码 —— 在微信里确认一下，把身份绑到这个码上。

    这里给的是**一个带按钮的页面**，不是直接跳授权页 —— 微信只认「玩家自己点出来」的
    授权，服务器 302 转过去会被降级成网页快照模式（拿到的昵称不是真人）。
    """
    if not wechat.configured():
        raise HTTPException(404, "服务器没有配置微信登录")
    code = (code or "").strip()
    if not wechat.code_exists(code):
        raise HTTPException(404, "这个码已经过期了，请回到电脑重新生成")
    state = wechat.new_state()
    cb = _redirect_uri(request).replace("/api/wechat/callback", "/api/wechat/handoff_cb")
    # ⚠️ 这里带的是 sid（我们那个 6 位码），**不能**叫 code ——
    #    微信回调时会再追加一个 code=（它自己的授权码），重名就取错了。
    redirect = f"{cb}?sid={urllib.parse.quote(code)}"
    return Response(_wx_handoff_page(wechat.auth_url(redirect, state)), media_type="text/html")


@app.get("/api/wechat/handoff_cb")
def api_wechat_handoff_cb(request: Request, code: str = "", state: str = "", sid: str = ""):
    """手机这边授权完了 —— 把身份绑到电脑那个码上。"""
    if not wechat.check_state(state):
        return _wx_page("登录请求过期了，请回到电脑重新生成二维码。", ok=False)
    if not code:
        return _wx_page("缺少授权码，请回到电脑重新生成二维码。", ok=False)
    try:
        info = wechat.exchange(code)
    except wechat.WeChatError as e:
        return _wx_page(str(e), ok=False)
    perm.remember_admin(accounts.upsert(info["openid"], info["unionid"], info["nickname"], info["avatar"]))
    if not wechat.bind_code(sid, info["openid"]):
        return _wx_page("这个码已经用过了，请回到电脑重新生成二维码。", ok=False)
    return _wx_page("认出来了！回到电脑继续就行。", ok=True)


def _wx_handoff_page(auth_url: str) -> str:
    """给手机看的一页：点一下按钮才开始授权（跟首页那个「微信登录」一个路子）。"""
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>掼蛋搭子 · 微信登录</title></head><body "
            "style=\"font-family:system-ui,-apple-system,sans-serif;text-align:center;"
            "padding:56px 24px;background:#f6f3ec;color:#2b2b2b\">"
            "<div style=\"font-size:38px\">🀄</div>"
            "<h1 style=\"font-size:20px;margin:14px 0 8px\">确认登录到这台电脑</h1>"
            "<p style=\"color:#666;margin:0 0 28px\">在微信里点下面这个按钮，允许之后"
            "这台电脑就自动登录好了</p>"
            "<button onclick=\"location.href='"
            + auth_url.replace("'", "%27") +
            "'\" style=\"font-size:18px;padding:12px 34px;border:0;border-radius:10px;"
            "background:#2e9e5b;color:#fff\">微信登录</button>"
            "</body></html>")


def _wx_page(text: str, ok: bool = True) -> Response:
    """给手机看的一页话。"""
    color = "#2e9e5b" if ok else "#c2372b"
    html = ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
            "<title>掼蛋搭子</title></head><body style=\"font-family:system-ui,sans-serif;"
            "text-align:center;padding:40px 20px;background:#f6f3ec\">"
            f"<div style=\"font-size:40px;color:{color}\">{'✓' if ok else '✗'}</div>"
            f"<p style=\"font-size:17px;color:#333\">{text}</p></body></html>")
    return Response(html, media_type="text/html")


@app.post("/api/nickname")
def api_nickname(body: dict, request: Request):
    """改自己账号上的名字 —— 别的玩家看到的就是这个名字。"""
    user = wx_user(request)
    if not user:
        raise HTTPException(403, "请先微信登录")
    name = accounts.set_nickname(user["uid"], body.get("name") or "")
    if not name:
        raise HTTPException(400, "昵称不能为空")
    return {"nickname": name}


# 消息接口（测试号后台「接口配置信息」那一栏填的 URL 指到这里）。
# 玩家给公众号发一条消息，微信就把他的 openid 推过来 —— 这是**不依赖授权弹窗**
# 的第二条认人途径：拒绝了弹窗的人，关注一下、发条消息，服务器照样知道他是谁。
@app.get("/api/wechat/hook")
def api_wechat_hook_get(request: Request, signature: str = "", timestamp: str = "",
                        nonce: str = "", echostr: str = ""):
    """微信的 Token 校验 —— 提交「接口配置信息」时微信会先 GET 一次这个地址。"""
    if not wechat.check_signature(signature, timestamp, nonce):
        raise HTTPException(403, "签名不对")
    return Response(echostr, media_type="text/plain")


@app.post("/api/wechat/hook")
async def api_wechat_hook_post(request: Request):
    """玩家发来的消息：记下他是谁。"""
    q = request.query_params
    if not wechat.check_signature(q.get("signature", ""), q.get("timestamp", ""), q.get("nonce", "")):
        raise HTTPException(403, "签名不对")
    try:
        body = (await request.body()).decode("utf-8", "replace")
    except Exception:
        body = ""
    msg = wechat.parse_message(body)
    if msg.get("from"):
        name = wechat.follower_name(msg["from"])
        perm.remember_admin(accounts.upsert(msg["from"], "", name, ""))
        # 玩家可能把备用登录的 6 位码发过来了 —— 对上了就记住他
        if wechat.claim_code(msg.get("content") or "", msg["from"]):
            return Response(wechat.reply_text(msg.get("to", ""), msg.get("from", ""),
                                              "收到你的码了，回去点「我已发送」就能进。"),
                            media_type="application/xml")
    return Response(wechat.reply_text(msg.get("to", ""), msg.get("from", ""),
                                      "已经认出你了：打开掼蛋搭子，点「微信登录」就能进。"),
                    media_type="application/xml")


# screen sizes the browsers report (to fit the table layout to the phones actually used)
CLIENTS: list[dict] = []


@app.post("/api/client")
def api_client(body: dict, request: Request):
    i = ident(request)
    row = {"t": time.strftime("%H:%M:%S"), "host": i["host"], "device": i["device"][:8]}
    for k in ("w", "h", "sw", "sh", "dpr", "fullscreen", "ua"):
        v = body.get(k)
        if isinstance(v, (int, float, bool)) or (isinstance(v, str) and len(v) <= 200):
            row[k] = v
    CLIENTS.append(row)
    del CLIENTS[:-40]
    return {"ok": True}


@app.get("/api/clients")
def api_clients(request: Request):
    need_admin(request, "查看设备屏幕信息")
    return {"clients": CLIENTS[::-1]}


@app.get("/MP_verify_{suffix}.txt")
def api_mp_verify(suffix: str):
    """微信的域名校验文件。

    公众平台后台改「网页授权域名」时，会给一个 `MP_verify_xxxx.txt`，
    要求放在域名根目录能被访问到 —— 把它丢进 `guandan_data/` 就行。
    """
    if not suffix or not all(c.isalnum() or c in "_-" for c in suffix):
        raise HTTPException(404, "not found")
    path = os.path.join(home(), f"MP_verify_{suffix}.txt")
    if not os.path.isfile(path):
        raise HTTPException(404, "not found")
    return FileResponse(path, media_type="text/plain")


@app.get("/api/info")
def api_info():
    try:
        from ..model import preset_table, RECOMMENDED_PRESET
        presets = preset_table()
    except ImportError:  # portable build: no PyTorch, play only
        presets, RECOMMENDED_PRESET = [], "medium"
    ips = lan_ips()
    port = STATE["port"]
    return {
        "version": __version__,
        "lan_urls": [f"http://{ip}:{port}/" for ip in ips],
        "home": home(),
        "device": device_info(),
        "presets": presets,
        "can_train": trainer.can_train(),
        "portable": trainer.PORTABLE,
        "recommended_preset": RECOMMENDED_PRESET,
        "default_model": default_model(),
        "cpu_count": os.cpu_count(),
        "limits": {"cuda": resource_limits("cuda"), "cpu": resource_limits("cpu")},
        "scoring": {k: v for k, v in scoring_presets.items() if v},
        "active_runs": trainer.active_runs(),
    }


@app.get("/api/qr")
def api_qr(text: str):
    import qrcode
    import qrcode.image.svg
    img = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage, box_size=10, border=1)
    buf = io.BytesIO()
    img.save(buf)
    return Response(buf.getvalue(), media_type="image/svg+xml")


@app.get("/api/models")
def api_models(all: bool = False):
    out = []
    for m in list_models(all=all):
        out.append({k: m[k] for k in ("id", "source", "group", "label", "hidden", "mtime", "size")})
    return out


@app.post("/api/models/manage")
def api_models_manage(body: dict, request: Request):
    """Rename and/or hide a model-list entry: {"key": "runs/<name>" | "models/<file>", "label"?, "hidden"?}."""
    need_admin(request, "整理模型列表")
    key = str(body.get("key") or "")
    if not (key.startswith("runs/") or key.startswith("models/") or key.startswith("builtin/")) or ".." in key:
        raise HTTPException(400, "无效的模型")
    if key.startswith("builtin/") and body.get("hidden"):
        raise HTTPException(400, "内置模型不能隐藏")
    set_model_entry(key, body.get("label"), body.get("hidden"))
    return {"ok": True}


# ------------------------------------------------------------------ training
@app.get("/api/train/runs")
def api_runs():
    return trainer.list_runs()


@app.post("/api/train/start")
def api_train_start(opts: dict, request: Request):
    need_train(request)
    if opts.get("base"):
        p = resolve_model(opts["base"])
        if not p:
            raise HTTPException(400, "找不到基准模型")
        opts["base"] = p
    try:
        name = trainer.start_run(opts)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"name": name}


@app.post("/api/train/stop")
def api_train_stop(body: dict, request: Request):
    need_train(request)
    try:
        if body.get("force"):
            trainer.force_stop(body["name"])
            return {"ok": True, "forced": True}
        r = trainer.stop_run(body["name"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return dict(r, ok=True)


@app.get("/api/train/metrics")
def api_train_metrics(name: str, since: float = 0.0):
    return {"rows": trainer.metrics(name, since), "status": trainer.run_status(name)}


@app.get("/api/train/log")
def api_train_log(name: str):
    return {"log": trainer.log_tail(name)}


@app.post("/api/train/export")
def api_train_export(body: dict, request: Request):
    need_train(request)
    try:
        p = trainer.export_model(body["run"], body["file"], body.get("as") or body["run"])
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"path": p}


# ------------------------------------------------------------------ rooms
# Several tables can run at once (each with its own players, AI and progress); the table list
# on the home page manages them.
MAX_ROOMS = 8


def rooms() -> list[Room]:
    """Open tables, oldest first."""
    for k in [k for k, r in STATE["rooms"].items() if r.closed]:
        del STATE["rooms"][k]
    return list(STATE["rooms"].values())


def get_room(room_id: str | None = None, token: str | None = None) -> Room | None:
    """The table with this id, the table that holds this seat token, or (neither given) the
    newest table, so that old clients and links keep working."""
    rs = rooms()
    if token:
        for r in rs:
            if r.seat_of_token(token) is not None:
                return r
    if room_id:
        return STATE["rooms"].get(room_id) if room_id in STATE["rooms"] and not STATE["rooms"][room_id].closed else None
    return rs[-1] if rs else None


def need_manage(r: Room, request: Request):
    """The host, or the device that opened this table."""
    if not r.can_manage(ident(request)):
        raise HTTPException(403, "只有房主或开这张桌的人可以管理这张牌桌")


def need_close(r: Room, request: Request):
    """Who may close this table: the host, whoever opened it, or the system administrator.

    The system administrator is the safety net for tables whose players all left
    (they stay open on purpose — the players may come back — but sometimes nobody
    ever does)."""
    if not r.can_close(ident(request)):
        raise HTTPException(403, "只有房主或系统管理员可以关闭这张牌桌")


def save_tables():
    """把现在开着的牌桌记到登记表上 —— 服务重启以后桌子和座位还在。"""
    tables_mod.dump(rooms())


def restore_tables():
    """把上一次开着的牌桌重新搭起来。

    桌子和座位还在，牌局从头开始（规则引擎没有整局序列化的接口，把牌存下来
    要改 Rust 引擎）。玩家再登录一次还能回到自己的座位。
    """
    for row in tables_mod.load():
        try:
            seats = [{"kind": s.get("kind") or "ai", "model": s.get("model"),
                      "name": s.get("name") or "", "user": s.get("user"),
                      "token": s.get("token")} for s in (row.get("seats") or [])]
            if len(seats) != 4:
                continue
            r = Room(row.get("mode") or "real", seats, hint_model=row.get("hint_model"),
                     timeout=int(row.get("timeout") or 0),
                     ai_speed=float(row.get("ai_speed") or 1.0),
                     length=row.get("length") or "full", think=row.get("think") or "fast",
                     scoring_name=row.get("scoring") or "none",
                     record_history=bool(row.get("record_history")),
                     room_id=row.get("id"), owner_user=row.get("owner_user"))
            r.owner = row.get("owner") or ""
            r.created = row.get("created") or time.time()
            r.score = list(row.get("score") or [0, 0])
            r.totals = list(row.get("totals") or [0, 0])
            r.points = list(row.get("points") or [0, 0])
            r.match_no = int(row.get("match_no") or 1)
            # 登录玩家的座位 token 是算出来的 ⇒ 重算一遍（密钥换过也能对上）
            for s in r.seats:
                if s.user:
                    s.token = accounts.seat_token(s.user, r.id, s.index)
            STATE["rooms"][r.id] = r
        except Exception:
            continue


@app.get("/api/rooms")
def api_rooms(request: Request):
    i = ident(request)
    return {"rooms": [dict(r.summary(), can_manage=r.can_manage(i), can_close=r.can_close(i))
                      for r in rooms()], "max": MAX_ROOMS}


@app.get("/api/room")
def api_room(request: Request, id: str = ""):
    r = get_room(id or None)
    if r is None:
        return {"exists": False}
    i = ident(request)
    return dict(r.public_info(), exists=True, can_manage=r.can_manage(i), can_close=r.can_close(i))


@app.post("/api/room/create")
def api_room_create(body: dict, request: Request):
    need_login(request)
    me = ident(request)
    user = me["user"]
    uid = user.get("uid") if user else None
    # 登录了的玩家，名字用服务器上账号里的（别人看到的名字不能由浏览器乱填）
    player_name = accounts.display_name(user) or (body.get("name") or "")
    if not (me["admin"] or perm.load()["guest_create"]):
        raise HTTPException(403, "房主没有开放其他设备开桌，请让房主开桌后扫码加入")
    mode = body.get("mode", "teach")
    seats_in = body.get("seats") or []
    model_default = resolve_model(body.get("model") or "") or default_model()
    if model_default is None:
        raise HTTPException(400, "没有可用的模型，请先训练或下载模型")
    if len(rooms()) >= MAX_ROOMS:
        raise HTTPException(400, f"最多同时开 {MAX_ROOMS} 桌，请先在首页关掉不用的牌桌")
    seats = []
    for i in range(4):
        s = seats_in[i] if i < len(seats_in) else {"kind": "ai"}
        kind = s.get("kind", "ai")
        if mode == "teach":
            kind = "human" if i == 0 else "ai"
        m = resolve_model(s.get("model") or "") or model_default
        seats.append({"kind": kind, "model": m if kind == "ai" else None, "name": s.get("name", "")})
    try:
        timeout = int(body.get("timeout") or 0)  # 0 = no limit on the turn clock
    except (TypeError, ValueError):
        timeout = 0
    timeout = 0 if timeout <= 0 else max(room_mod.TIMEOUT_MIN, min(room_mod.TIMEOUT_MAX, timeout))
    room = Room(mode, seats, hint_model=model_default, timeout=timeout,
                ai_speed=float(body.get("ai_speed", 1.0)),
                length="quick" if body.get("length") == "quick" else "full",
                think=(body.get("think") if body.get("think") in ("fast", "deep", "fused", "rule")
                       else "fast"),
                scoring_name=body.get("scoring") or "none",
                record_history=bool(body.get("record_history", perm.load()["record_history"])))
    room.owner = me["device"]
    room.owner_user = uid          # 微信账号当房主：换了手机登录也还能管这张桌
    STATE["rooms"][room.id] = room
    token = None
    seat = None
    # host_plays = False: this computer only hosts (and shows the table); the human seats are
    # taken by phones or other devices on the LAN
    if room.human_seats() and body.get("host_plays", True):
        seat, token = room.join(0 if seats[0]["kind"] == "human" else None,
                                player_name or "房主", user=uid)
    if uid:
        accounts.bind_table(uid, room.id, seat=seat, role="owner", name=player_name)
    save_tables()
    return {"room": room.id, "seat": seat, "token": token}


@app.post("/api/room/join")
def api_room_join(body: dict, request: Request):
    need_login(request)
    r = get_room(body.get("room"), body.get("token"))
    if r is None:
        if body.get("room") and body.get("token"):
            raise HTTPException(410, "这张牌桌已经关闭了")
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    user = wx_user(request)
    uid = user.get("uid") if user else None
    # 登录了的玩家，名字用服务器上账号里的（别人看到的名字不能由浏览器乱填）
    name = accounts.display_name(user) or body.get("name", "")
    try:
        seat, token = r.join(body.get("seat"), name, body.get("token"), user=uid)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if uid:
        accounts.bind_table(uid, r.id, seat=seat,
                            role="owner" if r.owner_user == uid else "player",
                            name=accounts.display_name(user))
    save_tables()
    return {"room": r.id, "seat": seat, "token": token}


@app.post("/api/room/fill_ai")
async def api_room_fill_ai(request: Request, body: dict | None = None):
    r = get_room((body or {}).get("room"))
    if r is None or r.status != "waiting":
        raise HTTPException(400, "牌桌已经开始或不存在")
    need_manage(r, request)
    r.fill_ai()
    r.maybe_start()
    await r.broadcast()
    save_tables()
    return {"ok": True}


@app.post("/api/room/pause")
async def api_room_pause(body: dict, request: Request):
    """Pause or resume a table from the table list."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    need_manage(r, request)
    r.set_pause(bool(body.get("paused")), "房主")
    await r.broadcast()
    return {"ok": True}


@app.post("/api/room/close")
async def api_room_close(request: Request, body: dict | None = None):
    rid = (body or {}).get("room")
    r = get_room(rid) if rid else None
    if r is not None:
        need_close(r, request)
    elif not rid:
        need_admin(request, "关闭所有牌桌")
    targets = [r] if r is not None else ([] if rid else rooms())  # no id: close all (old clients)
    # 是谁关的，桌上的人看得见（系统管理员关的桌别说成房主关的）
    who = "管理员" if ident(request).get("wx_admin") else "房主"
    for x in targets:
        await x.end(f"{who}关闭了这张牌桌")
        STATE["rooms"].pop(x.id, None)
    save_tables()
    return {"ok": True}


# ------------------------------------------------------------------ 牌局记录
# A record is one round (一局牌): the four hands, the moves, the result. It is written
# as a JSON file in the playHistory folder of the deployment and can be read back,
# downloaded and played on the table again.
def _record_of(body: dict) -> dict:
    """The record a request talks about: one of the files on the server, or the content
    of a file the player picked."""
    name = str(body.get("name") or "")
    if name:
        try:
            return history.read_record(name)
        except ValueError as e:
            raise HTTPException(400, str(e))
    content = body.get("content")
    if not content:
        raise HTTPException(400, "没有选择文件")
    try:
        return history.parse_record(str(content))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/room/save")
def api_room_save(body: dict, request: Request):
    """Save the round that is being played on the server (保存对局)."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    if r.seat_of_token(body.get("token")) is None and not r.can_manage(ident(request)):
        raise HTTPException(403, "只有桌上的玩家或房主可以保存对局")
    note = str(body.get("note") or "")[:2000]
    include = bool(body.get("include_history", True))
    ended = bool(body.get("ended"))   # save the round that just ended (the result dialog)
    try:
        name, path = r.save_round(note, include, ended=ended)
    except Exception as e:
        raise HTTPException(500, f"保存失败：{e}")
    return {"file": name, "size": os.path.getsize(path), "url": f"/api/history/{name}",
            "dir": history.history_dir()}


def like_key(request: Request) -> str:
    """点赞的人是谁：登录了就是他的 uid（换手机还是同一个人），没登录就是这台设备。

    没有身份就点不了赞 —— 不然一个人可以点无数次。"""
    i = ident(request)
    user = i.get("user") or {}
    uid = user.get("uid")
    if uid:
        return "u:" + str(uid)
    dev = str(i.get("device") or "").strip()
    return ("d:" + dev) if dev else ""


@app.get("/api/history")
def api_history(request: Request, sort: str = "hot"):
    """The records on the server: the most liked first (`sort=hot`, the default) or
    the newest first (`sort=time`)."""
    return {"dir": history.history_dir(), "sort": sort,
            "files": history.list_records(sort=sort, who=like_key(request))}


@app.post("/api/history/like")
def api_history_like(body: dict, request: Request):
    """给一局牌点赞 / 取消点赞。

    赞记在这一局自己的记录文件里（`rec["likes"]`）⇒ 下载下来的记录也带着。"""
    if not can_write_note(request):
        raise HTTPException(403, "登录之后才能点赞")
    who = like_key(request)
    if not who:
        raise HTTPException(400, "认不出是谁点的赞")
    name = str(body.get("name") or "")
    try:
        rec = history.read_record(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    on = bool(body.get("on", True))
    history.set_like(rec, who, on)
    history.rewrite_record(name, rec)
    return {"ok": True, "likes": history.like_count(rec), "liked": on, "file": name}


@app.post("/api/history/delete")
def api_history_delete(body: dict, request: Request):
    """删除一份记录文件 —— 系统管理员的特权（清理数据）。"""
    i = ident(request)
    if not (i.get("admin") or i.get("wx_admin")):
        raise HTTPException(403, "只有系统管理员可以删除牌局记录")
    name = str(body.get("name") or "")
    try:
        ok = history.delete_record(name)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not ok:
        raise HTTPException(404, "没有这份记录")
    return {"ok": True, "deleted": name}


def can_write_note(request: Request) -> bool:
    """Who may write a note on a recorded round.

    The host and the players logged in with WeChat may; so may everybody on the local
    network, because WeChat login does not work there (the callback only goes to the
    configured public domain) and the local network is where the tables are played.
    A guest coming in through the public entrance may only write when the host has not
    turned the guest restrictions on (the same switch as the other helper features)."""
    idt = ident(request)
    if idt.get("admin") or idt.get("user"):
        return True
    if not idt.get("public"):
        return True
    return not perm.load().get("guest_restrict")


@app.post("/api/history/note")
def api_history_note(body: dict, request: Request):
    """A note on one move of a recorded round (the 复盘 window writes them there).

    The note goes into the record file itself, so it travels with the record."""
    name = str(body.get("name") or "")
    try:
        i = int(body.get("i"))
    except Exception:
        raise HTTPException(400, "这一步的编号不对")
    if not can_write_note(request):
        raise HTTPException(403, "只有登录了的玩家可以写点评")
    try:
        rec = history.read_record(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    moves = rec.get("moves") or []
    if not (0 <= i < len(moves)):
        raise HTTPException(400, "这一步不在这一局里")
    text = str(body.get("text") or "")
    if len(text.strip()) > history.NOTE_MAX:
        raise HTTPException(400, f"点评太长了（最多 {history.NOTE_MAX} 字）")
    user = ident(request).get("user") or {}
    by = accounts.display_name(user) or "玩家"
    history.set_note(rec, i, text, by=by)
    try:
        history.rewrite_record(name, rec)
    except Exception as e:
        raise HTTPException(500, f"点评保存失败：{e}")
    return rec


@app.post("/api/room/comment")
def api_room_comment(body: dict, request: Request):
    """Put the player's comment on the round that just ended into the record file.

    The comment goes into the file the server wrote for that round (the "说明 / 备注"
    field, the same one the "保存对局" button fills in)."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    if r.seat_of_token(body.get("token")) is None and not r.can_manage(ident(request)):
        raise HTTPException(403, "只有桌上的玩家或房主可以点评")
    note = str(body.get("note") or "").strip()[:2000]
    if not note:
        raise HTTPException(400, "点评不能为空")
    try:
        name, path, updated = r.comment_round(note)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"点评保存失败：{e}")
    return {"file": name, "size": os.path.getsize(path), "url": f"/api/history/{name}",
            "dir": history.history_dir(), "updated": updated}


@app.post("/api/room/note")
def api_room_note(body: dict, request: Request):
    """A note on one move of the round that just ended (the 复盘 window writes them there).

    The note goes into the record file of that round: the file the server wrote for it, or
    one written now (the same as the comment on the round)."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    if r.seat_of_token(body.get("token")) is None and not r.can_manage(ident(request)):
        raise HTTPException(403, "只有桌上的玩家或房主可以点评")
    if not can_write_note(request):
        raise HTTPException(403, "只有登录了的玩家可以写点评")
    try:
        i = int(body.get("i"))
    except Exception:
        raise HTTPException(400, "这一步的编号不对")
    text = str(body.get("text") or "")
    if len(text.strip()) > history.NOTE_MAX:
        raise HTTPException(400, f"点评太长了（最多 {history.NOTE_MAX} 字）")
    seat = r.seat_of_token(body.get("token"))
    by = r.seats[seat].name if seat is not None else ""
    try:
        name, path = r.note_round(i, text, by=by)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"点评保存失败：{e}")
    return {"file": name, "size": os.path.getsize(path), "url": f"/api/history/{name}"}


@app.post("/api/room/review")
def api_room_review(body: dict, request: Request):
    """The record of the round that just ended (the "复盘" button in the result dialog).

    Nothing is written to a file here: the player only looks at the round."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    if r.seat_of_token(body.get("token")) is None and not r.can_manage(ident(request)):
        raise HTTPException(403, "只有桌上的玩家或房主可以复盘")
    try:
        return r.ended_record()
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/history/{name}")
def api_history_file(name: str):
    """The record file itself (the browser downloads it)."""
    try:
        history.read_record(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return FileResponse(os.path.join(history.history_dir(), name),
                        media_type="application/json", filename=name)


@app.post("/api/history/hands")
def api_history_hands(body: dict):
    """The four hands of a recorded round **as they were dealt** (before the tribute).

    The home page's 「重玩」 shows the allocation panel first (换牌重玩), and the panel
    needs the hands that are handed around."""
    name = str(body.get("name") or "")
    try:
        rec = history.read_record(name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    hands = history.dealt_hands(rec)
    if not hands:
        raise HTTPException(400, "这个记录摆不回手牌")
    return {"hands": {str(p): hands[p] for p in range(4)},
            "level": int(rec.get("level", 0) or 0),
            "round_no": int(rec.get("round_no", 0) or 0)}


@app.post("/api/history/import")
def api_history_import(body: dict):
    """Read a record for the review window: a file on the server or one the player
    picked. A file from somewhere else is kept on the server as well."""
    name = str(body.get("name") or "")
    rec = _record_of(body)
    if not name and body.get("store", True):
        try:
            history.write_record(rec, source="imported")
        except Exception:
            pass
    return rec


@app.post("/api/room/load")
async def api_room_load(body: dict, request: Request):
    """Put a recorded round on the table and play it back (录像回放).

    `replay` plays the round again instead of playing the recording back: the AI thinks
    again on the same hands (the "重玩" button on the home page).

    `perm` hands the round's hands around (换牌重玩): `perm[p]` is the seat whose hand
    seat `p` gets. The tribute is done again with the new hands."""
    r = get_room(body.get("room"))
    if r is None:
        raise HTTPException(404, "这张牌桌不存在或已经关闭")
    if r.seat_of_token(body.get("token")) is None and not r.can_manage(ident(request)):
        raise HTTPException(403, "只有桌上的玩家或房主可以导入牌局")
    rec = _record_of(body)
    perm = body.get("perm")
    try:
        r.load_record(rec, replay=bool(body.get("replay")),
                      perm=[int(x) for x in perm] if perm else None)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    await r.broadcast()
    return {"ok": True, "moves": len(r.tape or []), "round_no": r.round_no}


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    token = ws.query_params.get("token")
    rid = ws.query_params.get("room")
    r = get_room(rid, token)
    if r is None:
        await ws.send_json({"type": "error", "message": "这张牌桌已经关闭了" if (rid or token) else "当前没有牌桌", "fatal": True})
        await ws.close()
        return
    r.idents[ws] = ident(ws)
    seat = r.seat_of_token(token) if token else None
    if seat is None:
        if token:
            await ws.send_json({"type": "error", "message": "座位已失效，请重新加入", "fatal": True})
            await ws.close()
            return
        seat = -1
        r.spectators.add(ws)
    else:
        r.seats[seat].connections.add(ws)
    try:
        r.maybe_start()
        await r.broadcast()
        while True:
            msg = await ws.receive_json()
            if r.closed:
                await ws.send_json({"type": "error", "message": "牌桌已关闭", "fatal": True})
                break
            await r.handle(seat, ws, msg)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        r.idents.pop(ws, None)
        r.reveal.discard(ws)
        if seat >= 0:
            r.seats[seat].connections.discard(ws)
        else:
            r.spectators.discard(ws)
        try:
            await r.broadcast()
        except Exception:
            pass


@app.exception_handler(Exception)
async def on_error(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=500)


# The tables of the last run are put back when the server starts: the tables and the
# seats are there, the round starts over (the engine cannot save a round in progress).
restore_tables()
