"""The 复盘 window: the cards a player still holds must be the ones the count says.

掼蛋 is played with two decks, so the same card (the same rank and suit) can be in a hand
twice. The replay used to look at the cards as a set ("is this card still there?"), so a
card that had been played stayed on the table as long as its twin was still held — the
hand showed one card too many.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark = pytest.mark.skipif(not node, reason="node is not installed")

# a DOM stub with enough for the review window (util.js's h() and modal())
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; this.dataset = {};
                      this.classList = {
                        add: (c) => { if (!this.className.split(' ').includes(c)) this.className = (this.className + ' ' + c).trim(); },
                        remove: (c) => { this.className = this.className.split(' ').filter((x) => x !== c).join(' '); },
                      };
                      this.listeners = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  append(...nodes) { for (const n of nodes) if (n) this.children.push(n); }
  replaceChildren(...nodes) { this.children = nodes.filter(Boolean); }
  querySelector(sel) {
    const want = String(sel).replace(/^[.]/, '');
    let found = null;
    const walk = (n) => {
      if (found) return;
      if (String(n.className || '').split(' ').includes(want)) { found = n; return; }
      for (const c of n.children || []) walk(c);
    };
    for (const c of this.children || []) walk(c);
    return found;
  }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  remove() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
  focus() {}
  setSelectionRange() {}
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: () => ({ children: [], appendChild() {}, firstChild: { remove() {} } }),
  addEventListener: () => {},
  removeEventListener: () => {},
  body: new N('body'),
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }) };
"""

# the review window of a record whose seat 2 holds two copies of the 2 of diamonds (id 3)
# and plays one of them
CHECK = """
const { openReview } = await import(process.argv[2]);
const cardsMod = await import(process.argv[3]);

const hands = {
  '0': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
  '1': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
  '2': [3, 3, 12, 13, 14, 15, 8, 9, 10, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34, 36, 52, 53],
  '3': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
};
const rec = {
  format: 'guandan-round-record', version: 1, level: 0, level_name: '2', match_no: 1, round_no: 1,
  created_at: '2026-12-14T17:51:31',
  seats: [{ seat: 0, name: '玩家' }, { seat: 1, name: 'AI 东' }, { seat: 2, name: 'AI 北' }, { seat: 3, name: 'AI 西' }],
  hands,
  moves: [
    { seat: 2, kind: 1, cards: [3], desc: '单张 2', pass: false, trick: 0 },
    { seat: 0, kind: 0, cards: [], desc: '过', pass: true, trick: 0 },
  ],
};

openReview(rec);

// jump to the step after the play (the slider drives the replay)
function sliderOf() {
  let found = null;
  const walk = (n) => {
    if (found) return;
    if (n.attrs && n.attrs.type === 'range') { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return found;
}
const slider = sliderOf();
slider.value = 1;
slider.oninput();

// walk the DOM: the seat with dataset.p and its cards
function seat(p) {
  let found = null;
  const walk = (el) => {
    if (el.dataset && el.dataset.p !== undefined && String(el.dataset.p) === String(p)) found = el;
    for (const c of el.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return found;
}
function cardsOf(el) {
  const out = [];
  const walk = (n) => {
    if (n.classList && n.className && String(n.className).includes('card') && n.dataset && n.dataset.t !== undefined) {
      out.push(n);
    }
    for (const c of n.children || []) walk(c);
  };
  walk(el);
  return out;
}
function countOf(el) {
  let out = '';
  const walk = (n) => {
    if (n.className === 'count') out = n.text;
    for (const c of n.children || []) walk(c);
  };
  walk(el);
  return out;
}

const s2 = seat(2);
const cards = cardsOf(s2);
const visible = cards.filter((c) => c.style.display !== 'none');

// the cards in the order they are shown, and which of them start a new kind
const shown = [];
{
  const walk = (n) => {
    if (String(n.className || '').includes('card') && n.dataset && n.dataset.t !== undefined) {
      shown.push({ t: +n.dataset.t, gap: String(n.className || '').split(' ').includes('gap') });
      return;
    }
    for (const c of n.children || []) walk(c);
  };
  walk(s2);
}
// what the arrangement says: the same order, and the same cards start a new kind
const left = rec.hands['2'].slice();
left.splice(left.indexOf(3), 1);          // seat 2 played one 3 of diamonds
const groups = cardsMod.arrangeHand(left, rec.level).filter((g) => g.cards && g.cards.length);
const expect = [];
groups.forEach((g, gi) => {
  const before = groups[gi - 1];
  g.cards.forEach((t, i) => {
    expect.push({ t, gap: i === 0 && !!before && before.kind !== g.kind });
  });
});
console.log(JSON.stringify({
  drawn: cards.length, visible: visible.length, count: countOf(s2),
  types: visible.map((c) => c.dataset.t),
  shown, expect,
}));
"""

