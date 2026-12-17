"""还贡 (the tribute return) by the rule (src/treturn.rs) instead of the network's search.

The network's search for this one decision needs 43-147 s and, on the six positions
measured, never changed the network's move; the server gives up on it after AI_THINK_LIMIT
(30 s) anyway -- so the search was pure burnt CPU and a 30 s stall per 还贡. The rule plays
there instead: the smallest card that breaks no bomb / straight / tube / plate.

These tests run without PyTorch: they use the built-in model through the portable (numpy)
path, so they work on a machine where torch is not installed.
"""
import pytest

from guandan import _core
from guandan.agents import GameAgent, RULE_OFF
from guandan.paths import default_model

pytest.importorskip("numpy")


# the card type of a card = rank * 4 + suit (rank 0 = "2", 1 = "3", ...)
def c(rank, suit=0):
    return rank * 4 + suit


LEVEL = 7  # the level card is the 9, so the wild card (heart 9) is out of the way
OTHER = [[c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]]


def return_game(hand, current=0, level=LEVEL):
    """A position in the 还贡 phase: the current player has to give a card back."""
    g = _core.Game(1)
    g.set_view([0, 0], 0, level, [hand] + OTHER, current, phase=0)
    return g


# ------------------------------------------------------------------ the rule itself
def test_the_rule_returns_a_legal_card():
    g = return_game([c(0), c(1, 1), c(2, 2)])
    mv = _core.rule_return_choice(g)
    assert mv is not None
    assert tuple(mv) in [tuple(m) for m in g.legal_moves()]


def test_the_rule_returns_the_smallest_card():
    g = return_game([c(0), c(1, 1), c(2, 2)])
    mv = _core.rule_return_choice(g)
    assert list(mv[2]) == [c(0)], "the 2 is the cheapest card to give back"


def test_the_rule_does_not_break_a_bomb():
    # four 2s (a bomb) and a 3: the 3 goes back, the bomb stays whole
    g = return_game([c(0, 0), c(0, 1), c(0, 2), c(0, 3), c(1, 1)])
    mv = _core.rule_return_choice(g)
    assert list(mv[2]) == [c(1, 1)]


def test_the_rule_does_not_break_a_straight():
    # 2 3 4 5 6 (a straight) and a lonely 10: the 10 goes back, the straight stays whole
    g = return_game([c(0, 0), c(1, 1), c(2, 2), c(3, 3), c(4, 0), c(8, 0)])
    mv = _core.rule_return_choice(g)
    assert list(mv[2]) == [c(8, 0)]


def test_the_rule_is_deterministic():
    g = return_game([c(0), c(1, 1), c(2, 2)])
    a = _core.rule_return_choice(g)
    b = _core.rule_return_choice(g)
    assert list(a[2]) == list(b[2])


def test_the_rule_is_quick():
    import time
    g = return_game([c(0), c(1, 1), c(2, 2)])
    t0 = time.perf_counter()
    for _ in range(100):
        _core.rule_return_choice(g)
    assert (time.perf_counter() - t0) / 100 < 0.01, "the rule must be far cheaper than a search"


# ------------------------------------------------------------------ the agent
@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def test_the_agent_returns_the_card_by_the_rule(model):
    agent = GameAgent(model, "cpu", rule=dict(RULE_OFF))
    g = return_game([c(0), c(1, 1), c(2, 2)])
    mv, info = agent.choose_with_info(g)
    assert info["source"] == "tribute"
    assert list(mv[2]) == [c(0)]


def test_the_rule_can_be_turned_off(model):
    agent = GameAgent(model, "cpu", rule={**RULE_OFF, "tribute_rule": False})
    g = return_game([c(0), c(1, 1), c(2, 2)])
    mv, info = agent.choose_with_info(g)
    assert info["source"] != "tribute"
    assert tuple(mv) in [tuple(m) for m in g.legal_moves()]


def test_the_play_phase_is_not_touched_by_the_tribute_rule(model):
    # the same agent plays the play phase as before: the network decides
    agent = GameAgent(model, "cpu", rule=dict(RULE_OFF))
    g = _core.Game(1)
    g.set_view([0, 0], 0, LEVEL, [[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)]] + OTHER, 0)
    mv, info = agent.choose_with_info(g)
    assert info["source"] in ("net", "search", "rule")
    assert tuple(mv) in [tuple(m) for m in g.legal_moves()]


# ------------------------------------------------------------------ the room (end to end)
def test_the_rooms_ai_returns_the_card_by_the_rule(model):
    """The server's own path: the AI seat in the 还贡 phase must not start a search."""
    import time
    from guandan.server.room import Room

    seats = [{"kind": "ai", "model": model} for _ in range(4)]
    room = Room("real", seats, hint_model=model, timeout=0, seed=4242)
    room.game = _core.Game(1)
    room.game.set_view([0, 0], 0, LEVEL,
                       [[c(0), c(1, 1), c(2, 2)], [c(5, 0), c(5, 1)],
                        [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]], 0, phase=0)
    t0 = time.perf_counter()
    mv, info = room.ai_move(0)
    dt = time.perf_counter() - t0
    assert info["source"] == "tribute"
    assert list(mv[2]) == [c(0)]
    assert dt < 1.0, f"the 还贡 decision must not search ({dt:.1f}s)"
