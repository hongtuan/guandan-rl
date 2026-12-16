"""牌桌登记表：服务重启之后，牌桌和座位还在。

牌局本身不保存 —— 手里还剩几张牌、轮到谁、出到第几手，都在 Rust 引擎的
Game 对象里，引擎没有整局序列化的接口（set_view 只能把一副牌摆回起点，
会把已出的牌清掉）。硬存要改 Rust 引擎，风险大。

这里只存「有哪些桌、每桌谁坐着、桌主是谁、打了多少分」，重启后按这些把
牌桌重新搭起来：桌子和座位还在，牌局从头开始（页面会提示一句）。
"""
from __future__ import annotations

import json
import os
import time

from ..paths import home

FILE = "tables.json"


def _path() -> str:
    return os.path.join(home(), FILE)


def dump(rooms) -> None:
    """把现在开着的牌桌写进登记表。"""
    out = []
    for r in rooms:
        if r.closed:
            continue
        out.append({
            "id": r.id, "mode": r.mode, "length": r.length, "think": r.think,
            "scoring": r.scoring, "timeout": r.timeout, "ai_speed": r.ai_speed,
            "hint_model": r.hint_model, "record_history": r.record_history,
            "owner": r.owner, "owner_user": r.owner_user,
            "created": r.created, "score": list(r.score), "totals": list(r.totals),
            "points": list(r.points), "match_no": r.match_no,
            "seats": [{"index": s.index, "kind": s.kind, "model": s.model, "name": s.name,
                       "user": s.user, "token": s.token} for s in r.seats],
        })
    data = {"rooms": out, "saved": time.time()}
    path = _path()
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    except OSError:
        pass      # 目录不可写就算了，牌桌照常开


def load() -> list:
    """上一次服务关掉时开着的牌桌。"""
    try:
        with open(_path(), encoding="utf-8") as f:
            d = json.load(f)
    except Exception:
        return []
    if not isinstance(d, dict):
        return []
    rooms = d.get("rooms")
    return rooms if isinstance(rooms, list) else []
