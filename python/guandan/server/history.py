"""一局牌记录：把一局牌存成 JSON 文件（玩家手动保存，或服务端自动记录），把它们列出来、
读回来，并且用记录把手牌重新摆回规则引擎（导入复盘、录像回放到牌桌）。

一份记录 = 一局牌（打某一级的那一局）。一场牌（从 2 打到 A）在记录里是 match_no；
快速模式（每局独立）没有场，match_no 记 0。
"""
from __future__ import annotations

import json
import os
import re
import time

from .. import _core
from ..paths import play_history_dir

FORMAT = "guandan-round-record"
VERSION = 1

RANKS = ["2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K", "A"]
PLACES = ["头游", "二游", "三游", "末游"]

# the only file names that are read back (no paths, no other names)
NAME_RE = re.compile(r"^gdh_\d{4}_\d{2}_\d{2}_\d{2}_\d{2}_\d{2}(?:_\d+)?\.json$")

# the phases of the rules engine (see server/room.py)
PHASE_RETURN, PHASE_PLAY = 0, 1

# how long a note on one move can be (the note of the whole round has a limit of its own)
NOTE_MAX = 200


def history_dir() -> str:
    """The folder the records live in (playHistory inside the deployment folder)."""
    return play_history_dir()


def record_name(ts: float | None = None) -> str:
    """gdh_YYYY_MM_DD_HH_mm_ss.json — the system time of the moment the record is written."""
    return time.strftime("gdh_%Y_%m_%d_%H_%M_%S.json", time.localtime(ts if ts is not None else time.time()))


def unique_name(name: str) -> str:
    """A name that is not taken yet: two rounds ending in the same second do not overwrite
    each other, the second one gets _2 (then _3, ...)."""
    d = history_dir()
    if not os.path.exists(os.path.join(d, name)):
        return name
    stem, ext = os.path.splitext(name)
    for i in range(2, 1000):
        other = f"{stem}_{i}{ext}"
        if not os.path.exists(os.path.join(d, other)):
            return other
    return f"{stem}_{int(time.time())}{ext}"


def _seat_names(rec: dict) -> dict:
    return {int(s.get("seat", i)): (s.get("name") or "") for i, s in enumerate(rec.get("seats") or [])}


def _places(rec: dict) -> dict:
    """The final ranking of the round: seat -> name of the place."""
    out = {}
    res = rec.get("result") or {}
    order = res.get("order") or []
    for i, p in enumerate(order[:4]):
        out[int(p)] = PLACES[i]
    return out


