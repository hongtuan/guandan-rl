"""The turn clock, the system fallback and "the AI never plays for a human".

These tests run without PyTorch: they use the built-in model through the portable
(numpy) path, so they work on a machine where torch is not installed.
"""
import asyncio
import time

import pytest

from guandan.paths import default_model
from guandan.server import room as room_mod
from guandan.server.room import Room

pytest.importorskip("numpy")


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
    """A room whose human seat is the seat that plays first (so the clock can be watched)."""
    seats = [{"kind": "ai", "model": model}, {"kind": "ai", "model": model},
             {"kind": "ai", "model": model}, {"kind": "ai", "model": model}]
    room = Room("real", seats, hint_model=model, timeout=timeout, seed=seed)
    p = room.game.current
    seats[p] = {"kind": "human"}
    room = Room("real", seats, hint_model=model, timeout=timeout, seed=seed)
    assert room.game.current == p
    return room, p


# ------------------------------------------------------------------ the clock
def test_no_limit_means_no_clock(model):
    room, p = make_room(model, timeout=0)
    ws = FakeWS()
    room.seats[p].connections.add(ws)
    assert room.timeout == 0
    assert room.public_info()["unlimited"] is True

    async def go():
        task = asyncio.ensure_future(room.human_turn(p))
        await asyncio.sleep(1.2)          # longer than any clock we would set
        assert not task.done()            # nobody played for the player
        assert room.deadline is None      # and there is no deadline
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(go())


def test_the_clock_runs_out_and_the_system_plays_the_smallest_card(model):
    room, p = make_room(model, timeout=1)
    ws = FakeWS()
    room.seats[p].connections.add(ws)
    legal = [tuple(m) for m in room.game.legal_moves()]

    mv, how = asyncio.run(room.human_turn(p))

    assert how == "sys_min"              # the player has to lead: the smallest card is played
    assert tuple(mv) in legal             # and it is a legal move
    assert mv[0] == 1                    # a single card
    assert mv == room.game.legal_moves()[0]  # the engine sorts them: the smallest first


def test_the_system_passes_when_the_player_may_pass(model):
    room, p = make_room(model, timeout=1)
    g = room.game
    room._apply(p, g.legal_moves()[0])   # the leader plays: the next player may pass
    mv, how = room.sys_move(g)
    assert how == "sys_pass"
    assert mv[0] == 0                    # KIND_PASS


def test_the_other_players_are_warned_before_the_clock_runs_out(model, monkeypatch):
    monkeypatch.setattr(room_mod, "TIMEOUT_WARN_AT", 10.0)
    room, p = make_room(model, timeout=1)
    ws = FakeWS()
    room.seats[p].connections.add(ws)
    # a second player at the table, watching
    other = FakeWS()
    room.seats[(p + 1) % 4].connections.add(other)

    asyncio.run(room.human_turn(p))

    warns = [m for m in other.sent if m.get("type") == "timeout_warn"]
    assert warns, "the other players are not warned"
    assert warns[0]["player"] == p
    assert warns[0]["remain"] >= 1


def make_stuck_follower(model, timeout=1, limit=400):
    """A room whose current player cannot beat the last play, and who is the human.

    The deal follows the seed, so the search finds the same table every time."""
    for seed in range(1, limit):
        seats = [{"kind": "ai", "model": model} for _ in range(4)]
        room = Room("real", seats, hint_model=model, timeout=timeout, seed=seed)
        g = room.game
        leader = g.current
        for mv in g.legal_moves():
            if mv[0] not in (8, 9, 10):   # only a bomb can be unbeatable
                continue
            g2 = g.copy()
            g2.apply(mv[0], mv[1], list(mv[2]))
            legal = g2.legal_moves()
            if len(legal) == 1 and legal[0][0] == 0:
                seats[leader] = {"kind": "ai", "model": model}
                seats[(leader + 1) % 4] = {"kind": "human"}
                room = Room("real", seats, hint_model=model, timeout=timeout, seed=seed)
                room.game = g2
                return room, (leader + 1) % 4
    return None, None


