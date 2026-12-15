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


def test_the_result_dialog_has_no_save_button():
    """打完了的那一局自己会记下来（牌局记录开关），结算弹窗里只剩下一局 / 复盘 / 重玩这局 / 离开。"""
    src = source("table.js")
    dialog = body(src, "function showResult()", "// ------------------------------------------------------------ animations")
    assert "openSaveDialog" not in dialog, "the result dialog still has a save button"
    assert "T('保存对局')" not in dialog, "the result dialog still has a save button"
    # the 💾 button on the table itself is still there
    assert "openSaveDialog(roomId, seat.token)" in src, "the save button on the table is gone"
    # and the save dialog only knows the round that is being played
    hist = source("history.js")
    assert "opts.ended" not in hist, "the save dialog still has the ended round"


def test_the_result_dialog_has_no_end_table_button():
    """结束牌桌只在「离开牌桌」的弹窗里，结算弹窗里没有。"""
    src = source("table.js")
    dialog = body(src, "function showResult()", "// ------------------------------------------------------------ animations")
    assert "T('结束牌桌')" not in dialog, "the result dialog still has an end-table button"
    # ... and it is still there in the leave dialog
    leave = body(src, "function leave()", "// the host, or the device that opened this table")
    assert "T('结束牌桌')" in leave, "the leave dialog has no end-table button any more"


def test_the_replay_button_is_called_重玩这局():
    """「复盘重玩」改叫「重玩这局」：按钮、确认框和提示语都是这一个名字。"""
    src = source("table.js")
    assert "复盘重玩" not in src, "the old name is still on the page"
    assert "T('重玩这局')" in src, "the replay button has no name"
    assert "T('重玩这局？')" in src, "the confirm dialog has no name"
    # the english name goes with it
    lang = source("lang_table.js")
    assert "'重玩这局':" in lang, "the replay button has no english name"
    assert "复盘重玩" not in lang, "the old english name is still there"