def build_record(room, note: str = "", include_history: bool = True, source: str = "manual",
                 game=None, score: dict | None = None, ai_log=None) -> dict:
    """The record of the round that is being played on this table.

    `room` is a server.room.Room; only the parts that are needed are read, so the
    function also works for a room that is being replayed. `game` and `score` are the
    state of another moment (the round that just ended), the room's own state by
    default.

    `ai_log` is what the AI decided in that round (the decisions with the numbers behind
    them); the room's own log by default, and the snapshot of the round that just ended
    when the record is about that round."""
    g = game if game is not None else room.game
    sc = score or {}
    if ai_log is None:
        ai_log = room.ai_log_entries() if hasattr(room, "ai_log_entries") else []
    seats = []
    for s in room.seats:
        seats.append({
            "seat": s.index,
            "name": s.name,
            "kind": s.kind,
            "team": s.index % 2,
            "model": os.path.basename(s.model) if s.model else None,
        })
    hands = {str(p): list(g.dealt(p)) for p in range(4)}
    left = {str(p): list(g.hand(p)) for p in range(4)}
    phase = int(g.phase)
    rec = {
        "format": FORMAT,
        "version": VERSION,
        "source": source,
        "created_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "created_ts": int(time.time()),
        "table": {
            "room": room.id, "mode": room.mode, "length": room.length, "think": room.think,
            "scoring": room.scoring, "timeout": room.timeout,
        },
        "match_no": (sc.get("match_no", room.match_no) if room.length == "full" else 0),
        "round_no": int(g.round_no),
        "level": int(g.level),
        "level_name": RANKS[int(g.level)] if 0 <= int(g.level) < len(RANKS) else str(g.level),
        "banker": int(g.banker),
        "team_level": list(g.team_level),
        "a_fail": list(g.a_fail),
        "totals": list(sc.get("totals", room.totals)),
        "points": list(sc.get("points", room.points)),
        "score": list(sc.get("score", room.score)),
        # the score before this round (a recording put back on the table starts from here)
        "base_totals": list(sc.get("base_totals", getattr(room, "base_totals", room.totals))),
        "base_points": list(sc.get("base_points", getattr(room, "base_points", room.points))),
        "base_score": list(sc.get("base_score", getattr(room, "base_score", room.score))),
        "note": (note or "").strip()[:2000],
        "seats": seats,
        "finished": list(g.finished),
        "bombs": list(g.bombs),
        "tribute": [{"from": int(a), "to": int(b), "card": int(c), "is_return": bool(r)}
                    for (a, b, c, r) in g.tribute()],
        "anti_tribute": bool(g.anti_tribute),
        "pending_returns": [[int(a), int(b)] for (a, b) in g.pending_returns()],
        "phase": phase,
        "leader": 0,
        "hands": hands,
        "hands_left": left,
        "cards_text": {str(p): [_core.card_label(int(c)) for c in hands[str(p)]] for p in range(4)},
        "moves": [],
        "move_count": 0,
        # what the AI decided in this round, and the numbers behind every decision
        "ai_log": [dict(e) for e in (ai_log or [])],
        "result": None,
    }
    # the result of a round that is over (the engine keeps the one of the round before it)
    if phase >= 2:
        r = g.last_result()
        if r:
            order, win_team, gain, match_over, before, after, a_reset = r
            rec["result"] = {
                "order": list(order), "win_team": int(win_team), "gain": int(gain),
                "match_over": bool(match_over), "before": list(before), "after": list(after),
                "a_reset": bool(a_reset),
            }
    # who leads the round (the first one to play): needed to put the round back on the table
    hist = g.history()
    if hist:
        rec["leader"] = int(hist[0][0])
    elif phase == PHASE_RETURN and rec["pending_returns"]:
        rec["leader"] = int(rec["pending_returns"][0][0])
    elif rec["tribute"]:
        # the tribute is over: the player that gave the first tribute card leads
        rec["leader"] = _lead_after_tribute(rec["tribute"])
    else:
        rec["leader"] = int(getattr(room, "round_leader", 0) or 0)
    if include_history:
        moves = []
        for i, (seat, kind, key, cards) in enumerate(hist):
            cards = [int(c) for c in cards]
            kind = int(kind)
            desc = "过" if kind == 0 else g.describe(kind, int(key), cards)
            moves.append({
                "i": i, "seat": int(seat), "kind": kind, "key": int(key), "cards": cards,
                "desc": desc, "pass": kind == 0, "trick": 0,
            })
        rec["moves"] = moves
        rec["move_count"] = len(moves)
        for i, t in enumerate(_trick_ids(rec)):
            if i < len(moves):
                moves[i]["trick"] = t
    return rec


def auto_note(rec: dict) -> str:
    """The note of an automatically saved round: the level it was played at and the final
    ranking."""
    parts = [f"本局打 {rec.get('level_name', '?')}"]
    res = rec.get("result") or {}
    order = res.get("order") or []
    if order:
        names = _seat_names(rec)
        places = _places(rec)
        bits = [f"{places.get(int(p), '')} {names.get(int(p), '')}".strip() for p in order[:4]]
        parts.append("最终排名：" + "、".join(b for b in bits if b))
    return "；".join(parts)


