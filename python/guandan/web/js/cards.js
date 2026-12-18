// Card helpers. Card type t: rank*4+suit for 0..51 (rank 0="2" .. 12="A"; suit 0♠ 1♥ 2♣ 3♦), 52 small joker, 53 big joker.
import { T, isEn } from './i18n.js';

export const RANKS = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A'];
export const SUITS = ['♠', '♥', '♣', '♦'];
export const rankOf = (t) => (t >= 52 ? t - 52 + 13 : t >> 2);
export const suitOf = (t) => (t >= 52 ? 4 : t & 3);
export const strength = (r, level) => (r >= 13 ? r + 1 : r === level ? 13 : r);
export const rankName = (r) => (r === 13 ? T('小王') : r === 14 ? T('大王') : RANKS[r]);
export const levelName = (lv) => RANKS[lv];

// Suit shapes drawn as SVG: phones otherwise render ♠♥♣♦ with an emoji font of a different size,
// which overflows the visible strip of stacked cards.
const SUIT_PATHS = [
  // spade
  'M50 4C80 30 96 44 96 60C96 74 85 82 73 82C64 82 57 77 53 70C54 80 58 88 66 96H34C42 88 46 80 47 70C43 77 36 82 27 82C15 82 4 74 4 60C4 44 20 30 50 4Z',
  // heart
  'M50 92C20 68 4 50 4 31C4 15 16 5 29 5C39 5 46 11 50 19C54 11 61 5 71 5C84 5 96 15 96 31C96 50 80 68 50 92Z',
  // club
  'M50 6A21 21 0 0 1 69 37A21 21 0 1 1 57 72C58 82 62 89 68 96H32C38 89 42 82 43 72A21 21 0 1 1 31 37A21 21 0 0 1 50 6Z',
  // diamond
  'M50 2L90 50L50 98L10 50Z',
];
export function suitSvg(s, cls = '') {
  return `<svg class="sv${cls ? ' ' + cls : ''}" viewBox="0 0 100 100" aria-hidden="true"><path d="${SUIT_PATHS[s]}"/></svg>`;
}

export function cardName(t) {
  const r = rankOf(t);
  if (r >= 13) return rankName(r);
  return SUITS[suitOf(t)] + RANKS[r];
}

export function cardEl(t, opts = {}) {
  const { level = 0, size = '', back = false } = opts;
  const el = document.createElement('div');
  el.className = 'card' + (size ? ' ' + size : '');
  el.dataset.t = t;
  if (back) {
    el.classList.add('back');
    return el;
  }
  const r = rankOf(t);
  const s = suitOf(t);
  if (r >= 13) {
    el.classList.add('joker', r === 14 ? 'big' : 'small');
    el.innerHTML = isEn
      ? `<div class="idx">${r === 14 ? 'B<br>J' : 'S<br>J'}</div><div class="pip">★</div>`
      : `<div class="idx">${r === 14 ? '大<br>王' : '小<br>王'}</div><div class="pip">王</div>`;
    el.title = rankName(r);
    return el;
  }
  if (s === 1 || s === 3) el.classList.add('red');
  if (r === level) el.classList.add('lv');
  const isWild = r === level && s === 1;
  if (isWild) el.classList.add('wild');
  const rn = RANKS[r];
  el.innerHTML = `<div class="idx"><span class="r${rn === '10' ? ' ten' : ''}">${rn}</span><span class="s">${suitSvg(s)}</span></div><div class="pip">${suitSvg(s)}</div>${isWild ? `<span class="tagw">${isEn ? 'W' : '配'}</span>` : ''}`;
  el.title = cardName(t) + (isWild ? T('（逢人配）') : '');
  return el;
}

// Sort key: strength desc, wild first within level, then suit.
export function sortCards(cards, level, desc = true) {
  const wild = level * 4 + 1;
  const key = (t) => {
    const r = rankOf(t);
    let k = strength(r, level) * 10 + (t === wild ? 9 : 4 - suitOf(t));
    return desc ? -k : k;
  };
  return [...cards].sort((a, b) => key(a) - key(b));
}

// Columns of same rank (strength order). Wild cards get their own column.
export function columns(cards, level, desc = true) {
  const wild = level * 4 + 1;
  const sorted = sortCards(cards, level, desc);
  const cols = [];
  let cur = null;
  let curKey = null;
  for (const t of sorted) {
    const k = t === wild ? 'W' : rankOf(t);
    if (k !== curKey) {
      cur = [];
      cols.push(cur);
      curKey = k;
    }
    cur.push(t);
  }
  return cols;
}

// Give every physical card a stable id: "t:k" where k counts duplicates of type t.
export function withIds(cards) {
  const seen = {};
  return cards.map((t) => {
    seen[t] = (seen[t] || 0) + 1;
    return { t, id: `${t}:${seen[t]}` };
  });
}

export function miniRow(cards, level, size = 'm', max = 30) {
  const row = document.createElement('div');
  row.className = 'mini-hand';
  for (const t of sortCards(cards, level).slice(0, max)) row.appendChild(cardEl(t, { level, size }));
  return row;
}

// ---------------------------------------------------------------- 出牌展示 (the cards on the table)
// The kinds of a play (the engine's, src/moves.rs).
export const KIND = { PASS: 0, SINGLE: 1, PAIR: 2, TRIPLE: 3, HOUSE: 4, STRAIGHT: 5, TUBE: 6, PLATE: 7, BOMB: 8, FLUSH: 9, JOKER_BOMB: 10 };

// The engine's rank sequence (src/cards.rs seq_rank): the position 0 is A, 1 is 2, … 13 is A.
// Five positions in a row are a straight, so A2345 starts at 0 and 10JQKA at 9.
const seqRank = (pos) => (pos === 0 ? 12 : pos - 1);

