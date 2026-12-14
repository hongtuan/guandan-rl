"""The card counter's table, rendered for real: the header and the rows have to line up.

The table is built with the same helper the page uses (`h` from util.js), so the test needs
a small DOM stub — enough for createElement / createTextNode / appendChild.
"""
import json
import os
import shutil
import subprocess

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark = pytest.mark.skipif(not node, reason="node is not installed")

# a DOM stub with just enough for util.js's h()
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: () => null,
  addEventListener: () => {},
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }) };
"""

CHECK = """
const { h } = await import(process.argv[2]);
const { PLAY_COLUMNS, playedKinds } = await import(process.argv[3]);

// the same markup the table is built from (table.js)
const T = (s) => s;
function playTable(s, names) {
  const head = h('tr', {},
    h('th', { class: 'corner', title: T('player') }),
    h('th', { title: T('lead') }, T('领出')),
    ...PLAY_COLUMNS.map((c) => h('th', {}, T(c.label))));
  const rows = [];
  for (let r = 0; r < 4; r++) {
    const p = (r) % 4;
    const nums = playedKinds(s.kind_counts[p]);
    rows.push(h('tr', { class: r === 0 ? 'ours' : '' },
      h('th', { title: names[p] }, names[p]),
      h('td', { class: 'lead' }, String(s.leads[p] || 0)),
      ...nums.map((n) => h('td', {}, n ? String(n) : ''))));
  }
  return h('div', { class: 'plays' },
    h('h3', {}, h('span', {}, T('出牌统计'))),
    h('table', {}, h('thead', {}, head), h('tbody', {}, ...rows)));
}

// the text of a cell: h() appends the text as a child node
const textOf = (el) => el.children.map((c) => c.text).join('');

const s = { leads: [2, 0, 1, 0],
            kind_counts: [[0,1,0,0,0,0,0,0,0,0,0,0], [0,0,0,0,0,0,0,0,0,0,0,0],
                          [0,0,0,0,0,0,0,0,0,0,0,0], [0,0,0,0,0,0,0,0,0,0,0,0]] };
const t = playTable(s, ['我', 'AI 东', 'AI 北', 'AI 西']);
const headCells = t.children[1].children[0].children[0].children;
const bodyRows = t.children[1].children[1].children;
const widths = bodyRows.map((r) => r.children.length);
console.log(JSON.stringify({
  headCells: headCells.length,
  rows: bodyRows.length,
  widths,
  headLabels: headCells.map((c) => textOf(c)),
  firstRow: bodyRows[0].children.map((c) => textOf(c)),
  emptyRow: bodyRows[1].children.map((c) => textOf(c)),
}));
"""


def run(tmp_path):
    util = tmp_path / "util.mjs"
    src = open(os.path.join(JS_DIR, "util.js"), encoding="utf-8").read()
    util.write_text(src.replace("import { T, tr } from './i18n.js';",
                                "const T = (s) => s; const tr = (s) => s;"))
    cards = tmp_path / "cards.mjs"
    csrc = open(os.path.join(JS_DIR, "cards.js"), encoding="utf-8").read()
    cards.write_text(csrc.replace("import { T, isEn } from './i18n.js';",
                                 "const T = (s) => s; const isEn = false;"))
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(util), str(cards)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_the_header_and_the_rows_line_up(tmp_path):
    """One column for the leads and one for every kind: the rows must be as wide as the header."""
    got = run(tmp_path)
    assert got["headCells"] == 2 + PLAY_COLUMN_COUNT, got   # the corner + 领出 + the kinds
    assert got["rows"] == 4, got
    assert all(w == got["headCells"] for w in got["widths"]), got


def test_a_count_of_zero_is_left_empty(tmp_path):
    """A kind nobody played is left blank, not a zero."""
    got = run(tmp_path)
    assert got["firstRow"][0] == "我", got         # the player's name
    assert got["firstRow"][1] == "2", got          # the leads of the first player
    assert got["firstRow"][-1] == "1", got         # the single they played (the last column)
    assert got["firstRow"][-2] == "", got         # the pair they did not play
    assert got["emptyRow"][1] == "0", got          # no lead
    assert all(c == "" for c in got["emptyRow"][2:]), got


PLAY_COLUMN_COUNT = 9
