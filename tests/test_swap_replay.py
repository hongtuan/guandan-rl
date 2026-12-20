"""换牌重玩：重新分配这一局的手牌，再按分配好的牌打一遍。

- 分配面板有四个入口（北 / 南 / 西 / 东），每个入口选「用哪家的牌」；
  选了一个位置用别人的牌，那个位置就跟它**对调**（联动），
  所以四个入口永远是一一对应的排列；
- 服务端按分配好的手牌把这一局重新摊开，**进贡/还贡按换过的牌重做一遍**
  （谁进贡、贡什么牌、抗不抗贡都跟着手牌变），出牌顺序按进贡的结果来；
- 桌上只有一位玩家分配手牌：别的**在线真人玩家**要点头同意，
  AI 玩家不用点头。

这些用例不需要 PyTorch：直接用规则引擎。
"""
import asyncio
import os
import shutil
import subprocess

import pytest

from guandan.server.room import Room


def make_room(seats=None, seed=7, length="full"):
    if seats is None:
        seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length=length, seed=seed)


def play_the_round(r, limit=500):
    """Play the round on the table until it is over (the first legal move every time)."""
    g = r.game
    for _ in range(limit):
        if g.phase >= 2:
            break
        p = g.current
        mv = g.legal_moves()[0]
        r._apply(p, (mv[0], mv[1], list(mv[2])))
    return g.phase >= 2


def a_round_with_a_tribute():
    """A room whose second round has a tribute (the first round of a game has none).

    The table has just dealt that round, so the snapshot of the round is taken."""
    r = make_room()
    assert play_the_round(r)              # the first round: no tribute
    r.game.next_round()                   # the second round: the tribute
    assert r.game.phase == 0, "this round should start with the tribute"
    r.snapshot_round()
    return r


def expected_hands(raw, perm, tribute):
    """The hands the table should have: the swapped deal with the tribute put on top."""
    out = [sorted(raw[perm[p]]) for p in range(4)]
    for (frm, to, card, is_return) in tribute:
        if is_return:
            continue
        out[frm].remove(card)
        out[to].append(card)
        out[frm].sort()
        out[to].sort()
    return out


class FakeWS:
    """A websocket that only remembers what was sent to it."""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)

    def types(self):
        return [m.get("type") for m in self.sent]


# ------------------------------------------------------------------ the engine
def test_the_hands_are_swapped_and_the_tribute_is_done_again():
    """换过的手牌摆回桌上，进贡按**新手牌**重做一遍。"""
    r = a_round_with_a_tribute()
    raw = r.round_start.dealt_before_tribute()
    perm = [3, 1, 0, 2]     # seat 0 takes seat 3's hand, seat 2 takes seat 0's hand

    asyncio.run(r.do_swap_replay(perm, False))

    assert r.game.phase == 0, "the round does not start at the tribute any more"
    want = expected_hands(raw, perm, list(r.game.tribute()))
    for p in range(4):
        assert sorted(r.game.hand(p)) == want[p], f"seat {p} does not have the swapped cards"


def test_the_tribute_follows_the_new_hands():
    """进贡的牌跟着新手牌变：原来贡出去的牌不一样了。"""
    r = a_round_with_a_tribute()
    before = list(r.game.tribute())
    assert before, "this round should have a tribute"

    asyncio.run(r.do_swap_replay([3, 1, 0, 2], False))
    after = list(r.game.tribute())
    assert after, "the new round has no tribute any more"
    assert [t[:2] for t in after] == [t[:2] for t in before], "who pays did not change"
    assert any(t[2] != b[2] for t, b in zip(after, before)), \
        "the card that is given did not follow the new hands"


def test_the_round_is_played_again_with_the_new_hands():
    """换完牌，这一局能从头打到尾。"""
    r = a_round_with_a_tribute()
    asyncio.run(r.do_swap_replay([2, 1, 0, 3], False))
    assert play_the_round(r), "the swapped round did not finish"
    assert r.game.phase >= 2


def test_the_score_of_the_round_counts_once():
    """换牌重玩还是一局：分数不能算两遍。"""
    r = a_round_with_a_tribute()
    base = list(r.round_base[2])
    asyncio.run(r.do_swap_replay([1, 0, 3, 2], False))
    assert list(r.score) == base, "the score changed before the round was played"
    assert list(r.totals) == list(r.round_base[0])
    assert list(r.points) == list(r.round_base[1])


