"""录像回放（把记录摆回牌桌放一遍）：能暂停，也能看 AI 当时为什么那么出。

- 暂停是回放专用的（`tape_pause`），和「暂停牌桌」不是一回事：它只停回放，
  而且把手与手之间的计时**冻住**（继续之后接着走完剩下的一半）。
- 决策记录：回放时桌上的人不参与思考，所以点 AI 头像旁的按钮，看的是
  **录像里** AI 当时的决策（只给已经放出来的那几手）。

这些用例不需要 PyTorch：直接用规则引擎。
"""
import asyncio
import json
import os
import re
import shutil
import subprocess
import time

import pytest

from guandan.server import history
from guandan.server.room import Room


@pytest.fixture(autouse=True)
def rec_dir(tmp_path, monkeypatch):
    """The records go into a temporary folder (not the real playHistory)."""
    d = tmp_path / "playHistory"
    monkeypatch.setenv("GUANDAN_PLAY_HISTORY_DIR", str(d))
    return d


def make_room(length="full"):
    seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length=length, seed=7)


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


class FakeWS:
    """A websocket that only remembers what was sent to it."""

    def __init__(self):
        self.sent = []

    async def send_json(self, msg):
        self.sent.append(msg)


# ------------------------------------------------------------------ pausing the playback
def test_the_playback_can_be_paused_and_continued():
    """The button in the top bar pauses the recording and continues it."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)
    assert table.tape is not None

    ws = FakeWS()
    asyncio.run(table.handle(-1, ws, {"action": "tape_pause", "on": True}))
    assert table.tape_paused is True
    assert table.view(-1)["tape_paused"] is True

    asyncio.run(table.handle(-1, ws, {"action": "tape_pause", "on": False}))
    assert table.tape_paused is False


def test_pausing_the_table_is_not_pausing_the_playback():
    """The two pauses are separate: pausing the table does not freeze the recording's
    timer, and pausing the recording does not pause the table."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)

    ws = FakeWS()
    asyncio.run(table.handle(0, ws, {"action": "tape_pause", "on": True}))
    assert table.tape_paused is True
    assert table.manual_pause is None          # the table itself keeps running


def test_the_timer_freezes_while_the_playback_is_paused():
    """Paused: the wait between two moves does not run out.

    After continuing, the rest of the wait is still there (it does not start over)."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)

    async def run():
        table.tape_paused = True
        t0 = time.time()
        task = asyncio.ensure_future(table.wait_tape())
        await asyncio.sleep(0.5)
        assert not task.done(), "the wait went on while the playback was paused"
        table.tape_paused = False
        await task
        return time.time() - t0

    # 3 s of waiting, 0.5 s of it spent paused => a bit more than 3 s, not 3.5
    spent = asyncio.run(run())
    assert 3.0 <= spent < 4.5, spent


def test_pausing_the_playback_does_nothing_without_a_recording():
    """No recording on the table: the button does nothing."""
    table = make_room()
    ws = FakeWS()
    asyncio.run(table.handle(-1, ws, {"action": "tape_pause", "on": True}))
    assert table.tape_paused is False


def test_the_playback_runs_when_only_a_watcher_is_there():
    """回放时只要有人看着就放（旁观也算，不用真的坐在桌上）。

    桌上有人类座位、但那个人不在（手机锁屏了），看的人只是旁观 —— 回放照样放。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = Room("real", [{"kind": "human"}] + [{"kind": "ai"} for _ in range(3)],
                 hint_model=None, length="quick", seed=7)
    table.load_record(rec)
    assert table.can_run() is False, "nobody is there: the table waits"
    table.spectators.add(object())      # somebody is watching
    assert table.can_run() is True, "the playback does not run for a watcher"


# ------------------------------------------------------------------ the AI decisions
def test_the_recording_brings_the_ai_decisions_with_it():
    """The decisions of the recording are on the table, sorted by the move they belong to."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["ai_log"] = [
        {"i": 2, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [0]}, "why": {}},
        {"i": 0, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [1]}, "why": {}},
    ]
    table = make_room()
    table.load_record(rec)
    assert list(table.ai_log.keys()) == [1]
    assert [e["i"] for e in table.ai_log[1]] == [0, 2]      # sorted by the move
    assert table.tape_ai_seats() == [1]


def test_the_decisions_of_the_recording_are_given_to_the_viewer():
    """The button next to the avatar sends the decisions of the recording."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["ai_log"] = [
        {"i": 0, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [1]}, "why": {}},
        {"i": 1, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [2]}, "why": {}},
    ]
    rec["seats"] = [{"seat": i, "name": n} for i, n in enumerate(["甲", "乙", "丙", "丁"])]
    table = make_room()
    table.load_record(rec)
    ws = FakeWS()
    asyncio.run(table.handle(-1, ws, {"action": "ai_log", "seat": 1}))
    out = [m for m in ws.sent if m.get("type") == "ai_log"]
    assert len(out) == 1
    # the decisions of the recording are there, even before the playback played a move
    assert [e["i"] for e in out[0]["log"]] == [0, 1]
    assert out[0]["name"] == "乙"          # the name of the recording, not of the table


def test_the_whole_recorded_history_is_shown_during_the_playback():
    """回放时给的是**整份**决策记录（录像里全有）。

    用户要的是「各玩家的出牌决策历史」—— 只给已经放出来的那几手，回放刚起步时
    窗口是空的，看着就像功能没做。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["ai_log"] = [
        {"i": 0, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [1]}, "why": {}},
        {"i": 1, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [2]}, "why": {}},
        {"i": 2, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [3]}, "why": {}},
    ]
    table = make_room()
    table.load_record(rec)
    ws = FakeWS()

    def ask():
        asyncio.run(table.handle(-1, ws, {"action": "ai_log", "seat": 1}))
        out = [m for m in ws.sent if m.get("type") == "ai_log"][-1]
        return [e["i"] for e in out["log"]]

    assert ask() == [0, 1, 2], "the decisions of the recording are not shown"
    table.tape_shown = 1        # the playback has played one move
    assert ask() == [0, 1, 2], "the decisions must not depend on how far the playback got"
    # and how far the playback got is told to the frontend
    table.tape_shown = 3
    asyncio.run(table.handle(-1, ws, {"action": "ai_log", "seat": 1}))
    out = [m for m in ws.sent if m.get("type") == "ai_log"][-1]
    assert out["shown"] == 3, out


def test_the_decisions_of_the_new_table_do_not_mix_into_the_recording():
    """新桌子的 AI 在装载之前已经想过一手 —— 那是这张桌的，不是录像里的。

    重放的时候要把录像里的决策重新装一遍（不然会看出错的手）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["ai_log"] = [{"i": 0, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [1]}, "why": {}}]
    table = make_room()
    table.load_record(rec)
    # the AI of the new table thinks once before the recording is put on the table
    table.ai_log.setdefault(2, []).append({"i": 0, "seat": 2, "move": {}, "why": {}})
    asyncio.run(table.do_replay())
    assert [e["i"] for e in table.ai_log.get(1, [])] == [0], "the recording's decisions are gone"
    assert 2 not in table.ai_log, "the new table's decision is mixed into the recording"


def test_a_round_played_again_has_no_decisions_of_the_recording():
    """重玩这局: the AI thinks again, so the decisions of the recording do not apply."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec["ai_log"] = [{"i": 0, "seat": 1, "move": {"kind": 1, "key": 0, "cards": [1]}, "why": {}}]
    table = make_room()
    table.load_record(rec, replay=True)
    assert table.tape is None
    assert table.ai_log == {}
    assert table.tape_ai_seats() == []


# ------------------------------------------------------------------ no new files
def make_room_with_history():
    seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length="full", seed=7,
                record_history=True)


def play_the_tape(table):
    """Play the recording out move by move (what the table does on its own)."""
    while table.tape is not None:
        seat = table.game.current
        mv = table.next_tape_move(seat)
        if mv is None:
            break
        table._apply(seat, mv, "tape")
        table.tape_shown += 1


def test_the_playback_does_not_write_a_new_record_file():
    """回放不是自己打的一局 ⇒ 不写新的记录文件（那一局已经有一份了）。

    以前每回放一次就多一个文件，牌局记录里全是重复的。"""
    r = make_room()                # 打这一局的桌子不记历史（我们要的是「只有一份」）
    assert play_the_round(r)
    rec = history.build_record(r, include_history=True)
    name, _ = history.write_record(rec, source="auto")     # 原来那份记录
    files_before = [f["name"] for f in history.list_records()]
    assert files_before == [name], files_before

    table = make_room_with_history()
    table.load_record(rec)
    asyncio.run(table.do_replay())
    play_the_tape(table)
    assert table.game.phase >= 2, "the round did not end"

    files_after = [f["name"] for f in history.list_records()]
    assert files_after == files_before, f"the playback wrote a new file: {files_after}"


def test_a_comment_on_a_played_back_round_goes_into_the_original_file():
    """点评写回**原来那个文件**（不是新写一份重复的）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r, include_history=True)
    name, _ = history.write_record(rec, source="auto")

    table = make_room_with_history()
    table.load_record(rec)
    asyncio.run(table.do_replay())
    play_the_tape(table)

    table.comment_round("看这局回放的想法")
    after = history.read_record(name)
    assert after["note"].startswith("看这局回放的想法"), after["note"]
    assert [f["name"] for f in history.list_records()] == [name], "a second file was written"


def test_a_new_game_writes_its_record_again():
    """回放完了之后，正常打的局照旧写记录（别把自动记录关掉了）。"""
    table = make_room_with_history()
    assert play_the_round(table)
    files = [f["name"] for f in history.list_records()]
    assert len(files) == 1, files


