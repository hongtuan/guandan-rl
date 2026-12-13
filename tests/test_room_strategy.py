"""The playing strategy (do not feed an opponent, do not steal the partner's lead), the AI's
decision log and the replay of a round.

These tests run without PyTorch: they use the built-in model through the portable
(numpy) path, so they work on a machine where torch is not installed.
"""
import asyncio

import pytest

from guandan import _core
from guandan.paths import default_model
from guandan.server.room import Room

pytest.importorskip("numpy")

# a straight 2-6 in spades (card type = rank * 4 + suit)
STRAIGHT = [0, 4, 8, 12, 16]
LEVEL = 7  # the level card is 9, so the wild card (heart 9) is out of the way


class FakeWS:
    """A websocket that just keeps what the room sent to it."""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)

    def of(self, kind):
        return [m for m in self.sent if m.get("type") == kind]


@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def make_room(model, timeout=0, seed=4242):
    seats = [{"kind": "ai", "model": model}, {"kind": "ai", "model": model},
             {"kind": "ai", "model": model}, {"kind": "ai", "model": model}]
    return Room("real", seats, hint_model=model, timeout=timeout, seed=seed)


def game_with(hands, current=0, level=LEVEL):
    """A game with the given hands (seat 0 is the player to move unless told otherwise)."""
    g = _core.Game(1)
    g.set_view([0, 0], 0, level, hands, current)
    return g


def strategy(g, moves, preferred=0, values=None, belief=None):
    n = len(moves)
    vals = values if values is not None else [1.0] * n
    return _core.apply_strategy(g, g.current, [tuple(m) for m in moves], vals, preferred, belief, seed=7)


# ------------------------------------------------------------------ rule 1: do not feed an opponent
def test_a_type_with_as_many_cards_as_an_opponent_is_vetoed():
    # seat 1 (an opponent) has five cards left: a five-card type would be answered with the
    # same type and the opponent would go out.
    g = game_with([[0, 4, 8, 12, 16, 20, 24], [32, 33, 34, 35, 36],
                   [40, 41, 42, 43, 44], [48, 49, 50, 51]])
    moves = [tuple(m) for m in g.legal_moves()]
    five = [i for i, m in enumerate(moves) if m[0] == 5 and len(m[2]) == 5]
    assert five, "no straight in the hand"
    res = strategy(g, moves, preferred=five[0])
    v = res["verdicts"][five[0]]
    assert v["veto"] is True
    assert v["code"] == "avoid_feed"
    assert v["count"] == 5
    assert v["seat"] == 1


def test_a_type_of_another_size_is_played():
    # the opponents have four cards: a five-card type cannot be answered with the same type
    g = game_with([[0, 4, 8, 12, 16, 20, 24], [32, 33, 34, 35],
                   [40, 41, 42, 43, 44], [48, 49, 50, 51]])
    moves = [tuple(m) for m in g.legal_moves()]
    five = [i for i, m in enumerate(moves) if m[0] == 5 and len(m[2]) == 5][0]
    res = strategy(g, moves, preferred=five)
    assert res["verdicts"][five]["veto"] is False


def test_a_move_that_goes_out_is_never_vetoed():
    # the last five cards: going out is the best place, even if an opponent has five cards
    g = game_with([[0, 4, 8, 12, 16], [32, 33, 34, 35, 36],
                   [40, 41, 42, 43, 44], [48, 49, 50, 51]])
    moves = [tuple(m) for m in g.legal_moves()]
    five = [i for i, m in enumerate(moves) if m[0] == 5 and len(m[2]) == 5][0]
    res = strategy(g, moves, preferred=five)
    assert res["verdicts"][five]["veto"] is False


def test_the_vetoed_move_gives_way_to_the_next_best_one():
    g = game_with([[0, 4, 8, 12, 16, 20, 24], [32, 33, 34, 35, 36],
                   [40, 41, 42, 43, 44], [48, 49, 50, 51]])
    moves = [tuple(m) for m in g.legal_moves()]
    five = [i for i, m in enumerate(moves) if m[0] == 5 and len(m[2]) == 5][0]
    one = [i for i, m in enumerate(moves) if m[0] == 1 and len(m[2]) == 1][0]
    values = [0.0] * len(moves)
    values[five] = 2.0
    values[one] = 1.0
    res = strategy(g, moves, preferred=five, values=values)
    assert res["chosen"] == one


