"""The 理牌 engine of cards.js: every card stays on the table, the classic layout does not
change, and the three layouts on offer are the ones that fit the hand best.

The engine is JavaScript, so the test runs it with node.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
CARDS_JS = ROOT / "python" / "guandan" / "web" / "js" / "cards.js"

node = shutil.which("node") or shutil.which("nodejs")
needs_node = pytest.mark.skipif(not node, reason="node is not installed")

# The engine only needs the two words from i18n.js, so it is imported without the browser.
CHECK = """
const mod = await import(process.argv[2]);
let seed = 20241213;
const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
const pick = (n) => Math.floor(rnd() * n);
const problems = [];
const seen = {};
const count = {};
for (let h = 0; h < 300; h++) {
  const level = pick(13);
  const deck = [];
  for (let r = 0; r < 13; r++) for (let s = 0; s < 4; s++) deck.push(r * 4 + s);
  deck.push(52, 53);
  for (let i = deck.length - 1; i > 0; i--) {
    const j = pick(i + 1);
    const t = deck[i]; deck[i] = deck[j]; deck[j] = t;
  }
  const cards = deck.slice(0, 5 + pick(23));
  const want = {};
  for (const t of cards) want[t] = (want[t] || 0) + 1;
  const cands = mod.arrangeCandidates(cards, level);
  if (!cands.length) { problems.push('no layout for hand ' + h); continue; }
  if (cands.length > 3) problems.push('more than three layouts');
  for (const c of cands) {
    seen[c.id] = (seen[c.id] || 0) + 1;
    if (c.id.split(':')[1] !== 'keep') seen.wild = (seen.wild || 0) + 1;
    const cnt = {};
    for (const g of c.groups) for (const t of g.cards) cnt[t] = (cnt[t] || 0) + 1;
    for (const t of Object.keys(want)) if (cnt[t] !== want[t]) {
      problems.push(c.id + ': card ' + t + ' appears ' + (cnt[t] || 0) + ' times instead of ' + want[t]);
    }
    for (const t of Object.keys(cnt)) if (want[t] === undefined) problems.push(c.id + ': extra card ' + t);
    const again = mod.arrangeWith(c.id, cards, level);
    if (JSON.stringify(again) !== JSON.stringify(c.groups)) problems.push(c.id + ': not the same twice');
    if (new Set(cands.map((x) => x.id)).size !== cands.length) problems.push('the same layout twice');
  }
  // the classic layout ("牌型", the wild card left alone) is still exactly what it was and is
  // still reachable: the plan and the use of the wild card are named separately
  const classic = mod.arrangeHand(cards, level);
  const keep = mod.arrangeWith('groups:keep', cards, level);
  if (JSON.stringify(keep) !== JSON.stringify(classic)) problems.push('the classic layout is not reachable');
  const g = cands.find((c) => c.id.split(':')[0] === 'groups');
  if (!g) problems.push('the classic layout is missing');
  if (g && g.id === 'groups:keep' && JSON.stringify(g.groups) !== JSON.stringify(classic)) {
    problems.push('the classic layout changed');
  }
  // picking a layout gives the same thing again
  for (const c of cands) {
    const again = mod.arrangeWith(c.id, cards, level);
    if (JSON.stringify(again) !== JSON.stringify(c.groups)) problems.push(c.id + ': not the same twice');
  }
}

// The wild card (the ♥ of the level rank) fills a gap: three of a kind plus it is a bomb,
// four in a row of one suit plus it is a straight flush.
const wildLevel = 0;
const wildCard = wildLevel * 4 + 1;
const CASES = [
  { name: 'three of a kind plus the wild', cards: [28, 29, 30, wildCard, 12, 13, 20, 21, 40, 41], kind: '炸弹' },
  { name: 'four in a row of one suit plus the wild', cards: [4, 8, 12, 16, wildCard, 24, 25, 32, 33], kind: '同花顺' },
];
for (const c of CASES) {
  const cands = mod.arrangeCandidates(c.cards, wildLevel);
  const hit = cands.some((x) => x.groups.some((g) => g.kind === c.kind && g.cards.includes(wildCard)));
  if (!hit) {
    problems.push('the wild card does not complete a ' + c.kind + ' (' + c.name + ')');
    console.log('  ' + c.name + ':', JSON.stringify(cands.map((x) => x.groups.map((g) => g.kind))));
  }
}
console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length, seen }));
"""


@needs_node
def test_arrange_keeps_every_card_and_keeps_the_classic_layout(tmp_path):
    src = CARDS_JS.read_text()
    src = src.replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text(CHECK)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])

    assert res["n"] == 0, res["problems"]
    # the classic layout is always on offer, and the other ways show up as well
    assert sum(v for k, v in res["seen"].items() if k.startswith("groups")) > 0
    assert len([k for k, v in res["seen"].items() if v > 0]) >= 2
    # the wild card is used for a bomb or a straight flush in some hands
    assert res["seen"].get("wild", 0) > 0