def test_the_round_number_and_the_level_stay_the_same():
    """换的是手牌，不是这一局：级牌和局数都不变。"""
    r = a_round_with_a_tribute()
    no, level = r.game.round_no, r.game.level
    asyncio.run(r.do_swap_replay([3, 2, 1, 0], False))
    assert r.game.round_no == no
    assert r.game.level == level


def test_the_swap_of_a_round_without_a_tribute_keeps_the_leader():
    """没有进贡的局（一场的第一局）：先出牌的人还是原来那个人。"""
    r = make_room()
    # the first round of a match: the table has no previous round, so there is no tribute
    assert r.round_start.phase == 1, "the first round of a match has no tribute"
    leader = r.round_leader
    asyncio.run(r.do_swap_replay([1, 0, 3, 2], False))
    assert r.game.phase == 1, "a round without a tribute starts at the play"
    assert r.game.current == leader, "the leader changed"


def test_the_ai_thinks_again_after_the_swap():
    """换牌重玩：AI 重新想（录像里的决策不作数）。"""
    r = a_round_with_a_tribute()
    r.ai_log[0] = [{"i": 0}]
    asyncio.run(r.do_swap_replay([1, 0, 3, 2], False))
    assert r.ai_log == {}, "the decisions of the abandoned round are still there"


def test_the_swap_goes_through_the_loop_of_the_table():
    """整条路：分配 ⇒ 开始 ⇒ 牌桌的循环把这一局按新手牌重打一遍。"""
    r, ws1, ws2 = a_table_with_players()
    raw = r.round_start.dealt_before_tribute()
    perm = [1, 0, 3, 2]

    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": perm}))
    assert r.pending_replay is False, "the round started without the other player's agreement"
    asyncio.run(r.handle(1, ws2, {"action": "swap_reply", "ok": True}))
    assert r.pending_replay is True, "the table was not told to play the round again"

    # this is what the loop of the table does
    asyncio.run(r.do_replay(r.replay_ended))
    assert r.pending_replay is False
    want = expected_hands(raw, perm, list(r.game.tribute()))
    for p in range(4):
        assert sorted(r.game.hand(p)) == want[p], f"seat {p} does not have the swapped cards"


def test_the_round_that_just_ended_can_be_swapped_as_well():
    """打完的那一局也能换（结算弹窗里的那个键）。"""
    r = make_room()
    assert play_the_round(r)
    r.remember_ended_round()
    raw = r.ended_start.dealt_before_tribute()
    perm = [3, 2, 1, 0]

    asyncio.run(r.do_swap_replay(perm, True))
    want = expected_hands(raw, perm, list(r.game.tribute()))
    for p in range(4):
        assert sorted(r.game.hand(p)) == want[p], f"seat {p} does not have the swapped cards"


# ------------------------------------------------------------------ who allocates
def a_table_with_players():
    """A table with two human players (both connected) and two AI seats."""
    seats = [{"kind": "human", "name": "玩家一"}, {"kind": "human", "name": "玩家二"},
             {"kind": "ai", "name": "AI 北"}, {"kind": "ai", "name": "AI 西"}]
    r = make_room(seats)
    r.status = "playing"
    ws1, ws2 = FakeWS(), FakeWS()
    r.seats[0].connections.add(ws1)
    r.seats[1].connections.add(ws2)
    return r, ws1, ws2


def test_the_hands_are_sent_to_the_one_who_allocates():
    """分配的人拿到四家的手牌（面板要看到它们）。"""
    r, ws1, _ = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    kinds = [m.get("type") for m in ws1.sent]
    assert "swap_open" in kinds, "the hands never came"
    msg = [m for m in ws1.sent if m["type"] == "swap_open"][0]
    assert sorted(msg["hands"].keys()) == ["0", "1", "2", "3"]
    for p in range(4):
        assert len(msg["hands"][str(p)]) == 27, f"seat {p} does not have its 27 cards"


