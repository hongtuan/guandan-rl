"""出牌统计 (the play statistics) has a button of its own next to the counter's, and the
button that opens the AI's decision log shows a log, not a question mark.

The tools bar is drawn by `mountTable` (table.js), which needs a whole page around it, so
these checks look at the source: they keep the two switches apart and the icon in place.
"""
import os
import re

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")


def source(name: str) -> str:
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def test_the_play_statistics_have_a_button_of_their_own():
    src = source("table.js")
    # the button is in the tool bar, right after the counter's
    counter = src.index("T('记牌器')")
    stats = src.index("T('出牌统计')")
    assert counter < stats, "the statistics button has to sit next to the counter's"
    # it switches the statistics on and off, and it remembers that
    assert "S.stats = !S.stats" in src
    assert "pref.set('stats', S.stats)" in src
    # the table is shown by that switch, not by the counter's
    # （回放的时候统计**一直开着** ⇒ 那时不用那个开关）
    assert "S.stats || tape" in src
    assert "(you() >= 0 || tape)" in src
    assert re.search(r"S\.counter\s*&&\s*you\(\)\s*>=\s*0\s*\)\s*\?\s*playTable", src) is None, \
        "the counter must not switch the play statistics any more"
    # the counter keeps its own switch
    assert "S.counter = !S.counter" in src
    assert "pref.set('counter', S.counter)" in src


def test_the_ai_log_button_shows_a_log_instead_of_a_question_mark():
    src = source("table.js")
    assert "AI_LOG_ICON" in src, "the icon is missing"
    icon = re.search(r"const AI_LOG_ICON = (.*?);\n", src, re.S)
    assert icon, "the icon is not defined"
    assert "<svg" in icon.group(1), "the icon is not an svg"
    # the button next to an AI's avatar uses it
    button = re.search(r"class: 'ailog'.*?\}\)\);", src, re.S)
    assert button, "the AI log button is gone"
    assert "AI_LOG_ICON" in button.group(0)
    assert "？" not in button.group(0), "the question mark is still there"
    # and it is drawn small enough to fit the round button
    css = source("../css/app.css")
    assert re.search(r"\.ailog svg \{[^}]*width:[^}]*\}", css), "the icon has no size"


def test_the_ai_log_shows_why_the_ai_played_that():
    """The decisions carry the numbers behind them (why.js), and the wording is the same
    as the server's (the text that goes into the record file)."""
    src = source("table.js")
    assert "from './why.js'" in src, "the reasoning is not imported"
    assert "whyLines(e)" in src, "the log does not show the reasoning"
    why = source("why.js")
    for word in ("期望升级", "局势：", "手牌：", "没选："):
        assert word in why, f"the wording of {word} is missing in the interface"
    py = source("../../explain.py")
    for word in ("期望升级", "局势：", "手牌：", "没选："):
        assert word in py, f"the wording of {word} is missing on the server"
    # the win rate is not what the network knows: it must not show up anywhere
    assert "胜率" not in why, "the interface promises a win rate it does not have"
    assert "胜率" not in py, "the server promises a win rate it does not have"


def test_the_ai_log_shows_the_plays_as_text_and_says_which_trick():
    """The decisions are listed in one column: when it was played (trick and move), what it
    played (words, not pictures) and why."""
    src = source("table.js")
    log = src[src.index("function showAiLog"):src.index("function showHelp")]
    assert "aiMoveText(e" in log, "the plays are not written out"
    assert "cardEl(" not in log, "the plays are still drawn as pictures"
    assert "playCards(" not in log, "the plays are still drawn as pictures"
    # the trick and the move number
    assert "'第 {t} 轮 · 第 {n} 手'" in log, "the trick of the play is not shown"
    assert "e.trick" in log and "e.i" in log, "the trick and the move number are missing"
    # the text of a play: the kind of combination and the cards by rank and suit
    assert "cardName(c)" in log, "the cards are not written out by rank and suit"
    assert "sortCards(" in log, "the cards are not in order"
    # one column
    css = source("../css/app.css")
    row = re.search(r"\.ai-decision \{[^}]*\}", css)
    assert row, "the AI's decisions have no style"
    assert "grid-template-columns" not in row.group(0), "the decisions are still in columns"


def test_the_decision_text_says_ai_not_network():
    """「网络」在中文里常指互联网，而这个游戏恰恰是局域网联机的 —— 界面上说「AI」。

    「推演」也不能拿来指网络的评分：这个项目里「推演」= 搜索（残局精确解 +
    多世界推演），而那个「期望升级」永远是网络前向出来的。
    """
    why = source("why.js")
    for text in re.findall(r"T\('([^']+)'", why):
        assert "网络" not in text, f"the interface says 网络: {text}"
        assert "推演评分" not in text, f"the network's score is called a rollout: {text}"
    # the server's wording is the same
    py = source("../../explain.py")
    for text in re.findall(r'"([^"\n]*(?:选定|出牌|快招|首选)[^"\n]*)"', py):
        assert "网络" not in text, f"the server says 网络: {text}"
