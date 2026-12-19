"""The 理牌 engine of cards.js: every card stays on the table, the classic layout does not
change, and every way of arranging is on offer with the best one of each.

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
  // Two decks are played with, so the same card (the same rank and suit) can be in a hand
  // twice — and the heart of the level rank can be in it twice as well.
  const deck = [];
  for (let d = 0; d < 2; d++) {
    for (let r = 0; r < 13; r++) for (let s = 0; s < 4; s++) deck.push(r * 4 + s);
    deck.push(52, 53);
  }
  for (let i = deck.length - 1; i > 0; i--) {
    const j = pick(i + 1);
    const t = deck[i]; deck[i] = deck[j]; deck[j] = t;
  }
  const cards = deck.slice(0, 5 + pick(23));
  const want = {};
  for (const t of cards) want[t] = (want[t] || 0) + 1;
  const cands = mod.arrangeCandidates(cards, level);
  if (!cands.length) { problems.push('no layout for hand ' + h); continue; }
  if (cands.length > 8) problems.push('more layouts than there are ways of arranging');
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
  // the layout that leaves the fewest cards alone ("少单张") must not leave more of them
  // alone than the classic one
  const loneOf = (gs) => gs.filter((g) => g.kind === '单张').reduce((a, g) => a + g.cards.length, 0);
  const few = mod.arrangeWith('few:keep', cards, level);
  if (loneOf(few) > loneOf(keep)) {
    problems.push('少单张 leaves ' + loneOf(few) + ' cards alone, 牌型 only ' + loneOf(keep));
  }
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
  // the open hands (明牌) are shown in the order their owner would arrange them
  const ordered = mod.arrangedCards(cards, level);
  if (ordered.length !== cards.length) problems.push('arrangedCards lost cards');
  const ocnt = {};
  for (const t of ordered) ocnt[t] = (ocnt[t] || 0) + 1;
  for (const t of Object.keys(want)) {
    if (ocnt[t] !== want[t]) problems.push('arrangedCards: card ' + t + ' appears ' + (ocnt[t] || 0) + ' times instead of ' + want[t]);
  }
  const flat = [];
  for (const g of cands[0].groups) for (const t of g.cards) flat.push(t);
  if (JSON.stringify(ordered) !== JSON.stringify(flat)) problems.push('arrangedCards is not the best layout');
}

// Two wild cards in one hand (the heart of the level rank, from the two decks): one of them
// may be used for a combination, the other one stays wild. No card may get lost.
{
  const level = 0;
  const wild = level * 4 + 1;
  const hand = [wild, wild, 4, 8, 12, 13, 16, 20, 24, 28, 29, 30, 32, 36, 40, 44, 48, 52, 53, 5, 6, 7, 9, 10, 11, 14, 15];
  const want = {};
  for (const t of hand) want[t] = (want[t] || 0) + 1;
  for (const c of mod.arrangeCandidates(hand, level)) {
    const cnt = {};
    for (const g of c.groups) for (const t of g.cards) cnt[t] = (cnt[t] || 0) + 1;
    for (const t of Object.keys(want)) {
      if ((cnt[t] || 0) !== want[t]) {
        problems.push(c.id + ' (two wild cards): card ' + t + ' appears ' + (cnt[t] || 0) + ' times instead of ' + want[t]);
      }
    }
  }
  const ordered = mod.arrangedCards(hand, level);
  if (ordered.length !== hand.length) problems.push('two wild cards: arrangedCards lost cards');
  const ocnt = {};
  for (const t of ordered) ocnt[t] = (ocnt[t] || 0) + 1;
  for (const t of Object.keys(want)) {
    if (ocnt[t] !== want[t]) problems.push('two wild cards: arrangedCards: card ' + t + ' appears ' + (ocnt[t] || 0) + ' times instead of ' + want[t]);
  }
}

// The wild card (the ♥ of the level rank) fills a gap: three of a kind plus it is a bomb,
// four in a row of one suit plus it is a straight flush, four in a row plus it is a straight.
const wildLevel = 0;
const wildCard = wildLevel * 4 + 1;
const CASES = [
  { name: 'three of a kind plus the wild', cards: [28, 29, 30, wildCard, 12, 13, 20, 21, 40, 41], kind: '炸弹' },
  { name: 'four in a row of one suit plus the wild', cards: [4, 8, 12, 16, wildCard, 24, 25, 32, 33], kind: '同花顺' },
  // ♠3♠4♠5 + ♥6 + the wild: a straight of 3-7, but no straight flush (no ♠6 or ♠7)
  { name: 'four in a row plus the wild', cards: [4, 8, 12, 17, wildCard, 24, 25, 32, 33], kind: '顺子' },
];
for (const c of CASES) {
  const cands = mod.arrangeCandidates(c.cards, wildLevel);
  const hit = cands.some((x) => x.groups.some((g) => g.kind === c.kind && g.cards.includes(wildCard)));
  if (!hit) {
    problems.push('the wild card does not complete a ' + c.kind + ' (' + c.name + ')');
    console.log('  ' + c.name + ':', JSON.stringify(cands.map((x) => x.groups.map((g) => g.kind))));
  }
}

// The runs: the layout that leaves the fewest single cards may break a pair or a bomb for it.
const RUN_CASES = [
  {
    // ♠3 and then three cards each of the ranks 4, 5, 6, 7: the lone ♠3 goes into a run
    name: 'a run takes the lone cards',
    cards: [4, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22],
  },
  {
    // a bomb of 3s and the four spades 4-7: the bomb may be broken for the run
    name: 'a bomb is broken for a run',
    cards: [4, 5, 6, 7, 8, 12, 16, 20, 24, 25, 32, 33, 40],
  },
];
// a run is a straight or a straight flush (the same cards, a stronger play)
const isRun = (g) => g.kind === '顺子' || g.kind === '同花顺';
const loneCards = (groups) => groups.filter((g) => g.kind === '单张').reduce((a, g) => a + g.cards.length, 0);
for (const c of RUN_CASES) {
  // the layout that is out for the lone cards ("少单张")
  const few = mod.arrangeWith('few:keep', c.cards, wildLevel);
  const classic = mod.arrangeWith('groups:keep', c.cards, wildLevel);
  if (!few.some(isRun)) {
    problems.push('no run in ' + c.name);
    console.log('  ' + c.name + ':', few.map((g) => g.kind).join(','));
  }
  // it must not leave more single cards than the classic layout
  if (loneCards(few) > loneCards(classic)) {
    problems.push('the run layout leaves more single cards than the classic one (' + c.name + ')');
    console.log('  ' + c.name + ':', few.map((g) => g.kind).join(','), 'vs', classic.map((g) => g.kind).join(','));
  }
  // and the layout with the fewest single cards has to be among the ones on offer
  const cands = mod.arrangeCandidates(c.cards, wildLevel);
  const best = Math.min(...cands.map((x) => loneCards(x.groups)));
  if (best < loneCards(few) && !cands.some((x) => loneCards(x.groups) === best)) {
    problems.push('no layout with the fewest single cards is on offer (' + c.name + ')');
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


# The ways of arranging that were added: 多炸弹, 多同花 and 排大小, and the wild card
# completing the combination each way of arranging is named after.
NEW_PLANS = """
const mod = await import(process.argv[2]);
const problems = [];
const kinds = (groups) => groups.map((g) => g.kind);
const all = (groups) => groups.flatMap((g) => g.cards);