def test_the_state_says_that_a_recording_is_played_back():
    """The frontend shows the pause button of the playback only during a playback."""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    view = table.view(-1)
    assert view["tape"] is False
    table.load_record(rec)
    view = table.view(-1)
    assert view["tape"] is True
    assert view["tape_paused"] is False
    assert "tape_ai" in view


# ------------------------------------------------------------------ jumping in the playback
def test_the_playback_can_be_jumped_to_another_move():
    """进度条：跳到录像的第 N 手 —— 桌上的样子和一步步放过去的一样。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)
    ws = FakeWS()

    asyncio.run(table.handle(-1, ws, {"action": "tape_seek", "to": 3}))
    assert table.tape_shown == 3
    assert table.tape_i == 3
    view = table.view(-1)
    assert view["tape_pos"] == 3
    assert view["tape_total"] == len(table.tape)

    # the table is exactly as if the first three moves had been played
    g2 = history.rebuild_round(rec)
    for m in table.tape[:3]:
        g2.apply(int(m["kind"]), int(m["key"]), [int(c) for c in (m.get("cards") or [])])
    assert list(table.game.hand_counts()) == list(g2.hand_counts())
    assert table.game.current == g2.current
    for p in range(4):
        assert list(table.game.hand(p)) == list(g2.hand(p))


def test_jumping_out_of_the_recording_lands_on_its_last_move():
    """跳到录像之外 ⇒ 落在最后一手（不越界，也不往前跑）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)
    ws = FakeWS()

    asyncio.run(table.handle(-1, ws, {"action": "tape_seek", "to": 999}))
    assert table.tape_shown == len(table.tape)
    asyncio.run(table.handle(-1, ws, {"action": "tape_seek", "to": -5}))
    assert table.tape_shown == 0
    assert table.tape_i == 0


def test_there_is_no_progress_to_jump_without_a_recording():
    """没有录像的时候，跳进度什么也不做。"""
    table = make_room()
    ws = FakeWS()
    asyncio.run(table.handle(-1, ws, {"action": "tape_seek", "to": 3}))
    assert table.tape_shown == 0
    assert table.tape_i == 0


def test_the_moves_of_the_recording_are_given_to_the_viewer():
    """进度条上要标出每一手：谁出的、出了什么。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)
    ws = FakeWS()

    asyncio.run(table.handle(-1, ws, {"action": "tape_info"}))
    out = [m for m in ws.sent if m.get("type") == "tape_info"]
    assert len(out) == 1, ws.sent
    assert out[0]["total"] == len(table.tape)
    assert len(out[0]["steps"]) == len(table.tape)
    assert out[0]["steps"][0]["seat"] == table.tape[0]["seat"]


def test_the_table_stays_where_the_recording_ended():
    """录像放完了：桌子就停在这一局（**不自动发下一局**，也不重开一局）——
    客户端这时候给「回放完成」那一屏，关掉它就回首页。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r, include_history=True)
    table = make_room()
    table.load_record(rec)
    asyncio.run(table.do_replay())
    play_the_tape(table)
    assert table.game.phase >= 2, "the round did not end"
    assert table.tape_finished(), "the recording is not over"
    # the room says so, and waits (it does not deal the next round)
    round_no = table.game.round_no
    table.pending_replay = True          # something that wakes it up again
    asyncio.run(table.finish_tape())
    assert table.tape_done is True, table.tape_done
    assert table.game.round_no == round_no, "a new round was dealt"


def test_the_playback_gives_the_hands_the_round_started_with():
    """回放时把开局的那四手给出去：前端按它理牌，剩下的牌才和出牌历史对得上。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    table = make_room()
    table.load_record(rec)

    view = table.view(-1)
    assert len(view["tape_hands"]) == 4
    for p in range(4):
        assert sorted(view["tape_hands"][p]) == sorted(table.game.dealt(p))
    # 回放时：四家的手牌都发下去 —— **连受限的游客也给**（回放是拿来复盘的，
    # 而且回放不是「打牌」，桌上的人不参与思考，不涉及公平性）
    limited = table.view(-1, limited=True)
    assert len(limited["tape_hands"]) == 4, limited
    assert sorted(limited["hands"]) == ["0", "1", "2", "3"], limited["hands"]


def test_the_playback_says_which_seats_were_humans():
    """回放时告诉前端：录像里每个座位是真人还是 AI（手牌默认给不给看就按这个）。

    看的是**录像里**的人，不是桌上现在坐的谁 —— 从首页回放的时候，桌上那四个
    座位全是 AI（只是摆着录像里的名字）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    # the recording was played with two humans and two AIs
    rec["seats"][0]["kind"] = "human"
    rec["seats"][0]["name"] = "张三"
    rec["seats"][3]["kind"] = "human"
    rec["seats"][3]["name"] = "李四"
    table = make_room()          # the table the recording is played back on: all AI
    table.load_record(rec)
    view = table.view(-1)
    assert view["tape_kinds"] == ["human", "ai", "ai", "human"], view["tape_kinds"]
    # the names of the recording as well (the table shows today's names)
    assert view["tape_names"]["0"] == "张三", view["tape_names"]
    assert view["tape_names"]["3"] == "李四", view["tape_names"]


def test_a_recording_without_the_seats_does_not_hide_the_hands():
    """老记录没有座位信息 ⇒ 不知道谁是真人 ⇒ 别把牌藏起来（默认开着）。"""
    r = make_room()
    assert play_the_round(r)
    rec = history.build_record(r)
    rec.pop("seats", None)
    table = make_room()
    table.load_record(rec)
    view = table.view(-1)
    assert not any(view["tape_kinds"]), view["tape_kinds"]


# ------------------------------------------------------------------ the frontend
JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark_node = pytest.mark.skipif(not node, reason="node is not installed")


def js(name):
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def test_the_top_bar_has_a_pause_button_for_the_playback():
    """回放的时候顶栏有一个专用的暂停键（和「暂停牌桌」分开）。"""
    src = js("table.js")
    assert "action: 'tape_pause'" in src, "the button does not pause the playback"
    assert "on: !s.tape_paused" in src, "the button does not toggle"
    assert "tapeBtn.style.display = s.tape ? '' : 'none';" in src, \
        "the button is shown outside the playback as well"
    assert "'暂停回放'" in src and "'继续回放'" in src, "the button has no name"
    # the two buttons are not the same one
    assert "const tapeBtn" in src
    assert "const pauseBtn" in src
    # and the server knows what to do with it
    room = js("../../server/room.py")
    assert 'act == "tape_pause"' in room


def test_the_decisions_of_the_recording_are_reachable_from_the_table():
    """回放时，录像里有决策的那几家，桌边也有「AI 决策记录」按钮。"""
    src = js("table.js")
    assert "s.tape_ai || []" in src, "the button is not given to the recorded players"
    assert "if (st.kind === 'ai' || taped)" in src
    assert "showAiLog(m.seat, m.log, m.name, m.shown)" in src, \
        "the name of the recording is not used"
    # the wording is in the translation table as well
    lang = js("lang_table.js")
    assert "'暂停回放'" in lang and "'继续回放'" in lang


def test_the_pause_button_of_the_playback_is_not_shown_without_a_recording():
    """没有回放的时候，顶栏不出现这个键（别让人以为能暂停什么）。"""
    src = js("table.js")
    top = src[src.index("function renderTop()"):src.index("// How long a human player may think")]
    assert "tapeBtn.style.display = s.tape ? '' : 'none';" in top, \
        "the button is not hidden outside the playback"


# ------------------------------------------------------------------ the table really drawn
# a DOM stub with enough for the whole table (util.js's h() and the table itself)
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = { setProperty() {}, removeProperty() {} };
                      this.dataset = {};
                      this.classList = {
                        add: (c) => { if (!this.className.split(' ').includes(c)) this.className = (this.className + ' ' + c).trim(); },
                        remove: (c) => { this.className = this.className.split(' ').filter((x) => x !== c).join(' '); },
                        contains: (c) => this.className.split(' ').includes(c),
                        toggle: (c, on) => { if (on) this.classList.add(c); else this.classList.remove(c); },
                      };
                      this.listeners = {}; this.value = 0; this.parentNode = null; this.checked = false; }
  get childNodes() { return this.children; }
  get title() { return this.attrs.title || ''; }
  set title(v) { this.attrs.title = v; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  // like the DOM: a node that is already a child is moved, not copied
  appendChild(c) { const i = this.children.indexOf(c); if (i >= 0) this.children.splice(i, 1); this.children.push(c); if (c) c.parentNode = this; return c; }
  append(...nodes) { for (const n of nodes) if (n) this.appendChild(n); }
  replaceChildren(...nodes) { this.children = nodes.filter(Boolean); for (const c of this.children) if (c) c.parentNode = this; }
  remove() { const p = this.parentNode; if (!p) return; const i = p.children.indexOf(this); if (i >= 0) p.children.splice(i, 1); this.parentNode = null; }
  // is this node inside that one? (the little window closes when you click outside of it)
  contains(n) { let c = n; while (c) { if (c === this) return true; c = c.parentNode; } return false; }
  focus() {}
  setSelectionRange() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  // the web animations API: the table animates the cards that fly in
  animate() { return { finished: Promise.resolve(), cancel() {}, play() {}, onfinish: null }; }
  querySelectorAll(sel) { const want = String(sel).replace(/^[.]/, ''); const out = [];
    const walk = (n) => {
      if (String(n.className || '').split(' ').includes(want)) out.push(n);
      for (const c of n.children || []) walk(c);
    };
    walk(this); return out; }
  querySelector(sel) { const want = String(sel).replace(/^[.]/, ''); let found = null;
    const walk = (n) => { if (found) return;
      if (String(n.className || '').split(' ').includes(want)) { found = n; return; }
      for (const c of n.children || []) walk(c); };
    for (const c of this.children || []) walk(c); return found; }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  removeEventListener() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: () => ({ children: [], appendChild() {}, firstChild: { remove() {} } }),
  addEventListener: (k, fn) => { (globalThis.document.listeners[k] = globalThis.document.listeners[k] || []).push(fn); },
  removeEventListener: () => {},
  listeners: {},
  querySelectorAll(sel) { return this.body.querySelectorAll(sel); },
  body: new N('body'),
  documentElement: new N('html'),
  elementFromPoint: () => null,
  activeElement: null,
  hidden: false,
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }),
                      innerWidth: 1200, innerHeight: 900, devicePixelRatio: 1,
                      listeners: {},
                      addEventListener: (k, fn) => { (globalThis.window.listeners[k] = globalThis.window.listeners[k] || []).push(fn); },
                      removeEventListener: () => {} };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node', vibrate: () => {} },
                                                configurable: true, writable: true });