RECORD = """
  '2': [3, 3, 12, 13, 14, 15, 8, 9, 10, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34, 36, 52, 53],
"""


def _modules(tmp_path):
    """The javascript modules the review window needs, with the language stubbed out."""
    util = tmp_path / "util.mjs"
    src = open(os.path.join(JS_DIR, "util.js"), encoding="utf-8").read()
    util.write_text(src.replace("import { T, tr } from './i18n.js';",
                                "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const tr = (s) => s;"))
    cards = tmp_path / "cards.mjs"
    csrc = open(os.path.join(JS_DIR, "cards.js"), encoding="utf-8").read()
    cards.write_text(csrc.replace("import { T, isEn } from './i18n.js';",
                                  "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const isEn = false;"))
    why = tmp_path / "why.mjs"
    wsrc = open(os.path.join(JS_DIR, "why.js"), encoding="utf-8").read()
    why.write_text(wsrc.replace("import { T, tr } from './i18n.js';",
                                "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const tr = (s) => s;"))
    comment = tmp_path / "comment.mjs"
    msrc = open(os.path.join(JS_DIR, "comment.js"), encoding="utf-8").read()
    comment.write_text(msrc.replace("import { T, tr } from './i18n.js';",
                                    "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const tr = (s) => s;")
                               .replace("from './util.js';", "from './util.mjs';"))
    history = tmp_path / "history.mjs"
    hsrc = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    history.write_text(hsrc.replace("import { T, tr } from './i18n.js';",
                                    "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const tr = (s) => s;")
                            .replace("from './cards.js';", "from './cards.mjs';")
                            .replace("from './why.js';", "from './why.mjs';")
                            .replace("from './comment.js';", "from './comment.mjs';")
                            .replace("import { api, toast, h, modal } from './util.js';",
                                     "import { api, toast, h, modal } from './util.mjs';"))
    return util, cards, history, why


def run(tmp_path):
    util, cards, history, _ = _modules(tmp_path)
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(history), str(cards)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_cards_are_shown_by_the_kind_of_combination(tmp_path):
    """The cards of a player stand in the order of the kinds: a bomb together, then a
    full house, and the first card of a new kind a little further away."""
    got = run(tmp_path)
    shown = got["shown"]
    expect = got["expect"]
    assert shown, got
    # the cards are in the order of the arrangement
    assert [c["t"] for c in shown] == [c["t"] for c in expect], shown
    # and the same cards start a new kind of combination
    assert [c["gap"] for c in shown] == [c["gap"] for c in expect], shown
    # the four 5s are a bomb and stand together
    types = [c["t"] for c in shown]
    assert 12 in types and 13 in types and 14 in types and 15 in types, types
    i = types.index(12)
    assert types[i:i + 4] == [12, 13, 14, 15], types


def test_the_hand_shows_as_many_cards_as_the_count_says(tmp_path):
    """One copy of the 2 of diamonds was played: only one copy may stay on the table."""
    got = run(tmp_path)
    assert got["count"] == "26", got          # 27 cards, one played
    assert got["visible"] == 26, got          # and 26 cards are drawn
    assert got["drawn"] == 26, got            # only the cards that are left are drawn


def test_the_review_window_is_a_modal_with_a_close_button_in_the_corner():
    """复盘是真正的模态：点外面不关，只能点右上角的 ✕ 或者按 ESC。"""
    src = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    review = src[src.index("export function openReview"):src.index("// 把手里的记录放回牌桌")]
    assert "dismissible: false" in review, "the window can be closed by clicking outside"
    assert "class: 'modal-x'" in review, "there is no close button in the corner"
    assert "e.key === 'Escape'" in review, "the ESC key does not close the window"
    # the button at the bottom is gone (the one in the corner is the only way out)
    assert "onclick: () => m.close() }, T('关闭')" not in review, \
        "the window still has a close button at the bottom"