// The rank a move key stands for (the engine's rank_from_strength): the level card sits just
// below the small joker.
const rankFromStrength = (key, level) => (key >= 14 ? key - 1 : key === 13 ? level : key);

// The ranks of a combination and how many cards of each rank it holds: [[rank, count], …].
// A run (a straight, three pairs in a row, two triples in a row) follows the engine's
// sequence, so its ranks come out from small to large.
function comboSpec(cards, level, kind, key) {
  const seq = (n) => Array.from({ length: n }, (_, i) => seqRank(key + i));
  if (kind === KIND.STRAIGHT || kind === KIND.FLUSH) return seq(5).map((r) => [r, 1]);
  if (kind === KIND.TUBE) return seq(3).map((r) => [r, 2]);
  if (kind === KIND.PLATE) return seq(2).map((r) => [r, 3]);
  if (kind === KIND.BOMB || kind === KIND.TRIPLE || kind === KIND.PAIR || kind === KIND.SINGLE) {
    return [[rankFromStrength(key, level), cards.length]];
  }
  if (kind === KIND.HOUSE) {
    const wild = level * 4 + 1;
    const triple = rankFromStrength(key, level);
    const ranks = [...new Set(cards.filter((t) => t !== wild && t < 52).map(rankOf))];
    const pair = ranks.find((r) => r !== triple);
    if (pair == null) return null;
    // the triple comes first, unless the pair is the bigger rank (the cards were shown in
    // the order of their strength before)
    const spec = [[triple, 3], [pair, 2]];
    if (strength(pair, level) > strength(triple, level)) spec.reverse();
    return spec;
  }
  return null;   // the joker bomb and anything the engine has more kinds for
}

// The cards of a play in the order they are shown: the ranks from small to large, and the
// wild card (逢人配) at the place of the card it stands in for — inside its rank it comes
// last, so that it is clear which card it completes.
export function playCards(cards, level, kind, key) {
  const spec = comboSpec(cards, level, kind, key);
  if (!spec) return sortCards(cards, level);
  const wild = level * 4 + 1;
  const wilds = [];
  const byRank = new Map();
  for (const t of cards) {
    if (t === wild) { wilds.push(t); continue; }
    const r = rankOf(t);
    if (!byRank.has(r)) byRank.set(r, []);
    byRank.get(r).push(t);
  }
  const out = [];
  let w = 0;
  for (const [rank, need] of spec) {
    const mine = byRank.get(rank) || [];
    byRank.delete(rank);
    mine.sort((a, b) => suitOf(a) - suitOf(b));
    out.push(...mine);
    // the wild card fills the gap of this rank
    const gap = Math.max(0, need - mine.length);
    for (let i = 0; i < gap && w < wilds.length; i++) out.push(wilds[w++]);
  }
  // the cards the combination does not cover (a kind this list does not know)
  for (const [, list] of byRank) out.push(...list);
  return out;
}

// ---------------------------------------------------------------- 理牌 (arrange the hand)
// Natural-order windows for straights: A-2-3-4-5 up to 10-J-Q-K-A (rank indices, '2' = 0, 'A' = 12).
const WINDOWS = [[12, 0, 1, 2, 3], ...Array.from({ length: 9 }, (_, i) => [i, i + 1, i + 2, i + 3, i + 4])];

// A card that stands alone is the worst kind of card: it is the hardest to get rid of. The score
// of a layout counts the complete combinations and takes the lone cards off.
const SINGLE_COST = 1;

// How many cards a column of the hand holds at most: a band that is longer stands in several
// columns, from left to right.
const COLUMN_MAX = 6;

// The next natural rank (A follows K, or precedes 2).
const nextRank = (r) => (r === 12 ? 0 : r + 1);
// The windows of n consecutive ranks: 3 for three pairs in a row, 2 for two triples in a row.
function runWindows(n) {
  const out = [];
  for (let r = 0; r < 13; r++) {
    if (n === 3 && r === 11) continue;   // K-A-2 does not wrap
    const w = [r];
    for (let i = 1; i < n; i++) w.push(nextRank(w[w.length - 1]));
    out.push(w);
  }
  return out;
}
const TUBE_WINDOWS = runWindows(3);
const PLATE_WINDOWS = runWindows(2);

// Where each kind of combination sits in a layout (the display order).
const ORDERS = {
  groups: { bomb: 2, flush: 3, plate: 4, tube: 5, straight: 6, house: 7, triple: 8, pair: 9, single: 10 },
  few: { bomb: 2, flush: 3, straight: 4, tube: 5, plate: 6, house: 7, triple: 8, pair: 9, single: 10 },
  bomb: { bomb: 2, flush: 3, plate: 4, tube: 5, straight: 6, house: 7, triple: 8, pair: 9, single: 10 },
  flush: { flush: 2, bomb: 3, plate: 4, tube: 5, straight: 6, house: 7, triple: 8, pair: 9, single: 10 },
};

// The cards of a hand, counted, with the helpers that take them out again.
// `as` is the card the wild card (the ♥ of the level rank) stands in for: the wild then counts
// as that card, so the extraction below forms exactly the combination the engine would allow
// (three of a kind plus the wild is a bomb, four in a row of one suit plus the wild is a
// straight flush, four in a row plus the wild is a straight).
function handTools(cards, level, as) {
  const wild = level * 4 + 1;
  const cnt = new Array(54).fill(0);
  let wilds = 0;
  for (const t of cards) { if (t === wild) wilds++; else cnt[t]++; }
  if (as != null && wilds) cnt[as]++;
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  // Two decks are played with, so a hand can hold two wild cards. One of them may be used
  // for the group the player asked for; the others stay wild.
  const spareWilds = Math.max(0, wilds - (as != null && wilds ? 1 : 0));
  const take = (t) => { cnt[t]--; return t; };
  const takeRank = (r, n) => {  // n cards of rank r, preferring suits that are not needed elsewhere
    const out = [];
    for (let k = 0; k < n; k++) {
      let best = -1;
      for (let s = 0; s < 4; s++) if (cnt[r * 4 + s] > 0 && (best < 0 || cnt[r * 4 + s] > cnt[r * 4 + best])) best = s;
      out.push(take(r * 4 + best));
    }
    return out;
  };
  // the card the wild stood in for is the wild again in the finished group
  const fix = (cs) => (as == null ? cs : cs.map((t) => (t === as ? wild : t)));
  return { cnt, wilds, spareWilds, wild, as, fix, rankCount, take, takeRank };
}