globalThis.screen = { width: 1200, height: 900 };
globalThis.location = { protocol: 'http:', host: 'localhost', origin: 'http://localhost', hash: '' };
globalThis.fetch = async () => ({ ok: true, status: 200, json: async () => ({ can_manage: true }) });
globalThis.requestAnimationFrame = (fn) => setTimeout(() => fn(Date.now()), 16);
globalThis.cancelAnimationFrame = (id) => clearTimeout(id);
"""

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
// the table asks the server whether this device may manage it (the fetch stub answers)
// — give it a moment, otherwise the buttons of the host are not drawn
await new Promise((r) => setTimeout(r, 50));

function state(over) {
  return Object.assign({
    type: 'state', seq: 1, room: 'testroom', mode: 'real', length: 'quick',
    points: [0, 0], think: 'fast', scoring: 'none', totals: [0, 0], status: 'playing',
    you: 0, phase: 1, current: 0, level: 0, wild: 0, team_level: [0, 0], banker: 0,
    round_no: 1, match_no: 1, score: [0, 0], a_fail: [0, 0], is_leading: true,
    counts: [27, 27, 27, 27], finished: [],
    seats: [{ name: '玩家', kind: 'human', connected: true, taken: true, ready: true },
            { name: 'AI 东', kind: 'human', connected: true, taken: true, ready: true },
            { name: 'AI 北', kind: 'ai', connected: true, taken: true, ready: true },
            { name: 'AI 西', kind: 'ai', connected: true, taken: true, ready: true }],
    paused: false, pause_by: null, trick: {}, tribute: [], pending_returns: [],
    anti_tribute: false, tribute_leader: 0, tribute_jokers: [], deadline: null,
    server_time: Date.now(), timeout: 0, unlimited: true, warn_at: 5,
    event: { type: 'deal' }, hands: {}, revealed: false, hint_available: false,
    tape: false, tape_paused: false, tape_ai: [], last_move: null, limited: false,
    played: [[], [], [], []], leads: [0, 0, 0, 0], kind_counts: [[], [], [], []],
    bombs: [], multiplier: 1,
  }, over || {});
}

function feed(s) { globalThis.__ws.onmessage({ data: JSON.stringify(s) }); }

// find a node by its class
function byClass(cls) {
  let found = null;
  const walk = (n) => {
    if (found || !n) return;             // the stub cannot parse svg (the ring on the avatar)
    if (String(n.className || '').split(' ').includes(cls)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(app);
  return found;
}
// the seat of a player (the element with the seat number on it)
function seat(p) {
  let found = null;
  const walk = (n) => {
    if (n.dataset && n.dataset.p !== undefined && String(n.dataset.p) === String(p)) found = n;
    for (const c of n.children || []) walk(c);
  };
  walk(app);
  return found;
}
function buttonsIn(el) {
  const out = [];
  const walk = (n) => {
    if (!n) return;                       // the stub cannot parse svg (the ring on the avatar)
    if (n.tagName === 'BUTTON') out.push(n);
    for (const c of n.children || []) walk(c);
  };
  if (el) walk(el);
  return out;
}
function titleOf(el) { return el.attrs && el.attrs.title ? el.attrs.title : ''; }

// ---- 1. no recording: no pause button of the playback, no button on the human seats
feed(state());
const topbar = byClass('topbar');
const tapeBtn = buttonsIn(topbar).find((b) => titleOf(b) === '暂停回放');
const tablePause = buttonsIn(topbar).find((b) => titleOf(b) === '暂停');
const deal = buttonsIn(topbar).find((b) => titleOf(b) === '重新发牌');
const again = buttonsIn(topbar).find((b) => titleOf(b) === '重玩这局');
console.log(JSON.stringify({
  phase: 'norun',
  tapeBtn: !!tapeBtn,
  tapeBtnShown: tapeBtn ? tapeBtn.style.display !== 'none' : null,
  tablePauseShown: tablePause ? tablePause.style.display !== 'none' : null,
  dealShown: deal ? deal.style.display !== 'none' : null,
  againShown: again ? again.style.display !== 'none' : null,
  humanHasLog: buttonsIn(seat(0)).some((b) => String(b.className || '').includes('ailog')),
  aiHasLog: buttonsIn(seat(2)).some((b) => String(b.className || '').includes('ailog')),
}));

// ---- 2. a recording is played back: the pause button shows up and works
feed(state({ seq: 2, tape: true, tape_ai: [1, 2], tape_paused: false }));
const btn2 = buttonsIn(byClass('topbar')).find((b) => titleOf(b) === '暂停回放');
const shown = btn2 ? btn2.style.display !== 'none' : null;
const tablePause2 = buttonsIn(byClass('topbar')).find((b) => titleOf(b) === '暂停');
const deal2 = buttonsIn(byClass('topbar')).find((b) => titleOf(b) === '重新发牌');
const again2 = buttonsIn(byClass('topbar')).find((b) => titleOf(b) === '重玩这局');
btn2 && btn2.listeners.click && btn2.listeners.click[0]({});
console.log(JSON.stringify({
  phase: 'tape',
  tapeBtnShown: shown,
  tapeBtnText: btn2 ? btn2.text : null,
  tablePauseShown: tablePause2 ? tablePause2.style.display !== 'none' : null,
  dealShown: deal2 ? deal2.style.display !== 'none' : null,
  againShown: again2 ? again2.style.display !== 'none' : null,
  seat1HasLog: buttonsIn(seat(1)).some((b) => String(b.className || '').includes('ailog')),
  seat0HasLog: buttonsIn(seat(0)).some((b) => String(b.className || '').includes('ailog')),
  sent: sent.slice(),
}));

// ---- 3. paused: the button turns into ▶ and continuing sends on:false
feed(state({ seq: 3, tape: true, tape_ai: [1, 2], tape_paused: true }));
const btn3 = buttonsIn(byClass('topbar')).find((b) => titleOf(b) === '继续回放');
btn3 && btn3.listeners.click && btn3.listeners.click[0]({});
console.log(JSON.stringify({
  phase: 'paused',
  tapeBtnText: btn3 ? btn3.text : null,
  sent: sent.slice(),
}));

// ---- 4. the decision log of the recording opens with the name of the recording
feed(state({ seq: 4, tape: true, tape_ai: [1, 2], tape_paused: false }));
globalThis.__ws.onmessage({ data: JSON.stringify({
  type: 'ai_log', seat: 1, name: '录像里的东家',
  log: [{ i: 0, seat: 1, trick: 1, move: { kind: 1, key: 0, cards: [3], desc: '单张 2' },
          reason: { code: 'net' }, source: 'net',
          why: { value_kind: 'levels', q: 0.5, alt_q: 0.4, top_q: 0.5, gap: 0.1, count: 27,
                 leading: true, mine: 27, opps: [27, 27], hands_after: 8, dead_after: 1,
                 bombs_after: 0, sfs_after: 0 }, alts: [] }],
}) });

function textOfAll(el) {
  let out = '';
  const walk = (n) => {
    if (!n) return;                       // the stub cannot parse svg (the ring on the avatar)
    if (n.text) out += n.text + '|';
    for (const c of n.children || []) walk(c);
  };
  walk(el);
  return out;
}
const modalText = textOfAll(document.body);
console.log(JSON.stringify({
  phase: 'log',
  hasName: modalText.includes('录像里的东家'),
  hasWhy: modalText.includes('期望升级'),
  text: modalText.slice(0, 400),
}));
// ---- 5. every seat shows how many cards it has left — the player's own seat too
feed(state({ seq: 5 }));
const countTexts = [];
{
  const walk = (n) => {
    if (String(n.className || '').split(' ').includes('count')) {
      let out = '';
      const inner = (m) => { if (m.text) out += m.text; for (const c of m.children || []) inner(c); };
      inner(n);
      countTexts.push(out);
    }
    for (const c of n.children || []) walk(c);
  };
  walk(app);
}
console.log(JSON.stringify({ phase: 'counts', countTexts }));

// ---- 6. the plays are drawn in the order they came in: the newest one last (in landscape
// the zones overlap, and the play that came last must not be covered by the one before it)
feed(state({ seq: 6, current: 1, trick: {
  '0': { cards: [3], kind: 1, key: 0, desc: '单张 2' },
  '2': { cards: [4], kind: 1, key: 0, desc: '单张 3' },
} }));
const zoneOrder = app.querySelectorAll('.zone').map((z) => String(z.className || '').split(' ')[1]);
console.log(JSON.stringify({ phase: 'order', zoneOrder }));

// ---- 7. the playback notice stands in the top bar (in the middle, after the level
// plaque), not in the middle of the table
feed(state({ seq: 7, tape: true, current: 1, trick: {} }));
const tag = byClass('tape-tag');
const center = byClass('center-msg');
const lvbox = byClass('lvbox');
const tagParent = tag && tag.parentNode;
console.log(JSON.stringify({
  phase: 'tag',
  tagShown: tag ? tag.style.display !== 'none' : false,
  tagText: tag ? textOfAll(tag) : '',
  centerText: center ? textOfAll(center) : '',
  // the middle of the top bar — the card counter's panel sits on the left and covers it
  tagParent: tagParent ? String(tagParent.className || '') : '',
  // ... right after the level plaque
  afterLevel: !!(tagParent && lvbox
    && tagParent.children.indexOf(lvbox) >= 0
    && tagParent.children.indexOf(lvbox) < tagParent.children.indexOf(tag)),
}));

// ---- 8. the passes come out one after another (the AIs answer a big play at once, and the
// bubbles popping up together reads badly)
// the server sends one state per move: a play, then one pass per seat
const PLAY = { cards: [3], kind: 1, key: 0, desc: '单张 2' };
// the seat whose picture has a bubble on it (null when there is none)
function passSeat() {
  let found = null;
  const visit = (el, seat) => {
    const s = (el.dataset && el.dataset.p !== undefined) ? String(el.dataset.p) : seat;
    if (String(el.className || '').split(' ').includes('pass-bubble')) found = s;
    for (const c of el.children || []) visit(c, s);
  };
  visit(app, null);
  return found;
}
let ps = 20;
const tl = [];
const seats1 = [];
const t0 = Date.now();
const sample = () => {
  tl.push([Date.now() - t0, app.querySelectorAll('.pass-bubble').length]);
  const s = passSeat();
  if (s !== null && seats1[seats1.length - 1] !== s) seats1.push(s);
};
// the server keeps the entries of the trick (every seat that acted stays in it)
let trick = { '0': PLAY };
feed(state({ seq: ps++, current: 1, trick: { ...trick }, event: { type: 'play', player: 0, cards: [3] } }));
sample();
for (let p = 1; p <= 3; p++) {
  await new Promise((r) => setTimeout(r, 80));
  trick[String(p)] = { pass_: true };
  feed(state({ seq: ps++, current: (p + 1) % 4, trick: { ...trick }, event: { type: 'pass', player: p } }));
  sample();
}
const rightAfter = app.querySelectorAll('.pass-bubble').length;
for (let i = 0; i < 45; i++) { await new Promise((r) => setTimeout(r, 100)); sample(); }
const counts = tl.map((x) => x[1]);
const jumps = counts.filter((c, i) => i && c > counts[i - 1] + 1).length;
const first = tl.find((x) => x[1] > 0);
console.log(JSON.stringify({
  phase: 'passes', rightAfter, jumps, max: Math.max(...counts), seats: seats1,
  firstAt: first ? first[0] : null,
}));

// ---- 9. the trick ends: the server empties the trick and the last pass comes with it —
// the bubbles still have to come out one after another (this is where they used to pop up
// all at once)
let qs = 40;
const tl2 = [];
const seats2 = [];
const t1 = Date.now();
const sample2 = () => {
  tl2.push([Date.now() - t1, app.querySelectorAll('.pass-bubble').length]);
  const s = passSeat();
  if (s !== null && seats2[seats2.length - 1] !== s) seats2.push(s);
};
let trick2 = { '0': PLAY };
// the table is cleared between the tricks (the server empties it)
feed(state({ seq: qs++, current: 1, trick: {} }));
feed(state({ seq: qs++, current: 1, trick: { ...trick2 }, event: { type: 'play', player: 0, cards: [3] } }));
sample2();
for (let p = 1; p <= 2; p++) {
  await new Promise((r) => setTimeout(r, 60));
  trick2[String(p)] = { pass_: true };
  feed(state({ seq: qs++, current: p + 1, trick: { ...trick2 }, event: { type: 'pass', player: p } }));
  sample2();
}
await new Promise((r) => setTimeout(r, 60));
feed(state({ seq: qs++, current: 0, trick: {},
             event: { type: 'pass', player: 3, trick_end: true, leader: 0 } }));
sample2();
const rightAfterEnd = app.querySelectorAll('.pass-bubble').length;
for (let i = 0; i < 45; i++) { await new Promise((r) => setTimeout(r, 100)); sample2(); }
const counts2 = tl2.map((x) => x[1]);
const jumps2 = counts2.filter((c, i) => i && c > counts2[i - 1] + 1).length;
console.log(JSON.stringify({
  phase: 'trickend', rightAfterEnd, jumps: jumps2, max: Math.max(...counts2), seats: seats2,
}));

// ---- 10. several passes in one state (a server that sends them together): they still have
// to come out one after another
let rs = 60;
const tl3 = [];
const seats3 = [];
const t2 = Date.now();
const sample3 = () => {
  tl3.push([Date.now() - t2, app.querySelectorAll('.pass-bubble').length]);
  const s = passSeat();
  if (s !== null && seats3[seats3.length - 1] !== s) seats3.push(s);
};
// the table is cleared between the tricks (the server empties it)
feed(state({ seq: rs++, current: 1, trick: {} }));
feed(state({ seq: rs++, current: 1, trick: { '0': PLAY }, event: { type: 'play', player: 0, cards: [3] } }));
sample3();
await new Promise((r) => setTimeout(r, 80));
feed(state({ seq: rs++, current: 0, trick: {
  '0': PLAY, '1': { pass_: true }, '2': { pass_: true }, '3': { pass_: true },
} }));
sample3();
for (let i = 0; i < 45; i++) { await new Promise((r) => setTimeout(r, 100)); sample3(); }
const counts3 = tl3.map((x) => x[1]);
const jumps3 = counts3.filter((c, i) => i && c > counts3[i - 1] + 1).length;
console.log(JSON.stringify({
  phase: 'together', jumps: jumps3, max: Math.max(...counts3), seats: seats3,
}));

// ---- 11. the 「过」 hangs next to the picture of the player, not in the middle of the table
function bubblesUnder(root) {
  let n = 0;
  const walk = (el) => {
    if (String(el.className || '').split(' ').includes('pass-bubble')) n++;
    for (const c of el.children || []) walk(c);
  };
  for (const c of root.children || []) walk(c);
  return n;
}
const bubbles = app.querySelectorAll('.pass-bubble').length;
const inZones = app.querySelectorAll('.zone').reduce((a, z) => a + bubblesUnder(z), 0);
const inSeats = app.querySelectorAll('.seat').reduce((a, s) => a + bubblesUnder(s), 0)
  + app.querySelectorAll('.me-slot').reduce((a, s) => a + bubblesUnder(s), 0);
console.log(JSON.stringify({ phase: 'where', bubbles, inZones, inSeats }));

// ---- 12. during the playback the hint in the middle says 回放中 (not 观战中)
feed(state({ seq: 80, you: -1, tape: true, tape_paused: false, current: 2, trick: {} }));
const waitEl = byClass('wait');
console.log(JSON.stringify({ phase: 'hint', waitText: waitEl ? textOfAll(waitEl) : '' }));

// ---- 13. the AI's decisions: during the playback they can only be looked at while it is
// paused, and the window says where the playback is
function findAll(root, cls) {
  const out = [];
  const walk = (n) => {
    if (!n) return;                       // the stub cannot parse svg (the ring on the avatar)
    if (String(n.className || '').split(' ').includes(cls)) out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}
function aiButton() {
  return buttonsIn(seat(2)).find((b) => String(b.className || '').includes('ailog'));
}
feed(state({ seq: 81, you: -1, tape: true, tape_paused: false, current: 2, trick: {} }));
const btnPlaying = aiButton();
const lockedPlaying = btnPlaying ? String(btnPlaying.className).split(' ').includes('locked') : null;
const sentBefore = sent.filter((x) => x.action === 'ai_log').length;
if (btnPlaying) btnPlaying.listeners.click[0]({ stopPropagation() {} });
const sentPlaying = sent.filter((x) => x.action === 'ai_log').length - sentBefore;

feed(state({ seq: 82, you: -1, tape: true, tape_paused: true, current: 2, trick: {} }));
const btnPaused = aiButton();
const lockedPaused = btnPaused ? String(btnPaused.className).split(' ').includes('locked') : null;
const sentBefore2 = sent.filter((x) => x.action === 'ai_log').length;
if (btnPaused) btnPaused.listeners.click[0]({ stopPropagation() {} });
const sentPaused = sent.filter((x) => x.action === 'ai_log').length - sentBefore2;

// the server answers with the log of the AI (the playback is at the 5th move)
const body = globalThis.document.body;
const countCls = (cls) => findAll(body, cls).length;
const before = { x: countCls('modal-x'), now: countCls('now'), future: countCls('future'), step: countCls('ai-step') };
globalThis.__ws.onmessage({ data: JSON.stringify({ type: 'ai_log', seat: 2, name: 'AI 北',
  shown: 5,
  log: [{ i: 3, trick: 1, move: { cards: [5], desc: '单张 3' } },
        { i: 4, trick: 1, move: { cards: [], desc: '过' } },
        { i: 5, trick: 1, move: { cards: [7], desc: '单张 4' } }] }) });
const stepEl = findAll(body, 'ai-step')[countCls('ai-step') - 1];
console.log(JSON.stringify({
  phase: 'ailog',
  lockedPlaying, sentPlaying,
  lockedPaused, sentPaused,
  hasClose: countCls('modal-x') - before.x,
  nowRows: countCls('now') - before.now,
  futureRows: countCls('future') - before.future,
  stepText: stepEl ? textOfAll(stepEl) : '',
}));

// ---- 14. the space bar pauses the playback (during a playback it is not 「过」)
feed(state({ seq: 90, you: 0, tape: true, tape_paused: false, current: 0, phase: 1, trick: {} }));
const spaceEvent = { key: ' ', code: 'Space', preventDefault: () => {}, target: { tagName: 'BODY' } };
const beforeSpace = sent.length;
(globalThis.window.listeners.keydown || []).forEach((fn) => fn(spaceEvent));
const withWindow = sent.slice(beforeSpace);
// the window with the AI's decisions is still open (it says: close it to go on playing)
// ⇒ the space bar must not move the playback; after closing it, the space bar works
for (const x of document.body.querySelectorAll('modal-x')) { if (x.onclick) x.onclick(); }
const beforeSpace2 = sent.length;
(globalThis.window.listeners.keydown || []).forEach((fn) => fn(spaceEvent));
console.log(JSON.stringify({ phase: 'space', withWindow, sent: sent.slice(beforeSpace2) }));

// ---- 15. the line in the middle opens the progress bar, and it jumps to the chosen move
feed(state({ seq: 91, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             tape_total: 40, tape_pos: 12, tape_ai: [] }));
const waitEl2 = byClass('wait');
const canClick = !!(waitEl2 && waitEl2.listeners.click && waitEl2.listeners.click.length);
if (canClick) waitEl2.listeners.click[0]({});
const slider = document.body.querySelectorAll('seek-range')[0];
const beforeSeek = sent.length;
if (slider && slider.listeners.change) { slider.value = '25'; slider.listeners.change[0]({}); }
console.log(JSON.stringify({ phase: 'seek', canClick, hasSlider: !!slider,
                             sent: sent.slice(beforeSeek) }));

// ---- 16. the cards a player has left stand in the columns of their arrangement
const HAND = [3, 3, 12, 13, 14, 15, 8, 9, 10, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34, 36, 52, 53];
feed(state({ seq: 92, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             hands: { '0': HAND, '1': HAND, '2': HAND, '3': HAND },
             tape_hands: [HAND, HAND, HAND, HAND],
             played: [[], [], [], []] }));
function cardsIn(root) {
  const out = [];
  const walk = (n) => {
    if (String(n.className || '').split(' ').includes('card')) {
      out.push({ t: n.dataset ? n.dataset.t : undefined,
                 gap: String(n.className || '').split(' ').includes('gap') });
    }
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}
const northCards = cardsIn(seat(2));
// the mini hand has no labels (the cards are the point; the labels take room)
const northTags = [];
{
  const walk = (n) => {
    if (String(n.className || '').split(' ').includes('mini-tag')) northTags.push(textOfAll(n));
    for (const c of n.children || []) walk(c);
  };
  walk(seat(2));
}
// the hand at the bottom (the south player's, for a spectator) is drawn **the same way**
// as the others: rows of cards, not the columns of the playing table
const bottomEl = byClass('replay-hand');
const bottomCards = cardsIn(bottomEl);
// the size of the cards: 'p' = as big as the played cards (the play areas),
// 'm' = the small cards of the seats
function sizesIn(root) {
  const out = [];
  const walk = (n) => {
    const cls = String(n.className || '').split(' ');
    if (cls.includes('card')) {
      const s = cls.includes('p') ? 'p' : (cls.includes('m') ? 'm' : 'plain');
      if (!out.includes(s)) out.push(s);
    }
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}
console.log(JSON.stringify({ phase: 'columns', cards: northCards, tags: northTags,
                             bottom: bottomCards.length,
                             bottomRows: bottomEl ? bottomEl.querySelectorAll('mini-row').length : 0,
                             northRows: seat(2).querySelectorAll('mini-row').length,
                             bottomSizes: sizesIn(bottomEl),
                             northSizes: sizesIn(seat(2)) }));

// ---- 17. the columns come from the hand the round started with: a group that lost a card
// keeps its place (the cards that are left of a broken straight stay together)
const START2 = [12, 16, 20, 24, 28, 32, 33];   // a straight of one suit and a pair
const LEFT2 = [12, 20, 24, 28, 32, 33];         // the player played one card of the straight
feed(state({ seq: 93, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             hands: { '1': LEFT2, '2': LEFT2, '3': LEFT2 },
             tape_hands: [START2, START2, START2, START2] }));
console.log(JSON.stringify({ phase: 'frozen', cards: cardsIn(seat(2)).map((c) => c.t) }));

// ---- 18. the layout comes from the play history: the straight that was played is one
// column (in the order it was played), the pair that was kept is the next one
const START3 = [12, 16, 20, 24, 28, 32, 33];   // a straight and a pair
feed(state({ seq: 94, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             hands: { '2': START3 }, tape_hands: [START3, START3, START3, START3],
             tape_pos: 0 }));
globalThis.__ws.onmessage({ data: JSON.stringify({ type: 'tape_info', total: 1, pos: 0,
  steps: [{ i: 0, seat: 2, kind: 5, key: 3, cards: [12, 16, 20, 24, 28], desc: '顺子', pass: false }] }) });
const inferred = cardsIn(seat(2)).map((c) => c.t);
// the straight first (the play), the pair after it (the cards that were kept)
console.log(JSON.stringify({ phase: 'inferred', cards: inferred }));

// ---- 19. the playback: the notice stands in the middle of the table (in a rectangle of
// its own), and the plays are drawn around that rectangle
feed(state({ seq: 95, you: -1, tape: true, tape_paused: false, current: 2, trick: {} }));
const box = byClass('center-box');
const boardEl = byClass('board');
const bar = byClass('actionbar');
console.log(JSON.stringify({
  phase: 'center',
  boxText: box ? textOfAll(box) : '',
  boardClass: boardEl ? String(boardEl.className || '') : '',
  barEmpty: bar ? bar.children.length === 0 : true,
  // the south player's chip stays at its seat (not in front of the buttons)
  southInSlot: findAll(document.body, 'me-slot')[0]
    ? findAll(document.body, 'me-slot')[0].children.length > 0 : false,
}));

// ---- 20. the playback is over: the result screen is the 「完成」 screen — no 「下一局」,
// and closing it goes back to the home page
feed(state({ seq: 96, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             phase: 2, result: { order: [0, 1, 2, 3], win_team: 0, gain: 1, match_over: false,
                                 before: [2, 2], after: [3, 2], a_reset: false, score: 3 } }));
await new Promise((r) => setTimeout(r, 1800));
const modals = findAll(document.body, 'modal');
const doneBtns = [];
for (const m of modals) for (const b of buttonsIn(m)) doneBtns.push(textOfAll(b));
console.log(JSON.stringify({
  phase: 'done',
  btnTexts: doneBtns,
  screen: modals.length > 0,
  closeBtn: findAll(document.body, 'modal-x').length,
  // the counter and the play statistics are open during the playback
  // (they live in the table, not in the document body)
  counter: findAll(app, 'counter').length > 0,
  stats: findAll(app, 'plays').length > 0,
}));

// ---- 21. the recording is over and the round has no result (a broken recording):
// there is still a 「回放完成」 screen
feed(state({ seq: 97, you: -1, tape: true, tape_done: true, tape_paused: false,
             current: 2, trick: {}, phase: 1 }));
await new Promise((r) => setTimeout(r, 200));
const doneFound = findAll(document.body, 'modal').some((m) => textOfAll(m).includes('回放完成'));
console.log(JSON.stringify({ phase: 'tapedone', found: doneFound }));

// ---- 22. 回放：图标旁边有复选框（手牌的开关）和眼睛按钮（出过的牌）
const HAND4 = [3, 12, 16, 20, 24, 28, 32, 33];
feed(state({ seq: 100, you: -1, tape: true, tape_paused: false, current: 2, trick: {},
             hands: { '0': HAND4, '1': HAND4, '2': HAND4, '3': HAND4 },
             tape_hands: [HAND4, HAND4, HAND4, HAND4],
             tape_kinds: ['human', 'ai', 'ai', 'human'],
             tape_names: { '1': '录像里的东家' } }));
function togglesOf(p) {
  const out = [];
  const walk = (n) => {
    if (n.tagName === 'INPUT' && String(n.className || '').includes('hand-toggle')) out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(seat(p));
  return out;
}
function eyeOf(p) {
  return buttonsIn(seat(p)).find((b) => String(b.className || '').includes('plays-btn'));
}
// 复选框：每家一个（南家的手牌画在桌子下面那个盒子里，不在座位上）
const boxes = [0, 1, 2, 3].map((p) => { const t = togglesOf(p); return t.length ? !!t[0].checked : null; });
const eyes = [0, 1, 2, 3].map((p) => !!eyeOf(p));
// 手牌：真人开着、AI 关着（录像里谁是真人说了算，不是桌上现在坐的谁）
const handsOn = {
  south: cardsIn(byClass('replay-hand')).length,
  east: cardsIn(seat(1)).length,
  north: cardsIn(seat(2)).length,
  west: cardsIn(seat(3)).length,
};
// 勾上 AI 的那家 ⇒ 它的手牌摆出来；取消真人那家 ⇒ 收起来
const cbEast = togglesOf(1)[0];
cbEast.listeners.change[0]({ target: { checked: true } });
const eastAfter = cardsIn(seat(1)).length;
const cbNorth = togglesOf(2)[0];
cbNorth.listeners.change[0]({ target: { checked: false } });
const northAfter = cardsIn(seat(2)).length;
console.log(JSON.stringify({ phase: 'toggle', boxes, eyes, handsOn,
                             eastAfter, northAfter }));

// ---- 23. 眼睛按钮：弹出来的是「他出过的牌」，按出牌顺序排；点外面就关掉
globalThis.__ws.onmessage({ data: JSON.stringify({ type: 'tape_info', total: 3, pos: 2,
  steps: [{ i: 0, seat: 1, kind: 1, key: 0, cards: [3], desc: '单张 2', pass: false },
          { i: 1, seat: 2, kind: 2, key: 1, cards: [4, 8], desc: '对子 3', pass: false },
          { i: 2, seat: 1, kind: 1, key: 0, cards: [5], desc: '单张 3', pass: false }] }) });
const eye = eyeOf(1);
eye.listeners.click[0]({ stopPropagation() {} });
const pops = findAll(document.body, 'play-pop');
const popRows = pops.length ? pops[0].querySelectorAll('pp-row') : [];
const popText = pops.length ? textOfAll(pops[0]) : '';
const popCards = pops.length ? cardsIn(pops[0]).map((c) => c.t) : [];
const popPos = pops.length ? { left: pops[0].style.left, top: pops[0].style.top } : null;
// 点小窗口外面 ⇒ 关掉它
const outside = document.createElement('div');
(globalThis.document.listeners.click || []).forEach((fn) => fn({ target: outside }));
const afterOutside = findAll(document.body, 'play-pop').length;
// 再点一次眼睛按钮 ⇒ 也关掉
eye.listeners.click[0]({ stopPropagation() {} });
const openedAgain = findAll(document.body, 'play-pop').length;
eye.listeners.click[0]({ stopPropagation() {} });
const closedAgain = findAll(document.body, 'play-pop').length;
console.log(JSON.stringify({ phase: 'plays', rows: popRows.length, text: popText,
                             cards: popCards, pos: popPos, afterOutside,
                             openedAgain, closedAgain }));

// ---- 24. 玩牌（不是回放）：**同一个机制** —— 那行提示在桌面中央那个矩形里；
// 四家的出牌区围着那个矩形摆（位置在 CSS 上）
feed(state({ seq: 110, you: 0, current: 1, trick: {}, tape: false, deadline: null }));
const playBox = byClass('center-box');
const playBar = byClass('actionbar');
console.log(JSON.stringify({
  phase: 'play',
  boxText: playBox ? textOfAll(playBox) : '',
  // the action bar holds the player's own chip (the row at the bottom, in the middle),
  // but no buttons: it is not the player's turn
  barButtons: playBar ? buttonsIn(playBar).length : 0,
  // the four play areas are still the four areas of the table
  zones: app.querySelectorAll('.zone').length,
}));

// ---- 25. 轮到你出牌：按钮在操作栏里，倒计时在中央那个矩形里
feed(state({ seq: 111, you: 0, current: 0, trick: {}, tape: false, deadline: Date.now() + 20000 }));
const turnBox = byClass('center-box');
const turnBar = byClass('actionbar');
console.log(JSON.stringify({
  phase: 'turn',
  boxHasTimer: !!(turnBox && findAll(turnBox, 'timer-text').length),
  barTexts: turnBar ? buttonsIn(turnBar).map((b) => textOfAll(b)) : [],
}));

// ---- 26. 竖屏玩牌：南家的图标**固定在牌桌底部居中**（操作栏那一行），
// 不浮到左下角
feed(state({ seq: 112, you: 0, current: 1, trick: {}, tape: false }));
const southSeat = seat(0);
const meSlotEl = findAll(app, 'me-slot')[0];
const barEl = byClass('actionbar');
console.log(JSON.stringify({
  phase: 'chip',
  // the chip is in the action bar (the row at the bottom, in the middle) ...
  inBar: !!(meSlotEl && meSlotEl.children.length > 0
    && barEl && barEl.children.indexOf(meSlotEl) >= 0),
  // ... and not in the seat at the bottom left ...
  seatEmpty: southSeat ? southSeat.children.length === 0 : false,
  // ... and not in the middle of the table
  notInBox: !(byClass('center-box') && byClass('center-box').children
    .some((c) => String(c.className || '').includes('seat'))),
}));

process.exit(0);
"""

