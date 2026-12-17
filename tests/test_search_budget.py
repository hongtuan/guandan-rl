"""The wall-clock budget of the searches (the Rust side gives up and keeps the network's move).

The server waits at most `AI_THINK_LIMIT` (30 s) for a search and then plays the network's
quick move -- so a search that runs longer than that is burnt CPU whose answer nobody uses.
The budget (25 s, below the room's patience) makes the search give up **in time** instead:
the answer is either delivered and played, or the search stops and the network's move is
played right away.

These tests run without PyTorch (the portable numpy path).
"""
import time

import pytest

from guandan import _core
from guandan.agents import GameAgent
from guandan.paths import default_model

pytest.importorskip("numpy")


def c(rank, suit=0):
    return rank * 4 + suit


LEVEL = 7  # the level card is the 9, so the wild card (heart 9) is out of the way


@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def late_position(seed: int = 4242, cards_left: int = 26):
    """A real game position with few cards left: the endgame search is expensive there."""
    g = _core.Game(seed)
    g.set_view([0, 0], 0, LEVEL,
               [[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]], 0)
    rng = __import__("random").Random(seed)
    while g.phase == 1:
        if g.cards_left() <= cards_left:
            break
        mv = g.legal_moves()
        g.apply(mv[rng.randrange(len(mv))])
    return g


def test_the_endgame_search_gives_up_when_its_budget_is_gone():
    g = late_position()
    if g.phase != 1 or g.cards_left() > 26:
        pytest.skip("no position with few cards left")
    t0 = time.perf_counter()
    r = g.endgame_choose(0, cards=26, worlds=8, threads=1, max_seconds=0.0001)
    dt = time.perf_counter() - t0
    assert r is None, "out of time -> the caller keeps the network's move"
    assert dt < 5.0, f"the search must stop at once, not after {dt:.1f}s"


def test_the_endgame_search_still_works_without_a_budget():
    g = late_position()
    if g.phase != 1 or g.cards_left() > 26:
        pytest.skip("no position with few cards left")
    t0 = time.perf_counter()
    r = g.endgame_choose(0, cards=26, worlds=4, threads=1, max_seconds=0.0)
    dt = time.perf_counter() - t0
    assert dt < 60.0, f"the search must finish, not after {dt:.1f}s"
    assert r is None or isinstance(r, int)


def test_the_agent_passes_the_budget_to_the_search(model):
    agent = GameAgent(model, "cpu", search_budget=7.5)
    assert agent.search_budget == 7.5
    assert GameAgent(model, "cpu").search_budget == 0.0, "no budget by default"


def test_the_agent_answers_in_time_with_a_tiny_budget(model):
    from guandan.agents import ENDGAME_FAST
    agent = GameAgent(model, "cpu", endgame=dict(ENDGAME_FAST), search_budget=0.0001)
    g = late_position()
    if g.phase != 1:
        pytest.skip("no position")
    t0 = time.perf_counter()
    mv, info = agent.choose_with_info(g)
    dt = time.perf_counter() - t0
    assert dt < 10.0, f"the decision must not wait for the search, it took {dt:.1f}s"
    assert info["source"] != "search", "the search gave up -> the network's move is played"
    assert tuple(mv) in [tuple(m) for m in g.legal_moves()]


def test_the_room_gives_the_search_a_budget_below_its_patience():
    from guandan.server.room import AI_THINK_LIMIT, SEARCH_BUDGET
    assert 0 < SEARCH_BUDGET < AI_THINK_LIMIT, (
        "the search must answer before the room gives up on it, "
        "otherwise its answer is thrown away"
    )


def _full_table(seed: int = 20261217):
    """108 cards on the table: the multi-world rollout is the expensive path here."""
    import random
    rnd = random.Random(seed)
    deck = list(range(54))
    rnd.shuffle(deck)
    hands = [sorted(deck[i * 27:(i + 1) * 27]) for i in range(4)]
    g = _core.Game(seed)
    g.set_view([0, 0], -1, 2, hands, 0, [], False, [0, 0], 1, [], 0)
    return g


def test_the_rollout_gives_up_without_panicking(model):
    """The rollout's grid is incomplete when the budget runs out: it must be dropped, not
    used (an incomplete grid used to panic on an out-of-range slice)."""
    from guandan.agents import ENDGAME_FAST
    agent = GameAgent(model, "cpu", endgame=dict(ENDGAME_FAST), search_budget=0.05)
    agent.threads = 1
    g = _full_table()
    t0 = time.perf_counter()
    mv, info = agent.choose_with_info(g)
    dt = time.perf_counter() - t0
    assert dt < 15.0, f"the decision must not wait for the search, it took {dt:.1f}s"
    assert info["source"] != "search", "the search gave up -> the network's move is played"
    assert tuple(mv) in [tuple(m) for m in g.legal_moves()]