// The ways the wild card can be used: keep it as a spare card, complete a bomb with it, a
// straight flush with it, or a run with it. There is only one wild card in a hand, so the
// choices are few.
function wildUses(cards, level) {
  const wild = level * 4 + 1;
  const out = [{ id: 'keep', label: '', as: null }];
  if (!cards.includes(wild)) return out;
  const cnt = new Array(54).fill(0);
  for (const t of cards) if (t !== wild) cnt[t]++;
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  // a bomb: three of a kind plus the wild is a four-card bomb (the wild stands in for the
  // fourth suit, the one the rank does not have)
  let bombs = 0;
  for (let r = 0; r < 13 && bombs < 2; r++) {
    if (rankCount(r) !== 3) continue;
    for (let s = 0; s < 4; s++) {
      if (cnt[r * 4 + s] === 0) { out.push({ id: 'bomb' + bombs, label: '·炸弹', as: r * 4 + s }); bombs++; break; }
    }
  }
  // a straight flush: four in a row of one suit plus the wild fills the gap
  let flushes = 0;
  for (let s = 0; s < 4 && flushes < 3; s++) {
    for (const w of WINDOWS) {
      const missing = w.filter((r) => cnt[r * 4 + s] === 0);
      if (missing.length !== 1) continue;
      out.push({ id: 'flush' + flushes, label: '·同花顺', as: missing[0] * 4 + s, window: w });
      flushes++;
      break;
    }
  }
  // a run: four in a row plus the wild fills the gap of a straight
  let runs = 0;
  for (const w of WINDOWS) {
    const missing = w.filter((r) => rankCount(r) === 0);
    if (missing.length !== 1) continue;
    out.push({ id: 'run' + runs, label: '·顺子', as: missing[0] * 4, window: w });
    runs++;
    if (runs >= 3) break;
  }
  return out;
}

// The group the wild card was asked to complete. It comes out before everything else, so the
// wild really is used for that and not for something else.
function takeWildGroup(H, level, use, add, orders) {
  if (!use || use.as == null) return;
  const { take, takeRank, rankCount } = H;
  if (use.id.startsWith('bomb')) {
    const r = use.as >> 2;
    if (rankCount(r) >= 4) add('炸弹', takeRank(r, rankCount(r)), orders.bomb);
  } else if (use.id.startsWith('flush') && use.window) {
    const s = use.as & 3;
    add('同花顺', use.window.map((r) => take(r * 4 + s)), orders.flush);
  } else if (use.id.startsWith('run') && use.window) {
    // the wild fills the gap of a straight: the other cards may be of any suit
    add('顺子', use.window.map((r) => {
      for (let s = 0; s < 4; s++) if (H.cnt[r * 4 + s] > 0) return take(r * 4 + s);
      return use.as;
    }), orders.straight);
  }
}

// What it costs to take n cards of a rank for a run: how many lone cards that leaves behind.
// Negative is good: fewer lone cards on the table.
function runCost(count, n) {
  if (count < n) return 99;
  const left = count - n;
  const before = count === 1 ? 1 : 0;   // a lone card
  const after = left === 1 ? 1 : 0;
  return (after - before) * SINGLE_COST;
}

// What a run is worth: a straight flush beats a straight (the same the score of a layout
// says). It decides between two sets of runs that leave the same cards alone.
const RUN_VALUE = { '同花顺': 6, '顺子': 5, '三连对': 5, '钢板': 5 };
// How many runs a hand gets at most.
const MAX_RUNS = 4;
// How many sets of runs the search may look at. A hand with a run in every window would
// otherwise take a long time — and the layouts it produces are all much the same anyway.
const MAX_RUN_STATES = 2000;

// The runs that can be taken with the cards that are left: what it is, the cards it takes
// and what it costs (the cards it leaves standing alone).
function runOptions(cnt, orders) {
  const out = [];
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  // the cards of a rank a run takes: the suits that have the most copies of it first
  const takeOf = (r, n) => {
    const c = [cnt[r * 4], cnt[r * 4 + 1], cnt[r * 4 + 2], cnt[r * 4 + 3]];
    const cards = [];
    for (let k = 0; k < n; k++) {
      let best = -1;
      for (let s = 0; s < 4; s++) if (c[s] > 0 && (best < 0 || c[s] > c[best])) best = s;
      c[best]--;
      cards.push(r * 4 + best);
    }
    return cards;
  };
  // The cost is worked out first: a run that leaves more cards alone than it takes is not
  // worth it, and then its cards do not have to be picked out at all.
  const costOf = (ranks, n) => {
    let cost = 0, breaks = false;
    for (const r of ranks) {
      const c = rankCount(r);
      cost += runCost(c, n);
      if (c >= 4 && c - n < 4) breaks = true;
    }
    // a bomb is only broken for a run that takes lone cards off the table
    if (breaks && cost >= 0) return null;
    return cost;
  };
  const add = (kind, cards, order, cost) => {
    out.push({ kind, cards, order, cost, value: RUN_VALUE[kind] });
  };
  for (let s = 0; s < 4; s++) {
    for (const w of WINDOWS) {
      if (!w.every((r) => cnt[r * 4 + s] > 0)) continue;
      const cost = costOf(w, 1);
      if (cost === null || cost > 0) continue;
      add('同花顺', w.map((r) => r * 4 + s), orders.flush, cost);
    }
  }
  for (const w of WINDOWS) {
    if (!w.every((r) => rankCount(r) > 0)) continue;
    const cost = costOf(w, 1);
    if (cost === null || cost > 0) continue;
    add('顺子', w.flatMap((r) => takeOf(r, 1)), orders.straight, cost);
  }
  for (const w of TUBE_WINDOWS) {
    if (!w.every((r) => rankCount(r) >= 2)) continue;
    const cost = costOf(w, 2);
    if (cost === null || cost > 0) continue;
    add('三连对', w.flatMap((r) => takeOf(r, 2)), orders.tube, cost);
  }
  for (const w of PLATE_WINDOWS) {
    if (!w.every((r) => rankCount(r) >= 3)) continue;
    const cost = costOf(w, 3);
    if (cost === null || cost > 0) continue;
    add('钢板', w.flatMap((r) => takeOf(r, 3)), orders.plate, cost);
  }
  // the ones that take the most lone cards off the table first, and a straight flush
  // before a straight: the search looks at them in this order
  out.sort((a, b) => a.cost - b.cost || b.value - a.value);
  return out;
}

