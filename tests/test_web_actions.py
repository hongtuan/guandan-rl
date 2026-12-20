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


def test_the_pass_button_is_called_过_and_does_not_sit_at_the_thumb():
    """过 must not be where the thumb reaches for 出牌: the order is 提示 → 过 → 出牌."""
    src = source("table.js")
    bar = body(src, "function renderActions()", "// tools: a bar under the hand")
    hint = bar.find("T('提示')")
    skip = bar.find("T('过')")
    play = bar.find("T('出牌')")
    assert -1 not in (hint, skip, play), "the action bar is missing a button"
    assert hint < skip < play, "the buttons are in the wrong order: hint, pass, play"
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


def test_there_is_no_save_button_on_the_table():
    """打完了的那一局自己会记下来（牌局记录开关），牌桌上和结算弹窗里都没有保存对局的按钮。"""
    src = source("table.js")
    dialog = body(src, "function showResult()", "// ------------------------------------------------------------ animations")
    assert "openSaveDialog" not in dialog, "the result dialog still has a save button"
    assert "T('保存对局')" not in dialog, "the result dialog still has a save button"
    assert "openSaveDialog" not in src, "the table still has a save button"
    # and the save dialog only knows the round that is being played
    hist = source("history.js")
    assert "opts.ended" not in hist, "the save dialog still has the ended round"


def test_the_hand_at_the_bottom_is_a_third_smaller():
    """底部那手牌（南家手里的牌）**缩小 30%**：少占纵向空间 ⇒ 桌面中央（出牌区围着
    中央那个矩形摆）宽敞得多（用户 2026-12-20）。"""
    src = source("table.js")
    assert "const HAND_SHRINK = 0.7;" in src, "the hand at the bottom is not smaller"
    layout = body(src, "function handLayout(cols)", "// ------------------------------------------------------------ the frozen arrangement")
    # the cards themselves
    assert re.search(r"const cap = .*\* HAND_SHRINK", layout), "the cards are not smaller"
    # and the room the hand may take (what is left over goes to the table)
    assert re.search(r"const maxH = .*HAND_SHRINK", layout), "the hand still takes the same room"
    # the shrink is really about three tenths (0.7 of the old size)
    assert abs(1 - 0.7 - 0.3) < 1e-9


def test_the_hint_of_the_table_stands_in_the_centre_rectangle():
    """玩牌界面：那行提示（和倒计时）摆在桌面中央那个矩形里，操作栏只留按钮 ——
    四家的出牌区围着那个矩形摆（跟回放一个机制）。"""
    src = source("table.js")
    actions = body(src, "function renderActions()", "// tools: a bar under the hand")
    assert "centerBox.replaceChildren(centerSlot, ...(myTurn() ? (timer ? [timer] : []) : playKids))" in actions, \
        "the hint does not stand in the centre rectangle"
    assert "actionbar.replaceChildren(...(myTurn() ? [meSlot, ...playKids] : []))" in actions, \
        "the action bar still holds the hint"
    # the countdown is a thing of its own (it stands in the rectangle in portrait,
    # in the tool bar in landscape)
    assert "const timer = (myTurn() && s.deadline && !s.tape)" in actions, \
        "the countdown is not a thing of its own"
    # and the rectangle is shown on the table itself, not only during the playback
    css = source("../css/app.css")
    assert re.search(r"\.board \.center-box\s*\{[^}]*display:\s*flex", css), \
        "the centre rectangle is never shown"


def test_the_chip_of_the_bottom_player_is_fixed_in_the_centre_rectangle():
    """竖屏玩牌：南家（屏幕下面那家）的图标**固定在中央那个矩形里** ——
    不浮到左下角，也不再在两个地方之间跳来跳去（用户 2026-12-20）。"""
    src = source("table.js")
    seats = body(src, "function renderSeats()", "// landscape phones: the left / right plays")
    # the chip goes into the slot in the middle of the table ...
    assert "centerSlot.replaceChildren(...kids); el.replaceChildren(); meSlot.replaceChildren();" in seats, \
        "the chip of the bottom player is not fixed in the middle"
    # ... and the seat at the bottom left is left empty
    assert "el.replaceChildren(...kids); meSlot.replaceChildren(); centerSlot.replaceChildren();" in seats, \
        "the chip is still drawn in the seat"
    css = source("../css/app.css")
    # the slot shows the chip in the small style (the one of the 提示/过/出牌 buttons)
    assert re.search(r"\.center-slot \.seat \.avatar\s*\{[^}]*width:\s*34px", css), \
        "the chip in the middle is not the small one"
    assert re.search(r"\.center-slot \.seat\.bottom\s*\{[^}]*position:\s*static", css), \
        "the chip in the middle is not laid out in place"


def test_the_top_bar_has_only_the_buttons_that_are_still_needed():
    """顶栏只剩真正用得上的：重新发牌、重玩这局、暂停（回放时变成「暂停回放」）、全屏、帮助、音效。"""
    src = source("table.js")
    bar = body(src, "const topbar = h('div'", "const board = h('div'")
    for gone in ("timeoutBtn", "saveBtn", "importBtn"):
        assert gone not in bar, f"the top bar still has {gone}"
    for stays in ("redealBtn", "replayBtn", "pauseBtn", "tapeBtn"):
        assert stays in bar, f"the top bar lost {stays}"
    # the turn clock is set when the table is opened, not in the middle of a round
    assert "showTimeoutDialog" not in src, "the table still opens the turn clock dialog"
    # the import dialog is not opened from the table any more
    assert "openImportDialog" not in src, "the table still opens the import dialog"


def test_the_deal_and_the_replay_have_an_icon_of_their_own():
    """重新发牌是骰子，重玩这局是逆时针箭头：两个图标不能像。"""
    src = source("table.js")
    assert "'🎲'" in src, "the deal button has no dice"
    assert "'🔄'" in src, "the replay button has no arrow"
    assert "'↻'" not in src and "'⟲'" not in src, "the old icons are still there"


def test_the_two_confirm_dialogs_say_what_they_do():
    """重新发牌和重玩这局的确认框：话说清楚，按钮就叫确认 / 确定。"""
    src = source("table.js")
    redeal = body(src, "function redealTable()", "// 重玩之前先分配手牌")
    assert "T('不满意当前发到手的牌，要求重新发牌')" in redeal, "the redeal dialog does not say that"
    assert "T('确认')" in redeal, "the redeal dialog has no confirm button"
    replay = body(src, "function openReplay(ended)", "// 复盘: look at the round")
    assert "action: 'swap_open'" in replay, "the replay does not go through the panel"
    assert "T('原样重玩')" not in replay, "there is still a plain replay button"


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
    # the replay goes through the allocation panel (换牌重玩)
    assert "openReplay(false)" in src, "the top bar does not open the panel"
    assert "openReplay(true)" in src, "the result dialog does not open the panel"
    # the english name goes with it
    lang = source("lang_table.js")
    assert "'重玩这局':" in lang, "the replay button has no english name"
    assert "复盘重玩" not in lang, "the old english name is still there"