// 多炸弹: two bombs of the hand come out as two columns of their own.
const bombHand = [20, 21, 22, 23, 28, 29, 30, 31, 4, 8, 12, 16];
const bombLayout = mod.arrangeWith('bomb:keep', bombHand, 0);
const bombs = bombLayout.filter((g) => g.kind === '炸弹');
if (bombs.length !== 2) problems.push('多炸弹: expected two bombs, got ' + bombs.length);
if (bombs.some((g) => g.cards.length !== 4)) problems.push('多炸弹: a bomb column is not four cards');
if (all(bombLayout).length !== bombHand.length) problems.push('多炸弹: lost cards');

// 多同花: ♠3-7 and ♥3-7 are two straight flushes, each in a column of its own.
const flushHand = [4, 8, 12, 16, 20, 5, 9, 13, 17, 21, 24, 33];
const flushLayout = mod.arrangeWith('flush:keep', flushHand, 0);
const flushes = flushLayout.filter((g) => g.kind === '同花顺');
if (flushes.length !== 2) problems.push('多同花: expected two straight flushes, got ' + flushes.length);
if (flushes[0].cards.length !== 5) problems.push('多同花: a straight flush is not five cards');
if (all(flushLayout).length !== flushHand.length) problems.push('多同花: lost cards');

// 大小: the hand is split into the big cards, the middle ones and the small ones. A column
// holds at most six cards, so a band that is longer stands in several columns, from left to
// right.
const sizeHand = [44, 45, 46, 47, 48, 49, 50, 51, 40, 41, 42, 43, 32, 33, 16, 17];
const sizeLayout = mod.arrangeWith('size:keep', sizeHand, 0);
const bands = sizeLayout.filter((g) => g.kind === '大牌' || g.kind === '中牌' || g.kind === '小牌');
// the big band holds eight cards: it stands in a column of six and a column of two
if (bands.length !== 4) problems.push('大小: expected four columns, got ' + bands.length);
if (bands.map((g) => g.kind).join(',') !== '大牌,大牌,中牌,小牌') {
  problems.push('大小: the columns are out of order: ' + bands.map((g) => g.kind).join(','));
}
if (bands[0].cards.length !== 6 || bands[1].cards.length !== 2) {
  problems.push('大小: the big band stands in ' + bands[0].cards.length + ' and ' + bands[1].cards.length + ' cards');
}
if (bands.some((b) => b.cards.length > 6)) problems.push('大小: a column holds more than six cards');
if (all(sizeLayout).length !== sizeHand.length) problems.push('大小: lost cards');
// each column runs from big to small
for (const b of bands) {
  const st = b.cards.map((t) => mod.strength(mod.rankOf(t), 0));
  for (let i = 1; i < st.length; i++) if (st[i] > st[i - 1]) problems.push('大小: a column is not in order');
}
// and the bands keep their order: the big cards, then the middle ones, then the small ones
const firstOf = (k) => bands.findIndex((g) => g.kind === k);
if (!(firstOf('大牌') < firstOf('中牌') && firstOf('中牌') < firstOf('小牌'))) {
  problems.push('大小: the bands are not in the order big, middle, small');
}