MODULES = ["cards", "tribute", "history", "sound", "util", "reveal", "comment", "why", "swap",
           "i18n", "lang_main", "lang_table", "lang_train", "replay", "viewport"]


def _modules(tmp_path):
    """The javascript modules the table needs, as .mjs (so node can import them)."""
    for name in MODULES:
        src = open(os.path.join(JS_DIR, name + ".js"), encoding="utf-8").read()
        for other in MODULES:
            src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
        (tmp_path / (name + ".mjs")).write_text(src)
    src = open(os.path.join(JS_DIR, "table.js"), encoding="utf-8").read()
    for other in MODULES:
        src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
    (tmp_path / "table.mjs").write_text(src)
    return tmp_path / "table.mjs"


def run_table(tmp_path):
    table = _modules(tmp_path)
    script = tmp_path / "check_table.mjs"
    script.write_text(STUB + CHECK_TABLE)
    res = subprocess.run([node, str(script), str(table)], capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = []
    for line in res.stdout.strip().splitlines():
        line = line.strip()
        if line.startswith("{"):
            out.append(json.loads(line))
    return out


def test_every_seat_shows_the_cards_it_has_left(tmp_path):
    """每个人（包括自己）都在头像下面显示还剩几张牌：图标在左、数字在右。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    counts = by_phase["counts"]["countTexts"]
    assert len(counts) == 4, counts
    assert all(c == "27" for c in counts), counts


def test_the_passes_come_out_one_after_another(tmp_path):
    """别人连着过：一个一个冒出来，不要一起蹦出来（AI 对一手大牌几乎同时过）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["passes"]
    assert p["jumps"] == 0, p              # never two at once
    assert p["max"] == 1, p                # and only one of them is on the table
    assert p["seats"] == ["1", "2", "3"], p   # but all three come out in the end
    assert p["firstAt"] >= 500, p          # and the first one waits for the cards to land


def test_the_passes_come_out_one_after_another_when_the_trick_ends(tmp_path):
    """一墩结束（服务端把出牌区清空、最后一个「过」跟着结束事件来）：
    气泡还是一个一个出来 —— 这里以前是一起蹦出来的。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["trickend"]
    assert p["jumps"] == 0, p
    assert p["max"] == 1, p
    assert p["seats"] == ["1", "2", "3"], p


def test_several_passes_in_one_state_come_out_one_after_another(tmp_path):
    """一口气来了好几个「过」（服务端把几手一起发过来）：还是一个一个出来。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["together"]
    assert p["jumps"] == 0, p
    assert p["max"] == 1, p
    assert p["seats"] == ["1", "2", "3"], p


def test_the_previous_pass_bubble_gives_way_to_the_next_one(tmp_path):
    """一个「过」冒出来的时候，前一个就该消失（不然两个气泡并排站在桌上，
    新的那个还在冒出来的时候，两个叠在一起）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    for phase in ("passes", "trickend", "together"):
        p = by_phase[phase]
        assert p["max"] == 1, (phase, p)          # never two bubbles on the table
        assert p["seats"] == ["1", "2", "3"], (phase, p)   # each one had its turn


def test_the_pass_bubbles_hang_next_to_the_picture(tmp_path):
    """「过」的气泡挂在玩家头像旁边，不在桌面中央的出牌区里。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    w = by_phase["where"]
    assert w["bubbles"] == 1, w            # the one who passed last
    assert w["inZones"] == 0, w             # none of them in the middle of the table
    assert w["inSeats"] == w["bubbles"], w  # it is next to a picture


def test_the_plays_are_drawn_in_the_order_they_came_in(tmp_path):
    """出牌按顺序依次展示，最新出的牌画在最上面（横屏时各家的出牌区会重叠）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    order = by_phase["order"]["zoneOrder"]
    # seat 0 played last (the player to act is seat 1, the one after him) => its zone is last;
    # seat 2 played before that => its zone comes before it
    assert order[-1] == "bottom", order
    assert order[-2] == "top", order


def test_the_playback_notice_stands_in_the_top_bar(tmp_path):
    """回放的时候「对战回放」在顶栏**中间**（级牌信息的后面），不在桌子中间。

    顶栏左边是记牌器的面板 ⇒ 提示摆在那儿会被盖住（用户 2026-12-20）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    tag = by_phase["tag"]
    assert tag["tagShown"] is True, tag
    assert "对战回放" in tag["tagText"], tag
    assert "对战回放" not in tag["centerText"], tag
    # the middle of the top bar (the .grow box), right after the level plaque
    assert tag["tagParent"] == "grow", tag
    assert tag["afterLevel"], tag


def test_the_table_uses_the_centre_rectangle_too(tmp_path):
    """玩牌界面（不是回放）：那行提示也摆在桌面中央那个矩形里 ——
    四家的出牌区围着那个矩形摆（跟回放**一个机制**，用户 2026-12-20）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["play"]
    assert "等待" in p["boxText"], p
    assert p["barButtons"] == 0, p   # the action bar has no buttons (only the chip)
    assert p["zones"] == 4, p        # the four play areas are still there


def test_the_countdown_stands_in_the_centre_rectangle_on_your_turn(tmp_path):
    """轮到你出牌：倒计时在桌面中央那个矩形里（跟提示在一处），按钮在操作栏里。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    t = by_phase["turn"]
    assert t["boxHasTimer"], t
    assert "出牌" in "".join(t["barTexts"]), t


def test_the_chip_of_the_bottom_player_stands_in_the_middle_of_the_bottom(tmp_path):
    """竖屏玩牌：南家（屏幕下面那家）的图标**固定在牌桌底部居中**（操作栏那一行）——
    不浮到左下角，也不再在两个地方之间跳来跳去（用户 2026-12-20）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    c = by_phase["chip"]
    assert c["inBar"], c               # the chip is in the action bar (bottom, in the middle)
    assert c["seatEmpty"], c          # and not in the seat at the bottom left
    assert c["notInBox"], c           # nor in the middle of the table


def test_the_hint_in_the_middle_says_the_round_is_played_back(tmp_path):
    """回放的时候，中间那行写「回放中，轮到…」而不是「观战中，轮到…」。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    h = by_phase["hint"]
    assert "回放中" in h["waitText"], h
    assert "观战中" not in h["waitText"], h


def test_the_ai_decisions_can_only_be_looked_at_while_the_playback_is_paused(tmp_path):
    """回放的时候，AI 决策记录只在**暂停**的时候能看（播放着看，窗口里的
    「当前第几手」转眼就过时了）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    a = by_phase["ailog"]
    assert a["lockedPlaying"] is True, a      # the button is locked while it plays
    assert a["sentPlaying"] == 0, a           # and it does not ask for the log
    assert a["lockedPaused"] is False, a      # paused: the button works
    assert a["sentPaused"] == 1, a            # and the log is asked for


def test_the_ai_decision_window_says_where_the_playback_is(tmp_path):
    """看 AI 决策记录的时候，窗口上边有个关闭按钮（✕），
    并且标出「当前放到第几手」。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    a = by_phase["ailog"]
    assert a["hasClose"] == 1, a              # the ✕ in the corner of the window
    assert a["nowRows"] >= 1, a               # the move the playback is at is marked
    assert a["futureRows"] >= 1, a            # the ones that are not played yet are dimmed
    assert "第 5 手" in a["stepText"], a       # and it says which move that is


def test_the_table_draws_the_pause_button_of_the_playback(tmp_path):
    """回放的时候顶栏有一个 ⏸，点它就是暂停回放（不是暂停牌桌）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    assert "norun" in by_phase, got
    assert by_phase["norun"]["tapeBtnShown"] is False, \
        "the pause button shows up even without a recording"
    assert by_phase["norun"]["tablePauseShown"] is True, \
        "the pause button of the table is missing"
    assert by_phase["norun"]["dealShown"] is True, "the deal button is missing"
    assert by_phase["norun"]["againShown"] is True, "the replay button is missing"
    assert by_phase["norun"]["humanHasLog"] is False, \
        "a human player gets a decision button without a recording"
    assert by_phase["norun"]["aiHasLog"] is True, "the AI has no decision button"

    assert "tape" in by_phase, got
    assert by_phase["tape"]["tapeBtnShown"] is True, "the pause button is not shown"
    assert by_phase["tape"]["tablePauseShown"] is False, \
        "the table and the playback both have a pause button in the top bar"
    # 回放时不该有「重新发牌 / 重玩这局」：这一局不是自己打的
    assert by_phase["tape"]["dealShown"] is False, "the deal button is there during the playback"
    assert by_phase["tape"]["againShown"] is False, "the replay button is there during the playback"
    assert by_phase["tape"]["tapeBtnText"] == "⏸", by_phase["tape"]
    sent = by_phase["tape"]["sent"]
    assert {"action": "tape_pause", "on": True} in sent, sent
    # the seat of the recording (a human seat on this table) gets the button as well
    assert by_phase["tape"]["seat1HasLog"] is True, "the recorded player has no button"
    assert by_phase["tape"]["seat0HasLog"] is False, "a seat without decisions has a button"

    assert "paused" in by_phase, got
    assert by_phase["paused"]["tapeBtnText"] == "▶", by_phase["paused"]
    assert {"action": "tape_pause", "on": False} in by_phase["paused"]["sent"]

    assert "log" in by_phase, got
    assert by_phase["log"]["hasName"] is True, \
        "the decision log does not show the name of the recording"
    assert by_phase["log"]["hasWhy"] is True, \
        "the decision log does not show why the AI played that way"


def test_the_space_bar_pauses_the_playback(tmp_path):
    """回放的时候按空格：暂停/继续回放（这时桌上的人不出牌 ⇒ 空格不是「过」）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    sp = by_phase["space"]
    assert {"action": "tape_pause", "on": True} in sp["sent"], sp
    # it is not the 「过」 of the table
    assert not any(x.get("action") == "pass" for x in sp["sent"]), sp
    # the window with the AI's decisions is open ⇒ the playback stays put (it says so)
    assert sp["withWindow"] == [], sp


def test_the_line_in_the_middle_opens_the_progress_bar(tmp_path):
    """中间那行「回放中…」能点：点开进度条，跳到想看的那一手。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    sk = by_phase["seek"]
    assert sk["canClick"] is True, sk          # the line reacts to a click
    assert sk["hasSlider"] is True, sk          # and the progress bar is there
    assert {"action": "tape_seek", "to": 25} in sk["sent"], sk


def test_the_cards_a_player_has_left_stand_in_the_columns_of_their_arrangement(tmp_path):
    """桌上每个人剩下的牌按**牌型**分列摆（炸弹一列、顺子一列…），
    不是按点数排成一条 —— 每一列的第一张离前一张远一点，看得出是怎么分的。
    回放里**四家是同一种画法**：摊开的几行牌，不是玩牌界面那套竖着叠的牌列。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    cards = by_phase["columns"]["cards"]
    assert cards, by_phase["columns"]
    types = [c["t"] for c in cards]
    # the four 5s are a bomb: they stand together
    i = types.index(12)
    assert types[i:i + 4] == [12, 13, 14, 15], types
    # the first card of a column stands a little further away from the cards before it,
    # the cards behind it do not
    assert cards[i]["gap"] is True, cards[i]
    assert not any(c["gap"] for c in cards[i + 1:i + 4]), cards[i:i + 4]
    assert any(c["gap"] for c in cards), cards
    # the hand at the bottom (the south player's) is drawn **the same way** as the others
    col = by_phase["columns"]
    assert col["bottom"] == len(cards), col
    assert col["bottomRows"] >= 1, col
    assert col["bottomRows"] == col["northRows"], col
    # 桌上别人手里的牌**不写牌型标签**（标签占地方，牌才是要紧的）
    assert col["tags"] == [], col


def test_the_hand_at_the_bottom_is_as_big_as_the_played_cards(tmp_path):
    """桌面回放：底部那家（南家）手里剩下的牌**放大到出牌区那么大**，
    其它三家的手牌还是座位上那种小牌（用户 2026-12-20）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    col = by_phase["columns"]
    # 底部那手牌：和出牌区（.card.p）一样大
    assert col["bottomSizes"] == ["p"], col
    # 其它三家：**不变**，还是座位上那种小牌（.card.m）
    assert col["northSizes"] == ["m"], col


def test_the_hand_at_the_bottom_uses_the_size_of_the_played_cards():
    """底部那手牌的尺寸**跟着出牌区走**（--pcw / --pch）——
    牌距（--adv）和行数都按那个大小算（前端读 --mcw）。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)

    def bodies(selector):
        return [body.strip() for sel, body in rules if sel.strip() == selector]

    # 出牌区（.zone 里的牌）用 --pcw / --pch
    assert "--cw: var(--pcw)" in " ".join(bodies(".card.p")[0].split()), bodies(".card.p")
    # 底部那手牌：把 --mcw / --mch 换成出牌区的大小
    box = " ".join(" ".join(b.split()) for b in bodies(".hand-wrap > .replay-hand"))
    assert "--mcw: var(--pcw)" in box, box
    assert "--mch: var(--pch)" in box, box


