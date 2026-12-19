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
//
// `uses` says what the wild card(s) of the hand are spent on: one entry per wild card, with
// the card it stands for (`as`). The wild card counts as that card, so the extraction below
// forms exactly the combination the engine would allow (three of a kind plus the wild is a
// bomb, four in a row of one suit plus the wild is a straight flush, four in a row plus the
// wild is a straight).
function handTools(cards, level, uses) {
  const wild = level * 4 + 1;
  const cnt = new Array(54).fill(0);
  let wilds = 0;
  for (const t of cards) { if (t === wild) wilds++; else cnt[t]++; }
  const spent = uses || [];
  // the card the wild card stands for
  const stand = new Set();
  let used = 0;
  for (const u of spent) { used += u.as.length; for (const t of u.as) { cnt[t]++; stand.add(t); } }
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  // Two decks are played with, so a hand can hold two wild cards. Every one of them that is
  // spent is spoken for; the others stay wild. One spend can take two wild cards at once
  // (a bomb of two of a kind, a straight flush with two gaps).
  const spareWilds = Math.max(0, wilds - used);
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
  // the card the wild stood for is the wild again in the finished group
  const fix = (cs) => cs.map((t) => (stand.has(t) ? wild : t));
  return { cnt, wilds, spareWilds, wild, stand, fix, rankCount, take, takeRank };
}

// What a combination that a wild card completes is worth: the strength of the combination
// in the game. A straight flush is a bomb — it beats every straight and every bomb of fewer
// than five cards — so it is worth more than a straight.
const SPEND_VALUE = { '炸弹': 7, '同花顺': 8.5, '顺子': 5 };

// What a combination leaves behind when it takes cards away from a rank: a lone card (a
// pair that is broken) or a bomb that is taken apart.
function breakCost(cnt, slots) {
  const per = new Map();
  for (const t of slots) {
    const r = t >> 2;
    per.set(r, (per.get(r) || 0) + 1);
  }
  let cost = 0;
  for (const [r, taken] of per) {
    const n = cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
    if (n - taken === 1) cost += 1;                // a lone card is left behind
    else if (n >= 4 && n - taken < 4) cost += 2;   // a bomb is taken apart
  }
  return cost;
}

// The suit a wild card takes when it stands in for the missing rank of a straight: the one
// the other cards of the straight use the least, so that the straight does not turn into a
// straight flush by accident (that one has a spend of its own).
function runSuit(w, r, cnt) {
  let best = 0, fewest = 99;
  for (let s = 0; s < 4; s++) {
    let n = 0;
    for (const x of w) if (x !== r && cnt[x * 4 + s]) n++;
    if (n < fewest) { fewest = n; best = s; }
  }
  return best;
}