// 牌型: the plate (two triples in a row) comes before the straight — the six-card play is
// the stronger one.
// ♠3 ♥3 ♣3 and ♠4 ♥4 ♣4 are the plate; the straight 6-10 is in mixed suits on purpose,
// so that it is a plain straight and not a straight flush.
const chainHand = [12, 13, 14, 16, 17, 18, 24, 29, 33, 37, 41];
const chainLayout = mod.arrangeWith('groups:keep', chainHand, 0);
const plateAt = chainLayout.findIndex((g) => g.kind === '钢板');
const straightAt = chainLayout.findIndex((g) => g.kind === '顺子');
if (plateAt < 0) problems.push('牌型: no plate in ' + kinds(chainLayout).join(','));
if (straightAt < 0) problems.push('牌型: no straight in ' + kinds(chainLayout).join(','));
if (plateAt >= 0 && straightAt >= 0 && plateAt > straightAt) problems.push('牌型: the straight comes before the plate');

// the wild card: each way of arranging that is named after a combination wants the wild
// card for that combination — 多炸弹 a bomb, 多同花 a straight flush. Otherwise the two
// would be the same layout whenever the hand has the wild card.
const wildLevel = 0, wildCard = wildLevel * 4 + 1;
// three 5s (so the wild can make a bomb) and ♠3 ♠4 ♠5 ♠6 ♠7 (so it can make a straight
// flush of spades)
const wildHand = [12, 13, 14, 20, 4, 8, 16, 24, 28, wildCard, 32, 36, 40, 44, 48];
const wildCands = mod.arrangeCandidates(wildHand, wildLevel);
const wildBomb = wildCands.find((c) => c.id.split(':')[0] === 'bomb');
const wildFlush = wildCands.find((c) => c.id.split(':')[0] === 'flush');
if (!wildBomb || !wildFlush) {
  problems.push('the wild card hand has no 多炸弹 / 多同花 layout');
} else {
  const bombUsesWild = wildBomb.groups.some((g) => g.kind === '炸弹' && g.cards.includes(wildCard));
  const flushUsesWild = wildFlush.groups.some((g) => g.kind === '同花顺' && g.cards.includes(wildCard));
  if (!bombUsesWild) problems.push('多炸弹 did not use the wild card for a bomb');
  if (!flushUsesWild) problems.push('多同花 did not use the wild card for a straight flush');
  if (JSON.stringify(wildBomb.groups) === JSON.stringify(wildFlush.groups)) {
    problems.push('多炸弹 and 多同花 give the same layout when the hand has the wild card');
  }
}

// 排大小 sorts by size and nothing else: the wild card is the heart of the level rank, and
// the level rank is one of the biggest cards, so it belongs in the big band — not in a
// column of its own.
const sizeWild = mod.arrangeWith('size:keep', [wildCard, 44, 45, 46, 40, 41, 42, 16, 17], wildLevel);
if (sizeWild.some((g) => g.kind === '配')) problems.push('排大小: the wild card got a column of its own');
const bigBand = sizeWild.find((g) => g.kind === '大牌');
if (!bigBand) problems.push('排大小: no big band');
else if (!bigBand.cards.includes(wildCard)) problems.push('排大小: the wild card is not in the big band');

// 排花色 sorts by suit, and the wild card is a heart: it stays in the heart column unless
// it completes a straight flush of it.
const suitWild = mod.arrangeWith('suit:keep', [wildCard, 44, 45, 40, 41, 16, 17], wildLevel);
const heartCol = suitWild.find((g) => g.kind === '花色' && g.cards.includes(wildCard));
if (!heartCol && !suitWild.some((g) => g.kind === '同花顺' && g.cards.includes(wildCard))) {
  problems.push('排花色: the wild card is neither a heart nor a straight flush');
}

// every way of arranging is on offer for a hand, and each one keeps every card
const cands = mod.arrangeCandidates(bombHand, 0);
const plans = new Set(cands.map((c) => c.id.split(':')[0]));
for (const want of ['groups', 'few', 'bomb', 'flush', 'size', 'suit']) {
  if (!plans.has(want)) problems.push('the layout ' + want + ' is not on offer');
}

// the button row: the order the player sees them in
const order = [...cands].sort((a, b) => a.order - b.order).map((c) => c.label);
const wanted = ['多炸弹', '多同花', '多顺子', '多牌型', '少单张', '用配', '排大小', '排花色'];
if (JSON.stringify(order) !== JSON.stringify(wanted)) {
  problems.push('the button row is ' + order.join(' ') + ' instead of ' + wanted.join(' '));
}

// a plan named after a combination does not repeat it on the button: 「多炸弹·炸弹」
// (checked on a hand that has the wild card, so that there is something to repeat)
for (const c of wildCands) {
  if (['bomb', 'flush', 'suit'].includes(c.id.split(':')[0]) && c.wild) {
    problems.push(c.label + ' repeats itself on the button: ' + c.label + c.wild);
  }
}

