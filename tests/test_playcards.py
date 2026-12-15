"""出牌展示区 (the cards on the table): the ranks of a combination run from small to large,
and the wild card (逢人配) stands where the card it replaces stands.

The display is JavaScript, so the test runs it with node.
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

# Playing 2: the wild card is the ♥2 (the card type 1).
CHECK = """
const mod = await import(process.argv[2]);
const problems = [];
const level = 0;          // playing 2
const wild = level * 4 + 1;
const c = (r, s) => r * 4 + s;
const K = mod.KIND;

// The order the cards are shown in, as the ranks they are (the wild card as its own rank).
const shown = (cards, kind, key) => mod.playCards(cards, level, kind, key);
const check = (name, cards, kind, key, want) => {
  const got = shown(cards, kind, key);
  if (JSON.stringify(got) !== JSON.stringify(want)) {
    problems.push(name + ': got ' + JSON.stringify(got) + ' instead of ' + JSON.stringify(want));
  }
  // no card is lost and none is shown twice
  const cnt = (list) => {
    const m = {};
    for (const t of list) m[t] = (m[t] || 0) + 1;
    return m;
  };
  if (JSON.stringify(cnt(got)) !== JSON.stringify(cnt(cards))) problems.push(name + ': the cards changed');
};

// A straight runs from small to large: 4 5 6 7 8, not 8 7 6 5 4.
check('the straight 4-8', [c(2, 0), c(3, 0), c(4, 0), c(5, 0), c(6, 0)], K.STRAIGHT, 3,
  [c(2, 0), c(3, 0), c(4, 0), c(5, 0), c(6, 0)]);
check('the straight 10-A', [c(8, 0), c(9, 0), c(10, 0), c(11, 0), c(12, 0)], K.STRAIGHT, 9,
  [c(8, 0), c(9, 0), c(10, 0), c(11, 0), c(12, 0)]);
// A2345 is the smallest straight: the A stands in front of the 2.
check('the straight A-5', [c(12, 0), c(0, 0), c(1, 0), c(2, 0), c(3, 0)], K.STRAIGHT, 0,
  [c(12, 0), c(0, 0), c(1, 0), c(2, 0), c(3, 0)]);
// The wild card stands where the card it replaces stands: it is the 7 of the straight 4-8.
check('the straight 4-8 with the wild card', [wild, c(2, 0), c(3, 0), c(4, 0), c(6, 0)], K.STRAIGHT, 3,
  [c(2, 0), c(3, 0), c(4, 0), wild, c(6, 0)]);
// The same for a straight flush: the wild card is the ♥3 of the flush 3-7.
check('the straight flush 3-7 with the wild card', [wild, c(2, 1), c(3, 1), c(4, 1), c(5, 1)], K.FLUSH, 2,
  [wild, c(2, 1), c(3, 1), c(4, 1), c(5, 1)]);
// Three pairs in a row (7-8-9): the wild card is the second 7.
check('the tube 7-8-9 with the wild card', [wild, c(5, 0), c(6, 0), c(6, 1), c(7, 0), c(7, 1)], K.TUBE, 6,
  [c(5, 0), wild, c(6, 0), c(6, 1), c(7, 0), c(7, 1)]);
// Two triples in a row (7-8): the wild card is the third 7.
check('the plate 7-8 with the wild card', [wild, c(5, 0), c(5, 1), c(6, 0), c(6, 1), c(6, 2)], K.PLATE, 6,
  [c(5, 0), c(5, 1), wild, c(6, 0), c(6, 1), c(6, 2)]);
// A bomb of 7s: the wild card completes it, so it comes last.
check('the bomb of 7s with the wild card', [wild, c(5, 0), c(5, 1), c(5, 2)], K.BOMB, 5,
  [c(5, 0), c(5, 1), c(5, 2), wild]);
// A pair and a triple: the wild card is the last card of its rank.
check('the pair of 7s with the wild card', [wild, c(5, 0)], K.PAIR, 5, [c(5, 0), wild]);
check('the triple of 7s with the wild card', [wild, c(5, 0), c(5, 1)], K.TRIPLE, 5, [c(5, 0), c(5, 1), wild]);
// A full house (three 5s and a pair of 9s): the cards keep the order of their strength, the
// way they were shown before.
check('the full house', [c(3, 0), c(3, 1), c(3, 2), c(7, 0), c(7, 1)], K.HOUSE, 3,
  [c(7, 0), c(7, 1), c(3, 0), c(3, 1), c(3, 2)]);
