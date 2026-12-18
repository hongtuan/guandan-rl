"""回放（把记录摆回牌桌）**从进贡/还贡开始**。

一局牌是从进贡/还贡开始的：先由上一局的头游收进贡，再把牌还回去，然后才是出牌。
回放却从还贡**之后**开始 —— 那一段（谁收的什么、谁还的什么）就没了，看着像少了一截。

- 记录里本来就有进贡/还贡的记录（`tribute`），所以这一局可以摆回**还贡之前**：
  手牌把还贡的牌退回去、还贡的人重新排好；
- 回放的磁带（tape）把还贡的那几手排在出牌的前面 ⇒ 回放从进贡/还贡开始；
- 没有进贡的局（一局的开始、或者抗贡）还是从出牌开始。

这些用例不需要 PyTorch：直接用规则引擎。
"""
import asyncio

import pytest

from guandan.server import history
from guandan.server.room import Room


def make_room(length="full"):
    seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length=length, seed=7)


def play_the_round(r, limit=500):
    """Play the round on the table until it is over (the first legal move every time).

    In the tribute phase the legal moves are the cards to return, so the returns are
    played too."""
    g = r.game
    for _ in range(limit):
        if g.phase >= 2:
            break
        p = g.current
        mv = g.legal_moves()[0]
        r._apply(p, (mv[0], mv[1], list(mv[2])))
    return g.phase >= 2


def a_round_with_a_tribute():
    """A room whose second round has a tribute (the first round of a game has none).

    Returns the room and the four hands as they were when the tribute was still to be
    returned."""
    r = make_room()
    assert play_the_round(r)          # the first round: no tribute
    r.game.next_round()               # the second round: the tribute
    assert r.game.phase == 0, "this round should start with the tribute"
    hands = [list(r.game.hand(p)) for p in range(4)]
    pending = list(r.game.pending_returns())
    assert play_the_round(r)          # played through, the returns included
    return r, hands, pending


# ------------------------------------------------------------------ 摆回还贡之前
def test_a_record_with_a_tribute_goes_back_before_the_tribute():
    """这一局能摆回还贡之前：手牌、还贡的人、还贡的顺序都对。"""
    r, hands, pending = a_round_with_a_tribute()
    rec = history.build_record(r)
    assert rec["tribute"], "the record has no tribute"

    g = history.rebuild_round(rec)
    assert g.phase == 0, "the round did not go back to the tribute"
    assert list(g.pending_returns()) == pending, (g.pending_returns(), pending)
    for p in range(4):
        assert sorted(g.hand(p)) == sorted(hands[p]), f"seat {p} does not have its cards back"


def test_the_returns_are_played_again_and_the_round_comes_out_the_same():
    """把还贡和出牌都放一遍，手牌和原来打完之后一模一样。"""
    r, hands, _ = a_round_with_a_tribute()
    rec = history.build_record(r)
    after = [list(r.game.hand(p)) for p in range(4)]

    g = history.rebuild_round(rec)
    for m in history.return_moves(rec):
        g.apply(m["kind"], m["key"], m["cards"])
    assert g.phase == 1, "the tribute is still not over"
    for m in rec["moves"]:
        g.apply(m["kind"], m["key"], m["cards"])
    for p in range(4):
        assert sorted(g.hand(p)) == sorted(after[p]), f"seat {p} does not have the same cards"


def test_the_tape_starts_with_the_returns():
    """回放的磁带：还贡的那几手排在出牌的前面。"""
    r, _, _ = a_round_with_a_tribute()
    rec = history.build_record(r)
    returns = history.return_moves(rec)
    assert returns, "the record has no returns to play back"
    for m in returns:
        assert m["kind"] == 11, "the return is not a move of kind 11"
        assert m["seat"] >= 0 and len(m["cards"]) == 1

    table = make_room()
    table.load_record(rec)
    assert table.tape is not None
    assert len(table.tape) == len(returns) + len(rec["moves"])
    for i, m in enumerate(returns):
        assert table.tape[i]["seat"] == m["seat"]
        assert table.tape[i]["kind"] == 11
    # the table is back at the tribute (the room takes it over when the round starts)
    assert table.round_start.phase == 0
    asyncio.run(table.do_replay())
    assert table.game.phase == 0, "the table did not go back to the tribute"


def test_the_round_played_again_starts_at_the_tribute():
    """「重玩这局」：摆回牌桌的记录之后，重玩也从进贡/还贡开始。"""
    r, _, _ = a_round_with_a_tribute()
    rec = history.build_record(r)

    table = make_room()
    table.load_record(rec, replay=True)     # 重玩：磁带是空的，桌子自己打
    assert table.round_start.phase == 0, "the round does not start at the tribute"
    assert table.tape is None
    asyncio.run(table.do_replay())
    assert table.game.phase == 0, "the round does not start at the tribute"


def test_a_round_without_a_tribute_starts_at_the_play():
    """一局牌的第一局没有进贡 ⇒ 回放还是从出牌开始（不能凭空多一段）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    assert not rec["tribute"], "this round should have no tribute"

    g = history.rebuild_round(rec)
    assert g.phase == 1, "the round should start at the play"
    table = make_room()
    table.load_record(rec)
    assert table.tape is not None
    assert len(table.tape) == len(rec["moves"]), "the tape got extra moves"


def test_an_anti_tribute_starts_at_the_play():
    """抗贡：没有还贡 ⇒ 回放从出牌开始。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["tribute"] = [{"from": 1, "to": 0, "card": 53, "is_return": False}]
    rec["anti_tribute"] = True

    g = history.rebuild_round(rec)
    assert g.phase == 1, "the round should start at the play"
    table = make_room()
    table.load_record(rec)
    assert len(table.tape) == len(rec["moves"])


def test_the_round_played_again_on_a_table_starts_at_the_tribute():
    """自己打的一局：重玩也从进贡/还贡开始（快照就是还贡之前拍的）。"""
    r = make_room()
    assert play_the_round(r)       # the first round
    r.game.next_round()            # the second round: the tribute
    hands = [list(r.game.hand(p)) for p in range(4)]
    r.snapshot_round()             # what the table does when the next round starts
    assert r.round_start.phase == 0

    asyncio.run(r.do_replay())
    assert r.game.phase == 0, "the replayed round does not start at the tribute"
    for p in range(4):
        assert sorted(r.game.hand(p)) == sorted(hands[p]), f"seat {p} does not have its cards back"


def test_loading_a_record_through_the_endpoint_starts_at_the_tribute(tmp_path):
    """走一遍真的端点：POST /api/room/load ⇒ 桌上从进贡/还贡开始。"""
    import json

    from guandan.server import app as app_mod

    r, _, _ = a_round_with_a_tribute()
    rec = history.build_record(r)

    class Req:
        client = type("C", (), {"host": "127.0.0.1"})()
        headers = {}
        query_params = {}
        cookies = {}

    table = make_room()
    app_mod.STATE["rooms"][table.id] = table
    try:
        out = asyncio.run(app_mod.api_room_load(
            {"room": table.id, "content": json.dumps(rec)}, Req()))
        assert out["ok"] is True
        assert table.round_start.phase == 0, "the loaded round does not start at the tribute"
        assert table.tape and table.tape[0]["kind"] == 11, "the tape does not start with the returns"
    finally:
        app_mod.STATE["rooms"].clear()
