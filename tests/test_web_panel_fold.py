"""记牌器和出牌统计**可以折叠**（小屏幕上它们占的地方不小）。

两个面板各有一个小箭头（图像按钮）：
- 记牌器：面板顶上那一行（左边是箭头，右边是名字）；
- 出牌统计：标题那一行的右边。

点一下 ⇒ 面板收起来（只剩那个小按钮，表格不画了）；再点一下 ⇒ 展开。
收起来这件事**记着**（下次开桌还是收起来的）。

这些用例用 node 真跑一遍前端（那个 DOM 桩够画整张牌桌）。
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from test_tape_playback import STUB, _modules

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
CSS = os.path.join(os.path.dirname(JS_DIR), "css", "app.css")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark_node = pytest.mark.skipif(not node, reason="node is not installed")


def source(name: str) -> str:
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def css() -> str:
    with open(CSS, encoding="utf-8") as f:
        return f.read()


CHECK = """
const { mountTable } = await import(process.argv[2]);

// the storage remembers what was put into it (the folded state is remembered)
const store = {};
globalThis.localStorage = {
  getItem: (k) => (k in store ? store[k] : null),
  setItem: (k, v) => { store[k] = String(v); },
  removeItem: (k) => { delete store[k]; },
};

// the socket of the table (the stub only has to remember what was sent)
globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.readyState = 1; globalThis.__ws = this; }
  send(d) {}
  close() { this.readyState = 3; }
};

const app = document.createElement('div');
mountTable(app, 'testroom', true);
await new Promise((r) => setTimeout(r, 50));

function state(over) {
  return Object.assign({
    type: 'state', seq: 1, room: 'testroom', mode: 'real', length: 'quick',
    points: [0, 0], think: 'fast', scoring: 'none', totals: [0, 0], status: 'playing',
    you: -1, phase: 1, current: 0, level: 0, wild: 0, team_level: [0, 0], banker: 0,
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
    tape: true, tape_paused: false, tape_ai: [], last_move: null, limited: false,
    played: [[], [], [], []], leads: [0, 1, 0, 1], kind_counts: [[], [], [], []],
    bombs: [], multiplier: 1,
  }, over || {});
}
function feed(s) { globalThis.__ws.onmessage({ data: JSON.stringify(s) }); }