// a hand with all four jokers: every way of arranging has to keep them (and the 天王炸)
// a hand with one of each joker: they are not a pair
const jokerHand = [52, 52, 53, 53, 4, 8, 12, 16, 20];
for (const plan of ['groups', 'few', 'bomb', 'flush', 'size', 'suit']) {
  const layout = mod.arrangeWith(plan + ':keep', jokerHand, 0);
  const cnt = {};
  for (const g of layout) for (const t of g.cards) cnt[t] = (cnt[t] || 0) + 1;
  if (cnt[52] !== 2 || cnt[53] !== 2) problems.push(plan + ': the jokers were lost');
  const total = Object.values(cnt).reduce((a, b) => a + b, 0);
  if (total !== jokerHand.length) problems.push(plan + ': lost cards with the jokers');
  if (plan === 'suit') {
    // 排花色: the small joker and the big joker each have a column of their own
    if (!layout.some((g) => g.kind === '小王') || !layout.some((g) => g.kind === '大王')) {
      problems.push('suit: the jokers do not have a column each');
    }
  } else if (!layout.some((g) => g.kind === '天王炸')) problems.push(plan + ': no 天王炸');
}
const mixedJokers = mod.arrangeWith('suit:keep', [52, 53, 4, 8, 12], 0);
if (mixedJokers.some((g) => g.kind === '对子')) problems.push('the two jokers were called a pair');

// 排花色: four suit columns and up to two joker columns
const suitHand = [4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 52, 53];
const suitLayout = mod.arrangeWith('suit:keep', suitHand, 0);
const suitCols = suitLayout.filter((g) => g.kind === '花色');
if (suitCols.length !== 4) problems.push('排花色: expected four suit columns, got ' + suitCols.length);
if (suitLayout.filter((g) => g.kind === '小王' || g.kind === '大王').length !== 2) {
  problems.push('排花色: expected a column for each joker');
}
if (suitLayout.length < 4 || suitLayout.length > 6) {
  problems.push('排花色: expected four to six columns, got ' + suitLayout.length);
}

console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length, plans: [...plans] }));
"""


@needs_node
def test_the_new_ways_of_arranging(tmp_path):
    src = CARDS_JS.read_text()
    src = src.replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text(NEW_PLANS)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])

    assert res["n"] == 0, res["problems"]
    # all six ways of arranging are on offer at the same time
    assert len(res["plans"]) == 8, res["plans"]


# The straight flush must not be taken apart for a plain straight (2026-12-18).
#
# The hand: ♦5♦6♦7♦8♦9♦ (a straight flush), ♠7♦8♣9♠10♠J♠ and ♦2♠3♥4♠5♥6♥ (two straights),
# ♠K♠K♣K♣2♦2 (a full house), the two jokers, ♥Q♣Q, ♥5♣5, ♣7 — and ♣6.
# The player returns ♣6 as the tribute, and the arrangement took the straight flush apart:
# the diamonds went into two straights and a full house, and three cards were left alone
# instead of one.
STRAIGHT_FLUSH = """
const mod = await import(process.argv[2]);
const problems = [];
const lone = (groups) => groups.filter((g) => g.kind === '单张').reduce((a, g) => a + g.cards.length, 0);
const hasFlush = (groups) => groups.some((g) => g.kind === '同花顺');
// 牌: rank*4+suit, rank 0=2 .. 12=A, suit 0♠ 1♥ 2♣ 3♦
const c = (r, s) => r * 4 + s;
const LEVEL = 12;   // the level is the ace
const HAND = [
  c(3,3), c(4,3), c(5,3), c(6,3), c(7,3),        // ♦5 ♦6 ♦7 ♦8 ♦9
  c(5,0), c(6,3), c(7,2), c(8,0), c(9,0),        // ♠7 ♦8 ♣9 ♠10 ♠J
  c(0,3), c(1,0), c(2,1), c(3,0), c(4,1),        // ♦2 ♠3 ♥4 ♠5 ♥6
  c(11,0), c(11,0), c(11,2), c(0,2), c(0,3),     // ♠K ♠K ♣K ♣2 ♦2
  53, 53, c(10,1), c(10,2), c(3,1), c(3,2),     // 大王 大王 ♥Q ♣Q ♥5 ♣5
  c(5,2),                                       // ♣7
  c(4,2),                                       // ♣6 — the card that is returned
];
const after = HAND.filter((t) => t !== c(4, 2));
const few = mod.arrangeWith('few:keep', after, LEVEL);
if (!hasFlush(few)) {
  problems.push('the straight flush was taken apart: ' + few.map((g) => g.kind).join(','));
}
if (lone(few) !== 1) problems.push('the hand leaves ' + lone(few) + ' cards alone instead of one');
// every card is still there, and none of them twice
const cnt = {};
for (const g of few) for (const t of g.cards) cnt[t] = (cnt[t] || 0) + 1;
for (const t of after) {
  if (!cnt[t]) problems.push('card ' + t + ' is gone');
  else cnt[t]--;
}
for (const t of Object.keys(cnt)) if (cnt[t]) problems.push('card ' + t + ' is there too often');
// the hand before the tribute: the straight flush is there as well
const before = mod.arrangeWith('few:keep', HAND, LEVEL);
if (!hasFlush(before)) problems.push('the straight flush was already gone before the tribute');
console.log(JSON.stringify({ problems, n: problems.length, kinds: few.map((g) => g.kind) }));
"""


@needs_node
def test_the_straight_flush_is_not_taken_apart(tmp_path):
    """还贡之后：同花顺不能被拆掉，「少单张」也不能留下更多的单牌。"""
    src = CARDS_JS.read_text()
    src = src.replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text(STRAIGHT_FLUSH)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])

    assert res["n"] == 0, res["problems"]
    assert res["kinds"][0] == "同花顺", res["kinds"]


# The wild card (逢人配) must be used well — and with two decks a hand can hold TWO of them,
# each of them on a combination of its own (2026-12-18).
#
# The hand is the one from the player's report: the level is the ace, so the wild card is
# ♥A, and the hand holds two of them. After returning ♦7 the hand can make TWO straight
# flushes — one with each wild card — and that layout has to be on offer.
TWO_WILDS = """
const mod = await import(process.argv[2]);
const problems = [];
const c = (r, s) => r * 4 + s;      // rank*4+suit ; rank 0='2' .. 12='A' ; suit 0♠ 1♥ 2♣ 3♦
const LEVEL = 12;                    // the level is the ace
const WILD = c(12, 1);               // ♥A = the wild card (逢人配)
const HAND = [
  WILD, WILD,                         // two wild cards
  c(0, 3), c(0, 0), c(0, 0),          // 2♦ 2♠ 2♠
  c(1, 3), c(1, 0),                   // 3♦ 3♠
  c(2, 0),                            // 4♠
  c(3, 3), c(3, 0), c(3, 1), c(3, 2),  // 5♦ 5♠ 5♥ 5♣
  c(4, 3), c(4, 2),                   // 6♦ 6♣
  c(5, 3),                            // 7♦ — the card that is returned
  c(6, 2), c(6, 2),                   // 8♣ 8♣
  c(7, 1), c(7, 2),                   // 9♥ 9♣
  c(8, 0), c(8, 1),                   // 10♠ 10♥
  c(10, 0), c(10, 0),                 // Q♠ Q♠
  c(11, 3), c(12, 2),                 // K♦ A♣
  52, 52, 53,                         // 小王 小王 大王
];
const after = HAND.filter((t) => t !== c(5, 3));   // the player returns ♦7