def test_the_record_list_has_a_replay_button():
    """首页的牌局记录里多一个「重玩」：开一桌新牌桌，把这一局摆回去重新打一遍。"""
    hist = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    assert "opts.onReplay" in hist, "the record list has no replay button"
    assert "T('重玩')" in hist, "the replay button has no name"
    main = open(os.path.join(JS_DIR, "main.js"), encoding="utf-8").read()
    assert "async function replayRecord" in main, "there is no handler for the replay button"
    assert "replay: true" in main, "the round is played back instead of played again"
    assert "onReplay: replayRecord" in main, "the record list does not know about the replay button"


# ------------------------------------------------------------------ the AI's reasoning in the review
CHECK_WHY = """
const { openReview } = await import(process.argv[2]);

const hands = {
  '0': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
  '1': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
  '2': [3, 3, 12, 13, 14, 15, 8, 9, 10, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34, 36, 52, 53],
  '3': [0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34],
};
const rec = {
  format: 'guandan-round-record', version: 1, level: 0, level_name: '2', match_no: 1, round_no: 1,
  created_at: '2026-12-17T14:00:00',
  seats: [{ seat: 0, name: '玩家' }, { seat: 1, name: 'AI 东' }, { seat: 2, name: 'AI 北' }, { seat: 3, name: 'AI 西' }],
  hands,
  moves: [
    { i: 0, seat: 2, kind: 1, cards: [3], desc: '单张 2', pass: false, trick: 0 },
    { i: 1, seat: 0, kind: 0, cards: [], desc: '过', pass: true, trick: 0 },
  ],
  ai_log: [
    {
      i: 0, seat: 2, trick: 3,
      move: { kind: 1, key: 0, cards: [3], desc: '单张 2' },
      reason: { code: 'net' }, source: 'net',
      why: { value_kind: 'levels', q: 0.42, alt_q: 0.38, top_q: 0.42, gap: 0.04, count: 12,
             leading: true, mine: 27, opps: [26, 26], hands_after: 8, dead_after: 1,
             bombs_after: 0, sfs_after: 0 },
      alts: [],
    },
  ],
  notes: { '0': '这一步该过' },
};

openReview(rec);

function sliderOf() {
  let found = null;
  const walk = (n) => {
    if (found) return;
    if (n.attrs && n.attrs.type === 'range') { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return found;
}
const slider = sliderOf();
slider.value = 1;
slider.oninput();

function textOf(cls) {
  let out = '';
  const walk = (n) => {
    if (String(n.className || '') === cls) {
      const inside = (m) => {
        if (m.text) out += m.text + '\\n';
        for (const c of m.children || []) inside(c);
      };
      for (const c of n.children || []) inside(c);
      return;
    }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return out;
}
function ownText(cls) {
  let out = '';
  const walk = (n) => {
    if (String(n.className || '') === cls) { out = n.text || ''; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return out;
}
function valueOf(cls) {
  let out = null;
  const walk = (n) => {
    if (out !== null) return;
    if (String(n.className || '') === cls) { out = n.value; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return out;
}
console.log(JSON.stringify({ why: textOf('ai-why'), head: ownText('ai-head'), note: valueOf('note') }));
"""


