"""The rule layer (理牌 + 出牌规则) and its mix with the network (src/rules.rs).

These tests run without PyTorch: they use the built-in model through the portable (numpy)
path, so they work on a machine where torch is not installed.
"""
import numpy as np
import pytest

from guandan import _core
from guandan.agents import RuleAgent, fuse_values, RULE_WEIGHTS, RULE_FUSED
from guandan.paths import default_model

pytest.importorskip("numpy")

# the card type of a card = rank * 4 + suit (rank 0 = "2", 1 = "3", ...)
def c(rank, suit=0):
    return rank * 4 + suit


LEVEL = 7  # the level card is 9, so the wild card (heart 9) is out of the way


def game_with(hands, current=0, level=LEVEL):
    g = _core.Game(1)
    g.set_view([0, 0], 0, level, hands, current)
    return g


# ------------------------------------------------------------------ the decomposition
def test_a_straight_and_a_lonely_card():
    # 2 3 4 5 6 in five suits + a lonely king
    d = _core.rule_decompose([c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)], LEVEL)
    assert d["hands"] == 2          # the straight and the lonely card
    assert d["dead"] == 1           # the lonely card
    assert d["bombs"] == 0


def test_a_bomb_is_one_hand():
    d = _core.rule_decompose([c(3, 0), c(3, 1), c(3, 2), c(3, 3)], LEVEL)
    assert d["bombs"] == 1
    assert d["max_bomb"] == 4
    assert d["hands"] == 1
    assert d["dead"] == 0


def test_a_straight_flush_is_its_own_group():
    d = _core.rule_decompose([c(0, 0), c(1, 0), c(2, 0), c(3, 0), c(4, 0)], LEVEL)
    assert d["sfs"] == 1
    assert d["hands"] == 1


def test_three_pairs_in_a_row_make_a_tube():
    d = _core.rule_decompose([c(0, 0), c(0, 1), c(1, 0), c(1, 1), c(2, 0), c(2, 1)], LEVEL)
    assert d["hands"] == 1
    assert d["dead"] == 0


# ------------------------------------------------------------------ the rule score
def test_the_rule_layer_keeps_the_straight_whole():
    # 2 3 4 5 6 (a straight) and a lonely king: playing the lonely card leaves one clean
    # hand, playing the straight leaves a lonely card behind
    g = game_with([[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    moves = g.legal_moves()
    r = _core.rule_evaluate(g, 0, [tuple(m) for m in moves], RULE_WEIGHTS, 0.0)
    lonely = [i for i, m in enumerate(moves) if m[0] == 1 and m[2] == bytes([c(11)])][0]
    straight = [i for i, m in enumerate(moves) if m[0] == 5][0]
    assert r["chosen"] == lonely, "the straight should stay whole"
    assert r["scores"][lonely] > r["scores"][straight]


def test_breaking_a_bomb_is_paid_for():
    g = game_with([[c(3, 0), c(3, 1), c(3, 2), c(3, 3), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    moves = g.legal_moves()
    r = _core.rule_evaluate(g, 0, [tuple(m) for m in moves], RULE_WEIGHTS, 0.0)
    triple = [i for i, m in enumerate(moves) if m[0] == 3][0]
    single = [i for i, m in enumerate(moves) if m[0] == 1 and m[2] == bytes([c(11)])][0]
    assert r["scores"][single] > r["scores"][triple], "the bomb should stay whole"


def test_the_rules_never_vote_for_a_hard_move_without_a_margin():
    g = game_with([[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    moves = g.legal_moves()
    r = _core.rule_evaluate(g, 0, [tuple(m) for m in moves], RULE_WEIGHTS, 0.0)
    assert r["hard"] is None
    r2 = _core.rule_evaluate(g, 0, [tuple(m) for m in moves], RULE_WEIGHTS, 0.01)
    assert r2["hard"] == r2["chosen"]


# ------------------------------------------------------------------ the mix with the network
def test_the_mix_leaves_the_network_alone_at_weight_zero():
    q = np.array([0.1, 0.9, 0.5], np.float32)
    rule = np.array([3.0, 0.0, 1.0], np.float32)
    out = fuse_values(q, rule, 0.0)
    assert list(out) == list(q)
    assert int(np.argmax(out)) == 1


def test_the_mix_lets_the_rules_decide_alone_at_weight_one():
    q = np.array([0.1, 0.9, 0.5], np.float32)
    rule = np.array([3.0, 0.0, 1.0], np.float32)
    out = fuse_values(q, rule, 1.0)
    assert int(np.argmax(out)) == 0


def test_the_mix_lets_the_rules_break_a_near_tie():
    # the network barely prefers the second move, the rules clearly prefer the first
    q = np.array([0.500, 0.501, 0.100], np.float32)
    rule = np.array([2.0, 0.0, 0.5], np.float32)
    assert int(np.argmax(q)) == 1
    assert int(np.argmax(fuse_values(q, rule, 0.5))) == 0


# ------------------------------------------------------------------ the rule player
def test_the_rule_player_plays_a_legal_move_without_a_model():
    agent = RuleAgent()
    assert agent.model is None and agent.fastnet is None
    g = game_with([[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    mv, info = agent.choose_with_info(g)
    assert mv in [tuple(m) for m in g.legal_moves()]
    assert info["source"] == "rule"
    assert info["reason"].get("code")


def test_the_rule_player_never_beats_the_partner():
    # seat 2 is the partner of seat 0 and has just played
    g = game_with([[c(0), c(11)], [c(5, 0), c(5, 1)], [c(4)], [c(7, 0), c(7, 1)]], current=2)
    g.apply(1, 4, [c(4)])       # the partner plays the 6
    g.apply(0, 0, [])           # seat 3 passes
    assert g.current == 0
    agent = RuleAgent()
    mv, info = agent.choose_with_info(g)
    assert mv[0] == 0, "the partner's lead must not be stolen"
    assert info["reason"]["code"] in ("partner", "alt")


def test_the_rule_player_gives_back_the_smallest_card():
    g = _core.Game(1)
    g.set_view([0, 0], 0, LEVEL, [[c(0), c(1), c(2)], [c(5, 0), c(5, 1)],
                                  [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]], 0, phase=0)
    agent = RuleAgent()
    mv, _ = agent.choose_with_info(g)
    assert list(mv[2]) == [c(0)]


# ------------------------------------------------------------------ the network with the rules
@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


def test_the_agent_mixes_the_rules_into_its_choice(model):
    from guandan.agents import GameAgent
    agent = GameAgent(model, "cpu", rule=dict(RULE_FUSED))
    g = game_with([[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    mv, info = agent.choose_with_info(g)
    assert mv in [tuple(m) for m in g.legal_moves()]
    assert info["source"] in ("net", "search", "rule")


def test_the_agent_keeps_its_behaviour_without_the_rule_layer(model):
    from guandan.agents import GameAgent
    agent = GameAgent(model, "cpu")
    g = game_with([[c(0), c(1, 1), c(2, 2), c(3, 3), c(4), c(11)],
                   [c(5, 0), c(5, 1)], [c(6, 0), c(6, 1)], [c(7, 0), c(7, 1)]])
    mv, info = agent.choose_with_info(g)
    assert mv in [tuple(m) for m in g.legal_moves()]
    assert info["source"] in ("net", "search")