// How many cards are left standing alone when the rest of the hand is put into columns: a
// bomb of four or more takes every card of its rank, a triple takes a pair with it when
// there is one, the pairs are pairs — and whatever is left over stands alone.
function strandedAfter(cnt) {
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  let triples = 0, pairs = 0, alone = 0;
  for (let r = 0; r < 13; r++) {
    const c = rankCount(r);
    if (c >= 4) continue;              // a bomb takes every card of the rank
    if (c === 3) triples++;
    else if (c === 2) pairs++;
    else if (c === 1) alone++;
  }
  // the jokers: four of them are the 天王炸, two of them (of the same kind) a pair
  const jn = cnt[52] + cnt[53];
  if (jn >= 4) return alone;
  if (jn === 2 && (cnt[52] === 2 || cnt[53] === 2)) return alone;
  return alone + jn;
}

// The set of runs that leaves the fewest cards standing alone.
//
// ⚠️ Taking the runs one at a time, by the cards each one leaves alone, is not enough: two
// runs can cost the same, and the one that is taken first may use a card that the straight
// flush needs and break the flush for nothing (a straight flush is worth much more than a
// straight). So the sets are searched for: every set of runs that does not use a card twice
// is tried, and the set that leaves the fewest cards alone wins — and among the sets that
// tie, the one with the strongest runs wins.
function bestRuns(cnt, orders) {
  let best = { alone: 1e9, value: -1, runs: [] };
  const seen = new Map();
  let states = 0;
  const walk = (state, runs, depth, value) => {
    if (++states > MAX_RUN_STATES) return;
    // the same cards left can be reached in more than one way; the way with the stronger
    // runs is the one worth keeping
    const key = state.join(',');
    const was = seen.get(key);
    if (was !== undefined && was >= value) return;
    seen.set(key, value);
    const alone = strandedAfter(state);
    if (alone < best.alone || (alone === best.alone && value > best.value)) {
      best = { alone, value, runs: runs.slice() };
    }
    if (depth >= MAX_RUNS) return;
    for (const run of runOptions(state, orders)) {
      if (run.cost > 0) continue;   // a run that leaves more cards alone than it takes is not worth it
      const next = state.slice();
      for (const t of run.cards) next[t]--;
      walk(next, runs.concat([run]), depth + 1, value + run.value);
    }
  };
  walk(cnt, [], 0, 0);
  return best.runs;
}

// The runs of a hand: a straight, three pairs in a row, two triples in a row or a straight
// flush. They are chosen so that as few cards as possible are left standing alone: a pair
// may be broken (that leaves one lone card) and a bomb may be broken (that leaves a triple),
// but only when the run really takes more lone cards off than it puts on.
function takeRunsFew(H, level, groups, add, orders) {
  const runs = bestRuns(H.cnt, orders);
  for (const run of runs) {
    for (const t of run.cards) H.take(t);
    add(run.kind, run.cards, run.order);
  }
}

// The straight flushes of a hand: cheapest first (the fewest pairs / triples / bombs broken;
// taking one card from a 5-card bomb still leaves a bomb).
function takeStraightFlushes(H, level, groups, add, order) {
  const { cnt, rankCount, take } = H;
  const cost = (c) => (c >= 5 ? 0 : c === 4 ? 3 : c === 3 ? 2 : c === 2 ? 1 : 0);
  for (;;) {
    let best = null;
    for (let s = 0; s < 4; s++) {
      for (const w of WINDOWS) {
        if (!w.every((r) => cnt[r * 4 + s] > 0)) continue;
        const pen = w.reduce((a, r) => a + cost(rankCount(r)), 0);
        if (!best || pen < best.pen || (pen === best.pen && w[4] > best.w[4])) best = { s, w, pen };
      }
    }
    if (!best || best.pen > 4) break;
    add('同花顺', best.w.map((r) => take(r * 4 + best.s)), order);
  }
}

// The plain straights: only from cards that are not part of a pair or triple. `maxPenalty`
// says how many pairs may be broken for them (1 = at most one broken pair).
function takeStraights(H, level, groups, add, order, maxPenalty) {
  const { cnt, rankCount, takeRank } = H;
  for (;;) {
    let best = null;
    for (const w of WINDOWS) {
      if (!w.every((r) => rankCount(r) > 0)) continue;
      const pen = w.reduce((a, r) => a + (rankCount(r) === 1 ? 0 : rankCount(r) === 2 ? 1 : 3), 0);
      if (!best || pen < best.pen || (pen === best.pen && w[4] > best.w[4])) best = { w, pen };
    }
    if (!best || best.pen > maxPenalty) break;
    add('顺子', best.w.map((r) => takeRank(r, 1)[0]), order);
  }
}