// What the wild card(s) of a hand can stand for.
//
// The wild card (逢人配) stands for any card but a joker, so it can complete a bomb (three
// of a kind plus it), a straight flush (four in a row of one suit plus it) or a straight
// (four in a row plus it). Two decks are played with, so a hand can hold TWO wild cards:
// each of them can be spent on a combination of its own — that is how a hand gets two
// straight flushes.
//
// A wild card always stands for a card the hand does NOT have: that is the only way it can
// complete a combination.
//
// Every plan is a list of spends: one entry per wild card, saying which combination it
// completes and which card it stands for. `value` says what the plan is worth before the
// layout is built — the ways of arranging are tried with the plans that are worth the most.
export function wildPlans(cards, level) {
  const wild = level * 4 + 1;
  const nw = cards.filter((t) => t === wild).length;
  const keep = { id: 'keep', label: '', uses: [], value: 0 };
  if (!nw) return [keep];
  const cnt = new Array(54).fill(0);
  for (const t of cards) if (t !== wild) cnt[t]++;
  const rankCount = (r) => cnt[r * 4] + cnt[r * 4 + 1] + cnt[r * 4 + 2] + cnt[r * 4 + 3];
  const spends = [];
  const add = (u) => {
    if (u.as.length > nw) return;              // not enough wild cards for it
    // two spends that take the same cards are the same spend
    const key = u.slots.slice().sort((a, b) => a - b).join(',');
    if (spends.some((x) => x.key === key)) return;
    u.key = key;
    u.value = SPEND_VALUE[u.kind] - u.break;
    spends.push(u);
  };
  // A bomb: three of a kind plus the wild card, or two of a kind plus two wild cards.
  for (let r = 0; r < 13; r++) {
    const n = rankCount(r);
    if (n !== 3 && n !== 2) continue;
    const slots = [];
    for (let s = 0; s < 4; s++) for (let k = 0; k < cnt[r * 4 + s]; k++) slots.push(r * 4 + s);
    // the bomb needs four cards: the wild card stands for the suits of the rank the hand
    // does not have (a rank the hand holds twice has more suits missing than it needs)
    const missing = [];
    for (let s = 0; s < 4; s++) if (!cnt[r * 4 + s]) missing.push(r * 4 + s);
    const as = missing.slice(0, 4 - n);
    slots.push(...as);
    add({ kind: '炸弹', id: 'b' + r, rank: r, slots, as, break: breakCost(cnt, slots) });
  }
  // A straight flush: four in a row of one suit plus the wild card. The strongest windows
  // of the suit are enough — a hand rarely has more than one window of the same suit.
  for (let s = 0; s < 4; s++) {
    const found = [];
    for (let wi = 0; wi < WINDOWS.length; wi++) {
      const w = WINDOWS[wi];
      const gaps = [];
      for (const r of w) if (!cnt[r * 4 + s]) gaps.push(r * 4 + s);
      if (!gaps.length || gaps.length > 2) continue;
      const slots = [];
      let g = 0;
      for (const r of w) slots.push(cnt[r * 4 + s] ? r * 4 + s : gaps[g++]);
      found.push({ kind: '同花顺', id: 'f' + s + '-' + wi, suit: s, window: w, slots, as: gaps, break: breakCost(cnt, slots) });
    }
    const one = found.filter((x) => x.as.length === 1).slice(-2);
    const two = found.filter((x) => x.as.length === 2).slice(-1);
    for (const u of [...one, ...two]) add(u);
  }
  // A straight: four in a row plus the wild card. The wild card stands in for the rank that
  // is missing, in a suit the other cards of the straight do not use.
  const runs = [];
  for (let wi = 0; wi < WINDOWS.length; wi++) {
    const w = WINDOWS[wi];
    const missing = w.filter((r) => rankCount(r) === 0);
    if (!missing.length || missing.length > 2) continue;
    const slots = [];
    const as = [];
    for (const r of w) {
      const c = [cnt[r * 4], cnt[r * 4 + 1], cnt[r * 4 + 2], cnt[r * 4 + 3]];
      let best = -1;
      for (let s = 0; s < 4; s++) if (c[s] > 0 && (best < 0 || c[s] > c[best])) best = s;
      if (best < 0) {
        const t = r * 4 + runSuit(w, r, cnt);
        as.push(t);
        slots.push(t);
      } else slots.push(r * 4 + best);
    }
    runs.push({ kind: '顺子', id: 'r' + wi, window: w, slots, as, break: breakCost(cnt, slots) });
  }
  for (const u of [...runs.filter((x) => x.as.length === 1).slice(-3), ...runs.filter((x) => x.as.length === 2).slice(-2)]) add(u);
  // The plans: the wild card not spent, one wild card on one combination, two wild cards on
  // one combination, and — the reason this function exists — two wild cards each on a
  // combination of their own.
  const plans = [keep];
  for (const u of spends) plans.push({ id: u.id, label: '·' + u.kind, uses: [u], value: u.value });
  const ones = spends.filter((u) => u.as.length === 1);
  if (nw >= 2) {
    for (let i = 0; i < ones.length; i++) {
      for (let j = i + 1; j < ones.length; j++) {
        if (ones[i].slots.some((t) => ones[j].slots.includes(t))) continue;   // the same card twice
        const same = ones[i].kind === ones[j].kind;
        plans.push({
          id: ones[i].id + '+' + ones[j].id,
          label: '·' + ones[i].kind + (same ? '×2' : '+' + ones[j].kind),
          uses: [ones[i], ones[j]],
          value: ones[i].value + ones[j].value,
        });
      }
    }
  }
  return plans;
}

// Where a bomb stands in the layout.
//
// The engine ranks the bombs by their size (src/moves.rs): the straight flush has power 2,
// a bomb of five cards 1 and a bomb of four cards 0 — so the straight flush beats a bomb of
// five cards or fewer and comes before it; a bomb of six cards or more (power 3 and up) is
// the stronger one and comes before the straight flush.
function bombOrder(orders, n) {
  return n >= 6 ? orders.flush - 0.5 : orders.flush + 0.5;
}