def write_record(rec: dict, source: str | None = None) -> tuple[str, str]:
    """Write the record into the history folder. Returns (file name, full path)."""
    d = history_dir()
    if source:
        rec["source"] = source
    name = unique_name(record_name())
    rec["file"] = name
    path = os.path.join(d, name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return name, path


def rewrite_record(name: str, rec: dict) -> str:
    """Write a record back into the file it came from: the same name, the same place.

    Used when a player adds a comment to a round that was written already — the file
    keeps its name and everything else, only what the player wrote changes.
    Returns the full path."""
    name = str(name or "")
    if not NAME_RE.match(name):
        raise ValueError("文件名不对")
    path = os.path.join(history_dir(), name)
    rec["file"] = name
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rec, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)
    return path


# ------------------------------------------------------------------ 点赞
def like_count(rec: dict) -> int:
    """这一局被点了多少个赞。"""
    likes = rec.get("likes")
    return len(likes) if isinstance(likes, dict) else 0


def liked_by(rec: dict, who: str) -> bool:
    """这个人点过这一局没有。"""
    if not who:
        return False
    likes = rec.get("likes")
    return bool(isinstance(likes, dict) and likes.get(who))


def set_like(rec: dict, who: str, on: bool) -> bool:
    """点赞 / 取消点赞。返回点完之后的状态（True = 已赞）。

    点赞的人记在记录文件里（`rec["likes"]`），所以下载下来的记录也带着它。"""
    if not who:
        return False
    likes = rec.get("likes")
    if not isinstance(likes, dict):
        likes = {}
    if on:
        likes[who] = {"at": time.time()}
    else:
        likes.pop(who, None)
    rec["likes"] = likes
    return bool(on)


def notes_of(rec: dict) -> dict:
    """The notes the players wrote on the moves of the round: {move index: {text, by, at}}."""
    n = rec.get("notes")
    return n if isinstance(n, dict) else {}


