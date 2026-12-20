// 复盘 / 桌面回放：手牌的「理法」（列）和画法。
//
// 两个界面看的是同一件事：一个人手里剩下的牌，按他当时的理法摆着。
// 这里放两样东西：
//
//   · inferLayout()  —— **从出牌历史逆推**出来的理法
//   · columnCards() / splitRows() —— 把这些列画出来（单行/列，或最多两行）
//
// 为什么理法要逆推：出牌历史里已经带着理牌意图 —— 每一手出牌就是「这几张捏在
// 一起、当一个整体打出去的」，这是关于这个人当时怎么摆牌最硬的证据。事后拿剩下
// 的牌重新理一遍（cards.js 的 arrangeHand / arrangeCandidates）只能算出「哪种摆法
// 牌力最强」，那是引擎的意见，不是这个人当时摆的样子。
//
// 逆推出来的理法**只算一次**：回放往前走的时候，列只减牌、不挪位（跟玩牌界面的
// 「冻结理牌」一个规矩）。

import { cardEl, kindOf, arrangeHand, playCards } from './cards.js';

// 引擎的牌型编号（src/moves.rs::Kind）→ 名字。
// 用的是**客户端**的叫法（cards.js::kindOf 那一套：'三张' 而不是引擎的 '三同张'），
// 这样逆推出来的列和理牌界面的列说的是同一种话。
const KIND_NAMES = ['过', '单张', '对子', '三张', '三带二', '顺子', '三连对', '钢板', '炸弹', '同花顺', '天王炸'];
// 还贡（进贡/还贡）不是出牌：它只是把一张牌换到别人手里，不摆出牌型。
const KIND_TRIBUTE = 11;

// ------------------------------------------------------------------ 逆推理法

// 这个人打出去过的牌 ⇒ 一手一列（按出牌先后）。
// 牌型取**记录里的 kind**（引擎知道这一手到底是什么），不拿牌面反推 ——
// 逢人配能替别的点数：♦7 + ♥J(配) 是「对子 7」，光看牌面是看不出来的。
function kindOfMove(mv, cards, level) {
  const k = mv ? mv.kind : null;
  if (k === KIND_TRIBUTE) return null;          // 还贡不是出牌：没有牌型
  if (typeof k === 'number' && k > 0 && k < KIND_NAMES.length) return KIND_NAMES[k];
  const kk = kindOf(cards, level);
  return kk || (cards.length === 1 ? '单张' : null);
}

// 这个人从头到尾的理法（列）。
//
//   pool  —— 他开局那手牌（多重集：掼蛋两副牌，同一张牌可能有两份）
//   plays —— 他的出牌历史（playsOfSeat 给的：每一手带它在整局里的第几手）
//   level —— 级牌
//
// 返回 [{kind, cards, until}]：先是他打出去过的（出牌顺序），再是他一直没打出去的
// （按牌型分列，游戏自己的惯例）。
//
// `until` = 这一列是第几手打空���：那一手打出去以后，这一列就空了。
// 一直没打出去的列 until = null（永远是满的）。
export function inferLayout(pool, plays, level) {
  // 没有开局那手牌（老记录）⇒ 摆不出来：宁可空着，也不要摆出这人手里没有的牌
  if (!pool || !pool.length) return [];
  const left = new Map();
  for (const t of pool || []) left.set(t, (left.get(t) || 0) + 1);
  const cols = [];
  for (const mv of plays || []) {
    const cards = (mv.cards || []).slice();
    if (!cards.length) continue;
    // 牌离手了
    for (const t of cards) {
      const n = left.get(t) || 0;
      if (n > 0) left.set(t, n - 1);
    }
    // 列里的牌按**出牌时摆的顺序**排（点数从小到大，和桌上摆出来的那一手一样）
    const shown = (typeof mv.kind === 'number' && mv.kind > 0 && mv.kind < KIND_NAMES.length)
      ? playCards(cards, level, mv.kind, mv.key || 0)
      : cards;
    cols.push({ kind: kindOfMove(mv, cards, level), cards: shown, until: mv.at });
  }
  // 一直没打出去的牌：排在最后的几列（没有出牌证据 ⇒ 按牌型分）
  const rest = [];
  for (const [t, n] of left) for (let i = 0; i < n; i++) rest.push(+t);
  for (const g of arrangeHand(rest, level)) {
    if (g.cards && g.cards.length) cols.push({ kind: g.kind, cards: g.cards.slice(), until: null });
  }
  return cols;
}

// 一份出牌历史里，某个人打出去的那些手（按顺序）：
//   cards —— 这一手打的牌
//   kind  —— 引擎给的牌型（0 = 过，11 = 还贡）
//   key   —— 引擎给的牌型序号（这一手的大小）
//   at    —— 这一手在整局里的第几手（0 起）
// 「过」不带牌，跳过；**还贡留着**（它把一张牌换到别人手里，那张牌也要从
// 手里拿掉）。
export function playsOfSeat(moves, seat) {
  const out = [];
  (moves || []).forEach((m, i) => {
    if (!m || m.seat !== seat || m.pass) return;
    if (!(m.cards || []).length) return;
    out.push({ cards: m.cards.slice(), kind: m.kind, key: m.key, at: i });
  });
  return out;
}