// every layout keeps every card, and the wild card is never in a group twice
const check = (groups, label) => {
  const cnt = {};
  for (const g of groups) for (const t of g.cards) cnt[t] = (cnt[t] || 0) + 1;
  const want = {};
  for (const t of after) want[t] = (want[t] || 0) + 1;
  for (const t of Object.keys(want)) {
    if ((cnt[t] || 0) !== want[t]) {
      problems.push(label + ': card ' + t + ' appears ' + (cnt[t] || 0) + ' instead of ' + want[t]);
    }
  }
  for (const t of Object.keys(cnt)) if (want[t] === undefined) problems.push(label + ': extra card ' + t);
  // 两张配可以凑一门牌型（两张同点 + 两张配 = 炸弹），所以同一列里出现两张配是合法的；
  // 不合法的是**多出来的**配 —— 上面的逐张计数已经查过了。
};

const cands = mod.arrangeCandidates(after, LEVEL);
for (const cand of cands) check(cand.groups, cand.id);

// 多同花: the two straight flushes have to be on offer — one wild card for each of them
const flushCand = cands.find((x) => x.id.split(':')[0] === 'flush');
if (!flushCand) {
  problems.push('多同花 is not on offer');
} else {
  const flushes = flushCand.groups.filter((g) => g.kind === '同花顺');
  if (flushes.length !== 2) {
    problems.push('多同花: expected two straight flushes, got ' + flushes.length);
  }
  const spent = flushCand.groups.filter((g) => g.cards.includes(WILD)).length;
  if (spent !== 2) problems.push('多同花: only ' + spent + ' wild cards are spent');
  // the two straight flushes are two different ones
  if (flushes.length === 2 && flushes[0].cards.join() === flushes[1].cards.join()) {
    problems.push('多同花: the same straight flush twice');
  }
}

// 用配: the wild card is always spent, and it is in the first group of the layout
const wildCand = cands.find((x) => x.id.split(':')[0] === 'wild');
if (!wildCand) {
  problems.push('用配 is not on offer');
} else {
  const first = wildCand.groups[0];
  if (!first.cards.includes(WILD)) problems.push('用配: the wild card is not in the first group');
}

// 多顺子 and 用配 are new ways of arranging: they have to be on offer
const ids = cands.map((x) => x.id.split(':')[0]);
for (const want of ['runs', 'wild']) if (!ids.includes(want)) problems.push(want + ' is not on offer');