# ------------------------------------------------------------------ rule 2: do not steal the partner's lead
def play(g, cards):
    """The player to move plays these cards (an empty list means passing)."""
    if not cards:
        g.apply(0, 0, [])
        return
    for kind, key, interps in g.legal_interpretations(list(cards)):
        g.apply(kind, key, list(interps))
        return
    raise AssertionError(f"cannot play {cards}")


def test_beating_the_partner_is_vetoed():
    # seat 2 is the partner of seat 0: it plays a single, seat 3 passes, seat 0 must follow
    g = game_with([[8, 12], [32, 33], [4], [48, 49]], current=2)
    play(g, [4])             # the partner plays the 3
    play(g, [])              # seat 3 passes
    assert g.current == 0
    assert g.last_player == 2
    moves = [tuple(m) for m in g.legal_moves()]
    beat = [i for i, m in enumerate(moves) if m[0] == 1 and m[2]]
    assert beat, "no single to play"
    res = strategy(g, moves, preferred=beat[0])
    v = res["verdicts"][beat[0]]
    assert v["veto"] is True
    assert v["code"] == "partner"
    assert v["seat"] == 2


def test_the_pass_is_never_vetoed():
    g = game_with([[8, 12], [32, 33], [4], [48, 49]], current=2)
    play(g, [4])
    play(g, [])
    moves = [tuple(m) for m in g.legal_moves()]
    pas = [i for i, m in enumerate(moves) if m[0] == 0]
    assert pas
    res = strategy(g, moves, preferred=pas[0])
    assert res["verdicts"][pas[0]]["veto"] is False


def test_going_out_over_the_partner_is_allowed():
    # seat 0 has one card left: taking over goes out at once, which is the best place
    g = game_with([[8], [32, 33], [4], [48, 49]], current=2)
    play(g, [4])
    play(g, [])
    moves = [tuple(m) for m in g.legal_moves()]
    beat = [i for i, m in enumerate(moves) if m[0] == 1 and m[2]][0]
    res = strategy(g, moves, preferred=beat)
    v = res["verdicts"][beat]
    assert v["veto"] is False
    assert v["code"] == "partner_go"


# ------------------------------------------------------------------ the AI's decision log
def test_the_room_keeps_what_the_ai_decided(model):
    room = make_room(model)
    p = room.game.current
    mv, info = room.ai_move(p)
    room.record_decision(p, mv, info)
    assert room.ai_log[p], "the decision was not kept"
    entry = room.ai_log[p][-1]
    assert entry["move"]["kind"] == mv[0]
    assert entry["reason"].get("code"), "no reason for the move"
    assert entry["source"] in ("net", "search")


def test_the_table_can_ask_for_the_decisions_of_an_ai(model):
    room = make_room(model)
    p = room.game.current
    mv, info = room.ai_move(p)
    room.record_decision(p, mv, info)
    ws = FakeWS()
    asyncio.run(room.handle(p, ws, {"action": "ai_log", "seat": p}))
    logs = ws.of("ai_log")
    assert logs, "no answer to the ai_log request"
    assert logs[0]["seat"] == p
    assert logs[0]["log"], "the answer has no decisions"
    assert logs[0]["log"][-1]["move"]["kind"] == mv[0]


def test_the_agent_explains_its_choice(model):
    from guandan.agents import GameAgent
    agent = GameAgent(model, "cpu")
    g = room_game(model)
    mv, info = agent.choose_with_info(g)
    assert mv[0] >= 0
    assert info["reason"].get("code")
    assert info["source"] in ("net", "search")


def room_game(model):
    room = make_room(model)
    return room.game.copy()


# ------------------------------------------------------------------ the replay of a round
def test_the_replay_puts_the_table_back_to_the_start_of_the_round(model):
    room = make_room(model)
    hands = [list(room.game.hand(i)) for i in range(4)]
    current = room.game.current
    # play a few moves so that the table is somewhere else
    for _ in range(3):
        p = room.game.current
        mv, _info = room.ai_move(p)
        room._apply(p, mv)
    assert room.game.current != current or room.trick

    asyncio.run(room.do_replay())

    assert [list(room.game.hand(i)) for i in range(4)] == hands
    assert room.game.current == current
    assert room.trick == {}
    assert room.ai_log == {}          # the decisions of the first try are gone
    assert room.event.get("replay") is True


def test_the_replay_is_for_the_host_only(model):
    room = make_room(model)
    ws = FakeWS()
    room.seats[0].connections.add(ws)
    asyncio.run(room.handle(0, ws, {"action": "replay"}))
    errs = ws.of("error")
    assert errs, "a guest may not replay the round"
    assert room.pending_replay is False