def test_the_cards_of_the_others_fit_in_two_rows():
    """别人手里剩下的牌**两行之内**摆得下。

    （行数是**算出来**的：replay.js::splitRows 按座位给的宽度把列切成两行，牌叠得
    够紧才放得下 —— 不是碰运气。算得对不对见 tests/test_web_replay_layout.py。）"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)

    def bodies(selector):
        return [body.strip() for sel, body in rules if sel.strip() == selector]

    assert ".mini-hand .mini-tag" not in plain, "the mini hand still has labels on it"
    # the cards lie over each other: only half of a card shows
    m = re.search(r"margin-right:\s*calc\(var\(--mcw\)\s*\*\s*(-?[\d.]+)\)", bodies(".mini-hand .card")[0])
    assert m, "the cards of the mini hand do not lie over each other"
    overlap = float(m.group(1))
    assert overlap <= -0.5, "the cards of the mini hand take too much room"
    # the last card of a column stops earlier: the next column starts further away
    m = re.search(r"margin-right:\s*calc\(var\(--mcw\)\s*\*\s*(-?[\d.]+)\)", bodies(".mini-hand .card.end")[0])
    assert m, "the columns of the mini hand are not told apart"
    end = float(m.group(1))
    # the room for the east and west players: the seat gives the width (--mh-w) — the
    # frontend reads it to work out how many rows the cards take
    seat = " ".join(bodies(".seat.left, .seat.right")[0].split())
    # the width follows the screen (a big screen ⇒ a wider hand), but it is never
    # narrower than the 190px it always had
    assert "--mh-w: min(240px, max(190px, 19vw))" in seat, seat
    # the rows themselves: a line of cards per row, at most two rows
    assert ".mini-hand.rows" in plain, "the rows of the mini hand are not there"
    assert ".mini-row" in plain, "a line of cards is not there"
    # the width the mini hand gets is the one of its seat
    hand = " ".join(bodies(".mini-hand")[0].split())
    assert "max-width: var(--mh-w, 300px)" in hand, hand


def test_the_columns_come_from_the_hand_the_round_started_with(tmp_path):
    """回放里剩下的牌按**开局时**那一手摆：打出去的牌从原来那一列里去掉，
    那一列的位置不动 —— 重新理一遍的话，位置会乱（拆散的牌会跑到后面去）。

    （这是出牌历史还没送到时的**过渡**摆法；历史到了以后摆的是逆推出来的理法，
     见下面的 test_the_layout_comes_from_the_play_history。）"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    cards = by_phase["frozen"]["cards"]
    # 顺子拆了一手之后剩下的四张还在原来那一列 ⇒ 排在前面
    assert cards[:4] == [12, 20, 24, 28], cards
    # 对子还是对子，排在后面
    assert cards[4:] == [32, 33], cards


