"""玩牌界面：过按钮的叫法和位置，玩家头像的位置。

The action bar is drawn by `mountTable` (table.js), which needs a whole page around it, so
these checks look at the source: they keep the order of the buttons and the place of the
player's own chip.
"""
import os
import re

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")


def source(name: str) -> str:
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def body(src: str, start: str, end: str) -> str:
    """The part of the source between two markers."""
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


def test_the_pass_button_is_called_过_and_comes_after_the_play():
    src = source("table.js")
    bar = body(src, "function renderActions()", "// tools: a bar under the hand")
    hint = bar.find("T('提示')")
    play = bar.find("T('出牌')")
    skip = bar.find("T('过')")
    assert -1 not in (hint, play, skip), "the action bar is missing a button"
    assert hint < play < skip, "the buttons are in the wrong order: hint, play, skip"
    # and nothing on the page says 不出 any more
    for name in ("table.js", "history.js"):
        assert "T('不出')" not in source(name), f"{name} still shows 不出"


def test_the_server_says_过_for_a_pass():
    for path in ("../../server/room.py", "../../server/history.py"):
        with open(os.path.join(JS_DIR, path), encoding="utf-8") as f:
            src = f.read()
        assert '"不出"' not in src, f"{path} still describes a pass as 不出"


def test_the_own_chip_of_the_player_stands_in_front_of_the_buttons():
    src = source("table.js")
    # the chip (the avatar and the name) goes into a slot of its own
    assert "const meSlot = h('div', { class: 'me-slot' });" in src
    # while it is the player's turn, the seat is drawn into that slot (and the other way
    # round when the turn is over: the chip goes back to the table, the slot is emptied)
    seats = body(src, "function renderSeats()", "// landscape phones: the left / right plays")
    assert "if (r === 0) {" in seats, "the player's own seat is not handled on its own"
    assert "meSlot.replaceChildren(...kids)" in seats, "the chip does not move into the action bar"
    assert "el.replaceChildren(...kids); meSlot.replaceChildren();" in seats, \
        "the chip stays in the action bar when the turn is over"
    # and the slot stands in front of the buttons
    actions = body(src, "function renderActions()", "// tools: a bar under the hand")
    assert "[meSlot, ...playKids]" in actions, "the chip is not in front of the buttons"
    # the gap between them is the gap between the buttons
    css = source("../css/app.css")
    assert re.search(r"\.actionbar\s*\{[^}]*gap:\s*10px", css), "the buttons have no gap"
    assert re.search(r"\.me-slot\s*\{[^}]*display:\s*flex", css), "the chip has no place"