// the hand before the tribute: the straight flushes are there as well
const before = mod.arrangeCandidates(HAND, LEVEL);
const beforeFlush = before.find((x) => x.id.split(':')[0] === 'flush');
if (!beforeFlush || beforeFlush.groups.filter((g) => g.kind === '同花顺').length !== 2) {
  problems.push('before the tribute the two straight flushes are not on offer');
}
console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length }));
"""


@needs_node
def test_both_wild_cards_are_used(tmp_path):
    """两张逢人配：每一张都能用在各自的组合上（两套同花顺）。"""
    src = CARDS_JS.read_text()
    src = src.replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text(TWO_WILDS)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])

    assert res["n"] == 0, res["problems"]


# ---------------------------------------------------------------- 牌力 (docs/card_score.md)
#
# The points of a hand, the way docs/card_score.md sets them down, and the ways of
# arranging are ranked by them. The engine is JavaScript, so the test runs it with node.
POWER = """
const mod = await import(process.argv[2]);
const problems = [];
const level = 0;                 // playing 2
const wild = level * 4 + 1;      // the heart of the level rank: the wild card
const c = (r, s) => r * 4 + s;
const eq = (name, got, want) => { if (got !== want) problems.push(name + ': got ' + got + ', wanted ' + want); };
const score = (groups) => mod.handPower(groups, level).score;

// 炸弹 +4；同花顺和天王炸也是炸弹
eq('炸弹', score([{ kind: '炸弹', cards: [c(5,0), c(5,1), c(5,2), c(5,3)] }]), 4);
eq('同花顺', score([{ kind: '同花顺', cards: [c(0,0), c(1,0), c(2,0), c(3,0), c(4,0)] }]), 4);
eq('天王炸', score([{ kind: '天王炸', cards: [52, 52, 53, 53] }]), 5);   // 炸弹 +4，登基牌（大王）+1
// 钢板 +1、木板（三连对）+1、顺子 0
eq('钢板', score([{ kind: '钢板', cards: [c(1,0), c(1,1), c(1,2), c(2,0), c(2,1), c(2,2)] }]), 1);
eq('三连对', score([{ kind: '三连对', cards: [c(1,0), c(1,1), c(2,0), c(2,1), c(3,0), c(3,1)] }]), 1);
eq('顺子', score([{ kind: '顺子', cards: [c(2,0), c(3,0), c(4,0), c(5,0), c(6,0)] }]), 0);
// 登基牌：整手只加一次
eq('登基牌-大王', score([{ kind: '单张', cards: [53] }, { kind: '单张', cards: [52] }]), 1);
eq('登基牌-级牌对子', score([{ kind: '对子', cards: [c(0,0), c(0,2)] }]), 1);
eq('单张A不是登基牌', score([{ kind: '单张', cards: [c(12,0)] }]), 0);
// 赘牌：10 以下的单张、6 以下的对子
eq('赘牌-单张10', score([{ kind: '单张', cards: [c(8,0)] }]), -1);
eq('单张J不算赘牌', score([{ kind: '单张', cards: [c(9,0)] }]), 0);
eq('赘牌-对子6', score([{ kind: '对子', cards: [c(4,0), c(4,1)] }]), -1);
eq('对子7不算赘牌', score([{ kind: '对子', cards: [c(5,0), c(5,1)] }]), 0);
// 三带二：带的是小对子、或者三同张大 ⇒ 0；否则 -1
eq('三带二-小对子', score([{ kind: '三带二', cards: [c(1,0), c(1,1), c(1,2), c(2,0), c(2,1)] }]), 0);
eq('三带二-A三张', score([{ kind: '三带二', cards: [c(12,0), c(12,1), c(12,2), c(2,0), c(2,1)] }]), 0);
eq('三带二-负担', score([{ kind: '三带二', cards: [c(1,0), c(1,1), c(1,2), c(12,0), c(12,1)] }]), -1);
// 逢人配 +1；已经在炸弹里就不重复加
eq('逢人配', score([{ kind: '单张', cards: [wild] }]), 1);
eq('逢人配在炸弹里', score([{ kind: '炸弹', cards: [c(3,0), c(3,1), c(3,2), wild] }]), 4);

// 角色线：按手牌张数分档（docs/card_score.md 第四节）
eq('角色-27张8分', mod.powerRole(8, 27), '强牌');
eq('角色-27张6分', mod.powerRole(6, 27), '中牌');
eq('角色-27张4分', mod.powerRole(4, 27), '弱牌');
eq('角色-8张-2分', mod.powerRole(-2, 8), '强牌');
eq('角色-8张-5分', mod.powerRole(-5, 8), '弱牌');