def test_nobody_is_asked_before_the_hands_are_allocated():
    """**分配的时候不问人** —— 问的是「真的换了手牌」那一步（换了才问）。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    assert "swap_ask" not in ws2.types(), "the other player was asked too early"
    assert "swap_ask" not in ws1.types()


def test_the_other_players_are_asked_when_the_hands_change():
    """换了手牌 ⇒ 在线的真人玩家要点头；AI 不用。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    assert "swap_ask" in ws2.types(), "the other player was not asked"
    assert "swap_ask" not in ws1.types(), "the one who allocates is asked too"
    assert r.swap_need == [1], "the AI seats have to agree as well"
    state = [m for m in ws1.sent if m["type"] == "swap_state"]
    assert state and state[-1]["ok"] is False, "the owner was not told to wait"


def test_a_player_who_left_is_not_asked():
    """人不在桌上就不用点头。"""
    r, ws1, _ = a_table_with_players()
    r.seats[1].connections.clear()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    assert r.swap_need == [], "a player who left still has to agree"


def test_the_swap_starts_only_when_everybody_agreed():
    """别人还没点头，就不能开始。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    assert r.pending_replay is False, "the round started without the other player's agreement"

    # the other player agrees: now it may start
    asyncio.run(r.handle(1, ws2, {"action": "swap_reply", "ok": True}))
    assert r.pending_replay is True, "the round did not start after the agreement"
    state = [m for m in ws1.sent if m["type"] == "swap_state"]
    assert state and state[-1]["ok"] is True, "the agreement did not come through"


def test_a_refusal_cancels_the_swap():
    """有人不同意 ⇒ 不换。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    asyncio.run(r.handle(1, ws2, {"action": "swap_reply", "ok": False}))
    assert r.pending_replay is False, "the round started although nobody agreed"
    assert r.swap_owner == -1, "the swap is still open"
    assert "swap_cancel" in ws1.types(), "the one who allocates was not told"


def test_the_ai_players_do_not_have_to_agree():
    """其余是 AI：不用点头，分完就能开始。"""
    seats = [{"kind": "human", "name": "玩家"}, {"kind": "ai", "name": "AI 东"},
             {"kind": "ai", "name": "AI 北"}, {"kind": "ai", "name": "AI 西"}]
    r = make_room(seats)
    r.status = "playing"
    ws = FakeWS()
    r.seats[0].connections.add(ws)
    asyncio.run(r.handle(0, ws, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    assert r.swap_need == [], "the AI players have to agree"
    assert r.pending_replay is True, "the round did not start"


def test_the_same_hands_are_the_plain_replay():
    """手牌**没动过** ⇒ 就是原来的「重玩这局」：房主的特权，不用问别人。"""
    r, ws1, ws2 = a_table_with_players()
    r.idents[ws1] = {"device": "d1", "admin": True, "user": None}
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [0, 1, 2, 3]}))
    assert r.pending_replay is True, "the round did not start"
    assert r.swap_need == [], "the other players were asked for a plain replay"
    assert "swap_ask" not in ws2.types()


def test_only_the_host_may_replay_the_same_hands():
    """原样重玩还是房主的特权（换了手牌则谁都能来）。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(1, ws2, {"action": "swap_replay", "perm": [0, 1, 2, 3]}))
    assert r.pending_replay is False, "a guest replayed the round"
    err = [m for m in ws2.sent if m["type"] == "error"]
    assert err, "the guest was not told why"


def test_only_one_player_allocates_at_a_time():
    """一位玩家在分配的时候，别人不能再开一个。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(1, ws2, {"action": "swap_open"}))
    err = [m for m in ws2.sent if m["type"] == "error"]
    assert err, "the second player was let in as well"


def test_only_the_one_who_allocates_may_start():
    """没在分配的人不能替别人开始。"""
    r, ws1, ws2 = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(1, ws2, {"action": "swap_replay", "perm": [1, 0, 2, 3]}))
    assert r.pending_replay is False


def test_the_hands_must_be_a_permutation():
    """分配必须是一家一手牌：不能有两家抢同一手。"""
    r, ws1, _ = a_table_with_players()
    asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    asyncio.run(r.handle(0, ws1, {"action": "swap_replay", "perm": [0, 0, 1, 2]}))
    assert r.pending_replay is False, "a broken assignment was accepted"
    err = [m for m in ws1.sent if m["type"] == "error"]
    assert err