// The leftovers: 三带二, 三张, 对子, 单张.
function takeRest(H, level, groups, add, orders) {
  const { cnt, rankCount, take, takeRank } = H;
  const str = (r) => strength(r, level);
  const ranksWith = (n) => Array.from({ length: 13 }, (_, r) => r).filter((r) => rankCount(r) === n);
  // 三带二: each triple takes the weakest remaining pair
  const triples = ranksWith(3).sort((a, b) => str(b) - str(a));
  const pairs = ranksWith(2).sort((a, b) => str(a) - str(b));
  for (const r of triples) {
    const p = pairs.shift();
    if (p !== undefined) add('三带二', [...takeRank(r, 3), ...takeRank(p, 2)], orders.house);
    else add('三张', takeRank(r, 3), orders.triple);
  }
  for (const r of ranksWith(2)) add('对子', takeRank(r, 2), orders.pair);
  for (const t of [53, 52]) if (cnt[t] === 2) add('对子', [take(t), take(t)], orders.pair);
  for (let r = 0; r < 13; r++) while (rankCount(r) > 0) add('单张', takeRank(r, 1), orders.single);
  for (const t of [53, 52]) while (cnt[t] > 0) add('单张', [take(t)], orders.single);
}

// Group a hand into playable combinations, one column each: wild cards, 天王炸, bombs, 同花顺,
// 钢板, 三连对, 顺子, 三带二, 三张, 对子, 单张. Greedy and deterministic; it only rearranges
// the display, the player still chooses what to play.
export function arrangeHand(cards, level, use) {
  const H = handTools(cards, level, use && use.as != null ? use.as : null);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const str = (r) => strength(r, level);
  const o = ORDERS.groups;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  // the wild card is used for its own group (a bomb, a straight flush or a run), so it is not a
  // spare card any more
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, use, add, o);
  // bombs of 6+ outrank a straight flush: keep them whole
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 6) add('炸弹', takeRank(r, rankCount(r)), o.bomb);
  takeStraightFlushes(H, level, groups, add, o.flush);
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 4) add('炸弹', takeRank(r, rankCount(r)), o.bomb);
  takeStraights(H, level, groups, add, o.straight, 1);
  const ranksWith = (n) => Array.from({ length: 13 }, (_, r) => r).filter((r) => rankCount(r) === n);
  // 钢板: two triples of consecutive natural ranks (A can follow K or precede 2)
  const next = (r) => (r === 12 ? 0 : r + 1);
  for (const r of ranksWith(3)) {
    const r2 = next(r);
    if (rankCount(r) === 3 && rankCount(r2) === 3) add('钢板', [...takeRank(r, 3), ...takeRank(r2, 3)], o.plate);
  }
  // 三连对: three pairs of consecutive natural ranks (A-2-3 up to Q-K-A; K-A-2 does not wrap)
  for (const r of ranksWith(2)) {
    if (r === 11) continue;
    const r2 = next(r), r3 = next(r2);
    if (rankCount(r) === 2 && rankCount(r2) === 2 && rankCount(r3) === 2) {
      add('三连对', [...takeRank(r, 2), ...takeRank(r2, 2), ...takeRank(r3, 2)], o.tube);
    }
  }
  takeRest(H, level, groups, add, o);
  // display order: by kind, then strongest first
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : str(rankOf(t)))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// The runs come first, and they are picked to take as many lone cards off the table as possible:
// a pair may be broken (that leaves one lone card) and a bomb may be broken (that leaves a
// triple), and the wild card may complete a run. This is the layout that leaves the fewest
// single cards.
function arrangeFew(cards, level, use) {
  const H = handTools(cards, level, use && use.as != null ? use.as : null);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.few;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, use, add, o);
  takeRunsFew(H, level, groups, add, o);
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 4) add('炸弹', takeRank(r, rankCount(r)), o.bomb);
  takeRest(H, level, groups, add, o);
  const str = (r) => strength(r, level);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : str(rankOf(t)))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 多炸: one column per rank, the bombs first. The ranks that are one card short of a bomb
// sit together, so the player sees at once what can be finished.
function arrangeBomb(cards, level, use) {
  const H = handTools(cards, level, use && use.as != null ? use.as : null);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.bomb;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: H.fix(cs), order, bonus });
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, use, add, o);
  const ranks = [];
  for (let r = 0; r < 13; r++) if (rankCount(r)) ranks.push(r);
  // the ranks with the most cards first: a bomb, then a triple that is one card short
  ranks.sort((a, b) => rankCount(b) - rankCount(a) || strength(b, level) - strength(a, level));
  for (const r of ranks) {
    const n = rankCount(r);
    if (n >= 4) add('炸弹', takeRank(r, n), o.bomb);
    else if (n === 3) add('三张', takeRank(r, 3), o.triple);
    else if (n === 2) add('对子', takeRank(r, 2), o.pair);
    else add('单张', takeRank(r, 1), o.single);
  }
  for (const t of [53, 52]) while (cnt[t] > 0) add('单张', [take(t)], o.single);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : strength(rankOf(t), level))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 多同花顺: every suit that can make a straight flush gets one of its own, all of them at the
