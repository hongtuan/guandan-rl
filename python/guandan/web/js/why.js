// Why the AI played that: the conclusion, the numbers behind it and what else it weighed.
//
// The data comes from the server (the "why" block of an AI decision, see
// guandan/explain.py); the words are here, so that the interface can be in another
// language than the record file. The Chinese wording of the server (the "text" of the
// entry) is the same -- tests/test_ai_thinking.py keeps the two in step.
import { T, tr } from './i18n.js';

// How clear the choice was (the expected level gain, in levels). The same numbers as
// in guandan/explain.py.
const GAP_BIG = 0.30;
const GAP_SMALL = 0.10;

export function fmtVal(v) {
  return v == null ? '-' : (v >= 0 ? '+' : '') + Number(v).toFixed(2);
}

export function fmtGap(v) {
  return v == null ? '-' : Math.abs(Number(v)).toFixed(2);
}

// The reason of a decision, in words (the codes come from src/strategy.rs).
export function reasonText(r) {
  if (!r || !r.code || r.code === 'ok') return T('按 AI 首选出牌');
  const code = r.code;
  if (code === 'avoid_feed') return T('对手还剩 {n} 张，这个牌型正好 {n} 张，不送牌', { n: r.count });
  if (code === 'safe_type') return T('对手大概率要不起这个牌型（把握 {p}%）', { p: r.percent == null ? 0 : r.percent });
  if (code === 'partner') return T('队友出的牌，不抢（谁打谁收）');
  if (code === 'partner_go') return T('接了就能走完，拿最好的名次');
  if (code === 'partner_clean') return T('接了正好把难出的牌走掉');
  if (code === 'forced') return T('只有这一手可出');
  if (code === 'timeout') return T('思考超时，按 AI 快招出牌');
  if (code === 'search') return T('搜索推演后选定');
  if (code === 'rule') return T('规则选定（理牌后按规则出牌）');
  if (code === 'fused') return T('规则与 AI 融合后选定');
  if (code === 'tribute' || code === 'tribute_rule') return T('还贡（按规则还最小牌）');
  if (code === 'alt') {
    const v = r.veto;
    return v && v.code ? T('策略改选：{why}', { why: reasonText(v) }) : T('策略改选（首选被否决）');
  }
  return T('按 AI 首选出牌');
}

// The one line that says why this move was played.
export function conclusionText(entry) {
  const e = entry || {};
  const reason = e.reason || {};
  const code = reason.code;
  const w = e.why || null;
  if (code && code !== 'ok' && code !== 'net') {
    const t = reasonText(reason);
    if (t) return t;
  }
  if (code === 'forced') return T('只有这一手可出');
  if (e.source === 'tribute') return T('还贡（按规则还最小牌）');
  if (e.source === 'search') return T('搜索推演后选定');
  if (w && w.value_kind === 'rule') return T('规则选定（理牌后按规则出牌）');
  if (e.source === 'rule') return T('规则与 AI 融合后选定');
  if (!w || w.q == null) return T('按 AI 首选出牌');
  const q = Number(w.q);
  if (w.top_q != null && Number(w.top_q) > q + 1e-6) {
    return T('AI 首选是别的（{top}），这手 {q}', { top: fmtVal(w.top_q), q: fmtVal(w.q) });
  }
  const gap = w.gap == null ? null : Number(w.gap);
  if (gap != null && gap < GAP_SMALL) {
    return T('AI 评分最高的一手，但和次选只差 {gap} —— 局面接近，没有明显更好的选择', { gap: fmtGap(w.gap) });
  }
  if (gap != null && gap >= GAP_BIG) {
    return T('AI 评分最高的一手（期望 {q}，比次选高 {gap}）', { q: fmtVal(w.q), gap: fmtGap(w.gap) });
  }
  return T('AI 评分最高的一手（期望 {q}）', { q: fmtVal(w.q) });
}

// What the hand looks like after the move.
export function handLine(w) {
  if (!w) return '';
  const bits = [];
  if (w.hands_after != null) {
    bits.push(w.hands_after === 0
      ? T('这手打完就走完了（头游）')
      : T('打完这手还要 {n} 手出得完', { n: w.hands_after }));
  }
  if (w.dead_after) bits.push(T('{n} 张孤牌', { n: w.dead_after }));
  if (w.bombs_after) bits.push(T('留 {n} 个炸弹', { n: w.bombs_after }));
  if (w.sfs_after) bits.push(T('留 {n} 条同花顺', { n: w.sfs_after }));
  return bits.length ? T('手牌：{b}', { b: bits.join('、') }) : '';
}

// The numbers behind the decision: the score, the position and the hand afterwards.
export function dataLines(entry) {
  const w = (entry || {}).why;
  if (!w) return [];
  const out = [];
  if (w.q != null) {
    let line = w.value_kind === 'rule'
      ? T('规则评分 {q}', { q: fmtVal(w.q) })
      : T('期望升级 {q}', { q: fmtVal(w.q) });
    if (w.top_q != null && Number(w.top_q) > Number(w.q) + 1e-6) {
      line += T('（AI 首选 {top}，这手不是 AI 的首选）', { top: fmtVal(w.top_q) });
    } else if (w.alt_q != null) {
      line += T('（次选 {alt}）', { alt: fmtVal(w.alt_q) });
    }
    out.push(line);
  }
  const bits = [];
  if (w.leading === true) bits.push(T('领出'));
  else if (w.leading === false) bits.push(T('跟牌'));
  if (w.mine != null) bits.push(T('我方剩 {n} 张', { n: w.mine }));
  if (w.opps && w.opps.length) bits.push(T('对手剩 {n} 张', { n: w.opps.join(' / ') }));
  if (bits.length) out.push(T('局势：{b}', { b: bits.join(' · ') }));
  const hand = handLine(w);
  if (hand) out.push(hand);
  return out;
}

// What else the AI weighed, and why it did not play it.
export function altLines(entry, limit) {
  const lim = limit == null ? 3 : limit;
  const out = [];
  for (const a of ((entry || {}).alts || []).slice(0, lim)) {
    const bits = [];
    if (a.q != null) bits.push(fmtVal(a.q));
    if (a.veto) {
      const t = reasonText(a.veto);
      if (t) bits.push(t);
    }
    let line = T('没选：{desc}', { desc: tr(a.desc || '') });
    if (bits.length) line += T('（{b}）', { b: bits.join(' —— ') });
    out.push(line);
  }
  return out;
}

// The whole decision, as the lines it is shown in.
// `altLimit` caps how many of the alternatives are listed (the review window shows
// fewer than the decision log, to keep the window short).
export function whyLines(entry, altLimit) {
  const e = entry || {};
  const out = [conclusionText(e)];
  for (const l of dataLines(e)) out.push(l);
  for (const l of altLines(e, altLimit)) out.push(l);
  return out;
}