def run_why(tmp_path):
    util, cards, history, _ = _modules(tmp_path)
    script = tmp_path / "check_why.mjs"
    script.write_text(STUB + CHECK_WHY)
    res = subprocess.run([node, str(script), str(history)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_review_shows_why_the_ai_played_that(tmp_path):
    """The step of the replay shows what the AI thought of its move."""
    got = run_why(tmp_path)
    why = got["why"]
    assert why, got
    assert "期望升级" in why, why
    assert "局势：" in why, why
    assert "手牌：" in why, why
    assert "AI 北" in got["head"], got
    assert "3 轮" in got["head"], got      # which trick it was


def test_the_review_shows_the_note_of_a_step(tmp_path):
    """The note a player wrote on a step is in the box of that step."""
    got = run_why(tmp_path)
    assert got["note"] == "这一步该过", got


# ------------------------------------------------------------------ back to the table
CHECK_PLAY = """
const { openReview } = await import(process.argv[2]);

const rec = {
  format: 'guandan-round-record', version: 1, level: 0, level_name: '2', match_no: 1, round_no: 1,
  created_at: '2026-12-17T14:00:00',
  seats: [{ seat: 0, name: '玩家' }, { seat: 1, name: 'AI 东' }],
  hands: { '0': [], '1': [], '2': [], '3': [] },
  moves: [{ i: 0, seat: 1, kind: 1, cards: [3], desc: '单张 2', pass: false, trick: 0 }],
};

// a device that is not sitting at any table: the window still has to offer the playback
let called = null;
openReview(rec, { onPlayBack: (body) => { called = body; } });

function byClass(cls) {
  let found = null;
  const walk = (n) => {
    if (found) return;
    if (String(n.className || '').split(' ').includes(cls)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(globalThis.document.body);
  return found;
}
const btn = byClass('modal-act');
const icon = btn ? (btn.html || '') : null;
const title = btn ? (btn.attrs && btn.attrs.title ? btn.attrs.title : '') : null;
if (btn && btn.listeners && btn.listeners.click) btn.listeners.click[0]({});
console.log(JSON.stringify({ has: !!btn, icon, title, called: !!called, content: called ? typeof called.content : null }));
process.exit(0);
"""


def run_play(tmp_path):
    util, cards, history, _ = _modules(tmp_path)
    script = tmp_path / "check_play.mjs"
    script.write_text(STUB + CHECK_PLAY)
    res = subprocess.run([node, str(script), str(history)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_record_list_can_play_a_round_back_without_a_table():
    """记录列表里的「回放」不再要求手上正好有这张桌：没有就开一桌新的放。"""
    hist = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    row = hist[hist.index("function historyRow"):hist.index("// The saved rounds, five on a page")]
    assert "T('回放')" in row, "the record list has no playback button"
    assert "opts.roomId ?" not in row, "the playback button needs a table"
    assert "playBackTo(" in row, "the playback button does not know where to play"
    main = open(os.path.join(JS_DIR, "main.js"), encoding="utf-8").read()
    assert "async function playBackRecord" in main, "there is no way to open a table for a playback"
    assert "onPlayBack: playBackRecord" in main, "the record list does not know about it"
    assert "host_plays: false" in main, "the device should only watch the playback"


def test_the_review_window_has_a_back_arrow_to_the_table(tmp_path):
    """复盘窗口的**左上角**有一个返回箭头：回到牌桌看这一局。

    它在窗框上（不在会滚动的内容里）—— 放在底下的按钮在矮屏上会被滚动条挡住。
    手上没有牌桌时也能用：开一桌新的放这一局。"""
    got = run_play(tmp_path)
    assert got["has"] is True, "the review window has no button to play the round back"
    assert "<svg" in (got["icon"] or ""), "the button is not an icon: %s" % got
    assert got["title"], "the arrow has no name"
    assert got["called"] is True, "the button does nothing"
    assert got["content"] == "string", "the record was not handed over"

    # the arrow sits in the top left corner of the frame (the ✕ is in the top right one)
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    act = re.search(r"\.modal-act \{[^}]*\}", css)
    assert act, "the arrow has no style of its own"
    assert "top: 10px" in act.group(0) and "left: 10px" in act.group(0), \
        "the arrow is not in the top left corner"
    assert "right:" not in act.group(0), "the arrow is still in the right corner"

    # and the button at the bottom of the window is gone (one button, not two)
    hist = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    review = hist[hist.index("export function openReview"):hist.index("// 把手里的记录放回牌桌")]
    assert "T('回放到牌桌')) : null" not in review, \
        "there is still a button at the bottom of the review window"


def test_the_review_window_fits_without_scrolling():
    """复盘窗口要放得下（不出滚动条）：牌桌不能吃掉所有高度，标题和间距都是紧的，
    点评框的按钮和输入框并排。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    board = re.search(r"\.rv-board \{[^}]*\}", css)
    assert board, "the review board has no style"
    assert "max-height" in board.group(0), "the board can take as much height as it likes"
    assert "min-height" in board.group(0), "the board could get too short for the cards"
    # the title of the window is smaller than the default one of the other windows
    title = re.search(r"\.review h2 \{[^}]*\}", css)
    assert title and "font-size" in title.group(0), "the title of the review is not smaller"
    # the note box: the button sits next to the text field (one row instead of two)
    assert ".note-row" in css, "the note box has no row of its own"
    src = open(os.path.join(JS_DIR, "comment.js"), encoding="utf-8").read()
    assert "note-row" in src, "the note box is not a row"
    # the alternatives are shortened in the review (the full list is in the decision log)
    hist = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    assert "whyLines(ent, 2)" in hist, "the review lists all the alternatives"
    # the lower part of the window (the AI's reasoning, the note, the controls) is
    # narrower than the window and centred
    bottom = re.search(r"\.review-bottom \{[^}]*\}", css)
    assert bottom, "the lower part of the review has no width of its own"
    assert "80%" in bottom.group(0), "the lower part is not narrower than the window"
    assert "auto" in bottom.group(0), "the lower part is not centred"
    assert "review-bottom" in hist, "the lower part is not used"