// 第 k 手之后（k 手已经打出去了）这个人手里的牌：还立在那儿的列，和没进
// 任何一列的牌。
//
// 一列在它那一手打出去之后就空了（until < k）—— 列**不挪位**，只是空掉。
// ⚠️ 不能靠「牌面」去减：掼蛋两副牌，同一张牌有两份，打出去一份，手里那份
// 还在 —— 按牌面减会把没打的那一份也算成打掉了。
export function handAt(layout, cards, k) {
  const cols = [];
  for (const c of layout || []) {
    if (c.until !== null && c.until < k) continue;   // 这一手已经打出去了
    cols.push({ kind: c.kind, cards: c.cards });
  }
  // 没进任何一列的牌（进贡动过的那张）：它不在这个人的手里，却摆在他面前
  const have = new Map();
  for (const c of cols) for (const t of c.cards) have.set(t, (have.get(t) || 0) + 1);
  const left = new Map();
  for (const t of cards || []) left.set(t, (left.get(t) || 0) + 1);
  const miss = [];
  for (const [t, n] of left) {
    const extra = n - (have.get(t) || 0);
    for (let i = 0; i < extra; i++) miss.push(+t);
  }
  return { groups: cols, miss };
}

// ------------------------------------------------------------------ 画法

// 这些列摆成一条牌带：每一列的第一张离前一张远一点（gap，看得出这里换了一列），
// 每一列的最后一张收一收（end，这一列到这儿为止）。
// 复盘弹窗和桌面回放**共用**这个画法 ⇒ 两个界面的理法长得一样。
export function columnCards(groups, level, opts = {}) {
  const out = [];
  const gs = (groups || []).filter((g) => g && g.cards && g.cards.length);
  gs.forEach((g, gi) => {
    const before = gs[gi - 1];
    g.cards.forEach((t, i) => {
      const el = cardEl(t, { level, size: opts.size || 'm' });
      if (i === 0 && before && before.kind !== g.kind) el.classList.add('gap');
      if (opts.end && i === g.cards.length - 1) el.classList.add('end');
      out.push(el);
    });
  });
  return out;
}

// 单张的牌连成一片（单独一张单牌说明不了什么）：相邻的两列单张并成一列。
export function mergeSingles(groups) {
  const out = [];
  for (const g of (groups || [])) {
    if (!g || !g.cards || !g.cards.length) continue;
    const last = out[out.length - 1];
    if (g.kind === '单张' && last && last.kind === '单张') last.cards.push(...g.cards);
    else out.push({ kind: g.kind, cards: g.cards.slice() });
  }
  return out;
}

// 一行有多宽：每张牌走一步，每一列的最后一张多走一点（收一收，看得出列到头了），
// 每一列的第一张离前一张远一点（gap）。
function lineSize(cols, mcw) {
  let n = 0, extra = 0;
  cols.forEach((g, i) => {
    n += g.cards.length;
    extra += mcw * 0.2;      // 这一列的最后一张
    if (i > 0) extra += 2;   // 这一列的第一张（离前一张远一点）
  });
  return { n, extra };
}

// 这些列摆成**最多两行**。
//
// 列还是那些列（理法不变），这里只管怎么摆得下：切成两行，牌叠得够紧，
// 每行才放得进座位那么宽的地方。
//
//   width —— 一行能有多宽（像素）
//   mcw   —— 一张牌多宽（像素）
//
// 返回 {rows: [[列…], [列…]], adv: 每张牌走多远}。adv 是牌距：越大牌越清楚，
// 越小叠得越紧。
export function splitRows(groups, width, mcw) {
  const cols = mergeSingles(groups);
  const m = mcw || 24;
  const maxAdv = m * 0.5;      // 平常的样子：露出半张牌
  const minAdv = m * 0.22;     // 最紧的样子：牌点还看得见
  const w = Math.max(40, width || 0);
  if (!cols.length) return { rows: [], adv: maxAdv };
  // 切成两行：在所有切法里挑一个，让两行都放得下的牌距最大（行最均衡）
  let best = null;
  for (let k = 1; k < cols.length; k++) {
    const a = cols.slice(0, k), b = cols.slice(k);
    const sa = lineSize(a, m), sb = lineSize(b, m);
    const adv = Math.min(maxAdv,
      (w - sa.extra) / Math.max(1, sa.n),
      (w - sb.extra) / Math.max(1, sb.n));
    if (!best || adv > best.adv) best = { rows: [a, b], adv };
  }
  if (!best) {
    // 只有一列：一行摆完
    const s = lineSize(cols, m);
    const adv = Math.min(maxAdv, (w - s.extra) / Math.max(1, s.n));
    return { rows: [cols], adv: Math.max(minAdv, adv) };
  }
  // 实在放不下就压到最紧 —— 宁可两行挤一点，也不要摆成三行
  return { rows: best.rows, adv: Math.max(minAdv, best.adv) };
}

// 一行能有多宽。
//
//   seatEl —— 这些牌画在哪个座位上（CSS 给座位一个宽度：--mh-w，300px，
//              左右两家 190px）
//   slotEl —— 矮屏时牌画在横条里（那一格自己有多宽就多宽）
export function rowWidth(seatEl, slotEl, fallback = 300) {
  if (slotEl) {
    const w = slotEl.clientWidth
      || (slotEl.getBoundingClientRect && slotEl.getBoundingClientRect().width);
    if (w > 0) return w;
  }
  if (seatEl) {
    const px = cssPx(seatEl, '--mh-w');
    if (px > 0) return px;
  }
  return fallback;
}

// 一张牌多宽：CSS 上的 --mcw（24px / 19px / 18px / 16px 四档）。
export function cardWidth(el, fallback = 24) {
  const px = cssPx(el, '--mcw');
  return px > 0 ? px : fallback;
}

// CSS 上的一个长度（像素）。
function cssPx(el, name) {
  try {
    const cs = getComputedStyle(el);
    const px = parseFloat(cs && cs.getPropertyValue(name));
    if (px > 0) return px;
  } catch (e) {
    // 没有版面（单元测试里）⇒ 用默认值
  }
  return 0;
}