// 多种理法按牌力排：牌力大的在前，牌力一样时按原来的理牌分
let seed = 7;
const rnd = () => (seed = (seed * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
const pick = (n) => Math.floor(rnd() * n);
for (let i = 0; i < 300; i++) {
  const lv = pick(13);
  const deck = [];
  for (let d = 0; d < 2; d++) {
    for (let r = 0; r < 13; r++) for (let s = 0; s < 4; s++) deck.push(r * 4 + s);
    deck.push(52, 53);
  }
  for (let k = deck.length - 1; k > 0; k--) {
    const j = pick(k + 1);
    const t = deck[k]; deck[k] = deck[j]; deck[j] = t;
  }
  const cards = deck.slice(0, 5 + pick(23));
  const cands = mod.arrangeCandidates(cards, lv);
  if (cands.length !== 8) { problems.push('the ways of arranging are not 8: ' + cands.length); continue; }
  for (let k = 1; k < cands.length; k++) {
    if (cands[k - 1].power < cands[k].power) { problems.push('the ways of arranging are not ranked by the strength of the hand'); break; }
  }
  for (const cd of cands) {
    if (mod.handPower(cd.groups, lv).score !== cd.power) problems.push(cd.id + ': the strength does not match the layout');
  }
}
// the summary the hints show: the positive points, the negative ones and what they are for
{
  const lv = 7;                 // this hand is played at 9
  const w = lv * 4 + 1;         // the heart of the 9: the wild card
  const hand = [
    { kind: '同花顺', cards: [c(7, 2), w, c(9, 2), c(10, 2), c(11, 2)] },       // 炸弹 +4
    { kind: '同花顺', cards: [c(8, 1), c(9, 1), c(10, 1), c(11, 1), c(12, 1)] },  // 炸弹 +4
    { kind: '三连对', cards: [c(4, 0), c(4, 2), c(5, 0), c(5, 2), c(6, 1), c(6, 2)] },  // 木板 +1
    { kind: '三带二', cards: [c(2, 0), c(2, 0), c(2, 3), c(1, 1), c(1, 3)] },   // 0
    { kind: '对子', cards: [c(7, 0), c(7, 3)] },                              // 0
    { kind: '单张', cards: [53] },                                            // 登基牌 +1
    { kind: '单张', cards: [c(12, 3)] },                                      // 0
    { kind: '单张', cards: [c(10, 0)] },                                      // 0
    { kind: '单张', cards: [c(0, 0)] },                                       // 赘牌 -1
  ];
  const pw = mod.handPower(hand, lv);
  const sum = mod.powerSummary(pw);
  eq('牌力分', pw.score, 9);
  eq('正分', sum.pos, 10);
  eq('负分', sum.neg, -1);
  eq('明细', sum.text, '炸弹×2 +8、三连对 +1、登基牌 +1、赘牌 -1');
}
console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length }));
"""


# ---------------------------------------------------------------- 冻结的理牌
#
# The arrangement is worked out once and then stays as it is: while the cards are played the
# columns only lose the cards that were played, in the order they were arranged in. It is
# worked out again only when the player asks for it (another way of arranging, or cards
# grouped by hand) or when a card shows up that the arrangement does not cover (the tribute).
FROZEN = """
const mod = await import(process.argv[2]);
const problems = [];
const level = 3;
const c = (r, s) => r * 4 + s;
const deck = [];
for (let d = 0; d < 2; d++) {
  for (let r = 0; r < 13; r++) for (let s = 0; s < 4; s++) deck.push(r * 4 + s);
  deck.push(52, 53);
}
const cards = deck.slice(0, 20);

// the arrangement is worked out, and it covers the whole hand
const f1 = mod.frozenArrange(null, 'k1', 'few:keep', cards, level);
if (!f1 || !f1.groups.length) problems.push('no arrangement');
const covered = f1.groups.flatMap((g) => g.cards).length;
if (covered !== cards.length) problems.push('the arrangement does not cover the hand: ' + covered + '/' + cards.length);

// the cards are played: the arrangement stays the same, the columns only lose those cards
const less = cards.slice(0, 14);
const f2 = mod.frozenArrange(f1, 'k1', 'few:keep', less, level);
if (f2 !== f1) problems.push('the arrangement was worked out again while the cards were played');
const sh = mod.shrinkGroups(f1.groups, less, level);
const left = sh.groups.flatMap((g) => g.cards).length;
if (left !== less.length) problems.push('the columns do not hold the cards that are left: ' + left + '/' + less.length);
if (sh.miss.length) problems.push('there are cards that no column took: ' + sh.miss.length);
// the columns that are left keep their order (a column that was played out is gone);
// the kind of a column may change (a 三带二 that lost its triple is a pair now)
const before = f1.groups;
const after = sh.groups;
let at = 0;
for (const g of after) {
  let found = -1;
  for (let i = at; i < before.length; i++) {
    if (g.cards.every((t) => before[i].cards.includes(t))) { found = i; break; }
  }
  if (found < 0) { problems.push('the order of the columns changed: ' + JSON.stringify(g.cards)); break; }
  at = found + 1;
}

// the player changes the way of arranging: a new arrangement
const f3 = mod.frozenArrange(f1, 'k2', 'few:keep', less, level);
if (f3 === f1) problems.push('a new way of arranging did not make a new arrangement');

// a card shows up that the arrangement does not cover (the tribute): a new arrangement
const more = [...less, c(11, 2)];
const f4 = mod.frozenArrange(f1, 'k1', 'few:keep', more, level);
if (f4 === f1) problems.push('a card that showed up did not make a new arrangement');
const f4covered = f4.groups.flatMap((g) => g.cards).length;
if (f4covered !== more.length) problems.push('the new arrangement does not cover the hand');
console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length }));
"""


# ------------------------------------------------- 两张配 + 列缩小后牌型重判
#
# 两处：
# ① 两张配各用一处时，炸弹不能把同花顺的「替身牌」也吞掉（那会让布局里出现第三张配）
# ② 一列的牌打出去以后，牌型要重新判定（三带二少了三张就是一对了）
WILD_TWICE = """
const mod = await import(process.argv[2]);
const problems = [];
const level = 0;                 // playing 2
const wild = level * 4 + 1;      // the heart of the 2: the wild card
const c = (r, s) => r * 4 + s;