def test_a_guest_may_not_use_the_swap():
    """没微信登录的受限游客：不能换牌重玩。"""
    r, ws1, _ = a_table_with_players()
    r.idents[ws1] = {"device": "d1", "public": True, "admin": False, "user": None}
    from guandan.server import perm
    old = perm.load().get("guest_restrict")
    perm.save({**perm.load(), "guest_restrict": True})
    try:
        asyncio.run(r.handle(0, ws1, {"action": "swap_open"}))
    finally:
        if old is None:
            perm.save({k: v for k, v in perm.load().items() if k != "guest_restrict"})
        else:
            perm.save({**perm.load(), "guest_restrict": old})
    err = [m for m in ws1.sent if m["type"] == "error"]
    assert err, "the guest was let in"


def test_a_recorded_round_can_be_swapped():
    """从记录摆回牌桌的那一局也能换：记录里有上一局的名次 ⇒ 进贡能重做一遍。"""
    from guandan.server import history
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room([{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}])
    table.status = "playing"
    table.load_record(rec, replay=True)
    assert table.can_swap() is True, "a recorded round may not be swapped"


def test_a_recorded_round_gets_its_tribute_again_with_the_new_hands():
    """记录里的那一局换了手牌 ⇒ **进贡按新手牌重做一遍**（谁贡什么牌都跟着变）。"""
    from guandan.server import history
    seats = [{"kind": "human"}, {"kind": "ai"}, {"kind": "ai"}, {"kind": "ai"}]
    r = make_room(seats, seed=4)
    assert play_the_round(r)             # the first round: no tribute
    r.game.next_round()                  # the second round: the tribute
    assert play_the_round(r)             # played through (the returns included)
    rec = history.build_record(r)
    assert rec["tribute"], "this round should have a tribute"

    table = make_room(seats, seed=3)
    table.status = "playing"
    table.load_record(rec, replay=True)
    raw = table.round_start.dealt_before_tribute()
    before = list(table.round_start.tribute())

    perm = [1, 0, 2, 3]
    asyncio.run(table.do_swap_replay(perm, False))
    after = list(table.game.tribute())
    assert after, "the swapped round has no tribute any more"
    assert [t[:2] for t in after] == [t[:2] for t in before], "who pays did not change"
    assert any(t[2] != b[2] for t, b in zip(after, before)), \
        "the card that is given did not follow the new hands"
    want = expected_hands(raw, perm, after)
    for p in range(4):
        assert sorted(table.game.hand(p)) == want[p], f"seat {p} does not have the swapped cards"


def test_a_table_that_is_being_played_may_be_swapped():
    """自己打的这一局能换。"""
    r, _, _ = a_table_with_players()
    assert r.can_swap() is True


# ------------------------------------------------------------------ the frontend
JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark_node = pytest.mark.skipif(not node, reason="node is not installed")


def js(name):
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def test_the_button_stands_in_the_middle_of_the_panel():
    """中间那个格子里只留一个「开始」，宽度就够文字（不拉满）。"""
    src = js("swap.js")
    assert "grid.appendChild(h('div', { class: 'swap-actions' }, status, btn))" in src, \
        "the button is not in the middle of the cross"
    assert "T('取消')" not in src, "the cancel button is still there"
    css = js("../css/app.css")
    assert ".swap-actions { grid-area: 2 / 2 / 3 / 3;" in css, \
        "the button is not in the middle cell of the grid"
    assert ".swap-actions .btn { width: auto; }" in css, "the button is stretched"


def test_the_panel_is_closed_with_the_button_in_the_corner():
    """右上角有个 ✕：不用在面板里找「取消」。"""
    src = js("swap.js")
    assert "class: 'modal-x'" in src, "there is no close button in the corner"
    assert "closeBtn.onclick = () => close();" in src, "the close button does nothing"


def test_the_panel_has_four_entries_in_the_shape_of_the_table():
    """四个入口按牌桌的样子摆成十字：北在上、南在下、西在左、东在右。"""
    src = js("swap.js")
    assert "const DIR = ['南', '东', '北', '西'];" in src, "the seats have no direction"
    for area in ("n", "s", "w", "e"):
        assert f"area: '{area}'" in src, f"the {area} entry is missing"
    # north on top, south at the bottom, west on the left, east on the right
    css = js("../css/app.css")
    assert ".swap-slot.n { grid-area: 1 / 2 / 2 / 3; }" in css
    assert ".swap-slot.s { grid-area: 3 / 2 / 4 / 3; }" in css
    assert ".swap-slot.w { grid-area: 2 / 1 / 3 / 2; }" in css
    assert ".swap-slot.e { grid-area: 2 / 3 / 3 / 4; }" in css


