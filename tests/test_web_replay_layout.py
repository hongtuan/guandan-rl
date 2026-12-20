"""复盘 / 桌面回放的手牌理法：**从出牌历史逆推**出来的那几列（web/js/replay.js）。

这个模块是纯函数（除了画牌那几行），所以直接用 node 驱动：
`inferLayout` 逆推理法，`handAt` 看某一手之后手里剩下什么，`splitRows`
把列摆成最多两行。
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

# a DOM stub with just enough for cards.js's cardEl()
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
  insertBefore(node, ref) {
    const i = this.children.indexOf(node);
    if (i >= 0) this.children.splice(i, 1);
    const j = this.children.indexOf(ref);
    if (j < 0) { this.children.push(node); return node; }
    this.children.splice(j, 0, node);
    return node;
  }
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
  querySelectorAll(sel) {
    const want = String(sel).replace(/^[.]/, '');
    const out = [];
    const walk = (n) => {
      if (String(n.className || '').split(' ').includes(want)) out.push(n);
      for (const c of n.children || []) walk(c);
    };
    for (const c of this.children || []) walk(c);
    return out;
  }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  remove() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
  focus() {}
  setSelectionRange() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  animate() { return { finished: Promise.resolve(), cancel() {}, play() {}, onfinish: null }; }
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

# The layout of one seat: the columns, and what is left of them at every step.
CHECK = """
const { inferLayout, playsOfSeat, handAt, splitRows, mergeSingles } =
  await import(process.argv[2]);

const moves = JSON.parse(process.argv[3]);
const pool = JSON.parse(process.argv[4]);
const level = Number(process.argv[5]);
const seat = Number(process.argv[6]);

