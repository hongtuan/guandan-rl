// The tribute of the round: who paid which card, who gave a card back, and who leads
// after the tribute. The panel (the play statistics) shows it between its heading and
// the table, so that the cards that were given away stay readable while the round is
// played.
//
// 单贡 / 双贡 / 内贡 all look the same here: one line for every card that was paid,
// with the card that came back and the player who leads after the tribute.
// 抗贡 (the tribute was resisted) has no cards at all: the big jokers that stopped it
// are shown instead.
import { cardName } from './cards.js';
import { h } from './util.js';
import { T } from './i18n.js';

// The lines of the tribute block, one for every card that was paid. Empty when the
// round had no tribute (the first round of a match, a quick game).
export function tributeLines(s, nameOf) {
  const trib = s.tribute || [];
  if (s.anti_tribute) return [antiLine(s, nameOf)];
  const gives = trib.filter((t) => !t.is_return);
  if (!gives.length) return [];
  const lines = gives.map((t) => {
    const back = trib.find((r) => r.is_return && r.from === t.to && r.to === t.from);
    if (!back) {
      // the card has not come back yet (the round is still in the tribute phase)
      return T('{who} 进贡 {card} 给 {to}；', {
        who: nameOf(t.from), card: cardName(t.card), to: nameOf(t.to),
      });
    }
    return T('{who} 进贡 {card} 给 {to}，{to}还贡 {card2} 给 {who}；', {
      who: nameOf(t.from), card: cardName(t.card), to: nameOf(t.to), card2: cardName(back.card),
    });
  });
  // the player who leads after the tribute says so on their own line
  const leader = s.tribute_leader;
  if (leader != null && leader >= 0) {
    let i = gives.findIndex((t) => t.from === leader);
    if (i < 0) i = 0;
    lines[i] += T('由{who}领出；', { who: nameOf(leader) });
  }
  return lines;
}

// 抗贡: nobody paid, because the side that had to pay holds the two big jokers.
function antiLine(s, nameOf) {
  const holders = s.tribute_jokers || [];
  let line;
  if (holders.length) {
    line = T('{who} 抗贡（大王：{dist}）；', {
      who: holders.map((j) => nameOf(j.seat)).join('/'),
      dist: holders.map((j) => `${nameOf(j.seat)}×${j.count}`).join('、'),
    });
  } else {
    line = T('抗贡（进贡方持有两张大王）；');
  }
  const leader = s.tribute_leader;
  if (leader != null && leader >= 0) line += T('由{who}领出；', { who: nameOf(leader) });
  return line;
}

// The block itself (null when the round had no tribute).
export function tributeBox(s, nameOf) {
  const lines = tributeLines(s, nameOf);
  if (!lines.length) return null;
  return h('div', { class: 'tribute' }, ...lines.map((t) => h('div', { class: 'tribute-line' }, t)));
}