def test_the_two_players_swap_their_hands_with_each_other():
    """南家选了北家的牌 ⇒ 北家自动改用南家的牌（联动）。"""
    src = js("swap.js")
    # the seat that has the hand is found and given the one that gave it up
    assert "const q = sel.indexOf(v);" in src, "the other seat is not looked for"
    assert "if (q >= 0 && q !== p) sel[q] = old;" in src, "the hands are not swapped"
    assert "sel[p] = v;" in src


def test_every_replay_entry_goes_through_the_allocation_panel():
    """**所有重玩入口**都是先分配手牌、再重打。

    · 顶栏的「重玩这局」；
    · 结算弹窗里的「重玩这局」；
    · 牌局记录列表里的「重玩」（在首页上就分配）。
    """
    src = js("table.js")
    assert "onclick: () => openReplay(false)" in src, "the top bar does not open the panel"
    assert "onclick: () => openReplay(true)" in src, "the result dialog does not open the panel"
    assert "action: 'swap_open'" in src, "the panel is never opened"
    assert "action: 'swap_replay'" in src, "the replay is never started"
    # the panel is the first step: the button asks for the hands, not for the replay
    assert "send({ action: 'replay'" not in src, "the replay still starts without the panel"
    main = js("main.js")
    assert "openSwap(" in main, "the record list does not open the panel"
    assert "replay: true" in main and "perm:" in main, "the record list does not carry the assignment"
    panel = js("swap.js")
    assert "action: 'swap_reply'" in panel, "the other players cannot answer"


def test_the_server_answers_the_swap():
    """服务端那边：分配、点头、开始，都认。"""
    room = js("../../server/room.py")
    assert 'act == "swap_open"' in room
    assert 'act == "swap_reply"' in room
    assert 'act == "swap_replay"' in room
    assert 'act == "swap_cancel"' in room
    assert "replay_swapped" in room, "the hands are not swapped on the server"


def test_the_swapped_hand_is_a_new_hand_for_the_table():
    """换牌重玩：手牌整个换了 ⇒ 选中的牌、理的牌都作废（当新的一局）。"""
    src = js("table.js")
    assert "ev.redeal || ev.swap" in src, "the swapped hand is not treated as a new round"


def test_the_dialogs_go_away_when_the_swap_is_called_off():
    """换牌取消了：分配的面板和问别人同不同意的那一框都关掉。"""
    src = js("table.js")
    assert "if (S.swap) { S.swap.cancel(); S.swap = null; }" in src, "the panel stays open"
    assert "if (S.swapAsk) { S.swapAsk.close(); S.swapAsk = null; }" in src, \
        "the dialog of the other players stays open"


def test_the_help_window_says_which_button_does_what():
    """❓ 那个窗口（规则与操作）里写着顶栏每个键是干什么的 —— 重玩之前要分配手牌
    这件事也在里面，免得谁也不知道那一步。"""
    src = js("table.js")
    assert "T('🔄 重玩这局')" in src, "the help window does not mention the replay"
    assert "先分配手牌" in src, "the help window does not say that the hands are allocated first"
    assert "T('牌桌上的操作（顶栏那一排，从左到右）：')" in src, "the help window has no 操作 section"


