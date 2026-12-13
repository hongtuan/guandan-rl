// 牌局记录：把一局牌（打某一级的那一局）存成服务器上的文件，之后可以下载、导入、复盘，
// 也可以把录像放回牌桌重放一遍。
import { api, toast, h, modal } from './util.js';
import { T, tr } from './i18n.js';
import { cardEl, sortCards } from './cards.js';

const DIRS = ['南', '东', '北', '西'];
const PLACES = ['头游', '二游', '三游', '末游'];

function seatName(rec, seat) {
  const s = (rec.seats || []).find((x) => x.seat === seat);
  if (!s) return T('玩家{n}', { n: seat + 1 });
  return tr(s.name || T('玩家{n}', { n: seat + 1 }));
}

// "第 2 场第 5 局 · 打 5"（快速模式没有场）
function roundTitle(rec) {
  const bits = [];
  if (rec.match_no) bits.push(T('第 {n} 场', { n: rec.match_no }));
  bits.push(T('第 {n} 局', { n: rec.round_no }));
  bits.push(T('打 {r}', { r: rec.level_name }));
  return bits.join(' ');
}

function fileTime(rec) {
  const t = rec.created_at || '';
  return t.replace('T', ' ');
}

// ------------------------------------------------------------------ 保存对局
// opts.ended: save the round that just ended (the button in the result dialog)
export function openSaveDialog(roomId, token, opts = {}) {
  const box = h('div');
  box.appendChild(h('h2', {}, T('保存对局')));
  box.appendChild(h('div', { class: 'sub' }, opts.ended
    ? T('把刚打完的这一局存成文件放在服务器上，可以下载，也可以以后导入复盘。')
    : T('把这一局牌存成文件放在服务器上，可以下载，也可以以后导入复盘。')));
  const ta = h('textarea', { class: 'note', rows: 4, maxlength: 2000, placeholder: T('给这一局写点说明或备注…') });
  const withHistory = h('input', { type: 'checkbox' });
  withHistory.checked = true;
  box.appendChild(h('div', { class: 'field' }, h('label', {}, T('本局说明 / 备注')), ta));
  box.appendChild(h('label', { class: 'perm-row' },
    withHistory,
    h('span', {}, h('b', {}, T('一并导出各玩家的出牌、跟牌历史')),
      h('span', { class: 'dim' }, T('导入后可以复盘查看每个人的出牌过程。')))));
  const m = modal(box, { onClose: () => {} });
  const save = h('button', { class: 'btn primary' }, T('保存'));
  save.onclick = async () => {
    save.disabled = true;
    try {
      const r = await api.post('/api/room/save', {
        room: roomId, token, note: ta.value, include_history: withHistory.checked,
        ended: !!opts.ended,
      });
      m.close();
      showSaved(r);
    } catch (e) {
      save.disabled = false;
      toast(tr(e.message), 'err');
    }
  };
  box.appendChild(h('div', { class: 'actions' },
    h('button', { class: 'btn', onclick: () => m.close() }, T('取消')), save));
  setTimeout(() => ta.focus(), 60);
}

function showSaved(r) {
  const box = h('div');
  box.appendChild(h('h2', {}, T('已保存')));
  box.appendChild(h('div', { class: 'sub' }, T('这一局已经存到服务器上了。')));
  box.appendChild(h('div', { class: 'result-list' },
    h('div', { class: 'result-row' },
      h('span', { class: 'pl' }, T('文件')),
      h('span', {}, h('span', { class: 'rd' }, r.file)),
      h('span', {}, h('a', { class: 'btn small', href: r.url, download: r.file }, T('下载'))))));
  box.appendChild(h('div', { class: 'sub', style: { marginTop: '10px' } }, T('存放在服务器的 playHistory 目录里。')));
  const m = modal(box, { onClose: () => {} });
  box.appendChild(h('div', { class: 'actions' },
    h('button', { class: 'btn primary', onclick: () => m.close() }, T('知道了'))));
}

