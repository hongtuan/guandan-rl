"""服务端账号：微信登录的人，和他开的牌桌。

浏览器靠不住 —— 换设备、清缓存、重装 App，localStorage 里的 device、座位 token、
昵称全没了。所以「谁是谁」和「谁开的哪张桌」必须记在服务器上：

    users.json    账号 + 会话 + 牌桌绑定
    secret.key    本机密钥（座位 token 用它算出来，重启后还能重算）

这个模块只管账号，不碰微信 —— 微信那一半在 wechat.py。这样账号这一层
不依赖网络，能单独测。
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time

from ..paths import home

USERS_FILE = "users.json"
SECRET_FILE = "secret.key"
SESSION_DAYS = 30      # 登录一次能用多久
NICK_MAX = 20          # 昵称最长多少字

# 微信昵称不一定能当名字用：2021 年 9 月微信关掉了新用户自设昵称，
# 新注册的用户拿到的就是「微信用户」这三个字。
_BAD_NICKNAMES = {"微信用户", "WeChat User", "微信用户 "}

_STATE: dict = {"path": None, "data": None}
_SECRET: dict = {"path": None, "key": None}


# ---------------------------------------------------------------- 存取
def _path(name: str) -> str:
    return os.path.join(home(), name)


def _load() -> dict:
    """账号表（内存里放一份，改了写回盘）。"""
    path = _path(USERS_FILE)
    if _STATE["path"] == path and _STATE["data"] is not None:
        return _STATE["data"]
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    users = d.get("users")
    if not isinstance(users, dict):
        users = {}
    data = {"users": users}
    _STATE["path"], _STATE["data"] = path, data
    return data


def _save(data: dict):
    path = _path(USERS_FILE)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
    _STATE["path"], _STATE["data"] = path, data


def secret() -> bytes:
    """本机密钥：座位 token 和登录 state 都靠它签名。

    第一次用的时候生成一个，存到磁盘上（只有本机读得到）。
    存成十六进制文本：直接存二进制的话，随机密钥首尾碰上空白字节的话，
    读回来时被 strip 掉，前后两次算出来的 token 就不一样了。
    """
    path = _path(SECRET_FILE)
    if _SECRET["path"] == path and _SECRET["key"] is not None:
        return _SECRET["key"]
    key = b""
    try:
        with open(path, encoding="utf-8") as f:
            key = bytes.fromhex(f.read().strip())
    except (OSError, ValueError):
        pass
    if len(key) < 32:
        key = secrets.token_bytes(32)
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(key.hex())
            os.chmod(path, 0o600)
        except OSError:
            pass
    _SECRET["path"], _SECRET["key"] = path, key
    return key


# ---------------------------------------------------------------- 昵称
def usable_nickname(name: str) -> str:
    """微信昵称能不能拿来当玩家名：空的和「微信用户」都不行。"""
    n = (name or "").strip()
    if not n or n in _BAD_NICKNAMES:
        return ""
    return n[:NICK_MAX]


def display_name(user: dict | None) -> str:
    """这个人桌上的名字：自己设过的昵称优先，没有才用微信昵称。"""
    if not user:
        return ""
    return (user.get("nickname") or "").strip() or usable_nickname(user.get("wx_nickname") or "")


# ---------------------------------------------------------------- 账号
def uid_for(openid: str, unionid: str = "") -> str:
    """账号主键：有 unionid 用 unionid（同一个微信在公众号和开放平台下是同一个人），
    没有就用 openid（测试号只给 openid）。前缀区分，免得两边撞上。"""
    if unionid:
        return "u:" + unionid
    return "o:" + (openid or "")


def upsert(openid: str, unionid: str = "", wx_nickname: str = "", avatar: str = "") -> dict:
    """登录成功时记一笔：没有就建一个，有就更新。"""
    data = _load()
    users = data["users"]
    uid = uid_for(openid, unionid)
    u = users.get(uid)
    if u is None and unionid:
        # 同一个微信换了入口（测试号 ↔ 正式号，openid 会变）→ 按 unionid 找老账号
        for cand in users.values():
            if cand.get("unionid") == unionid:
                u = cand
                break
    if u is None:
        u = {"uid": uid, "openid": openid, "unionid": unionid, "wx_nickname": "",
             "nickname": "", "avatar": "", "created": time.time(), "last_login": 0.0,
             "sessions": {}, "tables": {}}
        users[uid] = u
    if openid:
        u["openid"] = openid
    if unionid:
        u["unionid"] = unionid
    if wx_nickname:
        u["wx_nickname"] = wx_nickname
    if avatar:
        u["avatar"] = avatar
    # 玩家没自己设过昵称 ⇒ 跟微信走
    if not u.get("nickname"):
        u["nickname"] = usable_nickname(wx_nickname)
    u["last_login"] = time.time()
    _save(data)
    return u


def get(uid: str) -> dict | None:
    return _load()["users"].get(uid)


def by_openid(openid: str) -> dict | None:
    """按 openid 找账号（发消息登录和网页授权认的是同一个人）。"""
    if not openid:
        return None
    for u in _load()["users"].values():
        if u.get("openid") == openid:
            return u
    return None


def all_users() -> list:
    """登录过的人：昵称 + uid（管理员在权限设置里挑管理员时用）。"""
    out = []
    for u in _load()["users"].values():
        out.append({
            "uid": u.get("uid") or "",
            "nickname": display_name(u),
            "wx_nickname": u.get("wx_nickname") or "",
            "created": u.get("created") or 0,
            "last_login": u.get("last_login") or 0,
        })
    out.sort(key=lambda u: u["last_login"], reverse=True)
    return out


def set_nickname(uid: str, name: str) -> str:
    """玩家自己改昵称 —— 改的是账号名，不是座位上的临时名。"""
    data = _load()
    u = data["users"].get(uid)
    if u is None:
        return ""
    n = (name or "").strip()[:NICK_MAX]
    u["nickname"] = n
    _save(data)
    return n


# ---------------------------------------------------------------- 会话
def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_session(uid: str) -> str:
    """给这个账号发一个会话 token（给浏览器的 Cookie 用）。"""
    data = _load()
    u = data["users"].get(uid)
    if u is None:
        return ""
    token = secrets.token_urlsafe(32)
    now = time.time()
    sessions = u.setdefault("sessions", {})
    for k in [k for k, v in sessions.items() if v.get("expires", 0) < now]:
        del sessions[k]
    sessions[_hash(token)] = {"created": now, "expires": now + SESSION_DAYS * 86400}
    _save(data)
    return token


def user_of(token: str | None) -> dict | None:
    """拿着会话 token 找账号；没有或者过期了就是 None。"""
    if not token:
        return None
    data = _load()
    h = _hash(token)
    now = time.time()
    for u in data["users"].values():
        s = (u.get("sessions") or {}).get(h)
        if s and s.get("expires", 0) >= now:
            return u
    return None


def logout(token: str | None):
    if not token:
        return
    data = _load()
    h = _hash(token)
    changed = False
    for u in data["users"].values():
        if h in (u.get("sessions") or {}):
            del u["sessions"][h]
            changed = True
    if changed:
        _save(data)


# ---------------------------------------------------------------- 牌桌绑定
def bind_table(uid: str, room_id: str, seat=None, role: str = "player", name: str = ""):
    """这个人坐在这张桌的哪个位置（seat 为空表示只是桌主）。"""
    if not uid or not room_id:
        return
    data = _load()
    u = data["users"].get(uid)
    if u is None:
        return
    t = u.setdefault("tables", {})
    old = t.get(room_id) or {}
    t[room_id] = {"seat": seat if seat is not None else old.get("seat"),
                  "role": role or old.get("role") or "player",
                  "name": name or old.get("name") or "",
                  "joined": old.get("joined") or time.time()}
    _save(data)


def unbind_table(uid: str, room_id: str):
    if not uid or not room_id:
        return
    data = _load()
    u = data["users"].get(uid)
    if u is None:
        return
    t = u.setdefault("tables", {})
    if room_id in t:
        del t[room_id]
        _save(data)


def tables_of(uid: str) -> list:
    """这个人开过 / 坐过的牌桌（新的在前）。"""
    if not uid:
        return []
    u = _load()["users"].get(uid)
    if u is None:
        return []
    out = []
    for room_id, t in (u.get("tables") or {}).items():
        out.append({"room": room_id, "seat": t.get("seat"), "role": t.get("role") or "player",
                    "name": t.get("name") or "", "joined": t.get("joined") or 0})
    out.sort(key=lambda r: r["joined"], reverse=True)
    return out


# ---------------------------------------------------------------- 座位 token
def seat_token(uid: str, room_id: str, seat: int) -> str:
    """登录玩家的座位 token：由密钥算出来，不是随机串。

    随机串只存在浏览器里（localStorage），换个浏览器或者服务重启就没了；
    算出来的只要知道 uid、牌桌号、座位号就能重算 ⇒ 玩家再登录一次，
    还能回到原来那张桌的原来那个座位。
    """
    mac = hmac.new(secret(), f"seat|{uid}|{room_id}|{seat}".encode("utf-8"),
                   hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode("ascii").rstrip("=")[:32]


def seat_token_matches(uid: str, room_id: str, seat: int, token: str | None) -> bool:
    return bool(token) and hmac.compare_digest(seat_token(uid, room_id, seat), token)