# ------------------------------------------------------------------ the panel really drawn
# a DOM stub with enough for the panel (util.js's h(), cards.js's cardEl, i18n.js)
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; this.dataset = {};
                      this.classList = {
                        add: (c) => { if (!this.className.split(' ').includes(c)) this.className = (this.className + ' ' + c).trim(); },
                        remove: (c) => { this.className = this.className.split(' ').filter((x) => x !== c).join(' '); },
                        contains: (c) => this.className.split(' ').includes(c),
                        toggle: (c, on) => { if (on) this.classList.add(c); else this.classList.remove(c); },
                      };
                      this.listeners = {}; }
  get value() { return this.attrs.value === undefined ? '' : this.attrs.value; }
  get childNodes() { return this.children; }
  set value(v) { this.attrs.value = v; }
  get title() { return this.attrs.title || ''; }
  set title(v) { this.attrs.title = v; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); this.children.push(c); return c; }
  append(...nodes) { for (const n of nodes) if (n) this.appendChild(n); }
  replaceChildren(...nodes) { this.children = nodes.filter(Boolean); }
  remove() {}
  focus() {}
  setSelectionRange() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  animate() { return { finished: Promise.resolve(), cancel() {}, play() {}, onfinish: null }; }
  querySelectorAll(sel) {
    const want = String(sel).replace(/^[.]/, '');
    const out = [];
    const walk = (n) => {
      if (String(n.className || '').split(' ').includes(want)) out.push(n);
      for (const c of n.children || []) walk(c);
    };
    walk(this); return out;
  }
  querySelector(sel) {
    const want = String(sel).replace(/^[.]/, '');
    let found = null;
    const walk = (n) => { if (found) return;
      if (String(n.className || '').split(' ').includes(want)) { found = n; return; }
      for (const c of n.children || []) walk(c); };
    for (const c of this.children || []) walk(c);
    return found;
  }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  removeEventListener() {}
  set innerHTML(v) { this.html = v; }
  get textContent() {
    if (this.children.length) return this.children.map((c) => c.textContent || '').join('');
    return this.text;
  }
  set textContent(v) { this.text = String(v); }
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  body: new N('body'),
  documentElement: new N('html'),
  addEventListener: () => {},
  removeEventListener: () => {},
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }),
                      innerWidth: 1200, innerHeight: 900, devicePixelRatio: 1,
                      addEventListener: () => {}, removeEventListener: () => {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', vibrate: () => {} },
                                                configurable: true, writable: true });
globalThis.screen = { width: 1200, height: 900 };
globalThis.location = { protocol: 'http:', host: 'localhost', origin: 'http://localhost', hash: '' };
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ can_manage: true }) });
globalThis.requestAnimationFrame = (fn) => setTimeout(() => fn(Date.now()), 16);
globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
"""

CHECK_SWAP = """
const { openSwap } = await import(process.argv[2]);

const hands = {};
for (let p = 0; p < 4; p++) {
  hands[String(p)] = [];
  for (let i = 0; i < 27; i++) hands[String(p)].push(p * 27 + i);
}
const sent = [];
openSwap({ hands, level: 0, need: [], onConfirm: (perm) => sent.push(perm) });

// the four entries, in the order they stand in the panel: north, west, east, south
const sels = [];
const walk = (n) => { if (n.tagName === 'SELECT') sels.push(n); for (const c of n.children || []) walk(c); };
walk(document.body);
if (sels.length !== 4) { console.log('BAD ' + sels.length + ' entries'); process.exit(1); }
// the panel shows the direction of every entry
const dirs = [];
const walkDirs = (n) => { if (n.className && String(n.className).includes('swap-dir')) dirs.push(n.textContent);
                          for (const c of n.children || []) walkDirs(c); };
walkDirs(document.body);
if (dirs.join(',') !== '北,西,东,南') { console.log('BAD dirs ' + dirs.join(',')); process.exit(1); }

// everybody has their own hand to begin with
const values = sels.map((s) => s.value);
if (values.join(',') !== '2,3,1,0') { console.log('BAD start ' + values.join(',')); process.exit(1); }

// 南 (the fourth entry) takes 北's hand (the first entry)
sels[3].value = '2';
sels[3].listeners.change.forEach((f) => f());
const after = sels.map((s) => s.value);
if (after.join(',') !== '0,3,1,2') { console.log('BAD swap ' + after.join(',')); process.exit(1); }

// and the other way round: 北 takes 南's hand again
sels[0].value = '3';
sels[0].listeners.change.forEach((f) => f());
const back = sels.map((s) => s.value);
if (back.join(',') !== '3,0,1,2') { console.log('BAD swap2 ' + back.join(',')); process.exit(1); }

// the button stands in the middle of the cross
const grids = [];
const walkGrids = (n) => {
  if (n.className && String(n.className).split(' ').includes('swap-grid')) grids.push(n);
  for (const c of n.children || []) walkGrids(c);
};
walkGrids(document.body);
const cells = (grids[0].children || []).map((c) => {
  const names = [];
  const wb = (n) => { if (n.tagName === 'BUTTON') names.push(n.textContent); for (const x of n.children || []) wb(x); };
  wb(c);
  return { cls: String(c.className), names };
});
const mid = cells.find((c) => c.cls.includes('swap-actions'));
if (!mid) { console.log('BAD the button is not in the middle'); process.exit(1); }
if (mid.names.join(',') !== '开始') { console.log('BAD the middle has ' + mid.names.join(',')); process.exit(1); }
// the ✕ in the corner of the window closes the panel
const xs = [];
const walkX = (n) => { if (n.className && String(n.className).split(' ').includes('modal-x')) xs.push(n);
                       for (const c of n.children || []) walkX(c); };