// every node with that class
function findAll(root, cls) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (String(n.className || '').split(' ').includes(cls)) out.push(n);
    for (const c of n.children || []) walk(c);
  };
  walk(root);
  return out;
}
function byClass(cls) { return findAll(app, cls)[0] || null; }
function buttonsIn(el) {
  const out = [];
  const walk = (n) => {
    if (!n) return;
    if (n.tagName === 'BUTTON') out.push(n);
    for (const c of n.children || []) walk(c);
  };
  if (el) walk(el);
  return out;
}
function titleOf(el) { return el.attrs && el.attrs.title ? el.attrs.title : ''; }
// the table inside the panel (the numbers that are drawn)
function tableIn(el) {
  let found = null;
  const walk = (n) => {
    if (found || !n) return;
    if (n.tagName === 'TABLE') { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(el);
  return found;
}

// ---- 1. the playback: both panels are open, each with its own little arrow
feed(state({ seq: 2 }));
const counter = byClass('counter');
const plays = byClass('plays');
const counterBtn = buttonsIn(counter).find((b) => String(b.className || '').includes('counter-toggle'));
const playsBtn = buttonsIn(plays).find((b) => String(b.className || '').includes('plays-toggle'));
console.log(JSON.stringify({
  phase: 'open',
  counterOpen: !!counter, playsOpen: !!plays,
  counterBtn: !!counterBtn, playsBtn: !!playsBtn,
  counterTable: !!tableIn(counter), playsTable: !!tableIn(plays),
  counterTitle: counterBtn ? titleOf(counterBtn) : '',
  playsTitle: playsBtn ? titleOf(playsBtn) : '',
  counterExpanded: counterBtn ? counterBtn.getAttribute('aria-expanded') : null,
}));

// ---- 2. fold the counter: the table is gone, only the arrow is left
counterBtn.listeners.click[0]({ stopPropagation() {} });
const counter2 = byClass('counter');
console.log(JSON.stringify({
  phase: 'counter-folded',
  folded: String(counter2.className || '').includes('folded'),
  table: !!tableIn(counter2),
  title: titleOf(buttonsIn(counter2).find((b) => String(b.className || '').includes('counter-toggle'))),
  expanded: buttonsIn(counter2).find((b) => String(b.className || '').includes('counter-toggle'))
    .getAttribute('aria-expanded'),
  stored: store.gd_counterFold,
}));

// ---- 3. and open it again
buttonsIn(byClass('counter')).find((b) => String(b.className || '').includes('counter-toggle'))
  .listeners.click[0]({ stopPropagation() {} });
console.log(JSON.stringify({
  phase: 'counter-open',
  folded: String(byClass('counter').className || '').includes('folded'),
  table: !!tableIn(byClass('counter')),
  stored: store.gd_counterFold,
}));

// ---- 4. fold the play statistics: its table is gone too
playsBtn.listeners.click[0]({ stopPropagation() {} });
const plays2 = byClass('plays');
console.log(JSON.stringify({
  phase: 'plays-folded',
  folded: String(plays2.className || '').includes('folded'),
  table: !!tableIn(plays2),
  title: titleOf(buttonsIn(plays2).find((b) => String(b.className || '').includes('plays-toggle'))),
  stored: store.gd_statsFold,
}));

// ---- 5. open it again
buttonsIn(byClass('plays')).find((b) => String(b.className || '').includes('plays-toggle'))
  .listeners.click[0]({ stopPropagation() {} });
console.log(JSON.stringify({
  phase: 'plays-open',
  folded: String(byClass('plays').className || '').includes('folded'),
  table: !!tableIn(byClass('plays')),
}));

// ---- 6. the panels come back the way they were left (the state is remembered)
feed(state({ seq: 3 }));
console.log(JSON.stringify({
  phase: 'again',
  counterTable: !!tableIn(byClass('counter')),
  playsTable: !!tableIn(byClass('plays')),
}));

process.exit(0);
"""


def run_table(tmp_path):
    table = _modules(tmp_path)
    script = tmp_path / "check_fold.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(table)], capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = []
    for line in res.stdout.strip().splitlines():
        line = line.strip()
        if line.startswith("{"):
            out.append(json.loads(line))
    return {g["phase"]: g for g in out}


# ------------------------------------------------------------------ the panels really fold
def test_both_panels_have_a_little_arrow_of_their_own(tmp_path):
    """回放的时候两个面板都开着 ⇒ 各有一个小箭头（图像按钮）。"""
    got = run_table(tmp_path)
    p = got["open"]
    assert p["counterOpen"] and p["playsOpen"], p
    assert p["counterBtn"], "the counter has no button of its own"
    assert p["playsBtn"], "the play statistics have no button of their own"
    # the tables are there while they are open
    assert p["counterTable"] and p["playsTable"], p
    # the button says what it does
    assert p["counterTitle"] == "折叠记牌器", p
    assert p["playsTitle"] == "折叠出牌统计", p
    assert p["counterExpanded"] == "true", p


def test_the_counter_can_be_folded_away_and_opened_again(tmp_path):
    """记牌器：点一下收起来（表格不画了），再点一下展开。"""
    got = run_table(tmp_path)
    folded = got["counter-folded"]
    assert folded["folded"] is True, folded
    assert folded["table"] is False, "the table is still there"
    assert folded["title"] == "展开记牌器", folded
    assert folded["expanded"] == "false", folded
    # the state is remembered (the next table comes up the same way)
    assert folded["stored"] == "true", folded
    opened = got["counter-open"]
    assert opened["folded"] is False, opened
    assert opened["table"] is True, "the table did not come back"
    assert opened["stored"] == "false", opened


def test_the_play_statistics_can_be_folded_away_and_opened_again(tmp_path):
    """出牌统计：一样的（这个面板比记牌器还高，小屏幕上更占地方）。"""
    got = run_table(tmp_path)
    folded = got["plays-folded"]
    assert folded["folded"] is True, folded
    assert folded["table"] is False, "the table is still there"
    assert folded["title"] == "展开出牌统计", folded
    assert folded["stored"] == "true", folded
    opened = got["plays-open"]
    assert opened["folded"] is False, opened
    assert opened["table"] is True, "the table did not come back"


def test_the_panels_come_back_the_way_they_were_left(tmp_path):
    """记着的：下一个状态来了，面板还是刚才那样。"""
    got = run_table(tmp_path)
    assert got["again"]["counterTable"] is True, got["again"]
    assert got["again"]["playsTable"] is True, got["again"]


# ------------------------------------------------------------------ the source and the styles
def test_the_arrow_is_an_image_button():
    """折叠/展开用的是一个图像按钮（一个 svg 的小箭头），不是文字。"""
    src = source("table.js")
    icon = re.search(r"const FOLD_ICON = (.*?);\n", src, re.S)
    assert icon, "the icon is not defined"
    assert "<svg" in icon.group(1), "the icon is not an svg"
    # the arrow turns to the right once the panel is folded
    assert "panel-toggle" in src
    assert "toggleCounterFold" in src and "toggleStatsFold" in src
    # the two panels have their own state, and it is remembered
    assert "pref.set('counterFold', S.counterFold)" in src
    assert "pref.set('statsFold', S.statsFold)" in src
    assert "S.counterFold = !S.counterFold" in src
    assert "S.statsFold = !S.statsFold" in src


def test_the_folded_panels_take_no_room():
    """收起来了 ⇒ 表格不画了（CSS 里藏起来），面板只剩那个小按钮。"""
    c = css()
    assert re.search(r"\.counter\.folded \.counter-body[^{]*\{[^}]*display:\s*none", c), \
        "the counter's table is still there when it is folded"
    assert re.search(r"\.plays\.folded table[^{]*\{[^}]*display:\s*none", c), \
        "the play statistics' table is still there when it is folded"
    # the counter's panel does not take clicks (pointer-events: none) ⇒ the arrow has to ask for them
    assert re.search(r"\.panel-toggle \{[^}]*pointer-events:\s*auto", c), \
        "the arrow cannot be clicked (the panel does not take clicks)"
    assert re.search(r"\.panel-toggle\.folded svg \{[^}]*rotate\(-90deg\)", c), \
        "the arrow does not turn when the panel is folded"
    # the arrow has a size of its own
    assert re.search(r"\.panel-toggle svg \{[^}]*width:[^}]*\}", c)


def test_the_folded_state_is_remembered_in_the_preferences():
    """记牌器和出牌统计各自的折叠状态存在本机（pref）。"""
    src = source("table.js")
    assert "counterFold: pref.get('counterFold', false)" in src
    assert "statsFold: pref.get('statsFold', false)" in src


def test_the_new_text_is_translated():
    """新加的四个字要有英文（界面语言写死中文，但词典还留着）。"""
    known = set(re.findall(r"'([^']+)'\s*:", source("lang_table.js")))
    for text in ("折叠记牌器", "展开记牌器", "折叠出牌统计", "展开出牌统计"):
        assert text in known, f"{text!r} has no English translation"