// ------------------------------------------------------------------ 导入牌局
export async function openImportDialog(opts = {}) {
  const box = h('div');
  box.appendChild(h('h2', {}, T('导入牌局')));
  box.appendChild(h('div', { class: 'sub' }, T('选一个之前保存的文件，复盘看看每个人的出牌过程。')));
  const list = h('div', { class: 'result-list' });
  box.appendChild(list);
  const m = modal(box, { onClose: () => {} });
  widen(m);
  const file = h('input', { type: 'file', accept: '.json,application/json', style: { display: 'none' } });
  file.onchange = async () => {
    const f = file.files && file.files[0];
    if (!f) return;
    const text = await f.text();
    m.close();
    await importRecord({ content: text }, opts);
  };
  box.appendChild(file);
  box.appendChild(h('div', { class: 'actions' },
    h('button', { class: 'btn', onclick: () => file.click() }, T('从本机选择文件')),
    h('button', { class: 'btn', onclick: () => m.close() }, T('取消'))));

  list.appendChild(h('div', { class: 'muted' }, T('正在读取…')));
  let data;
  try {
    data = await api.get('/api/history');
  } catch (e) {
    list.replaceChildren(h('div', { class: 'muted' }, tr(e.message)));
    return;
  }
  const files = data.files || [];
  if (!files.length) {
    list.replaceChildren(h('div', { class: 'muted' }, T('服务器上还没有保存过牌局。')));
    return;
  }
  list.replaceChildren(...files.map((f) => historyRow(f, { ...opts, close: () => m.close() })));
}

function historyRow(f, opts) {
  const title = [];
  if (f.match_no) title.push(T('第 {n} 场', { n: f.match_no }));
  title.push(T('第 {n} 局', { n: f.round_no }));
  title.push(T('打 {r}', { r: f.level_name || '' }));
  const who = (f.seats || []).filter(Boolean).map((n) => tr(n)).join(T('、'));
  const row = h('div', { class: 'hist-row' },
    h('div', { class: 't' }, title.join(' '), who ? h('span', { class: 'dim' }, ' · ' + who) : null),
    h('div', { class: 'acts' },
      h('button', { class: 'btn small', onclick: () => importRecord({ name: f.name }, opts) }, T('复盘')),
      opts.roomId ? h('button', { class: 'btn small', onclick: () => { if (opts.close) opts.close(); playBack(f.name, opts); } }, T('回放')) : null,
      h('a', { class: 'btn small ghost', href: '/api/history/' + encodeURIComponent(f.name), download: f.name }, T('下载'))),
    h('div', { class: 'n' }, (f.created_at || '').replace('T', ' ') + (f.note ? ' · ' + f.note.replace(/\s+/g, ' ').slice(0, 60) : '')));
  return row;
}

async function importRecord(body, opts) {
  try {
    const rec = await api.post('/api/history/import', body);
    openReview(rec, opts);
  } catch (e) {
    toast(tr(e.message), 'err');
  }
}

// 把录像放回牌桌，从头自动重放一遍
async function playBack(name, opts) {
  try {
    await api.post('/api/room/load', { room: opts.roomId, token: opts.token, name });
    toast(T('开始回放这一局'));
    if (opts.onPlay) opts.onPlay();
  } catch (e) {
    toast(tr(e.message), 'err');
  }
}