def test_the_replay_after_the_round_ended_goes_back_to_that_round(model):
    """The round that just ended can be played again (the button in the result dialog)."""
    room = make_room(model)
    # a round that is nearly over: three players have one card each
    g = _core.Game(5)
    g.set_view([0, 0], 0, 7, [[0], [4], [8], [12, 16]], 0)
    room.game = g
    room.snapshot_round()
    hands = [list(g.hand(i)) for i in range(4)]
    level = g.level
    # play the round out
    for _ in range(6):
        p = room.game.current
        moves = [tuple(m) for m in room.game.legal_moves()]
        mv = next((m for m in moves if m[0] != 0), None)
        if mv is None:
            break
        room._apply(p, mv)
    assert room.game.phase == 2, "the round is over"

    asyncio.run(room.do_replay())

    assert [list(room.game.hand(i)) for i in range(4)] == hands
    assert room.game.level == level, "the level card is the same"
    assert room.game.phase == 1, "the round is played again"


def test_the_replay_after_the_round_ended_restores_that_round(model):
    """The round that just ended can be played again: the hands must be the ones of that
    round, not of another deal."""
    room = make_room(model)
    # a round that ends quickly: three players have one card each
    g = _core.Game(5)
    g.set_view([0, 0], 0, 7, [[0], [4], [8], [12, 16]], 0)
    room.game = g
    room.snapshot_round()
    hands = [list(g.hand(i)) for i in range(4)]
    ws = FakeWS()
    room.spectators.add(ws)     # somebody is watching, so the table plays

    async def go():
        task = asyncio.ensure_future(room.loop())
        try:
            for _ in range(300):
                await asyncio.sleep(0.1)
                if room.game.phase == 2:
                    break
            assert room.game.phase == 2, "the round did not end"
            # the host asks for a replay
            room.owner = "dev"
            room.idents[ws] = {"device": "dev"}
            await room.handle(-1, ws, {"action": "replay"})
            for _ in range(300):
                await asyncio.sleep(0.1)
                if room.game.phase == 1:
                    break
            assert room.game.phase == 1, "the round was not played again"
        finally:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

    asyncio.run(go())
    assert [list(room.game.hand(i)) for i in range(4)] == hands, "the replay gave other cards"


def test_the_replay_after_a_redeal_gives_the_new_cards(model):
    """After a re-deal the round is a new one: the replay must give the cards of the round
    that is being played, not the ones of the deal that was thrown away."""
    room = make_room(model)
    before = [list(room.game.hand(i)) for i in range(4)]
    asyncio.run(room.do_redeal())
    after = [list(room.game.hand(i)) for i in range(4)]
    assert after != before, "the re-deal did not deal new cards"
    asyncio.run(room.do_replay())
    assert [list(room.game.hand(i)) for i in range(4)] == after, "the replay gave the old cards"


def test_the_replay_of_the_finished_round_keeps_that_round(model):
    """The button in the result dialog plays the round that just ended again, even when the
    next round has already been dealt."""
    room = make_room(model)
    g = _core.Game(5)
    g.set_view([0, 0], 0, 7, [[0], [4], [8], [12, 16]], 0)
    room.game = g
    room.snapshot_round()
    hands = [list(g.hand(i)) for i in range(4)]
    # play the round out
    for _ in range(6):
        p = room.game.current
        moves = [tuple(m) for m in room.game.legal_moves()]
        mv = next((m for m in moves if m[0] != 0), None)
        if mv is None:
            break
        room._apply(p, mv)
    assert room.game.phase == 2
    room.remember_ended_round()      # what the table does when a round ends
    # the next round is dealt
    room.game = _core.Game(6)
    room.game.set_levels([3, 3], 0, True)
    room.snapshot_round()
    other = [list(room.game.hand(i)) for i in range(4)]

    asyncio.run(room.do_replay(ended=True))

    assert [list(room.game.hand(i)) for i in range(4)] == hands, "the replay gave another round"
    assert other != hands


def test_the_replay_of_the_running_round_is_the_running_one(model):
    """Without the "ended" flag the round that is being played is replayed."""
    room = make_room(model)
    room.snapshot_round()
    hands = [list(room.game.hand(i)) for i in range(4)]
    asyncio.run(room.do_replay())
    assert [list(room.game.hand(i)) for i in range(4)] == hands
