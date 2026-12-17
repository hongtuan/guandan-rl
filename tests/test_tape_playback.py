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
    assert "on: !(S.s && S.s.tape_paused)" in src, "the button does not toggle"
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
                      this.listeners = {}; this.value = 0; }
  get childNodes() { return this.children; }
  get title() { return this.attrs.title || ''; }
  set title(v) { this.attrs.title = v; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  append(...nodes) { for (const n of nodes) if (n) this.children.push(n); }
  replaceChildren(...nodes) { this.children = nodes.filter(Boolean); }
  remove() {}
  focus() {}
  setSelectionRange() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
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
  getElementById: () => null,
  addEventListener: () => {},
  removeEventListener: () => {},
  body: new N('body'),
  documentElement: new N('html'),
  elementFromPoint: () => null,
  activeElement: null,
  hidden: false,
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
    if (found) return;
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
process.exit(0);
"""

MODULES = ["cards", "tribute", "history", "sound", "util", "reveal", "comment", "why",
           "i18n", "lang_main", "lang_table", "lang_train"]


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