// The joker bomb keeps the big jokers in front.
check('the joker bomb', [52, 52, 53, 53], K.JOKER_BOMB, 0, [53, 53, 52, 52]);

// A play the engine has no kind for is shown as before (from big to small).
const unknown = shown([c(2, 0), c(3, 0), wild], 0, 0);
if (unknown.length !== 3) problems.push('an unknown kind lost cards');

// The ranks of a play never go back: the cards run from small to large. The ranks are read
// in the engine's order (A, 2, 3, …, K, A), so that the A2345 straight runs the right way.
const seqPos = (r) => (r === 12 ? 0 : r + 1);
const RUNS = [
  { name: 'the straight 4-8', cards: [c(2, 0), c(3, 0), c(4, 0), c(5, 0), c(6, 0)], kind: K.STRAIGHT, key: 3 },
  { name: 'the straight A-5', cards: [c(12, 0), c(0, 0), c(1, 0), c(2, 0), c(3, 0)], kind: K.STRAIGHT, key: 0 },
  { name: 'the tube 7-8-9', cards: [c(5, 0), c(5, 1), c(6, 0), c(6, 1), c(7, 0), c(7, 1)], kind: K.TUBE, key: 6 },
  { name: 'the plate 7-8', cards: [c(5, 0), c(5, 1), c(5, 2), c(6, 0), c(6, 1), c(6, 2)], kind: K.PLATE, key: 6 },
];
for (const r of RUNS) {
  const got = shown(r.cards, r.kind, r.key);
  for (let i = 1; i < got.length; i++) {
    if (seqPos(mod.rankOf(got[i])) < seqPos(mod.rankOf(got[i - 1]))) problems.push(r.name + ': the ranks go back');
  }
}

// The wild card is the last card of its rank in every kind of play.
const WILD_PLAYS = [
  { name: 'the straight 4-8', cards: [wild, c(2, 0), c(3, 0), c(4, 0), c(6, 0)], kind: K.STRAIGHT, key: 3, rank: 5 },
  { name: 'the tube 7-8-9', cards: [wild, c(5, 0), c(6, 0), c(6, 1), c(7, 0), c(7, 1)], kind: K.TUBE, key: 6, rank: 5 },
  { name: 'the plate 7-8', cards: [wild, c(5, 0), c(5, 1), c(6, 0), c(6, 1), c(6, 2)], kind: K.PLATE, key: 6, rank: 5 },
  { name: 'the bomb of 7s', cards: [wild, c(5, 0), c(5, 1), c(5, 2)], kind: K.BOMB, key: 5, rank: 5 },
  { name: 'the pair of 2s', cards: [wild, c(0, 0)], kind: K.PAIR, key: 13, rank: 0 },
  { name: 'the full house', cards: [wild, c(7, 0), c(7, 1), c(3, 0), c(3, 1)], kind: K.HOUSE, key: 7, rank: 7 },
];
for (const r of WILD_PLAYS) {
  const got = shown(r.cards, r.kind, r.key);
  const at = got.indexOf(wild);
  if (at < 0) { problems.push(r.name + ': the wild card is gone'); continue; }
  // the wild card is the last card of the rank it stands in for
  const after = got.slice(at + 1).filter((t) => mod.rankOf(t) === r.rank);
  if (after.length) problems.push(r.name + ': the wild card is not the last card of its rank');
  // and the cards around it are in order (a full house is not a run: its two groups keep the
  // order of their strength, the way they were shown before)
  if (r.kind !== K.HOUSE) {
    for (let i = 1; i < got.length; i++) {
      const a = got[i - 1] === wild ? r.rank : mod.rankOf(got[i - 1]);
      const b = got[i] === wild ? r.rank : mod.rankOf(got[i]);
      if (b < a) problems.push(r.name + ': the ranks go back');
    }
  }
}

console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length }));
"""


@needs_node
def test_the_cards_on_the_table_run_from_small_to_large(tmp_path):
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