// the hand of the screenshot: three eights, two wild cards, clubs 4-7 and a straight 3-7
const hand = [52, wild, wild, c(0, 0), c(0, 3), c(11, 2), c(11, 3), c(10, 3),
              c(9, 0), c(9, 2), c(9, 3), c(8, 2), c(8, 3), c(7, 1),
              c(6, 1), c(6, 1), c(6, 3), c(5, 2), c(5, 2),
              c(4, 2), c(4, 3),
              c(3, 2), c(3, 1), c(3, 3), c(2, 2), c(2, 0), c(1, 0)];

// no layout may use more wild cards than the hand has
for (const cand of mod.arrangeCandidates(hand, level)) {
  const used = cand.groups.flatMap((g) => g.cards).filter((t) => t === wild).length;
  if (used > 2) problems.push(cand.id + ': the wild card is used ' + used + ' times (the hand has 2)');
}

// no plan at all may use more wild cards than the hand has: the bomb must not swallow the
// stand-in card of the straight flush (the wild card that completes it)
const plans = mod.wildPlans(hand, level);
let both = 0;
for (const wp of plans) {
  const groups = mod.arrangeHand(hand, level, wp.uses);
  const wilds = groups.flatMap((g) => g.cards).filter((t) => t === wild).length;
  if (wilds > 2) problems.push(wp.id + ': the wild card is used ' + wilds + ' times (the hand has 2)');
  const isBombAndFlush = wp.uses.length === 2 && wp.uses.some((u) => u.kind === '炸弹') && wp.uses.some((u) => u.kind === '同花顺');
  if (isBombAndFlush) {
    both++;
    const bomb = groups.find((g) => g.kind === '炸弹');
    const flush = groups.find((g) => g.kind === '同花顺');
    if (!bomb || bomb.cards.length !== 4) problems.push(wp.id + ': the bomb is not 4 cards (3 + a wild card)');
    if (!flush || flush.cards.length !== 5) problems.push(wp.id + ': the straight flush is not 5 cards (4 + a wild card)');
  }
}
if (!both) problems.push('there is no plan with a wild card for the bomb and one for the straight flush');

// a column that lost cards is named again: a 三带二 that lost its triple is a pair
const check = (kind, cards, left, want) => {
  const sh = mod.shrinkGroups([{ kind: kind, cards: cards }], left, level);
  const got = sh.groups.length ? sh.groups[0].kind : null;
  if (got !== want) problems.push(kind + ' → ' + got + ', wanted ' + want);
};
check('三带二', [c(8, 0), c(8, 2), c(8, 3), c(7, 0), c(7, 1)], [c(7, 0), c(7, 1)], '对子');
check('三带二', [c(8, 0), c(8, 2), c(8, 3), c(7, 0), c(7, 1)], [c(8, 0), c(8, 2), c(8, 3)], '三张');
check('炸弹', [c(8, 0), c(8, 1), c(8, 2), c(8, 3)], [c(8, 0), c(8, 1), c(8, 2)], '三张');
check('炸弹', [c(8, 0), c(8, 1), c(8, 2), c(8, 3)], [c(8, 0), c(8, 1), c(8, 2), c(8, 3)], '炸弹');
check('同花顺', [c(2, 2), c(3, 2), c(4, 2), c(5, 2), c(6, 2)], [c(2, 2), c(3, 2), c(4, 2), c(5, 2)], null);
check('对子', [c(7, 0), c(7, 1)], [c(7, 0)], '单张');
check('三张', [c(7, 0), c(7, 1), c(7, 2)], [c(7, 0), c(7, 1)], '对子');
check('同花顺', [c(2, 2), c(3, 2), c(4, 2), c(5, 2), c(6, 2)], [c(2, 2), c(3, 2), c(4, 2), c(5, 2), c(6, 2)], '同花顺');
check('自选', [c(7, 0), c(9, 1)], [c(7, 0)], '自选');
console.log(JSON.stringify({ problems: problems.slice(0, 8), n: problems.length }));
"""


def _run_js(tmp_path, script_text):
    """The engine is JavaScript: the test runs it with node."""
    src = CARDS_JS.read_text()
    src = src.replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text(script_text)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180)
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


@needs_node
def test_hand_power_counts_the_points_of_the_doc(tmp_path):
    """牌力：按 docs/card_score.md 记分，多种理法按牌力排。"""
    res = _run_js(tmp_path, POWER)
    assert res["n"] == 0, res["problems"]


@needs_node
def test_two_wild_cards_are_not_used_thrice(tmp_path):
    """两张配各用一处：炸弹不能把同花顺的替身牌吞掉；列缩小时牌型重新判定。"""
    res = _run_js(tmp_path, WILD_TWICE)
    assert res["n"] == 0, res["problems"]


@needs_node
def test_the_arrangement_stays_while_the_cards_are_played(tmp_path):
    """理好的牌不重排：出牌时一列一列地少，只有玩家自己动才重新理。"""
    res = _run_js(tmp_path, FROZEN)
    assert res["n"] == 0, res["problems"]