// ------------------------------------------------------------------ 复盘窗口
export function openReview(rec, opts = {}) {
  const moves = rec.moves || [];
  const level = rec.level || 0;
  const box = h('div', { class: 'review' });

  // 每一步之后四家还剩的牌
  const hands = [];
  for (let p = 0; p < 4; p++) hands.push(((rec.hands || {})[String(p)] || []).slice());
  const steps = [hands.map((x) => x.slice())];
  for (const m of moves) {
    if (!m.pass) {
      const h2 = hands[m.seat] || [];
      for (const c of m.cards || []) {
        const i = h2.indexOf(c);
        if (i >= 0) h2.splice(i, 1);
      }
    }
    steps.push(hands.map((x) => x.slice()));
  }

  box.appendChild(h('h2', {}, T('复盘')));
  box.appendChild(h('div', { class: 'sub' }, roundTitle(rec) + (rec.created_at ? ' · ' + fileTime(rec) : '')));
  if (rec.note) box.appendChild(h('div', { class: 'review-note' }, rec.note));
  if (rec.result) {
    const order = rec.result.order || [];
    const line = order.map((p, i) => `${PLACES[i]} ${seatName(rec, p)}`).join(T(' · '));
    box.appendChild(h('div', { class: 'review-note' }, T('最终排名：{r}', { r: line })));
  }

  const handsEl = h('div', { class: 'review-hands' });
  const moveEl = h('div', { class: 'review-move-now' });
  const counter = h('span', { class: 'dim' });
  const slider = h('input', { type: 'range', min: 0, max: moves.length, value: 0 });
  slider.oninput = () => show(+slider.value);

  function show(k) {
    const st = steps[k] || steps[steps.length - 1];
    handsEl.replaceChildren(...st.map((cards, p) => h('div', { class: 'review-hand' },
      h('span', { class: 'who' }, DIRS[p] + ' ' + seatName(rec, p)),
      h('div', { class: 'cards' }, ...sortCards(cards, level).map((c) => cardEl(c, { level, size: 'm' }))))));
    const mv = k > 0 ? moves[k - 1] : null;
    if (mv) {
      moveEl.replaceChildren(h('span', {}, T('{p} {d}', { p: seatName(rec, mv.seat), d: tr(mv.desc || '') })),
        h('div', { class: 'cards' }, ...sortCards(mv.cards || [], level).map((c) => cardEl(c, { level, size: 'm' }))));
    } else {
      moveEl.replaceChildren(h('span', { class: 'dim' }, T('发牌')));
    }
    counter.textContent = `${k} / ${moves.length}`;
    for (const el of listEl.children) el.classList.toggle('on', +el.dataset.k === k);
  }

  const listEl = h('div', { class: 'review-moves' });
  moves.forEach((mv, i) => {
    const el = h('div', { class: 'review-move', 'data-k': i + 1, onclick: () => { slider.value = i + 1; show(i + 1); } },
      h('span', { class: 'dim' }, String(i + 1)),
      h('span', {}, seatName(rec, mv.seat)),
      h('span', { class: 'd' }, tr(mv.desc || '')));
    listEl.appendChild(el);
  });
  if (!moves.length) listEl.appendChild(h('div', { class: 'muted' }, T('这个文件里没有出牌历史。')));

  box.appendChild(h('div', { class: 'review-step' },
    h('button', { class: 'btn small', onclick: () => { slider.value = Math.max(0, +slider.value - 1); show(+slider.value); } }, T('上一手')),
    slider,
    h('button', { class: 'btn small', onclick: () => { slider.value = Math.min(moves.length, +slider.value + 1); show(+slider.value); } }, T('下一手')),
    counter));
  box.appendChild(moveEl);
  box.appendChild(handsEl);
  box.appendChild(h('div', { class: 'sub', style: { marginTop: '10px' } }, T('出牌历史（点一下可以跳过去）')));
  box.appendChild(listEl);

  const m = modal(box, { onClose: () => {} });
  widen(m);
  box.appendChild(h('div', { class: 'actions' },
    opts.roomId ? h('button', { class: 'btn', onclick: () => { m.close(); playBackByRecord(rec, opts); } }, T('回放到牌桌')) : null,
    h('button', { class: 'btn primary', onclick: () => m.close() }, T('关闭'))));
  show(0);
}

// the record windows need more room than the usual dialog
function widen(m) {
  const box = m.el && m.el.querySelector('.modal');
  if (box) box.classList.add('wide');
}

// 把手里的记录放回牌桌（不经过服务器上的文件）
async function playBackByRecord(rec, opts) {
  try {
    await api.post('/api/room/load', { room: opts.roomId, token: opts.token, content: JSON.stringify(rec) });
    toast(T('开始回放这一局'));
    if (opts.onPlay) opts.onPlay();
  } catch (e) {
    toast(tr(e.message), 'err');
  }
}

// ------------------------------------------------------------------ 首页的记录列表
export async function historyPanel() {
  const box = h('div', { class: 'panel' });
  box.appendChild(h('h2', {}, T('牌局记录')));
  const list = h('div', { class: 'result-list' });
  box.appendChild(list);
  list.appendChild(h('div', { class: 'muted' }, T('正在读取…')));
  let data;
  try {
    data = await api.get('/api/history');
  } catch (e) {
    list.replaceChildren(h('div', { class: 'muted' }, tr(e.message)));
    return box;
  }
  const files = data.files || [];
  if (!files.length) {
    list.replaceChildren(h('div', { class: 'muted' }, T('还没有保存过牌局。在牌桌上点“保存对局”就会存到这里。')));
    return box;
  }
  list.replaceChildren(...files.slice(0, 20).map((f) => historyRow(f, {})));
  return box;
}
