"""AI 的「思考依据」：决策时算出来的那些数（为什么这么出、局势怎么样），以及它们的中文说法。

这些用例不需要 PyTorch：规则档直接用规则引擎，网络档用内置模型走 numpy 那条路。
"""
import pytest

from guandan import _core, explain
from guandan.agents import GameAgent, RuleAgent
from guandan.paths import default_model

pytest.importorskip("numpy")


@pytest.fixture(scope="module")
def model():
    m = default_model()
    if not m:
        pytest.skip("no model available")
    return m


# ------------------------------------------------------------------ the data behind a decision
def test_the_why_block_has_the_numbers_behind_the_decision(model):
    g = _core.Game(4242)
    agent = GameAgent(model)
    mv, info = agent.choose_with_info(g)
    why = info["why"]
    assert why, "the decision came without the numbers behind it"
    assert why["value_kind"] == "levels", "the network's score is in levels"
    assert why["q"] is not None
    assert why["count"] >= 1, "the number of the candidate moves is missing"
    assert why["mine"] == len(g.hand(g.current))
    assert len(why["opps"]) == 2, "the opponents are the two players that are not the partner"
    assert why["leading"] == bool(g.is_leading)


def test_the_score_is_the_expected_level_gain(model):
    """`q` is the network's own score times three: the expected change of the level, the
    same unit the hint panel shows (see Room.hints)."""
    g = _core.Game(99)
    agent = GameAgent(model)
    mv, info = agent.choose_with_info(g)
    # the agent's own numbers: the network's score of the move that was played
    moves = g.legal_moves()
    q = agent.evaluate(g)
    assert q, "the network did not score any move"
    assert -3.0 <= info["why"]["q"] <= 3.0, "the score is not in levels"
    assert info["why"]["alt_q"] is not None, "the second best move is missing"
    assert info["why"]["top_q"] >= info["why"]["q"] - 1e-6


def test_the_hand_after_the_move_is_the_hand_the_engine_sees(model):
    g = _core.Game(7)
    agent = GameAgent(model)
    mv, info = agent.choose_with_info(g)
    why = info["why"]
    me = g.current
    hand = list(g.hand(me))
    for c in list(mv[2]):
        if c in hand:
            hand.remove(c)
    d = _core.rule_decompose(hand, int(g.level))
    assert why["hands_after"] == d["hands"]
    assert why["dead_after"] == d["dead"]
    assert why["bombs_after"] == d["bombs"]


def test_the_rule_agent_says_that_it_is_a_rule_score():
    g = _core.Game(11)
    agent = RuleAgent()
    mv, info = agent.choose_with_info(g)
    why = info["why"]
    assert why["value_kind"] == "rule", "the rule score is not a level"
    assert why["q"] is not None


def test_the_rule_score_is_not_multiplied_by_three():
    """The rule score has its own scale: it must not be dressed up as a level gain."""
    g = _core.Game(11)
    agent = RuleAgent()
    mv, info = agent.choose_with_info(g)
    q = info["why"]["q"]
    assert -50 < q < 50, "the rule score is not the rule score"


# ------------------------------------------------------------------ the words
def test_the_text_says_what_it_is_built_on(model):
    g = _core.Game(4242)
    agent = GameAgent(model)
    mv, info = agent.choose_with_info(g)
    lines = explain.explain(info["why"], info["reason"], info["source"],
                             [dict(a, desc="一对A") for a in info["alts"][:2]])
    assert lines, "the decision came without a word about it"
    text = "\n".join(lines)
    assert "胜率" not in text, "the win rate is not what the network knows"
    assert "期望升级" in text, "the score is not in the text"
    assert "局势：" in text, "the position is not in the text"
    assert "手牌：" in text, "the hand is not in the text"


def test_a_close_call_says_so():
    why = {"value_kind": "levels", "q": 0.42, "alt_q": 0.38, "top_q": 0.42, "gap": 0.04,
           "count": 12, "leading": True, "mine": 8, "opps": [12, 5],
           "hands_after": 3, "dead_after": 1, "bombs_after": 1, "sfs_after": 0}
    c = explain.conclusion_text(why, {"code": "net"}, "net")
    assert "次选" in c, "a close call is not said to be one"
    assert "0.04" in c


def test_a_clear_call_says_how_much_clearer_it_is():
    why = {"value_kind": "levels", "q": 0.72, "alt_q": 0.31, "top_q": 0.72, "gap": 0.41,
           "count": 12, "leading": True, "mine": 8, "opps": [12, 5],
           "hands_after": 3, "dead_after": 1, "bombs_after": 1, "sfs_after": 0}
    c = explain.conclusion_text(why, {"code": "net"}, "net")
    assert "0.41" in c
    assert "最高" in c


def test_the_veto_of_the_strategy_is_the_reason():
    why = {"value_kind": "levels", "q": 0.5, "alt_q": 0.2, "top_q": 0.5, "gap": 0.3,
           "count": 3, "leading": False, "mine": 9, "opps": [4, 7],
           "hands_after": 4, "dead_after": 0, "bombs_after": 0, "sfs_after": 0}
    reason = {"code": "alt", "veto": {"code": "avoid_feed", "count": 4}}
    c = explain.conclusion_text(why, reason, "net")
    assert "策略改选" in c
    assert "不送牌" in c


def test_the_reason_codes_have_their_own_words():
    assert "只有这一手可出" == explain.reason_text({"code": "forced"})
    assert "不送牌" in explain.reason_text({"code": "avoid_feed", "count": 5})
    assert "把握" in explain.reason_text({"code": "safe_type", "percent": 80})
    assert "队友" in explain.reason_text({"code": "partner"})
    assert "还贡" in explain.reason_text({"code": "tribute_rule"})
    assert explain.reason_text({"code": "ok"}) == ""
    assert explain.reason_text(None) == ""


def test_the_hand_line_says_what_the_hand_looks_like_after():
    why = {"hands_after": 3, "dead_after": 1, "bombs_after": 2, "sfs_after": 0}
    line = explain.hand_line(why)
    assert "3 手" in line
    assert "1 张孤牌" in line
    assert "2 个炸弹" in line
    assert "同花顺" not in line, "there is no straight flush left"
    assert "走完" in explain.hand_line({"hands_after": 0})


def test_the_alternative_that_was_not_played_is_named():
    alts = [{"desc": "一对A", "q": 0.38, "veto": {"code": "avoid_feed", "count": 5}}]
    lines = explain.alt_lines(alts)
    assert lines and "一对A" in lines[0]
    assert "不送牌" in lines[0]
    assert "+0.38" in lines[0]
