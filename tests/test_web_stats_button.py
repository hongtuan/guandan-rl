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
    assert "S.stats && you() >= 0" in src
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