def test_the_layout_comes_from_the_play_history(tmp_path):
    """出牌历史到了以后，手牌按**逆推出来的理法**摆：打过的那一手就是一列，
    剩下的牌（他一直留着的）排在后面 —— 摆的是他当时摆的样子，不是引擎觉得
    最好的摆法。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    cards = by_phase["inferred"]["cards"]
    # 顺子（打过的那一手）在前面，对子（没打出去的）在后面
    assert cards == [12, 16, 20, 24, 28, 32, 33], cards


def test_the_playback_notice_stands_in_the_middle_of_the_table(tmp_path):
    """回放时「回放中…」在桌面中央那个矩形里（操作栏空着），四家的出牌区围着
    那个矩形摆；南家的头像留在座位上（手牌的上面），不挪到操作栏前面。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    c = by_phase["center"]
    assert "回放中" in c["boxText"], c
    assert "playback" in c["boardClass"], c
    assert c["barEmpty"], c            # the action bar has nothing to do
    assert not c["southInSlot"], c    # the south player's chip stays at its seat


def test_the_play_areas_are_drawn_around_the_centre_rectangle():
    """四家的出牌区围着中央那个矩形（**玩牌界面和回放一个机制**）：
    南、北紧靠矩形的下、上边（横着居中）；东、西从矩形的右、左边开始
    （往各自手牌那边伸，竖着和矩形的中心对齐）。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)

    def bodies(selector):
        return [body.strip() for sel, body in rules if sel.strip() == selector]

    # the rectangle itself: the size comes from the CSS (the JS puts the zones around it)
    box = bodies(".center-box")[0]
    assert "var(--rect-w" in box and "var(--rect-h" in box, box
    # it is shown on the table itself — not only during the playback
    assert bodies(".board .center-box"), "the rectangle is never shown"
    # the south and the north: against the top and the bottom edge of the rectangle
    top = bodies(".zone.top")[0]
    bottom = bodies(".zone.bottom")[0]
    assert "bottom: calc(50% + var(--rect-h) / 2" in top, top
    assert "top: calc(50% + var(--rect-h) / 2" in bottom, bottom
    assert "translateX(-50%)" in top and "translateX(-50%)" in bottom, (top, bottom)
    # the east and the west: from the right and the left edge of the rectangle, in the
    # middle of it vertically
    east = bodies(".zone.right")[0]
    west = bodies(".zone.left")[0]
    assert "left: calc(50% + var(--rect-w) / 2" in east, east
    assert "right: calc(50% + var(--rect-w) / 2" in west, west
    for body in (east, west):
        assert "top: 50%" in body, body
        assert "translateY(-50%)" in body, body
    # the south player's chip: at the bottom in the middle, next to their own cards
    # (that one is the playback's: on the table the chip stays where it is)
    chip = bodies(".board.playback .seat.bottom")[0]
    assert "left: 50%" in chip and "translateX(-50%)" in chip, chip


def test_the_playback_ends_on_a_screen_that_goes_back_to_the_home_page(tmp_path):
    """回放完了：停在「完成」那一屏（结算那屏）——
    没有「下一局」（不自动开下一局），关掉它就回首页（不去别的对局）。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    d = by_phase["done"]
    assert d["screen"], d
    assert d["btnTexts"], d
    # no 「下一局」 — the playback does not go on to the next round
    assert not any("下一局" in t for t in d["btnTexts"]), d["btnTexts"]
    # 「回首页」 is there, and so is the ✕ in the corner
    assert any("回首页" in t for t in d["btnTexts"]), d["btnTexts"]
    assert d["closeBtn"] >= 1, d