// The groups the wild card(s) are spent on. They come out before everything else, so the
// wild really is used for that and not for something else.
function takeWildGroup(H, level, uses, add, orders) {
  for (const u of uses || []) {
    if (u.kind === '炸弹') {
      // 只拿这个炸弹自己的牌（u.slots）：整副点数的牌都拿走的话，会把另一张配的
      // "替身牌"也吞掉 —— 那张配要留给同花顺（同花顺就少了一张，还挂着同花顺的标签）
      const cards = u.slots.map((t) => H.take(t));
      add('炸弹', cards, bombOrder(orders, cards.length));
    } else if (u.kind === '同花顺') {
      add('同花顺', u.slots.map((t) => H.take(t)), orders.flush);
    } else if (u.kind === '顺子') {
      const cards = u.slots.map((t) => H.take(t));
      // a straight whose cards are all of one suit is a straight flush
      const same = cards.length === 5 && cards.every((t) => t < 52 && suitOf(t) === suitOf(cards[0]));
      add(same ? '同花顺' : '顺子', cards, same ? orders.flush : orders.straight);
    }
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

// 钢板: two triples of consecutive natural ranks (A can follow K or precede 2).
function takePlates(H, level, add, order) {
  const { rankCount, takeRank } = H;
  const next = (r) => (r === 12 ? 0 : r + 1);
  const ranksWith = (n) => Array.from({ length: 13 }, (_, r) => r).filter((r) => rankCount(r) === n);
  for (const r of ranksWith(3)) {
    const r2 = next(r);
    if (rankCount(r) === 3 && rankCount(r2) === 3) add('钢板', [...takeRank(r, 3), ...takeRank(r2, 3)], order);
  }
}

// 三连对: three pairs of consecutive natural ranks (A-2-3 up to Q-K-A; K-A-2 does not wrap).
function takeTubes(H, level, add, order) {
  const { rankCount, takeRank } = H;
  const next = (r) => (r === 12 ? 0 : r + 1);
  const ranksWith = (n) => Array.from({ length: 13 }, (_, r) => r).filter((r) => rankCount(r) === n);
  for (const r of ranksWith(2)) {
    if (r === 11) continue;
    const r2 = next(r), r3 = next(r2);
    if (rankCount(r) === 2 && rankCount(r2) === 2 && rankCount(r3) === 2) {
      add('三连对', [...takeRank(r, 2), ...takeRank(r2, 2), ...takeRank(r3, 2)], order);
    }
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
export function arrangeHand(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const str = (r) => strength(r, level);
  const o = ORDERS.groups;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  // the wild card is used for its own group (a bomb, a straight flush or a run), so it is not a
  // spare card any more
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, uses, add, o);
  // bombs of 6+ outrank a straight flush: keep them whole
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 6) { const cs = takeRank(r, rankCount(r)); add('炸弹', cs, bombOrder(o, cs.length)); }
  takeStraightFlushes(H, level, groups, add, o.flush);
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 4) { const cs = takeRank(r, rankCount(r)); add('炸弹', cs, bombOrder(o, cs.length)); }
  takeStraights(H, level, groups, add, o.straight, 1);
  takePlates(H, level, add, o.plate);
  takeTubes(H, level, add, o.tube);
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
function arrangeFew(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.few;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, uses, add, o);
  takeRunsFew(H, level, groups, add, o);
  for (let r = 0; r < 13; r++) if (rankCount(r) >= 4) { const cs = takeRank(r, rankCount(r)); add('炸弹', cs, bombOrder(o, cs.length)); }
  takeRest(H, level, groups, add, o);
  const str = (r) => strength(r, level);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : str(rankOf(t)))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 多炸: one column per rank, the bombs first. The ranks that are one card short of a bomb
// sit together, so the player sees at once what can be finished.
function arrangeBomb(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.bomb;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: H.fix(cs), order, bonus });
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, uses, add, o);
  const ranks = [];
  for (let r = 0; r < 13; r++) if (rankCount(r)) ranks.push(r);
  // the ranks with the most cards first: a bomb, then a triple that is one card short
  ranks.sort((a, b) => rankCount(b) - rankCount(a) || strength(b, level) - strength(a, level));
  for (const r of ranks) {
    const n = rankCount(r);
    if (n >= 4) { const cs = takeRank(r, n); add('炸弹', cs, bombOrder(o, cs.length)); }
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
function arrangeFlush(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.flush;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: H.fix(cs), order, bonus });
  // the wild cards that are not used for their own group are hearts: they go into the heart
  // column, where they may still complete a straight flush. The ones that are left after
  // that stand in a column of their own.
  let wildFree = H.spareWilds;
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, uses, add, o);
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
    if (n >= 4) { const cs = takeRank(r, n); add('炸弹', cs, bombOrder(o, cs.length)); }
    else if (n === 3) add('三张', takeRank(r, 3), o.triple);
    else if (n === 2) add('对子', takeRank(r, 2), o.pair);
    else add('单张', takeRank(r, 1), o.single);
  }
  for (const t of [53, 52]) while (cnt[t] > 0) add('单张', [take(t)], o.single);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : strength(rankOf(t), level))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 多顺子: every run the hand can make gets a column of its own — the straight flushes
