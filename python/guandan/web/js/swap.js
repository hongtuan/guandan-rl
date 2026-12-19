// 换牌重玩：**重玩之前**的手牌分配界面。
//
// 面板按牌桌的样子摆成十字：北在上、南在下、西在左、东在右；
// 每个入口是一个下拉框「用{d}的牌」——默认就是各人自己的牌。
//
// 联动：南家选了北家的牌 ⇒ 北家自动改用南家的牌（两家对调），
// 所以四个入口永远是一一对应的排列，不会出现两家抢同一手牌。
//
// 分配好之后点「开始」才重打：
// · 手牌**没动过** ⇒ 就是原来的「重玩这局」（一样的手牌）；
// · 手牌**换了** ⇒ 别的真人玩家要点头同意（AI 不用），然后按新手牌重打，
//   进贡/还贡按新手牌重做一遍（服务端的事）。
import { miniRow } from './cards.js';
import { h, modal } from './util.js';
import { T } from './i18n.js';

// 座位号 → 方位（和牌桌上一致：南在下、东在右、北在上、西在左）
const DIR = ['南', '东', '北', '西'];
// 面板里的四个入口：座位 + 它在十字里的位置
const SPOTS = [
  { seat: 2, area: 'n' },
  { seat: 3, area: 'w' },
  { seat: 1, area: 'e' },
  { seat: 0, area: 's' },
];

// The allocation panel. `onConfirm(perm)` is called with the assignment when the
// player starts the replay: `perm[p]` is the seat whose hand position p gets.
// `need` are the players who have to agree (they are asked when the assignment
// really changes the hands, so the panel starts ready to go).
export function openSwap({ hands = {}, level = 0, need = [], onConfirm, title, sub, confirmText }) {
  const sel = [0, 1, 2, 3];   // sel[p] = the seat whose hand position p gets
  const sels = [];
  const previews = [];
  let agreed = !need.length;
  let waiting = need.slice();

  const status = h('div', { class: 'swap-status' });
  const btn = h('button', { class: 'btn primary' }, T(confirmText || '开始'));
  const grid = h('div', { class: 'swap-grid' });
  const box = h('div', { class: 'swap-panel' },
    h('h2', {}, T(title || '换牌重玩')),
    h('div', { class: 'sub' }, T(sub || '重新分配这一局的手牌，再按分配的牌打一遍：进贡/还贡会按新手牌重做一遍。')),
    grid);
  // the button stands in the **middle** of the cross (the empty cell between west and
  // east) — not at the bottom of the window
  grid.appendChild(h('div', { class: 'swap-actions' }, status, btn));

  let m = null;
  let started = false;      // the replay has started (the confirm button was pressed)
  const close = () => { if (m) m.close(); };

  function render() {
    for (const sp of SPOTS) {
      const src = sel[sp.seat];
      previews[sp.seat].replaceChildren(miniRow(hands[String(src)] || [], level, 'm'));
      sels[sp.seat].value = String(src);
    }
    if (agreed) {
      status.textContent = '';
      btn.disabled = false;
    } else {
      status.textContent = T('等待 {names} 同意', { names: waiting.join('、') });
      btn.disabled = true;
    }
  }

  // One position takes the hand of another one: the two swap (the hand of the seat that
  // had it now goes to the position that gave it up) — so the four positions always keep
  // one hand each.
  function setSel(p, v) {
    const old = sel[p];
    if (old === v) return;
    const q = sel.indexOf(v);
    if (q >= 0 && q !== p) sel[q] = old;
    sel[p] = v;
    render();
  }

  for (const sp of SPOTS) {
    const s = h('select', { class: 'swap-sel' });
    DIR.forEach((d, i) => {
      s.appendChild(h('option', { value: i }, T('用{d}的牌', { d })));
    });
    s.addEventListener('change', () => setSel(sp.seat, +s.value));
    sels[sp.seat] = s;
    const prev = h('div', { class: 'swap-cards' });
    previews[sp.seat] = prev;
    grid.appendChild(h('div', { class: 'swap-slot ' + sp.area },
      h('div', { class: 'swap-dir' }, T(DIR[sp.seat])),
      s,
      prev));
  }

  btn.addEventListener('click', () => {
    if (!agreed) return;
    started = true;
    close();
    onConfirm && onConfirm(sel.slice());
  });

  m = modal(box, {
    wide: true,
    // closed without starting: the server lets somebody else allocate
    onClose: () => { if (!started) onConfirm && onConfirm(null); },
  });
  // 右上角的 ✕：关闭窗口（跟复盘窗口一样）—— 不用在面板里找个「取消」
  const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
  m.el.querySelector('.modal').appendChild(closeBtn);
  closeBtn.onclick = () => close();
  render();
  return {
    // the other players answered
    state(m2) {
      agreed = !!m2.ok;
      waiting = m2.need || [];
      render();
    },
    cancel() { close(); },
    el: m.el,
  };
}

// The other players of the table are asked: may the hands be swapped and the round played
// again? They answer with "swap_reply".
export function askSwap(msg, send) {
  const box = h('div', {},
    h('h2', {}, T('{name} 想换牌重玩', { name: msg.owner || '' })),
    h('div', { class: 'sub' }, T('这一局要重新分配手牌再打一遍（进贡/还贡也按新手牌重做一遍），同意吗？')));
  const m = modal(box, { onClose: () => {} });
  box.appendChild(h('div', { class: 'actions' },
    h('button', { class: 'btn', onclick: () => { m.close(); send({ action: 'swap_reply', ok: false }); } }, T('不同意')),
    h('button', { class: 'btn primary', onclick: () => { m.close(); send({ action: 'swap_reply', ok: true }); } }, T('同意'))));
  return m;
}
