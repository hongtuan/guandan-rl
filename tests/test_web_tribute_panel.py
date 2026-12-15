"""The tribute of the round, shown in the play statistics panel: who paid which card, who
gave a card back, and who leads after the tribute (抗贡 shows the big jokers instead).

The lines are built by `tribute.js`, so the test loads it with the same small DOM stub
the other web tests use (h() from util.js needs createElement / createTextNode).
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

# the i18n stub: the Chinese text with its placeholders filled in (i18n.js's T())
I18N_STUB = ("const T = (s, vars) => vars ? "
             "s.replace(/\\{(\\w+)\\}/g, (m, k) => (k in vars ? String(vars[k]) : m)) : s;")

CHECK = """
const { tributeLines, tributeBox } = await import(process.argv[4]);
const names = ['我', 'AI 东', 'AI 北', 'AI 西'];
const nameOf = (p) => names[p];

// the card types: 0 = ♠2, 4 = ♠3, 53 = 大王
const one = {                       // 单贡: the last player pays, the payer leads
  anti_tribute: false,
  tribute_leader: 3,
  tribute_jokers: [],
  tribute: [
    { from: 3, to: 1, card: 0, is_return: false },
    { from: 1, to: 3, card: 4, is_return: true },
  ],
};
const two = {                       // 双贡: both of them pay, the bigger card's payer leads
  anti_tribute: false,
  tribute_leader: 3,
  tribute_jokers: [],
  tribute: [
    { from: 3, to: 1, card: 0, is_return: false },
    { from: 2, to: 0, card: 5, is_return: false },
    { from: 1, to: 3, card: 4, is_return: true },
    { from: 0, to: 2, card: 8, is_return: true },
  ],
};
const half = {                      // the card has not come back yet
  anti_tribute: false,
  tribute_leader: 3,
  tribute_jokers: [],
  tribute: [{ from: 3, to: 1, card: 0, is_return: false }],
};
const none = { anti_tribute: false, tribute_leader: -1, tribute_jokers: [], tribute: [] };
const anti = {                      // 抗贡: nobody pays, the big jokers stop it
  anti_tribute: true,
  tribute_leader: 1,
  tribute_jokers: [{ seat: 2, count: 1 }, { seat: 3, count: 1 }],
  tribute: [],
};
const antiOne = {                   // 抗贡: one of them holds both big jokers
  anti_tribute: true,
  tribute_leader: 1,
  tribute_jokers: [{ seat: 3, count: 2 }],
  tribute: [],
};

console.log(JSON.stringify({
  one: tributeLines(one, nameOf),
  two: tributeLines(two, nameOf),
  half: tributeLines(half, nameOf),
  none: tributeLines(none, nameOf),
  noneBox: tributeBox(none, nameOf),
  anti: tributeLines(anti, nameOf),
  antiOne: tributeLines(antiOne, nameOf),
  boxClass: tributeBox(one, nameOf).className,
  boxLines: tributeBox(one, nameOf).children.length,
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
    trib = tmp_path / "tribute.mjs"
    tsrc = open(os.path.join(JS_DIR, "tribute.js"), encoding="utf-8").read()
    trib.write_text(tsrc.replace("import { T } from './i18n.js';", I18N_STUB)
                    .replace("from './cards.js'", "from './cards.mjs'")
                    .replace("from './util.js'", "from './util.mjs'"))
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(util), str(cards), str(trib)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return json.loads(res.stdout.strip().splitlines()[-1])


def test_one_card_is_paid_and_given_back(tmp_path):
    """单贡: the player who paid names the card, the one who got it gives one back."""
    got = run(tmp_path)
    assert got["one"] == ["AI 西 进贡 ♠2 给 AI 东，AI 东还贡 ♠3 给 AI 西；由AI 西领出；"], got


def test_both_players_pay_and_only_the_leader_says_so(tmp_path):
    """双贡: a line for every card that was paid; the leader is named on their own line."""
    got = run(tmp_path)
    lines = got["two"]
    assert len(lines) == 2, got
    assert lines[0] == "AI 西 进贡 ♠2 给 AI 东，AI 东还贡 ♠3 给 AI 西；由AI 西领出；", got
    assert lines[1] == "AI 北 进贡 ♥3 给 我，我还贡 ♠4 给 AI 北；", got


def test_the_card_that_has_not_came_back_yet(tmp_path):
    """In the tribute phase the card that comes back is not known yet."""
    got = run(tmp_path)
    assert got["half"] == ["AI 西 进贡 ♠2 给 AI 东；由AI 西领出；"], got


def test_a_round_without_a_tribute_shows_nothing(tmp_path):
    got = run(tmp_path)
    assert got["none"] == [], got
    assert got["noneBox"] is None, got


def test_the_resisted_tribute_shows_the_big_jokers(tmp_path):
    """抗贡: nobody paid, so the big jokers that stopped it are shown instead."""
    got = run(tmp_path)
    assert got["anti"] == ["AI 北/AI 西 抗贡（大王：AI 北×1、AI 西×1）；由AI 东领出；"], got
    assert got["antiOne"] == ["AI 西 抗贡（大王：AI 西×2）；由AI 东领出；"], got


def test_the_block_is_a_box_of_lines(tmp_path):
    got = run(tmp_path)
    assert got["boxClass"] == "tribute", got
    assert got["boxLines"] == 1, got