walkX(document.body);
if (!xs.length) { console.log('BAD no close button in the corner'); process.exit(1); }
if (!xs[0].onclick) { console.log('BAD the close button does nothing'); process.exit(1); }
xs[0].onclick();
// closing gives nothing back (the server is told to let go) — it does not start the replay
if (sent.length !== 1 || sent[0] !== null) {
  console.log('BAD closing the panel started the replay'); process.exit(1);
}

// the confirm button sends the assignment
const btns = [];
const walkBtns = (n) => { if (n.tagName === 'BUTTON') btns.push(n); for (const c of n.children || []) walkBtns(c); };
walkBtns(document.body);
const go = btns.find((b) => b.textContent === '开始');
if (!go) { console.log('BAD no button'); process.exit(1); }
go.listeners.click.forEach((f) => f());
const last = sent[sent.length - 1];
if (!last) { console.log('BAD not sent'); process.exit(1); }
// the assignment is by seat (南=0, 东=1, 北=2, 西=3): seat 0 has seat 2's hand,
// seat 1 its own, seat 2 has seat 3's hand, seat 3 has seat 0's hand
if (last.join(',') !== '2,1,3,0') { console.log('BAD perm ' + last.join(',')); process.exit(1); }
console.log('OK');
"""


def test_the_panel_really_swaps_the_hands(tmp_path):
    """面板真的跑一遍：南家选北家的牌 ⇒ 北家自动用南家的牌（联动）。"""
    import shutil as _sh
    for name in ("swap.js", "cards.js", "util.js", "i18n.js", "lang_main.js", "lang_table.js",
                 "lang_train.js", "why.js"):
        src = js(name)
        for other in ("cards", "util", "i18n", "lang_main", "lang_table", "lang_train", "why"):
            src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
        (tmp_path / (name[:-3] + ".mjs")).write_text(src)
    (tmp_path / "stub.mjs").write_text(STUB)
    (tmp_path / "check.mjs").write_text(CHECK_SWAP)
    res = subprocess.run([node, str(tmp_path / "check.mjs"), str(tmp_path / "swap.mjs")],
                         capture_output=True, text=True, timeout=90,
                         env={**os.environ, "NODE_OPTIONS": "--import " + str(tmp_path / "stub.mjs")})
    assert res.returncode == 0, res.stdout + res.stderr
    assert "OK" in res.stdout, res.stdout + res.stderr


# the table really drawn: the swap button in the top bar, the panel, and the other
# players being asked
CHECK_TABLE = """
const { mountTable } = await import(process.argv[2]);

const sent = [];
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.readyState = 1; globalThis.__ws = this; }
  send(d) { sent.push(JSON.parse(d)); }
  close() { this.readyState = 3; }
};

const app = document.createElement('div');
mountTable(app, 'testroom', true);
await new Promise((r) => setTimeout(r, 50));

function state(over) {
  return Object.assign({
    type: 'state', seq: 1, room: 'testroom', mode: 'real', length: 'quick',
    points: [0, 0], think: 'fast', scoring: 'none', totals: [0, 0], status: 'playing',
    you: 0, phase: 1, current: 0, level: 0, wild: 0, team_level: [0, 0], banker: 0,
    round_no: 1, match_no: 1, score: [0, 0], a_fail: [0, 0], is_leading: true,
    counts: [27, 27, 27, 27], finished: [],
    seats: [{ name: '玩家', kind: 'human', connected: true, taken: true, ready: true },
            { name: 'AI 东', kind: 'ai', connected: true, taken: true, ready: true },
            { name: 'AI 北', kind: 'ai', connected: true, taken: true, ready: true },
            { name: 'AI 西', kind: 'ai', connected: true, taken: true, ready: true }],
    paused: false, pause_by: null, trick: {}, tribute: [], pending_returns: [],
    anti_tribute: false, tribute_leader: 0, tribute_jokers: [], deadline: null,
    server_time: Date.now(), timeout: 0, unlimited: true, warn_at: 5,
    event: { type: 'deal' }, hands: {}, revealed: false, hint_available: false,
    tape: false, tape_paused: false, tape_ai: [], last_move: null, limited: false,
    played: [[], [], [], []], leads: [0, 0, 0, 0], kind_counts: [[], [], [], []],
    bombs: [], multiplier: 1, can_swap: true,
  }, over || {});
}
function feed(s) { globalThis.__ws.onmessage({ data: JSON.stringify(s) }); }