def set_note(rec: dict, i: int, text: str, by: str = "") -> dict:
    """Put a note on one move of the round (or take it away when the text is empty).

    The note goes into the record itself, so it travels with the record: downloading it
    brings the notes along, and importing the record somewhere else keeps them."""
    i = int(i)
    notes = notes_of(rec)
    text = str(text or "").strip()[:NOTE_MAX]
    if text:
        notes[str(i)] = {"text": text, "by": str(by or "")[:40],
                         "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
    else:
        notes.pop(str(i), None)
    rec["notes"] = notes
    return rec


def summary(rec: dict) -> dict:
    """The short description of a record (the file list)."""
    names = _seat_names(rec)
    res = rec.get("result") or {}
    order = res.get("order") or []
    places = _places(rec)
    return {
        "created_at": rec.get("created_at", ""),
        "created_ts": rec.get("created_ts", 0),
        "source": rec.get("source", "manual"),
        "match_no": rec.get("match_no", 0),
        "round_no": rec.get("round_no", 0),
        "level": rec.get("level", 0),
        "level_name": rec.get("level_name", ""),
        "note": rec.get("note", ""),
        "move_count": rec.get("move_count", 0),
        "likes": like_count(rec),
        "seats": [names.get(i, "") for i in range(4)],
        "result": [{"seat": int(p), "place": places.get(int(p), "")} for p in order[:4]],
    }


def list_records(limit: int = 200, sort: str = "hot", who: str = "") -> list[dict]:
    """The records on the server.

    `sort` is "hot" (the most liked first; the same number of likes keeps the newer
    one first) or "time" (the newest first). `who` is the person asking: the records
    say whether that person liked them."""
    d = history_dir()
    out = []
    try:
        names = sorted(os.listdir(d), reverse=True)
    except OSError:
        return out
    for name in names:
        if not NAME_RE.match(name):
            continue
        path = os.path.join(d, name)
        try:
            st = os.stat(path)
        except OSError:
            continue
        item = {"name": name, "size": st.st_size, "mtime": int(st.st_mtime)}
        try:
            with open(path, encoding="utf-8") as f:
                rec = json.load(f)
            if isinstance(rec, dict):
                item.update(summary(rec))
                item["liked"] = liked_by(rec, who)
        except Exception:
            item["error"] = "文件读不出来"
        # 这一局是什么时候打的（不是文件最后一次被改的时间 —— 点了赞文件就变了）
        item["created_ts"] = int(item.get("created_ts") or item["mtime"] or 0)
        out.append(item)
    if sort == "time":
        out.sort(key=lambda it: -int(it.get("created_ts") or 0))
    else:
        # 综合排序：赞多的在前，一样多时新的在前
        out.sort(key=lambda it: (-int(it.get("likes") or 0), -int(it.get("created_ts") or 0)))
    return out[:limit]


def delete_record(name: str) -> bool:
    """Delete a record file (the administrator's privilege: cleaning up the data).

    Returns False when there is no such file."""
    name = str(name or "")
    if not NAME_RE.match(name):
        raise ValueError("文件名不对")
    path = os.path.join(history_dir(), name)
    if not os.path.isfile(path):
        return False
    os.remove(path)
    return True


def read_record(name: str) -> dict:
    """The record of a file in the history folder. ValueError when the name is not a record
    file or the file cannot be read."""
    name = str(name or "")
    if not NAME_RE.match(name):
        raise ValueError("文件名不对")
    path = os.path.join(history_dir(), name)
    if not os.path.isfile(path):
        raise ValueError("找不到这个文件")
    try:
        with open(path, encoding="utf-8") as f:
            rec = json.load(f)
    except Exception:
        raise ValueError("文件读不出来")
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        raise ValueError("这不是掼蛋牌局记录文件")
    return rec


def parse_record(text: str) -> dict:
    """The record of a file that comes from somewhere else (a file the player picked)."""
    try:
        rec = json.loads(text)
    except Exception:
        raise ValueError("这不是一个 JSON 文件")
    if not isinstance(rec, dict) or rec.get("format") != FORMAT:
        raise ValueError("这不是掼蛋牌局记录文件")
    return rec


def _lead_after_tribute(tribute) -> int:
    """Who leads after the tribute: the player that gave the first tribute card."""
    for t in tribute or []:
        if not t.get("is_return"):
            return int(t.get("from", 0))
    return 0


def dealt_hands(rec: dict) -> list[list[int]] | None:
    """The four hands **as they were dealt** (before the tribute moved any card).

    The record has the hands of the start of the play — the tribute is already in them.
    The deal itself is what gets handed around when the round is played again with
    other hands, so the tribute has to be taken out of them again."""
    try:
        g = rebuild_game(rec, apply_moves=False)
    except Exception:
        return None
    return [list(h) for h in g.dealt_before_tribute()]


def prev_order_of(rec: dict) -> list[int] | None:
    """The finishing order of the **previous** round — what the tribute of this round
    was computed from.

    The record does not have it, but the tribute records say who it was:
    the one who received the first tribute card is the head of the previous round,
    the one who gave it is the last place.

    * one tribute card ⇒ the other team finished second (else the tribute would have
      been doubled) ⇒ the second place is on the giver's team;
    * two tribute cards ⇒ both partners finished first and second, the two others
      third and fourth.

    None when the round had no tribute (the first round of a match, or 抗贡) — then
    there is nothing to redo."""
    gives = [t for t in (rec.get("tribute") or []) if not t.get("is_return")]
    if not gives or rec.get("anti_tribute"):
        return None
    first = int(gives[0]["to"])
    payer = int(gives[0]["from"])
    team_first, team_payer = first & 1, payer & 1
    if team_first == team_payer:
        return None               # that cannot be: the tribute goes across the table
    if len(gives) == 1:
        # 单贡: the head is on one team, the last place on the other; the second place
        # must be on the giver's team (else the tribute would have been doubled)
        others = [p for p in range(4) if p not in (first, payer)]
        second = next((p for p in others if p & 1 == team_payer), None)
        third = next((p for p in others if p & 1 == team_first), None)
        if second is None or third is None:
            return None
        return [first, second, third, payer]
    if len(gives) == 2:
        # 双贡: the two partners finished first and second, the other two third and fourth
        second = int(gives[1]["to"])
        others = [p for p in range(4) if p not in (first, second)]
        if len(others) != 2:
            return None
        # third and fourth: the engine breaks a tie by seat order, so the one right
        # after the head goes first (that is how the engine itself reads it)
        nxt = (first + 1) & 3
        third = nxt if nxt in others else others[0]
        fourth = others[1] if third == others[0] else others[0]
        return [first, second, third, fourth]
    return None


def tribute_start(rec: dict) -> dict | None:
    """The round at the start of the tribute phase (进贡/还贡).

    The record has the tribute records: who gave a card to whom (进贡) and who returned
    what (还贡). Out of them the state **before** the returns can be put together:

    * the hands with the returns undone (the card goes back to who returned it);
    * the returns to be played, in the order they were made;
    * who does the next return.

    None when the round had no tribute at all (the first round of a game, or 抗贡) — then
    the round starts at the play, like it did.
    """
    tribute = rec.get("tribute") or []
    gives = [t for t in tribute if not t.get("is_return")]
    if not gives or rec.get("anti_tribute"):
        return None
    hands = {p: [int(c) for c in (rec.get("hands", {}).get(str(p)) or [])] for p in range(4)}
    if sum(len(h) for h in hands.values()) != 108:
        return None
    # The record was written while the tribute was still going on ⇒ its hands are the ones
    # from **before** the tribute cards were given ⇒ put that exchange back.
    if int(rec.get("phase", PHASE_PLAY)) == PHASE_RETURN:
        for t in gives:
            p, r, c = int(t["from"]), int(t["to"]), int(t["card"])
            if c not in hands[p]:
                return None
            hands[p].remove(c)
            hands[r].append(c)
    # the returns that already happened: undo them (the card goes back to the returner)
    for t in tribute:
        if not t.get("is_return"):
            continue
        r, p, c = int(t["from"]), int(t["to"]), int(t["card"])
        if c not in hands[p]:
            return None          # the record does not fit: no replay from the tribute
        hands[p].remove(c)
        hands[r].append(c)
    # the returns: the one who received a card returns it. The replay plays them all
    # again, from the first one.
    pending = [(int(t["to"]), int(t["from"])) for t in gives]
    if not pending:
        return None
    return {"hands": hands, "pending": pending, "current": pending[0][0],
            "lead": _lead_after_tribute(tribute),
            "returns": [t for t in tribute if t.get("is_return")]}


def return_moves(rec: dict) -> list[dict]:
    """The 还贡 steps of a recorded round, as moves of the round.

    The engine does not keep the returns in its history (they are not plays), but the
    record has the tribute records — so the returns can be put back as moves: the seat
    that returned, kind 11 (还贡) and the card that was returned.

    They go in front of the plays, so that a replay starts with the tribute, the way the
    round did."""
    out = []
    for t in (rec.get("tribute") or []):
        if not t.get("is_return"):
            continue
        card = int(t["card"])
        out.append({"i": len(out), "seat": int(t["from"]), "kind": 11,
                    "key": card >> 2, "cards": [card],
                    "desc": "还贡 " + _core.card_label(card),
                    "pass": False, "trick": 0, "return": True})
    return out


def rebuild_game(rec: dict, apply_moves: bool = True):
    """The engine state of a recorded round: the opening hands of the four players, the
    level, the tribute — and, with apply_moves, every move of the round played again.

    Raises ValueError when the record does not fit the engine."""
    return _rebuild(rec, apply_moves, False)


def rebuild_round(rec: dict):
    """The round at the **start**: before the tribute (进贡/还贡) is returned.

    The record has the tribute records, so the round can be put back on the table where
    it began: the hands with the returns undone and the returns that are still to come.
    The returns are played again from there, so a replay starts with the tribute — the way
    the round was played.

    A round without a tribute (the first round of a game, or 抗贡) starts at the play."""
    return _rebuild(rec, False, True)


def _rebuild(rec: dict, apply_moves: bool, tribute_phase: bool):
    hands = rec.get("hands") or {}
    hs = [[int(c) for c in (hands.get(str(p)) or [])] for p in range(4)]
    # the four hands of a round are always 27 cards each (the whole deck twice)
    if any(len(h) > 27 for h in hs) or sum(len(h) for h in hs) != 108:
        raise ValueError("手牌不对")
    team_level = [int(x) for x in (rec.get("team_level") or [0, 0])]
    if len(team_level) != 2 or any(x > 12 or x < 0 for x in team_level):
        raise ValueError("级牌不对")
    level = int(rec.get("level", 0))
    if level < 0 or level > 12:
        raise ValueError("级牌不对")
    tribute = [{"from": int(t["from"]), "to": int(t["to"]), "card": int(t["card"]),
                "is_return": bool(t.get("is_return"))} for t in (rec.get("tribute") or [])]
    pending = [(int(a), int(b)) for a, b in (rec.get("pending_returns") or [])]
    phase = int(rec.get("phase", PHASE_PLAY))
    leader = int(rec.get("leader", 0))
    if leader < 0 or leader > 3:
        raise ValueError("座位不对")
    # 回放从进贡/还贡开始：把这一局摆回还贡之前（没有进贡的局还是从出牌开始）
    ts = tribute_start(rec) if tribute_phase else None
    if ts:
        hs = [ts["hands"][p] for p in range(4)]
        pending = ts["pending"]
        current = ts["current"]
        lead = ts["lead"]
        phase = PHASE_RETURN
        # the tribute cards that were given are already on the table: the returns are
        # what is left to do
        tribute = [t for t in tribute if not t["is_return"]]
    else:
        current = leader
        lead = _lead_after_tribute(tribute)
        phase = PHASE_RETURN if phase == PHASE_RETURN else PHASE_PLAY
    try:
        g = _core.Game(0)
        g.set_view(
            team_level=team_level,
            banker=int(rec.get("banker", -1)),
            level=level,
            hands=hs,
            current=current,
            tribute=[(t["from"], t["to"], t["card"], t["is_return"]) for t in tribute],
            anti_tribute=bool(rec.get("anti_tribute")),
            a_fail=[int(x) for x in (rec.get("a_fail") or [0, 0])],
            phase=phase,
            pending_returns=pending,
            lead_after_tribute=lead,
            # the finishing order of the previous round: the tribute of this round was
            # computed from it, and it is needed to do the tribute again when the hands
            # of the round are handed around (换牌重玩)
            prev_order=prev_order_of(rec),
        )
    except Exception as e:
        raise ValueError(f"这个记录摆不回牌桌：{e}")
    if apply_moves:
        # the returns come first (a round that starts with the tribute)
        for m in (return_moves(rec) if ts else []):
            try:
                g.apply(int(m["kind"]), int(m["key"]), [int(c) for c in (m.get("cards") or [])])
            except Exception as e:
                raise ValueError(f"回放还贡时出错：{e}")
        for m in rec.get("moves") or []:
            try:
                g.apply(int(m["kind"]), int(m["key"]), [int(c) for c in (m.get("cards") or [])])
            except Exception as e:
                raise ValueError(f"回放第 {int(m.get('i', 0)) + 1} 手时出错：{e}")
    return g


def _trick_ids(rec: dict) -> list[int]:
    """The number of the trick every move belongs to (the engine counts them)."""
    try:
        g = rebuild_game(rec, apply_moves=False)
        ids = []
        for m in rec.get("moves") or []:
            g.apply(int(m["kind"]), int(m["key"]), [int(c) for c in (m.get("cards") or [])])
            ids.append(int(g.trick_id))
        return ids
    except Exception:
        return []