# ------------------------------------------------------- nothing to beat: pass at once
def test_the_table_passes_when_nothing_can_beat_the_last_play(model):
    """Nothing of the player's cards beats the last play: passing is the only legal move, so
    the table passes for them instead of making them sit through the clock."""
    room, p = make_stuck_follower(model)
    if room is None:
        pytest.skip("no deal with an unbeatable play")
    ws = FakeWS()
    room.seats[p].connections.add(ws)
    assert len(room.game.legal_moves()) == 1     # the pass is all there is

    mv, how = asyncio.run(room.human_turn(p))

    assert how == "noplay"
    assert mv[0] == 0                             # a pass
    assert room.deadline is None                  # and no clock was started


# ------------------------------------------------------- the AI stays out of it
def test_the_ai_is_never_asked_to_play_for_a_human(model, monkeypatch):
    """A player who left is waited for; when the clock runs out the system plays, not the AI."""
    def no_ai(*a, **kw):
        raise AssertionError("the AI must not be asked to play for a human")

    monkeypatch.setattr(room_mod, "get_agent", no_ai)
    room, p = make_room(model, timeout=1)
    ws = FakeWS()
    room.seats[p].connections.add(ws)

    mv, how = asyncio.run(room.human_turn(p))

    assert how in ("sys_pass", "sys_min")
    assert mv is not None


def test_a_player_who_left_is_waited_for(model):
    """Nobody at the table: the table pauses instead of the AI taking over."""
    room, p = make_room(model, timeout=1)
    assert not room.can_run()
    mv, how = asyncio.run(room.human_turn(p))
    assert mv is None and how is None
    assert not hasattr(room, "auto_move")   # the AI takeover is gone


# ------------------------------------------------------------------ the AI's own clock
def test_the_ai_gives_up_after_its_own_limit(model, monkeypatch):
    monkeypatch.setattr(room_mod, "AI_THINK_LIMIT", 0.5)
    room, p = make_room(model, timeout=0)
    ai = next(i for i, s in enumerate(room.seats) if s.kind == "ai")
    ws = FakeWS()
    room.seats[ai].connections.add(ws)

    def hang(_seat):
        time.sleep(1.5)          # a search that never finishes in time
        return (1, 0, [])

    monkeypatch.setattr(room, "ai_move", hang)
    mv = asyncio.run(room.ai_turn(ai))

    assert mv is not None, "the AI must still play a move"
    assert ws.of("ai_timeout"), "the table is not told that the AI ran out of time"


# ------------------------------------------------------------------ the host's clock
def test_the_host_can_change_the_turn_clock(model):
    room, p = make_room(model, timeout=0)
    host = FakeWS()
    room.idents[host] = {"admin": True, "device": "host"}
    asyncio.run(room.handle(p, host, {"action": "set_timeout", "timeout": 30}))
    assert room.timeout == 30
    assert room.public_info()["unlimited"] is False

    asyncio.run(room.handle(p, host, {"action": "set_timeout", "timeout": 0}))
    assert room.timeout == 0
    assert room.public_info()["unlimited"] is True


def test_a_guest_cannot_change_the_turn_clock(model):
    room, p = make_room(model, timeout=0)
    guest = FakeWS()
    asyncio.run(room.handle(p, guest, {"action": "set_timeout", "timeout": 30}))
    assert room.timeout == 0
    assert guest.of("error")


# ------------------------------------------------------------------ hints are advice only
def test_hints_work_in_a_real_game(model):
    room, p = make_room(model, timeout=0)
    ws = FakeWS()
    room.seats[p].connections.add(ws)
    asyncio.run(room.handle(p, ws, {"action": "hint"}))
    hints = ws.of("hints")
    assert hints, "no hint in a real game"
    assert hints[0]["hints"], "the hint list is empty"
    # a hint is advice: the game state is untouched by asking for one
    assert room.game.current == p
    assert room.view(p)["hint_available"] is True