const plays = playsOfSeat(moves, seat);
const layout = inferLayout(pool, plays, level);
// the columns, and what is left of the hand after every step
const steps = [];
for (let k = 0; k <= moves.length; k++) {
  const left = pool.slice();
  for (const m of moves.slice(0, k)) {
    if (m.pass || m.seat !== seat) continue;      // only this seat's own cards leave
    for (const c of (m.cards || [])) {
      const i = left.indexOf(c);
      if (i >= 0) left.splice(i, 1);
    }
  }
  const hand = handAt(layout, left, k);
  steps.push({
    groups: hand.groups.map((g) => ({ kind: g.kind, cards: g.cards })),
    miss: hand.miss,
    left: left.slice(),
  });
}
console.log(JSON.stringify({
  layout: layout.map((c) => ({ kind: c.kind, cards: c.cards, until: c.until })),
  steps,
}));
"""

# The rows the columns are drawn in: at most two, and they fit.
CHECK_ROWS = """
const { splitRows } = await import(process.argv[2]);
const groups = JSON.parse(process.argv[3]);
const width = Number(process.argv[4]);
const mcw = Number(process.argv[5]);
const r = splitRows(groups, width, mcw);
const size = (cols) => {
  let n = 0, extra = 0;
  cols.forEach((g, i) => { n += g.cards.length; extra += mcw * 0.2; if (i > 0) extra += 2; });
  return { n, extra };
};
console.log(JSON.stringify({
  rows: r.rows.map((row) => row.map((g) => ({ kind: g.kind, cards: g.cards }))),
  adv: r.adv,
  widths: r.rows.map((row) => size(row).n * r.adv + size(row).extra),
  cards: r.rows.map((row) => row.reduce((a, g) => a + g.cards.length, 0)),
}));
"""


def _modules(tmp_path):
    """The javascript modules, with the language stubbed out."""
    cards = tmp_path / "cards.mjs"
    csrc = open(os.path.join(JS_DIR, "cards.js"), encoding="utf-8").read()
    cards.write_text(csrc.replace("import { T, isEn } from './i18n.js';",
                                  "const T = (s, v) => String(s).replace(/\\{(\\w+)\\}/g, (m, k) => (v && k in v ? String(v[k]) : m)); const isEn = false;"))
    replay = tmp_path / "replay.mjs"
    rsrc = open(os.path.join(JS_DIR, "replay.js"), encoding="utf-8").read()
    replay.write_text(rsrc.replace("from './cards.js';", "from './cards.mjs';"))
    return cards, replay


def run(tmp_path, moves, pool, level=0, seat=0):
    _cards, replay = _modules(tmp_path)
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(replay), json.dumps(moves),
                          json.dumps(pool), str(level), str(seat)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def run_rows(tmp_path, groups, width, mcw=24):
    _cards, replay = _modules(tmp_path)
    script = tmp_path / "check_rows.mjs"
    script.write_text(STUB + CHECK_ROWS)
    res = subprocess.run([node, str(script), str(replay), json.dumps(groups),
                          str(width), str(mcw)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


# 27 cards: 2 of diamonds twice, a bomb of 5s, three 7s and the rest singles.
POOL = ([3, 3] + [4, 5, 6, 4, 5, 6, 4, 5] + [8, 8, 8] + [9, 10, 11, 12, 13, 14]
        + [16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31, 32])
MOVES = [
    # the bomb of 5s (rank 1: cards 4, 5, 6 are the 5s) — one play, one column
    {"seat": 0, "kind": 8, "cards": [4, 5, 6], "pass": False},
    # a single 2 of diamonds — the player holds two of them
    {"seat": 0, "kind": 1, "cards": [3], "pass": False},
    {"seat": 1, "kind": 0, "cards": [], "pass": True},
]


def test_every_play_is_one_column(tmp_path):
    """打出去过的每一手 = 一列（那是这个人当时捏在一起的一把牌）。"""
    got = run(tmp_path, MOVES, POOL, 0, 0)
    cols = got["layout"]
    # the two plays come first, in the order they were played
    assert cols[0]["cards"] == [4, 5, 6], cols
    assert cols[0]["kind"] == "炸弹", cols
    assert cols[1]["cards"] == [3], cols
    assert cols[1]["kind"] == "单张", cols
    # the column knows in which move it empties
    assert cols[0]["until"] == 0 and cols[1]["until"] == 1, cols
    # the cards that were never played come after them
    assert all(c["until"] is None for c in cols[2:]), cols


def test_the_layout_covers_the_whole_hand(tmp_path):
    """理法把这手牌分成了列，一张不多一张不少。"""
    got = run(tmp_path, MOVES, POOL, 0, 0)
    cards = [t for c in got["layout"] for t in c["cards"]]
    assert sorted(cards) == sorted(POOL), (len(cards), len(POOL))


def test_the_columns_do_not_move_while_the_replay_plays(tmp_path):
    """回放往前走的时候：列只空掉，不挪位（每一列的牌只会越来越少）。"""
    got = run(tmp_path, MOVES, POOL, 0, 0)
    prev = None
    for k, step in enumerate(got["steps"]):
        cards = [t for g in step["groups"] for t in g["cards"]]
        assert sorted(cards) == sorted(step["left"]), (k, cards, step["left"])
        if prev is not None:
            # every column of this step is a column of the last one, with fewer cards
            for g in step["groups"]:
                assert any(set(g["cards"]) <= set(p) for p in prev), (k, g, prev)
        prev = [g["cards"] for g in step["groups"]]


def test_the_copy_that_was_played_is_the_one_that_leaves(tmp_path):
    """两副牌：同一张牌有两份 —— 打出��一份，手里那份**还在**（不能按牌面去减）。"""
    got = run(tmp_path, MOVES, POOL, 0, 0)
    # after the first move (the bomb): both 2s of diamonds are still there
    step = got["steps"][1]
    cards = [t for g in step["groups"] for t in g["cards"]]
    assert cards.count(3) == 2, cards
    # after the second move (one 2 of diamonds): the other one is still there
    step = got["steps"][2]
    cards = [t for g in step["groups"] for t in g["cards"]]
    assert cards.count(3) == 1, cards


def test_the_columns_empty_when_their_play_is_played(tmp_path):
    """一手打出去，那一列就空了（但列还在原来的位置上）。"""
    got = run(tmp_path, MOVES, POOL, 0, 0)
    # before the first play: the bomb is still in hand
    first = got["steps"][0]["groups"]
    assert first[0]["cards"] == [4, 5, 6], first
    # after it: the column is gone (it is empty)
    after = got["steps"][1]["groups"]
    assert all([4, 5, 6] != g["cards"] for g in after), after
    # the other 2 of diamonds is still there, and it is the copy that was not played
    assert [3] in [g["cards"] for g in after], after


def test_the_tribute_moves_a_card_without_playing_it(tmp_path):
    """还贡（kind 11）不是出牌：那张牌离开手里，但不摆出一列牌型。"""
    moves = [{"seat": 0, "kind": 11, "cards": [3], "pass": False}]
    got = run(tmp_path, moves, POOL, 0, 0)
    assert got["layout"][0]["kind"] is None, got["layout"]
    # the pool holds two 2s of diamonds: after the return one of them is gone
    step = got["steps"][1]
    cards = [t for g in step["groups"] for t in g["cards"]] + step["miss"]
    assert cards.count(3) == 1, cards


def test_the_columns_are_drawn_in_at_most_two_rows(tmp_path):
    """最多两行：牌多的手也摆得下（座位就那么宽）。"""
    groups = [{"kind": "炸弹", "cards": [4, 5, 6, 7, 8]},
              {"kind": "对子", "cards": [9, 10]},
              {"kind": "单张", "cards": [11]},
              {"kind": "单张", "cards": [12]},
              {"kind": "三张", "cards": [13, 14, 15]}]
    got = run_rows(tmp_path, groups, 190, 24)
    assert len(got["rows"]) <= 2, got
    # every card is on the table (the two single cards flow together)
    assert sum(got["cards"]) == 12, got


def test_a_full_hand_of_27_cards_fits_in_two_rows(tmp_path):
    """一整手 27 张牌（八列）在座位那么宽的地方（左右两家 190px）两行摆得下。"""
    groups = [{"kind": "炸弹", "cards": [0, 1, 2, 3, 4]},
              {"kind": "同花顺", "cards": [5, 6, 7, 8, 9]},
              {"kind": "钢板", "cards": [10, 11, 12, 13, 14, 15]},
              {"kind": "顺子", "cards": [16, 17, 18, 19, 20]},
              {"kind": "三张", "cards": [21, 22, 23]},
              {"kind": "对子", "cards": [24, 25]},
              {"kind": "单张", "cards": [26]}]
    got = run_rows(tmp_path, groups, 190, 24)
    assert len(got["rows"]) <= 2, got
    assert sum(got["cards"]) == 27, got
    # and every row fits into the width it was given
    for w in got["widths"]:
        assert w <= 190.001, (w, got)


def test_a_row_fits_into_the_width_it_is_given(tmp_path):
    """一行放不下的时候：牌叠得更紧（步长变小），但**不超过两行**。"""
    groups = [{"kind": "炸弹", "cards": list(range(40, 45))},
              {"kind": "对子", "cards": [46, 47]},
              {"kind": "单张", "cards": [48]}]
    got = run_rows(tmp_path, groups, 190, 24)
    assert len(got["rows"]) <= 2, got
    assert got["adv"] >= 24 * 0.22, got     # the tightest it gets
    # the two rows are about the same size (the split balances them)
    assert abs(got["cards"][0] - got["cards"][1]) <= 2, got


def test_the_single_cards_flow_together(tmp_path):
    """单张连成一片（单独一张单牌说明不了什么）。"""
    got = run_rows(tmp_path, [{"kind": "单张", "cards": [1]}, {"kind": "单张", "cards": [2]}],
                   190, 24)
    assert len(got["rows"]) == 1, got
    assert len(got["rows"][0]) == 1, got     # the two single cards are one column


def test_the_layout_of_a_real_record_is_stable(tmp_path):
    """真记录上跑一遍：每一手之后，列只空掉，不挪位。"""
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "playHistory")
    files = sorted(f for f in os.listdir(path) if f.endswith(".json"))
    if not files:
        pytest.skip("no records in playHistory")
    rec = json.load(open(os.path.join(path, files[0]), encoding="utf-8"))
    moves = rec.get("moves") or []
    for seat in range(4):
        got = run(tmp_path, moves, rec["hands"][str(seat)], rec.get("level", 0), seat)
        prev = None
        for step in got["steps"]:
            cards = [t for g in step["groups"] for t in g["cards"]]
            assert sorted(cards) == sorted(step["left"]), (seat, cards, step["left"])
            if prev is not None:
                for g in step["groups"]:
                    assert any(set(g["cards"]) <= set(p) for p in prev), (seat, g, prev)
            prev = [g["cards"] for g in step["groups"]]