// top; the rest of the cards are grouped by rank.
function arrangeFlush(cards, level, use) {
  const H = handTools(cards, level, use && use.as != null ? use.as : null);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.flush;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: H.fix(cs), order, bonus });
  // the wild cards that are not used for their own group are hearts: they go into the heart
  // column, where they may still complete a straight flush. The ones that are left after
  // that stand in a column of their own.
  let wildFree = H.spareWilds;
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, use, add, o);
  for (let s = 0; s < 4; s++) {
    const col = [];
    for (let r = 0; r < 13; r++) for (let k = 0; k < cnt[r * 4 + s]; k++) col.push(r * 4 + s);
    if (wildFree && s === 1) col.push(H.wild);   // the wild is a heart
    if (!col.length) continue;
    const fs = straightFlushes(col, level, s);
    if (!fs.length) continue;
    const f = fs[0];
    add('同花顺', f, o.flush);
    const used = new Map();
    for (const t of f) used.set(t, (used.get(t) || 0) + 1);
    for (const [t, n] of used) {
      if (t === H.wild) wildFree -= n;
      else cnt[t] -= n;
    }
  }
  if (wildFree) add('配', Array(wildFree).fill(H.wild), 0);
  // what is left, by rank
  const ranks = [];
  for (let r = 0; r < 13; r++) if (rankCount(r)) ranks.push(r);
  ranks.sort((a, b) => strength(b, level) - strength(a, level));
  for (const r of ranks) {
    const n = rankCount(r);
    if (n >= 4) add('炸弹', takeRank(r, n), o.bomb);
    else if (n === 3) add('三张', takeRank(r, 3), o.triple);
    else if (n === 2) add('对子', takeRank(r, 2), o.pair);
    else add('单张', takeRank(r, 1), o.single);
  }
  for (const t of [53, 52]) while (cnt[t] > 0) add('单张', [take(t)], o.single);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : strength(rankOf(t), level))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 排大小: the hand in three bands by size — the big cards, the middle ones and the small ones —
// each band from big to small. Nothing here is a play of its own; it is a way of reading the
// hand ("where are my jokers and my level card, what can I throw away").
// The wild card is the heart of the level rank, and the level rank is one of the biggest cards,
// so it belongs in the big band with the rest of them — this layout only sorts by size and
// never uses the wild card for anything.
function arrangeSize(cards, level) {
  const H = handTools(cards, level, null);
  const { cnt, wilds, wild, take } = H;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: cs, order, bonus });
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  const bands = [
    { kind: '大牌', lo: 11 },            // K and up: the level card and the jokers
    { kind: '中牌', lo: 8, hi: 10 },     // J, 10, 9
    { kind: '小牌', lo: 0, hi: 7 },      // 8 down to 2
  ];
  bands.forEach((b, i) => {
    const col = [];
    for (let r = 0; r < 13; r++) {
      const st = strength(r, level);
      if (st < b.lo || (b.hi != null && st > b.hi)) continue;
      for (let s = 0; s < 4; s++) while (cnt[r * 4 + s] > 0) { col.push(r * 4 + s); cnt[r * 4 + s]--; }
    }
    if (i === 0) {
      for (const t of [53, 52]) while (cnt[t] > 0) { col.push(t); cnt[t]--; }
      for (let k = 0; k < wilds; k++) col.push(wild);
    }
    if (!col.length) return;
    // A column holds at most six cards: a band that is longer stands in several columns,
    // from left to right, the big cards first.
    const sorted = sortCards(col, level, true);
    for (let k = 0; k < sorted.length; k += COLUMN_MAX) add(b.kind, sorted.slice(k, k + COLUMN_MAX), i);
  });
  return groups;
}

// One column per suit: the straight flushes of that suit are what the player looks for here.
function arrangeSuit(cards, level, use) {
  const H = handTools(cards, level, use && use.as != null ? use.as : null);
  const { cnt, wilds, wild } = H;
  const o = ORDERS.few;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  takeWildGroup(H, level, use, add, o);
  for (let s = 0; s < 4; s++) {
    let col = [];
    for (let r = 0; r < 13; r++) for (let k = 0; k < cnt[r * 4 + s]; k++) col.push(r * 4 + s);
    // the wild cards are hearts, and they are only here when they are not used for their own group
    if (H.spareWilds && s === 1) for (let k = 0; k < H.spareWilds; k++) col.push(wild);
    if (!col.length) continue;
    // the straight flush of this suit is a play of its own: it comes out of the column
    const flushes = straightFlushes(col, level, s);
    if (flushes.length) {
      const f = flushes[0];
      add('同花顺', f, o.flush);
      const used = new Map();
      for (const t of f) used.set(t, (used.get(t) || 0) + 1);
      col = col.filter((t) => {
        const n = used.get(t) || 0;
        if (n) { used.set(t, n - 1); return false; }
        return true;
      });
    }
    if (!col.length) continue;
    groups.push({ kind: '花色', cards: sortCards(col, level, true), order: 9, bonus: 1 });
  }
  // the small joker and the big joker each get a column of their own: the layout has four
  // suit columns and up to two joker columns
  for (const [t, kind] of [[52, '小王'], [53, '大王']]) {
    const col = [];
    for (let k = 0; k < cnt[t]; k++) col.push(t);
    if (!col.length) continue;
    groups.push({ kind, cards: col, order: 1, bonus: 1 });
  }
  return groups;
}

// What a complete combination is worth in a layout.
const GROUP_VALUE = {
  '天王炸': 8, '炸弹': 6, '同花顺': 6, '顺子': 5, '钢板': 5, '三连对': 5,
  '三带二': 3, '三张': 2, '对子': 2, '单张': 0.4, '配': 0.2, '花色': 0.5, '大牌': 0.4,
};