// first, then the straights, then the three pairs in a row and the two triples in a row.
// The rest of the hand is grouped by rank.
function arrangeRuns(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, rankCount, take, takeRank } = H;
  const o = ORDERS.few;
  const groups = [];
  const add = (kind, cs, order, bonus) => groups.push({ kind, cards: H.fix(cs), order, bonus });
  if (H.spareWilds) add('配', Array(H.spareWilds).fill(H.wild), 0);
  if (cnt[52] === 2 && cnt[53] === 2) add('天王炸', [take(53), take(53), take(52), take(52)], 1);
  takeWildGroup(H, level, uses, add, o);
  // the runs: a pair may be broken for a straight (that leaves one lone card), a bomb is not
  takeStraightFlushes(H, level, groups, add, o.flush);
  takeStraights(H, level, groups, add, o.straight, 2);
  takeTubes(H, level, add, o.tube);
  takePlates(H, level, add, o.plate);
  // the rest by rank
  const ranks = [];
  for (let r = 0; r < 13; r++) if (rankCount(r)) ranks.push(r);
  ranks.sort((a, b) => strength(b, level) - strength(a, level));
  for (const r of ranks) {
    const n = rankCount(r);
    if (n >= 4) { const cs = takeRank(r, n); add('炸弹', cs, bombOrder(o, cs.length)); }
    else if (n === 3) add('三张', takeRank(r, 3), o.triple);
    else if (n === 2) add('对子', takeRank(r, 2), o.pair);
    else add('单张', takeRank(r, 1), o.single);
  }
  for (const t of [53, 52]) while (cnt[t] > 0) add('单张', [take(t)], o.single);
  const top = (g) => Math.max(...g.cards.map((t) => (t >= 52 ? t - 52 + 14 : strength(rankOf(t), level))));
  groups.sort((a, b) => a.order - b.order || b.cards.length - a.cards.length || top(b) - top(a));
  return groups;
}