def test_the_completion_screen_shows_even_without_a_result(tmp_path):
    """录像放完了，这一局却没有结果（录像是断的）⇒ 也有一屏「回放完成」。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    assert by_phase["tapedone"]["found"], by_phase["tapedone"]


def test_the_counter_and_the_play_statistics_are_open_during_the_playback(tmp_path):
    """回放的时候记牌器和出牌统计**一直开着**（回放就是来看牌的），
    每一手都在更新。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    d = by_phase["done"]
    assert d["counter"], d
    assert d["stats"], d


def test_the_east_and_west_plays_grow_towards_their_own_players():
    """东、西两家的出牌区**从中央那个矩形的边开始**往各自那头伸 ——
    西家的牌往左伸（牌子贴着矩形），东家的往右伸。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)

    def bodies(selector):
        return [body.strip() for sel, body in rules if sel.strip() == selector]

    left, right = bodies(".zone.left"), bodies(".zone.right")
    # the west: its right edge is the left edge of the rectangle
    assert "right: calc(50% + var(--rect-w) / 2" in left[0], left[0]
    assert "align-items: flex-end" in left[0], left[0]
    # the east: its left edge is the right edge of the rectangle
    assert "left: calc(50% + var(--rect-w) / 2" in right[0], right[0]
    assert "align-items: flex-start" in right[0], right[0]


def test_the_east_and_west_plays_stand_in_the_middle_of_the_centre_rectangle():
    """四家的出牌区围着中央那个矩形：北家在它的上面、南家在它的下面（各留一点空当），
    东、西和它的中间对齐 —— 四家的牌围成一圈，不是散在四个角上。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)

    def bodies(selector):
        return [body.strip() for sel, body in rules if sel.strip() == selector]

    # the rectangle: its height and the room left around it
    # (the size of the rectangle comes from :root — the device profile writes it there,
    #  the CSS keeps a fallback for the moment before the javascript runs)
    root = bodies(":root")[0]
    rect_h = int(re.search(r"--rect-h:\s*([0-9]+)px", root).group(1))
    board = bodies(".board")[0]
    gap = int(re.search(r"--rect-gap:\s*([0-9]+)px", board).group(1))
    assert rect_h > 0 and gap > 0, (rect_h, gap)
    # the north stands right above the rectangle, the south right below it
    assert "bottom: calc(50% + var(--rect-h) / 2 + var(--rect-gap))" in bodies(".zone.top")[0]
    assert "top: calc(50% + var(--rect-h) / 2 + var(--rect-gap))" in bodies(".zone.bottom")[0]
    # the east and the west stand in the middle of it (vertically)
    for sel in (".zone.left", ".zone.right"):
        body = bodies(sel)[0]
        assert "top: 50%" in body, body
    # and the numbers really are one gap away from the rectangle — for every table height
    for height in (500, 600, 700):
        rect_top = height / 2 - rect_h / 2
        rect_bottom = height / 2 + rect_h / 2
        north_bottom = height - (height / 2 + rect_h / 2 + gap)
        south_top = height / 2 + rect_h / 2 + gap
        assert abs(north_bottom - (rect_top - gap)) < 0.01, (height, north_bottom, rect_top)
        assert abs(south_top - (rect_bottom + gap)) < 0.01, (height, south_top, rect_bottom)
        # the east and the west are level with the middle of the rectangle
        assert abs(height / 2 - (rect_top + rect_bottom) / 2) < 0.01, height