// The cards that stand alone in a layout: the ones that sit in a column which is not a play
// of its own, and that have no partner in their rank. Those are the cards the player cannot
// get rid of, and the fewer of them the better.
function strandedCards(groups, level) {
  const wild = level * 4 + 1;
  const total = new Map();
  for (const g of groups) {
    for (const t of g.cards) {
      if (t === wild) continue;
      const r = t >= 52 ? t : rankOf(t);
      total.set(r, (total.get(r) || 0) + 1);
    }
  }
  let n = 0;
  for (const g of groups) {
    if (g.kind === '单张' || g.kind === '配' || g.kind === '大牌') {
      n += g.cards.length;   // a column of loose cards
      continue;
    }
    if (g.kind === '花色' || g.kind === '中牌' || g.kind === '小牌') {
      // inside a suit or size column, a rank that appears once and has no partner anywhere
      // is loose
      const perRank = new Map();
      for (const t of g.cards) {
        const r = t >= 52 ? t : rankOf(t);
        perRank.set(r, (perRank.get(r) || 0) + 1);
      }
      for (const [r, c] of perRank) if (c === 1 && total.get(r) === 1) n += 1;
    }
  }
  return n;
}

// How good a layout is: the complete combinations it shows, minus the cards that stand alone.
// (A pair or a triple that is broken up already shows up here: the card that is left on its
// own cannot be played with anything.)
function scoreLayout(groups, level) {
  const gs = scoringGroups(groups);
  let s = 0;
  for (const g of gs) s += (GROUP_VALUE[g.kind] ?? 0.4) * (g.bonus || 1);
  s -= SINGLE_COST * strandedCards(gs, level);
  return s;
}

// The jokers stand in two columns (the small one and the big one); for the score they are one
// group again, the way they were when they shared a column: two of a kind are a pair, and
// two pairs together are the 天王炸.
function scoringGroups(groups) {
  const jokers = groups.filter((g) => g.kind === '小王' || g.kind === '大王');
  if (!jokers.length) return groups;
  const cards = jokers.flatMap((g) => g.cards);
  const n = cards.length;
  const pair = jokers.some((g) => g.cards.length === 2);
  const merged = {
    kind: n >= 4 ? '天王炸' : (n === 2 && pair) ? '对子' : '单张',
    cards,
    order: 1,
    bonus: n >= 4 ? 2 : 1,
  };
  return [...groups.filter((g) => g.kind !== '小王' && g.kind !== '大王'), merged];
}

// The ways to arrange a hand on offer. Each one lays the cards out differently.
//
//   多炸弹   按点数聚拢：炸弹排最前，三张、对子依次，看哪些点数差一张成炸弹
//   多同花   每门花色的同花顺抽出来放最前，其余按点数分列
//   多牌型   牌型分组：炸弹、同花顺、钢板、三连对、顺子、三带二、三张、对子、单张各一列
//   少单张   尽量少留单牌：连牌可以拆对子、必要时拆炸弹
//   排大小   按牌力分三档：大牌 / 中牌 / 小牌，档内从大到小
//   排花色   按花色分列：一门花色一列，该花色的同花顺抽出来
//
// `order` is where the button sits in the row: a fixed order, so that the player learns
// where each way of arranging is instead of hunting for it. The six come in three pairs —
// the two that hunt for the strongest combinations, the two that group by card type, the
// two that only sort the hand — and within a pair the more used one comes first.
// `prefer` says how the wild card (逢人配) should be spent for this way of arranging:
// 多炸弹 wants a bomb, 多同花 wants a straight flush, 排花色 wants it left as a heart.
// Without it the score alone decides, and a bomb and a straight flush score the same, so
// the wild card would end up in the same place in every layout — 多同花 would then be
// 多炸弹 with another name.
const ARRANGE_PLANS = [
  { id: 'bomb', label: '多炸弹', order: 1, prefer: ['bomb'], run: arrangeBomb },
  { id: 'flush', label: '多同花', order: 2, prefer: ['flush'], run: arrangeFlush },
  { id: 'groups', label: '多牌型', order: 3, run: arrangeHand },
  { id: 'few', label: '少单张', order: 4, run: arrangeFew },
  { id: 'size', label: '排大小', order: 5, run: arrangeSize },
  { id: 'suit', label: '排花色', order: 6, prefer: ['keep'], run: arrangeSuit },
];

// The kind of a way of using the wild card: 'keep' (it stays a spare card), 'bomb',
// 'flush' or 'run'.
const useKind = (id) => (id === 'keep' ? 'keep' : id.replace(/[0-9]+$/, ''));

// How well a way of using the wild card suits this way of arranging: 0 is the combination
// the plan is named after, 1 is keeping the wild card as a spare card, 2 is anything else.
// A plan without a preference leaves it all to the score.
function useRank(plan, use) {
  if (!plan.prefer) return 0;
  if (plan.prefer.includes(useKind(use.id))) return 0;
  return use.id === 'keep' ? 1 : 2;
}

// The layouts on offer for this hand: one per way of arranging, the best one of each.
// Every way of using the wild card is tried for every plan, and the best one for each plan
// wins; the score decides, so whether the wild completes a bomb, a straight flush or a run
// depends on the hand — unless the plan names its own combination, which wins outright.
// Sorted by score, so the first one is the layout that fits this hand best.
export function arrangeCandidates(cards, level) {
  const uses = wildUses(cards, level);
  const byPlan = new Map();
  for (const plan of ARRANGE_PLANS) {
    let best = null;
    for (const use of uses) {
      const groups = plan.run(cards, level, use);
      const cand = {
        id: plan.id + ':' + use.id,
        label: plan.label,
        // The button reads 「label·炸弹」: the second part says what the wild card was spent
        // on. A plan that is named after a combination already says it — 多炸弹 would read
        // 「多炸弹·炸弹」 — so it keeps the button short.
        wild: plan.prefer ? '' : use.label,
        order: plan.order,
        use,
        groups,
        score: scoreLayout(groups, level),
      };
      const rank = useRank(plan, use);
      const prevRank = best ? useRank(plan, best.use) : 9;
      if (!best || rank < prevRank || (rank === prevRank && cand.score > best.score)) best = cand;
    }
    byPlan.set(plan.id, best);
  }
  const out = [];
  for (const c of [...byPlan.values()].sort((a, b) => b.score - a.score)) {
    // every way of arranging stays on offer, even when two of them give the same columns
    // for this hand: the player asked for a way of arranging, not for a set of layouts
    out.push(c);
  }
  return out;
}