function byClass(cls) {
  let found = null;
  const walk = (n) => {
    if (found) return;
    if (String(n.className || '').split(' ').includes(cls)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(app);
  return found;
}
function buttonsIn(el) {
  const out = [];
  const walk = (n) => { if (n.tagName === 'BUTTON') out.push(n); for (const c of n.children || []) walk(c); };
  if (el) walk(el);
  return out;
}
function titleOf(el) { return el.attrs && el.attrs.title ? el.attrs.title : ''; }

// ---- the top bar has the replay button, and it opens the allocation panel
feed(state());
const topbar = byClass('topbar');
const againBtn = buttonsIn(topbar).find((b) => titleOf(b) === '重玩这局');
if (!againBtn) { console.log('BAD no replay button'); process.exit(1); }
if (againBtn.style.display === 'none') { console.log('BAD the replay button is hidden'); process.exit(1); }

// pressing it asks the server for the hands (the panel opens with them)
againBtn.listeners.click.forEach((f) => f());
if (!sent.some((m) => m.action === 'swap_open')) { console.log('BAD not asked'); process.exit(1); }

// ---- the panel opens with the four entries
const hands = {};
for (let p = 0; p < 4; p++) { hands[String(p)] = []; for (let i = 0; i < 27; i++) hands[String(p)].push(p * 27 + i); }
feed({ type: 'swap_open', hands, level: 0, seat: 0, ended: false, need: [] });
const sels = [];
const walkSels = (n) => { if (n.tagName === 'SELECT') sels.push(n); for (const c of n.children || []) walkSels(c); };
walkSels(document.body);
if (sels.length !== 4) { console.log('BAD the panel has ' + sels.length + ' entries'); process.exit(1); }

// the other players are asked: a dialog with 同意 / 不同意
feed({ type: 'swap_ask', owner: '玩家二', owner_seat: 1 });
const texts = [];
const walkTexts = (n) => { const t = n.textContent; if (t) texts.push(t); for (const c of n.children || []) walkTexts(c); };
walkTexts(document.body);
if (!texts.some((t) => t.includes('同意'))) { console.log('BAD nobody was asked'); process.exit(1); }
console.log('OK');
process.exit(0);
"""


def test_the_table_opens_the_panel_and_asks_the_others(tmp_path):
    """牌桌真的画一遍：顶栏有换牌重玩的键，面板有四个入口，别人被问到。"""
    for name in ("cards", "tribute", "history", "sound", "util", "reveal", "comment", "why",
                 "swap", "i18n", "lang_main", "lang_table", "lang_train", "replay"):
        src = js(name + ".js")
        for other in ("cards", "tribute", "history", "sound", "util", "reveal", "comment", "why",
                      "swap", "i18n", "lang_main", "lang_table", "lang_train", "replay"):
            src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
        (tmp_path / (name + ".mjs")).write_text(src)
    src = js("table.js")
    for other in ("cards", "tribute", "history", "sound", "util", "reveal", "comment", "why",
                  "swap", "i18n", "lang_main", "lang_table", "lang_train", "replay"):
        src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
    (tmp_path / "table.mjs").write_text(src)
    (tmp_path / "stub.mjs").write_text(STUB)
    (tmp_path / "check.mjs").write_text(CHECK_TABLE)
    res = subprocess.run([node, str(tmp_path / "check.mjs"), str(tmp_path / "table.mjs")],
                         capture_output=True, text=True, timeout=90,
                         env={**os.environ, "NODE_OPTIONS": "--import " + str(tmp_path / "stub.mjs")})
    assert res.returncode == 0, res.stdout + res.stderr
    assert "OK" in res.stdout, res.stdout + res.stderr