# ------------------------------------------------------------------ 回放：手牌开关 + 出过的牌
def test_every_player_has_a_switch_for_their_hand_during_the_playback(tmp_path):
    """回放时每家的图标旁边有一个复选框：勾上就摆出这家的手牌。

    默认只有**真人**是勾上的（AI 的牌想看的时候自己点开）—— 勾没勾看的是
    **录像里**那个座位是真人还是 AI，不是桌上现在坐的是谁。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["toggle"]
    # every seat has a checkbox and an eye
    assert p["boxes"] == [True, False, False, True], p      # 录像里：真人、AI、AI、真人
    assert p["eyes"] == [True, True, True, True], p
    # and the hands follow the checkboxes: the humans' cards are on the table, the AIs' are not
    assert p["handsOn"]["south"] > 0, p      # 南家的手牌画在桌子下面那个盒子里
    assert p["handsOn"]["west"] > 0, p
    assert p["handsOn"]["east"] == 0, p
    assert p["handsOn"]["north"] == 0, p


def test_the_switch_shows_and_hides_the_hand_of_that_player(tmp_path):
    """勾上 AI 的那家 ⇒ 它的手牌摆出来；取消真人那家 ⇒ 收起来。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["toggle"]
    assert p["eastAfter"] > 0, p        # AI 那家勾上了 ⇒ 牌出来了
    assert p["northAfter"] == 0, p      # 真人那家取消了 ⇒ 牌收起来了


def test_the_eye_button_shows_the_cards_that_player_has_played(tmp_path):
    """眼睛按钮弹出来的是「他出过的牌」，按出牌顺序排。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["plays"]
    assert p["rows"] == 2, p            # 东家出了两手（南家/北家的不算他的）
    assert "录像里的东家" in p["text"], p     # 写的是录像里的名字
    assert "单张 2" in p["text"] and "单张 3" in p["text"], p
    # the cards of the two plays, in the order they were played
    assert p["cards"] == [3, 5], p
    # the little window stands somewhere (near the picture)
    assert p["pos"] and p["pos"]["left"] is not None, p


def test_the_window_of_the_played_cards_closes_when_you_click_outside_of_it(tmp_path):
    """点小窗口外面 ⇒ 关掉它；再点眼睛按钮 ⇒ 也收起来。"""
    got = run_table(tmp_path)
    by_phase = {g["phase"]: g for g in got}
    p = by_phase["plays"]
    assert p["afterOutside"] == 0, p    # 点外面 ⇒ 关了
    assert p["openedAgain"] == 1, p     # 再点眼睛 ⇒ 又出来
    assert p["closedAgain"] == 0, p     # 再点一下 ⇒ 收起来