// One layout in a given way (the plan and the use of the wild card the player picked).
export function arrangeWith(planId, cards, level) {
  const [pid, uid] = String(planId || '').split(':');
  const plan = ARRANGE_PLANS.find((p) => p.id === pid) || ARRANGE_PLANS[0];
  const uses = wildUses(cards, level);
  const use = uses.find((u) => u.id === (uid || 'keep')) || uses[0];
  return plan.run(cards, level, use);
}

// The cards of a hand in the order the player would arrange them (the best layout). The open
// hands (明牌) are shown this way, so that the hand of every player can be read at a glance.
export function arrangedCards(cards, level) {
  if (!cards || !cards.length) return [];
  const cands = arrangeCandidates(cards, level);
  if (!cands.length) return [...cards];
  const out = [];
  const used = new Map();   // how many copies of a card the columns took
  for (const g of cands[0].groups) {
    for (const t of g.cards) { out.push(t); used.set(t, (used.get(t) || 0) + 1); }
  }
  // the cards that no column took: counted one by one, because the same card (the same rank
  // and suit) can be in a hand twice — two decks are played with
  const left = [];
  for (const t of cards) {
    const n = used.get(t) || 0;
    if (n > 0) { used.set(t, n - 1); continue; }   // this copy is in a column
    left.push(t);
  }
  return out.concat(left);
}

// The combinations the card counter counts, in the order the table shows them. The numbers
// are the engine's kinds (src/moves.rs): 1 single, 2 pair, 3 triple, 4 full house, 5 straight,
// 6 tube, 7 plate, 8 bomb, 9 straight flush, 10 joker bomb. The joker bomb counts as a bomb.
export const PLAY_COLUMNS = [
  { label: '炸弹', kinds: [8, 10] },
  { label: '同花顺', kinds: [9] },
  { label: '三带二', kinds: [4] },
  { label: '三连对', kinds: [6] },
  { label: '钢板', kinds: [7] },
  { label: '顺子', kinds: [5] },
  { label: '三张', kinds: [3] },
  { label: '对子', kinds: [2] },
  { label: '单张', kinds: [1] },
];

// How many combinations of each kind a player has played, in the order of PLAY_COLUMNS.
export function playedKinds(counts) {
  if (!counts) return [];
  return PLAY_COLUMNS.map((col) => col.kinds.reduce((n, k) => n + (counts[k] || 0), 0));
}

// Cards of every rank not yet seen by this player (not in their hand and not played this round).
// Returns [{label, left, total, level}] from 大王 down to 2, the level rank right after the jokers.
//
// The level card and the wild card (逢人配, the heart of the level card) are counted apart:
// there are 8 cards of the level rank, 2 of them are the wild card, so 6 are plain level
// cards and 2 are wild cards.
export function cardCounter(hand, played, level) {
  const seen = new Array(15).fill(0);
  const wild = level * 4 + 1;           // the heart of the level card is the wild card
  let wildSeen = 0;
  for (const t of hand) { seen[rankOf(t)]++; if (t === wild) wildSeen++; }
  for (const list of played) for (const t of list) { seen[rankOf(t)]++; if (t === wild) wildSeen++; }
  const out = [
    { label: isEn ? 'BJ' : '大', r: 14, joker: true, big: true },
    { label: isEn ? 'SJ' : '小', r: 13, joker: true },
    { label: '♥', r: level, wild: true },
    { label: RANKS[level], r: level, level: true },
  ];
  for (let r = 12; r >= 0; r--) if (r !== level) out.push({ label: RANKS[r], r });
  return out.map((c) => {
    let total, left;
    if (c.wild) {
      total = 2;
      left = total - wildSeen;
    } else if (c.level) {
      total = 6;                        // the 8 cards of the level rank, 2 of them wild
      left = total - (seen[level] - wildSeen);
    } else {
      total = c.r >= 13 ? 2 : 8;
      left = total - seen[c.r];
    }
    return { ...c, total, left: Math.max(0, left) };
  });
}

// Which cards of a hand are still there, in the order of the hand.
//
// The game is played with two decks, so the same card (the same rank and suit) can be in
// a hand twice: what matters is how many copies are left, not whether the card is there
// at all. `hand` is the hand as it was at the start, `left` the cards that are left now.
// Returns [{t, shown}] for every card of the hand.
export function remainingCards(hand, left) {
  const counts = new Map();
  for (const t of left || []) counts.set(t, (counts.get(t) || 0) + 1);
  const drawn = new Map();
  return (hand || []).map((t) => {
    const n = drawn.get(t) || 0;
    drawn.set(t, n + 1);
    return { t, shown: n < (counts.get(t) || 0) };
  });
}

// Straight flushes of one suit that the hand can make (wild cards fill gaps), strongest first.
// Each is a list of card types to select.
export function straightFlushes(cards, level, suit) {
  const wild = level * 4 + 1;
  const have = new Set(cards.filter((t) => t !== wild && t < 52));
  const wilds = cards.filter((t) => t === wild).length;
  const out = [];
  for (let i = WINDOWS.length - 1; i >= 0; i--) {
    const w = WINDOWS[i];
    const types = w.map((r) => r * 4 + suit);
    const missing = types.filter((t) => !have.has(t));
    if (missing.length > wilds) continue;
    // a straight flush made entirely of the wild cards' own suit/rank is still fine
    out.push(types.map((t) => (have.has(t) ? t : wild)));
  }
  return out;
}