// 用配: the same layout as 多牌型, but the wild card (逢人配) is always spent — on the
// combination that is worth the most — and the group it is in comes first. This layout is
// about what the wild card is worth, not about squeezing the last pair out of the hand.
function arrangeWild(cards, level, uses) {
  const groups = arrangeHand(cards, level, uses);
  const wild = level * 4 + 1;
  const withWild = groups.filter((g) => g.cards.includes(wild));
  const without = groups.filter((g) => !g.cards.includes(wild));
  return [...withWild, ...without];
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
function arrangeSuit(cards, level, uses) {
  const H = handTools(cards, level, uses);
  const { cnt, wilds, wild } = H;
  const o = ORDERS.few;
  const groups = [];
  const add = (kind, cs, order) => groups.push({ kind, cards: H.fix(cs), order });
  takeWildGroup(H, level, uses, add, o);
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
//
// The numbers follow the strength of the combination in the game: a straight flush is a
// bomb (it beats every straight and every bomb of fewer than five cards), a bomb is worth
// more the more cards it has, and a card that stands alone is worth almost nothing — it is
// the card the player has the hardest time getting rid of.
const GROUP_VALUE = {
  '天王炸': 12.5, '同花顺': 8.5, '钢板': 6, '三连对': 5.5, '顺子': 5,
  '三带二': 3, '三张': 2, '对子': 2, '单张': 0.4, '配': 0.5, '花色': 0.5, '大牌': 0.4,
};
// A bomb is worth more the more cards it has: a five card bomb beats a four card one.
const bombValue = (n) => 7 + Math.max(0, n - 4) * 0.9;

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
  for (const g of gs) {
    const v = g.kind === '炸弹' ? bombValue(g.cards.length) : (GROUP_VALUE[g.kind] ?? 0.4);
    s += v * (g.bonus || 1);
  }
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

// ---------------------------------------------------------------- 手牌牌力 (docs/card_score.md)
//
// The points of a hand, the way docs/card_score.md sets them down:
//
//   炸弹（同花顺和天王炸也算炸弹）      +4
//   登基牌（手里最大的那张牌）           +1   （整手只加一次）
//   钢板 / 木板（三连对）                +1
//   逢人配                              +1   （已经在炸弹里就不重复加）
//   赘牌：10 以下的单张、6 以下的对子     -1
//   三带二：三同张大、或带的是小对子 → 0；否则 -1
//
// The points are counted on the layout that is on the table: the combinations have been
// optimized first (that is what the arrangement does), so only the cards that could not be
// used in anything are 赘牌.
const POWER_BOMB = 4;
const POWER_BOARD = 1;
const POWER_ONE = 1;
const POWER_CLUTTER = -1;
// the strengths of the 10 and of the 6 (the level card is the biggest of the naturals, so it
// is never a small card)
const POWER_SMALL = 8;
const POWER_SMALL_PAIR = 4;
// the level card, A and K are big enough to carry a 三带二 on their own
const POWER_BIG_TRIPLE = 11;

// The lines that say what the points mean, by the number of cards in the hand
// (docs/card_score.md, section four): a short hand cannot make a bomb, so the same points
// mean something else in a hand of 8 cards than in a hand of 27.
const POWER_LINES = [
  { n: 8, strong: -2, weak: -4 },
  { n: 11, strong: -1, weak: -4 },
  { n: 14, strong: 0, weak: -3 },
  { n: 17, strong: 1, weak: -2 },
  { n: 20, strong: 3, weak: -1 },
  { n: 24, strong: 6, weak: 2 },
  { n: 27, strong: 8, weak: 4 },
];

// 强牌 / 中牌 / 弱牌 — the lines above, interpolated in between.
export function powerRole(score, n) {
  const lines = POWER_LINES;
  let a = lines[0], b = lines[0];
  if (n >= lines[lines.length - 1].n) a = b = lines[lines.length - 1];
  else {
    for (let i = 0; i < lines.length - 1; i++) {
      if (n >= lines[i].n && n <= lines[i + 1].n) { a = lines[i]; b = lines[i + 1]; break; }
    }
  }
  const t = a === b ? 0 : (n - a.n) / (b.n - a.n);
  const strong = Math.round(a.strong + (b.strong - a.strong) * t);
  const weak = Math.round(a.weak + (b.weak - a.weak) * t);
  if (score >= strong) return '强牌';
  if (score > weak) return '中牌';
  return '弱牌';
}

// The points of a layout: how strong the hand is as it is laid out.
// `groups` are the columns of the layout (the kinds are the ones of cards.js).
export function handPower(groups, level) {
  const wild = level * 4 + 1;
  const items = [];
  let score = 0;
  let n = 0;
  const add = (label, delta, cards) => { score += delta; items.push({ label, delta, cards }); };
  // the biggest card of the hand: the 登基牌. Only the big joker, the small joker and the
  // level card (when there are two of them) count — a single A is not a 登基牌.
  let levelCount = 0;
  for (const g of groups) for (const t of g.cards) if (t < 52 && rankOf(t) === level) levelCount++;
  const bigOf = (t) => (t === 53 ? 4 : t === 52 ? 3 : (t < 52 && rankOf(t) === level && levelCount >= 2 ? 2 : 0));
  let foundation = null;
  for (const g of groups) {
    for (const t of g.cards) {
      const p = bigOf(t);
      if (p && (!foundation || p > foundation.p)) foundation = { p, g };
    }
  }
  for (const g of groups) {
    n += g.cards.length;
    const ranks = new Map();
    for (const t of g.cards) { const r = rankOf(t); ranks.set(r, (ranks.get(r) || 0) + 1); }
    const isBomb = g.kind === '炸弹' || g.kind === '天王炸' || g.kind === '同花顺';
    if (isBomb) add('炸弹', POWER_BOMB, g.cards);
    else if (g.kind === '钢板' || g.kind === '三连对') add(g.kind, POWER_BOARD, g.cards);
    if (foundation && g === foundation.g) add('登基牌', POWER_ONE, g.cards);
    if (g.cards.includes(wild) && !isBomb) add('逢人配', POWER_ONE, g.cards);
    if (g.kind === '单张') {
      const t = g.cards[0];
      if (t < 52 && strength(rankOf(t), level) <= POWER_SMALL) add('赘牌', POWER_CLUTTER, g.cards);
    } else if (g.kind === '对子') {
      const t = g.cards[0];
      if (t < 52 && strength(rankOf(t), level) <= POWER_SMALL_PAIR) add('赘牌', POWER_CLUTTER, g.cards);
    } else if (g.kind === '三带二') {
      let triple = null, pair = null;
      for (const [r, c] of ranks) { if (c === 3) triple = r; else if (c === 2) pair = r; }
      const big = triple !== null && (triple === level || strength(triple, level) >= POWER_BIG_TRIPLE);
      const small = pair !== null && strength(pair, level) <= POWER_SMALL_PAIR;
      if (!(big || small)) add('三带二', POWER_CLUTTER, g.cards);
    }
  }
  return { score, role: powerRole(score, n), items, cards: n };
}

// The kinds that are a play of their own (the columns the arrangement makes).
const PLAY_KINDS = ['炸弹', '天王炸', '同花顺', '钢板', '三连对', '顺子', '三带二', '三张', '对子', '单张'];

// What kind of combination these cards are.
//
// A column can lose cards while they are played (the arrangement stays as it is), and then
// it is no longer the kind it was: a 三带二 that lost its triple is a pair now. This names
// the kind of what is left; null when the cards are not a combination of their own.
export function kindOf(cards, level) {
  const n = cards.length;
  if (!n) return null;
  const wild = level * 4 + 1;
  // the jokers stand on their own
  const jokers = cards.filter((t) => t >= 52);
  if (jokers.length === n) {
    if (n === 4) return '天王炸';
    if (n === 2 && cards[0] === cards[1]) return '对子';
    return null;
  }
  // the ranks and how many cards of each: the wild card counts as the level rank
  const ranks = new Map();
  for (const t of cards) {
    const r = t === wild ? level : (t >> 2);
    ranks.set(r, (ranks.get(r) || 0) + 1);
  }
  const list = [...ranks.entries()];
  if (list.length === 1) {
    if (n === 1) return '单张';
    if (n === 2) return '对子';
    if (n === 3) return '三张';
    if (n >= 4) return '炸弹';
    return null;
  }
  if (n === 5) {
    // a full house: three of one rank and two of another
    const counts = list.map(([, c]) => c).sort((a, b) => b - a);
    if (counts[0] === 3 && counts[1] === 2) return '三带二';
    // a straight or a straight flush: five ranks in a row (A2345 and 10JQKA are the two
    // that wrap, the engine's own windows)
    const window = WINDOWS.find((w) => list.every(([r]) => w.includes(r)));
    if (!window) return null;
    const suits = new Set(cards.filter((t) => t < 52).map((t) => t & 3));
    return suits.size === 1 ? '同花顺' : '顺子';
  }
  if (n === 6) {
    // two triples in a row (钢板) or three pairs in a row (三连对)
    const counts = list.map(([, c]) => c);
    if (list.length === 2 && counts.every((c) => c === 3)) {
      return PLATE_WINDOWS.some((w) => list.every(([r]) => w.includes(r))) ? '钢板' : null;
    }
    if (list.length === 3 && counts.every((c) => c === 2)) {
      return TUBE_WINDOWS.some((w) => list.every(([r]) => w.includes(r))) ? '三连对' : null;
    }
    return null;
  }
  return null;
}

// The frozen arrangement: the columns keep their order and only lose the cards that were
// played. `cards` are the cards that are still in the hand; `miss` are the cards that no
// column took (there should be none).
export function shrinkGroups(groups, cards, level) {
  const left = new Map();
  for (const t of cards) left.set(t, (left.get(t) || 0) + 1);
  const out = [];
  for (const g of groups) {
    const keep = [];
    for (const t of g.cards) {
      const n = left.get(t) || 0;
      if (n <= 0) continue;
      left.set(t, n - 1);
      keep.push(t);
    }
    if (!keep.length) continue;
    // the kind may no longer be the one it was: a 三带二 that lost its triple is a pair now,
    // and cards that are not a combination of their own get no name at all
    let kind = g.kind;
    if (keep.length !== g.cards.length && PLAY_KINDS.includes(g.kind)) {
      kind = kindOf(keep, level);
    }
    out.push({ kind, cards: keep });
  }
  const miss = [];
  for (const [t, n] of left) for (let i = 0; i < n; i++) miss.push(t);
  return { groups: out, miss };
}

// Does the arrangement cover all these cards? A card that it does not cover is a card that
// showed up out of nowhere (the tribute) — the arrangement is out of date then.
export function groupsCover(groups, cards) {
  const have = new Map();
  for (const g of groups) for (const t of g.cards) have.set(t, (have.get(t) || 0) + 1);
  for (const t of cards) {
    const n = have.get(t) || 0;
    if (n <= 0) return false;
    have.set(t, n - 1);
  }
  return true;
}

// The points of a layout in one line: how much is positive and how much is negative, and
// what the points are for（炸弹×2 +8、三连对 +1、赘牌 -1）.
export function powerSummary(power) {
  const m = new Map();
  let pos = 0, neg = 0;
  for (const it of (power && power.items) || []) {
    const e = m.get(it.label) || { n: 0, delta: it.delta };
    e.n++;
    m.set(it.label, e);
    if (it.delta > 0) pos += it.delta; else neg += it.delta;
  }
  const parts = [];
  for (const [label, e] of m) {
    const sum = e.delta * e.n;
    parts.push((e.n > 1 ? T(label) + '×' + e.n : T(label)) + ' ' + (sum > 0 ? '+' : '') + sum);
  }
  return { pos, neg, parts, text: parts.join('、') };
}

// The frozen arrangement.
//
// It is worked out when the player arranges (or changes the way of arranging, or groups
// cards by hand) and then it stays as it is: while the cards are played the columns only
// lose the cards that were played, in the order they were arranged in. A new arrangement is
// only made when the key changed — the key says what the arrangement was made for (the way
// of arranging and the cards the player grouped by hand) — or when a card shows up that the
// arrangement does not cover (the tribute changes the hand at the root).
//
// `frozen` is the arrangement in force ({key, groups}), `cards` are the cards the
// arrangement is about.
export function frozenArrange(frozen, key, planId, cards, level) {
  if (frozen && frozen.key === key && groupsCover(frozen.groups, cards)) return frozen;
  const groups = arrangeWith(planId, cards, level).map((g) => ({ kind: g.kind, cards: g.cards.slice() }));
  // the cards that no column took become a column of their own: then the arrangement covers
  // the whole hand, and a card that shows up later is a sign that it is out of date
  const taken = new Map();
  for (const g of groups) for (const t of g.cards) taken.set(t, (taken.get(t) || 0) + 1);
  const miss = [];
  for (const t of cards) {
    const n = taken.get(t) || 0;
    if (n > 0) { taken.set(t, n - 1); continue; }
    miss.push(t);
  }
  if (miss.length) groups.push({ kind: '单张', cards: sortCards(miss, level, true) });
  return { key, groups };
}

// The ways to arrange a hand on offer. Each one lays the cards out differently.
//
//   多炸弹   按点数聚拢：炸弹排最前，三张、对子依次，看哪些点数差一张成炸弹
//   多同花   每门花色的同花顺抽出来放最前，其余按点数分列
//   多顺子   能成的连牌（顺子 / 三连对 / 钢板）各占一列，其余按点数分列
//   多牌型   牌型分组：炸弹、同花顺、钢板、三连对、顺子、三带二、三张、对子、单张各一列
//   少单张   尽量少留单牌：连牌可以拆对子、必要时拆炸弹
//   用配     逢人配一定用上：用最能撑起它的组合，那一列排在最前
//   排大小   按牌力分三档：大牌 / 中牌 / 小牌，档内从大到小
//   排花色   按花色分列：一门花色一列，该花色的同花顺抽出来
//
// `order` is where the button sits in the row: a fixed order, so that the player learns
// where each way of arranging is instead of hunting for it. The eight come in four pairs —
// the three that hunt for the strongest combinations, the two that group by card type, the
// two that only sort the hand, and the one that is about the wild card — and within a pair
// the more used one comes first.
// `prefer` says which combination the wild card (逢人配) should be spent on for this way of
// arranging: 多炸弹 wants a bomb, 多同花 wants a straight flush, 多顺子 wants a straight.
// Without it the score alone decides, so the wild card would end up in the same place in
// every layout — 多同花 would then be 多炸弹 with another name.
const ARRANGE_PLANS = [
  { id: 'bomb', label: '多炸弹', order: 1, prefer: ['炸弹'], run: arrangeBomb },
  { id: 'flush', label: '多同花', order: 2, prefer: ['同花顺'], run: arrangeFlush },
  { id: 'runs', label: '多顺子', order: 3, prefer: ['顺子'], run: arrangeRuns },
  { id: 'groups', label: '多牌型', order: 4, run: arrangeHand },
  { id: 'few', label: '少单张', order: 5, pick: 'few', run: arrangeFew },
  { id: 'wild', label: '用配', order: 6, pick: 'wild', run: arrangeWild },
  { id: 'size', label: '排大小', order: 7, noWild: true, run: arrangeSize },
  { id: 'suit', label: '排花色', order: 8, keepWild: true, run: arrangeSuit },
];

// How many wild plans a way of arranging is tried with. Building a layout and scoring it is
// the expensive part, and the hand is redrawn on every move — so only the plans that are
// worth the most are tried.
//
// Sixteen is enough to reach the best plan every time (measured on 2000 random hands: with
// eight there were hands whose best plan was never tried, with sixteen there were none),
// and it costs about a millisecond for a hand that holds a wild card.
const MAX_WILD_PLANS = 16;

// The wild plans a way of arranging is tried with.
//
// A way of arranging that names a combination (多炸弹 wants a bomb, 多同花 a straight
// flush) is tried with the plans that spend the wild card that way first; the plans that
// are worth the most come next. The wild card that is not spent is always worth a try —
// sometimes it cannot complete anything.
function plansFor(mode, all) {
  if (mode.noWild || mode.keepWild) return all.slice(0, 1);
  const wanted = (mode.prefer ? all.filter((p) => p.uses.some((u) => mode.prefer.includes(u.kind))) : [])
    .sort((a, b) => b.value - a.value);
  const rest = all.filter((p) => !wanted.includes(p)).sort((a, b) => b.value - a.value);
  const tried = [...wanted, ...rest].slice(0, MAX_WILD_PLANS);
  if (mode.pick === 'wild') {
    // 用配: the wild card is spent, not kept
    const spent = tried.filter((p) => p.uses.length);
    if (spent.length) return spent;
  }
  if (!tried.includes(all[0])) tried.push(all[0]);
  return tried;
}

// How strong the combination a wild card completes is: a straight flush is a bomb (it beats
// every straight and every bomb of fewer than five cards), so it is the strongest of the
// three.
const SPEND_RANK = { '同花顺': 3, '炸弹': 2, '顺子': 1 };
// The strongest combination the wild card(s) of a plan complete.
const spendRank = (wp) => Math.max(0, ...wp.uses.map((u) => SPEND_RANK[u.kind] || 0));

// How well a way of spending the wild card suits this way of arranging: 0 is the
// combination the way of arranging is named after, 1 is keeping the wild card as a spare
// card, 2 is anything else. A way of arranging without a preference leaves it all to the
// score.
function useRank(mode, wp) {
  if (!mode.prefer || !mode.prefer.length) return 0;
  if (wp.uses.some((u) => mode.prefer.includes(u.kind))) return 0;
  return wp.uses.length ? 2 : 1;
}

// The cards that stand alone in a layout: the ones in a column of their own. They are the
// cards the player has the hardest time getting rid of.
const loneCards = (groups) => groups.filter((g) => g.kind === '单张').reduce((a, g) => a + g.cards.length, 0);

// Two layouts of the same worth: the one with fewer plays wins — the hand goes out faster.
function betterLayout(a, b) {
  if (a.score !== b.score) return a.score > b.score;
  return a.groups.length < b.groups.length;
}

// The layouts on offer for this hand: one per way of arranging, the best one of each.
// Every way of spending the wild card(s) is tried for every way of arranging, and the best
// one for each wins; the score decides, so whether the wild completes a bomb, a straight
// flush or a straight depends on the hand — unless the way of arranging names its own
// combination, which wins outright.
// Sorted by score, so the first one is the layout that fits this hand best.
export function arrangeCandidates(cards, level) {
  const all = wildPlans(cards, level);
  const byPlan = new Map();
  for (const mode of ARRANGE_PLANS) {
    let best = null;
    for (const wp of plansFor(mode, all)) {
      const groups = mode.run(cards, level, wp.uses);
      const cand = {
        id: mode.id + ':' + wp.id,
        label: mode.label,
        // The button reads 「label·炸弹」: the second part says what the wild card was spent
        // on. A way of arranging that is named after a combination already says it — 多炸弹
        // would read 「多炸弹·炸弹」 — so it keeps the button short.
        wild: mode.prefer ? '' : wp.label,
        order: mode.order,
        use: wp,
        groups,
        score: scoreLayout(groups, level),
      };
      const rank = useRank(mode, wp);
      const prevRank = best ? useRank(mode, best.use) : 9;
      // 用配: the wild card is spent on the strongest combination it can complete (a
      // straight flush before a bomb before a straight); the other ways of arranging: the
      // score decides. Two layouts of the same worth: the one with fewer plays wins — the
      // hand goes out faster.
      const better = !best || rank < prevRank || (rank === prevRank && (
        mode.pick === 'wild'
          ? spendRank(wp) > spendRank(best.use) || (spendRank(wp) === spendRank(best.use) && betterLayout(cand, best))
          : mode.pick === 'few'
            ? loneCards(cand.groups) < loneCards(best.groups)
              || (loneCards(cand.groups) === loneCards(best.groups) && betterLayout(cand, best))
            : betterLayout(cand, best)));
      if (better) best = cand;
    }
    byPlan.set(mode.id, best);
  }
  const out = [];
  // the strength of the hand each way of arranging leaves (docs/card_score.md): the ways are
  // ranked by it, and the best one is the one the player gets by default
  for (const c of byPlan.values()) {
    c.pw = handPower(c.groups, level);
    c.power = c.pw.score;
  }
  for (const c of [...byPlan.values()].sort((a, b) => (b.power - a.power) || (b.score - a.score) || (a.groups.length - b.groups.length))) {
    // every way of arranging stays on offer, even when two of them give the same columns
    // for this hand: the player asked for a way of arranging, not for a set of layouts
    out.push(c);
  }
  return out;
}

// One layout in a given way (the way of arranging and the way of spending the wild card the
// player picked).
export function arrangeWith(planId, cards, level) {
  const [pid, uid] = String(planId || '').split(':');
  const mode = ARRANGE_PLANS.find((p) => p.id === pid) || ARRANGE_PLANS[0];
  const plans = wildPlans(cards, level);
  const wp = plans.find((u) => u.id === (uid || 'keep')) || plans[0];
  return mode.run(cards, level, wp.uses);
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
