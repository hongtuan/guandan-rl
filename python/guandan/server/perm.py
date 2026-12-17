"""Who may manage what.

The host (房主) is the computer that runs the server, plus any device that logged in with the
host password (房主密码). Other devices (phones on the LAN) can join and watch tables, open their
own tables (unless the host turned that off) and manage only the tables they opened; the training
center is for the host unless the host allows guests.

This keeps family and friends on the same Wi-Fi from closing each other's tables by accident; it
is not meant as protection against a determined attacker on the network (plain HTTP).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import time

from ..paths import home

FILE = "settings.json"
DEFAULTS = {"guest_create": True, "guest_train": False, "record_history": True,
           "require_login": False,
           "guest_restrict": True,   # 游客不能用记牌器/出牌统计/重新发牌/重玩/明牌
           "pin_salt": None, "pin_hash": None, "admin_tokens": [],
           # 系统管理员：微信登录的人（uid 是微信给的唯一标识，openid/unionid 算出来的）
           "admins": [],             # 管理员的 uid
           # 按昵称认的管理员（第一次登录后记下 uid，就不再看昵称了）
           "admin_names": ["阿团哥"]}
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
_fails: dict[str, list[float]] = {}  # wrong passwords per address (rate limit)


def load() -> dict:
    try:
        with open(os.path.join(home(), FILE), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        d = {}
    if not isinstance(d, dict):
        d = {}
    out = dict(DEFAULTS)
    out.update({k: v for k, v in d.items() if k in DEFAULTS})
    if not isinstance(out["admin_tokens"], list):
        out["admin_tokens"] = []
    if not isinstance(out.get("admins"), list):
        out["admins"] = []
    if not isinstance(out.get("admin_names"), list):
        out["admin_names"] = []
    return out


def save(d: dict):
    p = os.path.join(home(), FILE)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)
    os.replace(tmp, p)


def _h(s: str, salt: str = "") -> str:
    return hashlib.sha256((salt + s).encode("utf-8")).hexdigest()


def is_local(host: str | None, own_ips=()) -> bool:
    """The request comes from the computer that runs the server."""
    return bool(host) and (host in LOOPBACK or host in own_ips)


def token_ok(token: str | None) -> bool:
    if not token:
        return False
    h = _h(token)
    return any(hmac.compare_digest(h, t) for t in load()["admin_tokens"])


def is_admin(host: str | None, token: str | None, own_ips=()) -> bool:
    return is_local(host, own_ips) or token_ok(token)


def is_wx_admin(user: dict | None) -> bool:
    """这个人是不是系统管理员（微信登录的那一套）。

    微信给的是**唯一标识**（openid / unionid，服务器算成 `uid`），所以认的是 uid，
    换手机、清缓存、换浏览器都还是同一个人。昵称只用来「第一次登录时认一下」
    （昵称会被改，uid 不会）。"""
    if not user:
        return False
    d = load()
    uid = str(user.get("uid") or "")
    if uid and uid in d["admins"]:
        return True
    names = {str(n).strip() for n in d["admin_names"] if str(n).strip()}
    if not names:
        return False
    # 只认**微信的昵称**（微信给的，玩家改不了）—— 玩家自己在应用里改的名字不能算数，
    # 否则谁都能把昵称改成「阿团哥」来当管理员。
    nick = str(user.get("wx_nickname") or "").strip()
    return bool(nick) and nick in names


def remember_admin(user: dict | None) -> bool:
    """按昵称认出来是管理员 ⇒ 把他的 uid 记下来（以后就不看昵称了）。"""
    if not user or not is_wx_admin(user):
        return False
    uid = str(user.get("uid") or "")
    if not uid:
        return False
    d = load()
    if uid not in d["admins"]:
        d["admins"].append(uid)
        save(d)
    return True


def pin_set() -> bool:
    return bool(load()["pin_hash"])


def set_pin(pin: str | None):
    """Set (or clear with an empty pin) the host password; logs out every remote host device."""
    d = load()
    pin = (pin or "").strip()
    if pin:
        salt = secrets.token_hex(8)
        d["pin_salt"], d["pin_hash"] = salt, _h(pin, salt)
    else:
        d["pin_salt"] = d["pin_hash"] = None
    d["admin_tokens"] = []
    save(d)


def login(pin: str, host: str) -> str:
    """A new host token for this device, or ValueError."""
    now = time.time()
    recent = [t for t in _fails.get(host, []) if now - t < 300]
    _fails[host] = recent
    if len(recent) >= 5:
        raise ValueError("密码错误次数太多，请 5 分钟后再试")
    d = load()
    if not d["pin_hash"]:
        raise ValueError("房主还没有设置房主密码")
    if not hmac.compare_digest(_h(str(pin).strip(), d["pin_salt"] or ""), d["pin_hash"]):
        _fails[host].append(now)
        raise ValueError("房主密码不对")
    token = secrets.token_urlsafe(24)
    d["admin_tokens"] = (d["admin_tokens"] + [_h(token)])[-20:]
    save(d)
    return token


def logout(token: str | None):
    if not token:
        return
    d = load()
    h = _h(token)
    d["admin_tokens"] = [t for t in d["admin_tokens"] if t != h]
    save(d)


def update(guest_create=None, guest_train=None, record_history=None, require_login=None,
           guest_restrict=None, admins=None, admin_names=None):
    d = load()
    if guest_create is not None:
        d["guest_create"] = bool(guest_create)
    if guest_train is not None:
        d["guest_train"] = bool(guest_train)
    if record_history is not None:
        d["record_history"] = bool(record_history)
    if require_login is not None:
        d["require_login"] = bool(require_login)
    if guest_restrict is not None:
        d["guest_restrict"] = bool(guest_restrict)
    if admins is not None:
        d["admins"] = [str(a) for a in admins if str(a)]
    if admin_names is not None:
        d["admin_names"] = [str(a).strip() for a in admin_names if str(a).strip()]
    save(d)
