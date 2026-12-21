// 牌局记录：把一局牌（打某一级的那一局）存成服务器上的文件，之后可以下载、导入、复盘，
// 也可以把录像放回牌桌重放一遍。
import { api, toast, h, modal } from './util.js';
import { T, tr } from './i18n.js';
import { cardEl, sortCards, playCards } from './cards.js';
import { vp, fitFan } from './viewport.js';
import { inferLayout, playsOfSeat, columnCards, handAt } from './replay.js';
import { whyLines } from './why.js';
import { createNoteBox } from './comment.js';

const PLACES = ['头游', '二游', '三游', '末游'];
// the seat a player sits at: the table is seen from the south
const DIRS = ['南', '东', '北', '西'];
// the table is seen from the south: 下、右、上、左 — the order the cards are played in
const RVDIR = ['bottom', 'right', 'top', 'left'];
// how many saved rounds one page of the list shows
const PER_PAGE = 5;
// how long the cards of one play fly into the middle of the table (the same as the real table)
const FLY_MS = 340;
// the shortest time between two plays of the review: the next player takes over (or passes)
// only after this, so that one play can be read before the next one comes
const STEP_MS = 1200;
// a pass gets a longer pause: the AI answers a big play with a pass, and the bubbles of
// the three of them would come one after the other without a break in between
const PASS_STEP_MS = 2400;

function seatName(rec, seat) {
  const s = (rec.seats || []).find((x) => x.seat === seat);
  if (!s) return T('玩家{n}', { n: seat + 1 });
  return tr(s.name || T('玩家{n}', { n: seat + 1 }));
}

// Is this seat played by the computer? (the AI's name starts with "AI")
function isAiSeat(rec, seat) {
  const s = (rec.seats || []).find((x) => x.seat === seat);
  if (!s) return false;
  return s.kind === 'ai' || /^AI/i.test(s.name || '');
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
// The round that is being played (the 💾 button on the table). The round that just ended
// is recorded on its own (the "记录牌局历史" switch), so the result dialog has no save
// button any more.
export function openSaveDialog(roomId, token) {
  const box = h('div');
  box.appendChild(h('h2', {}, T('保存对局')));
  box.appendChild(h('div', { class: 'sub' }, T('把这一局牌存成文件放在服务器上，可以下载，也可以以后导入复盘。')));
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
  list.replaceChildren(pagedList(files, { ...opts, close: () => m.close() }));
}

function historyRow(f, opts) {
  const title = [];
  if (f.match_no) title.push(T('第 {n} 场', { n: f.match_no }));
  title.push(T('第 {n} 局', { n: f.round_no }));
  title.push(T('打 {r}', { r: f.level_name || '' }));
  const who = (f.seats || []).filter(Boolean).map((n) => tr(n)).join(T('、'));
  // 赞：点了变亮，再点一下取消
  const likeBtn = h('button', {
    class: 'btn small like' + (f.liked ? ' on' : ''), title: T('给这一局点赞'),
    onclick: async () => {
      likeBtn.disabled = true;
      try {
        const r = await api.post('/api/history/like', { name: f.name, on: !f.liked });
        f.likes = r.likes; f.liked = r.liked;
        likeBtn.classList.toggle('on', !!r.liked);
        likeLabel.textContent = String(r.likes);
        toast(r.liked ? T('已点赞') : T('已取消点赞'));
        // 「最热」的顺序变了 ⇒ 重新排一次（按时间排的顺序没变，不用动）
        if (opts.onLiked) opts.onLiked();
      } catch (e) { toast(tr(e.message), 'err'); }
      likeBtn.disabled = false;
    },
  });
  const likeLabel = h('span', {}, String(f.likes || 0));
  likeBtn.append(h('span', { class: 'ico' }, '👍'), likeLabel);   // appendChild 只能加一个
  const row = h('div', { class: 'hist-row' },
    h('div', { class: 't' }, title.join(' '), who ? h('span', { class: 'dim' }, ' · ' + who) : null),
    h('div', { class: 'acts' },
      likeBtn,
      h('button', { class: 'btn small', onclick: () => importRecord({ name: f.name }, opts) }, T('复盘')),
      // 回放：就在这张牌桌上放；手上没有桌就开一桌新的放（AI 不用重新想）
      h('button', { class: 'btn small', onclick: () => { if (opts.close) opts.close(); playBackTo(f.name, opts); } }, T('回放')),
      opts.onReplay ? h('button', { class: 'btn small', onclick: () => opts.onReplay(f.name) }, T('重玩')) : null,
      h('a', { class: 'btn small ghost', href: '/api/history/' + encodeURIComponent(f.name), download: f.name }, T('下载')),
      // 系统管理员可以删掉这份记录（清理数据）
      opts.isAdmin ? h('button', { class: 'btn small danger', onclick: () => opts.onDelete && opts.onDelete(f, row) }, T('删除')) : null),
    h('div', { class: 'n' }, (f.created_at || '').replace('T', ' ') + (f.note ? ' · ' + f.note.replace(/\s+/g, ' ').slice(0, 60) : '')));
  return row;
}

// The saved rounds, five on a page, the newest first.
// state.page is remembered by the caller: when the list is read again (a new sort, a
// like, a delete) the page stays where it was instead of falling back to the first one.
function pagedList(files, opts, state = { page: 0 }) {
  const box = h('div');
  const list = h('div', { class: 'result-list' });
  const nav = h('div', { class: 'rv-pages' });
  box.append(list, nav);
  const pages = Math.max(1, Math.ceil(files.length / PER_PAGE));
  const draw = () => {
    // the list can get shorter (a record was deleted) ⇒ the page has to step back
    if (!Number.isInteger(state.page) || state.page < 0) state.page = 0;
    if (state.page > pages - 1) state.page = pages - 1;
    list.replaceChildren(...files.slice(state.page * PER_PAGE, state.page * PER_PAGE + PER_PAGE)
      .map((f) => historyRow(f, opts)));
    nav.replaceChildren();
    if (pages > 1) {
      nav.append(
        h('button', { class: 'btn small', disabled: state.page === 0, onclick: () => { state.page--; draw(); } }, T('上一页')),
        h('span', { class: 'dim' }, T('第 {a} / {b} 页', { a: state.page + 1, b: pages })),
        h('button', { class: 'btn small', disabled: state.page >= pages - 1, onclick: () => { state.page++; draw(); } }, T('下一页')));
    }
  };
  draw();
  return box;
}

async function importRecord(body, opts) {
  try {
    const rec = await api.post('/api/history/import', body);
    if (opts.close) opts.close();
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

// 回放到牌桌：手上就有这张桌就放这张桌；没有就开一桌新的放（见 main.js 的 playBackRecord）
function playBackTo(name, opts) {
  if (opts.roomId) return playBack(name, opts);
  if (opts.onPlayBack) return opts.onPlayBack({ name });
  toast(T('手上没有牌桌，先开一桌吧'), 'err');
  return Promise.resolve();
}

// The arrow that takes the recording back to the table (the review window's corner).
const BACK_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" ' +
  'stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="M19 12H5"/><path d="M11 6l-6 6 6 6"/></svg>';

// ------------------------------------------------------------------ 复盘
// The table at every step of the recording: the hands that are left, the plays of the
// running trick, the places and the player to move.
function reviewSteps(rec, moves) {
  const hands = [];
  for (let p = 0; p < 4; p++) hands.push(((rec.hands || {})[String(p)] || []).slice());
  const steps = [];
  let plays = {};
  let places = {};
  let trick = -1;
  let done = 0;
  let order = [];   // the seats in the order they played (the newest last)
  const push = () => {
    steps.push({
      hands: hands.map((x) => x.slice()),
      plays: Object.assign({}, plays),
      places: Object.assign({}, places),
      trick,
      order: order.slice(),
    });
  };
  push();
  for (const m of moves) {
    if (m.trick !== trick) {   // the last trick is over: the table is cleared
      plays = {};
      trick = m.trick;
      order = [];
    }
    if (!m.pass) {
      const h2 = hands[m.seat] || [];
      for (const c of m.cards || []) {
        const i = h2.indexOf(c);
        if (i >= 0) h2.splice(i, 1);
      }
      if (!h2.length && places[m.seat] === undefined) places[m.seat] = done++;
    }
    plays[m.seat] = m;
    order = order.filter((x) => x !== m.seat);
    order.push(m.seat);
    push();
  }
  // who is to move at each step: the player of the next move
  for (let k = 0; k < steps.length; k++) {
    steps[k].current = k < moves.length ? moves[k].seat
      : (moves.length ? moves[moves.length - 1].seat : (rec.leader || 0));
  }
  return steps;
}

// The layout of the four hands, read off the play history (see replay.js): what a player
// held as one group is in the plays themselves — every play is a group that was held
// together and played as one.
//
// It is worked out **once**, when the window opens: while the replay plays, the columns
// only lose the cards that were played (they do not move).
function seatLayouts(rec, moves) {
  const level = rec.level || 0;
  const out = {};
  for (let p = 0; p < 4; p++) {
    const pool = (rec.hands || {})[String(p)] || [];
    out[p] = inferLayout(pool, playsOfSeat(moves, p), level);
  }
  return out;
}

// The four seats and the four places where the cards are played, seen from the south.
function reviewBoard(rec, steps, moves, layouts) {
  const level = rec.level || 0;
  const board = h('div', { class: 'rv-board' });
  const seats = {};
  const zones = {};
  const parts = {};   // the pieces of every seat, so they can be changed in place
  const shown = {};   // what every place of the table shows at the moment
  const center = h('div', { class: 'rv-center' });
  for (let r = 0; r < 4; r++) {
    const p = r;   // seat 0 sits at the bottom, the cards are played counter-clockwise
    seats[p] = h('div', { class: `rv-seat ${RVDIR[r]}` });
    zones[p] = h('div', { class: `rv-zone ${RVDIR[r]}` });
    board.append(seats[p], zones[p]);
    const av = h('div', { class: 'avatar' + (isAiSeat(rec, p) ? ' ai' : '') },
      h('span', { class: 'av-main' }, isAiSeat(rec, p) ? 'AI' : (seatName(rec, p) || '?').slice(0, 1)),
      h('span', { class: 'av-dir' }, DIRS[p]));
    // the picture and the 「过」 that hangs next to it (the pill is put in and taken out
    // again — the picture itself stays where it is)
    const avWrap = h('div', { class: 'av-wrap' }, av);
    const bubble = h('div', { class: 'pass-bubble' }, T('过'));
    const mark = h('div', { class: 'pass-mark' }, bubble);
    const count = h('span', { class: 'count' });
    const badge = h('span', { class: 'badge' });
    badge.style.display = 'none';
    // the cards the player holds: they lie next to the picture (up and down, or on the side),
    // the cards that are left, in the columns of the layout read off the play history
    const hand = h('div', { class: 'rv-hand' });
    parts[p] = { av, avWrap, mark, bubble, count, badge, hand, ai: isAiSeat(rec, p), key: '', passed: false };
    // the picture says who it is (the name or AI, and the seat), so only the number of cards
    // is written next to it
    seats[p].replaceChildren(h('div', { class: 'rv-who' }, avWrap, h('div', { class: 'info' }, count, badge)), hand);
    seats[p].dataset.p = p;
    shown[p] = null;
  }
  board.appendChild(center);

  function drawSeat(p, st, k) {
    // only the numbers change: the seat itself stays where it is (no flicker)
    const s = parts[p];
    const cnt = st.hands[p].length;
    const place = st.places[p];
    s.count.textContent = String(cnt);
    s.count.style.display = place !== undefined ? 'none' : '';
    s.badge.textContent = place !== undefined ? T(PLACES[place]) : '';
    s.badge.style.display = place !== undefined ? '' : 'none';
    s.av.className = 'avatar' + (s.ai ? ' ai' : '') + (p === st.current ? ' turn' : '');
    // The cards that are left, in the columns of the layout that was read off the play
    // history: a column is empty once the play it stands for has been played — the
    // columns themselves do not move. Only the player who just played has a different
    // hand, so the other three keep the layout they have.
    const cards = st.hands[p];
    const key = cards.join(',');
    if (key !== s.key) {
      s.key = key;
      const sh = handAt(layouts[p] || [], cards, k);
      const els = columnCards(sh.groups, level);
      // the cards that no column took (the tribute moved one): they stand on their own
      for (const t of sh.miss) els.push(cardEl(t, { level, size: 'm' }));
      s.hand.replaceChildren(...els);
    }
  }

  function drawZone(p, st, animate) {
    const mv = st.plays[p] || null;
    if (shown[p] === mv) return;   // nothing changed here: the cards stay as they are
    shown[p] = mv;
    const el = zones[p];
    el.replaceChildren();
    if (!mv) return;
    if (mv.pass) {
      // a pass only flashes the player that passes; the cards on the table stay
      if (animate) flashPass(p);
      return;
    }
    const row = h('div', { class: 'cards' });
    for (const c of playCards(mv.cards || [], level, mv.kind, mv.key)) row.appendChild(cardEl(c, { level, size: 'p' }));
    el.append(row, h('div', { class: 'desc' }, tr(mv.desc || '')));
    if (animate) flyIn(el, seats[p]);
  }

  // The 「过」 on the table: only the player who passed last has one. The bubble of the one
  // before him gives way to the new one — otherwise the two of them stand next to each
  // other for a moment, and that reads badly (user 2026-12-19).
  function drawPasses(st) {
    let last = -1;
    for (const p of st.order) {
      const mv = st.plays[p];
      if (mv && mv.pass) last = p;    // the order is the order they played in (the newest last)
    }
    for (const p of Object.keys(parts)) setPass(+p, +p === last);
  }

  // the 「过」 next to the picture of the player: it is put in and taken out again, so it
  // pops every time it appears (the pop is the animation on the bubble itself)
  function setPass(p, on) {
    const s = parts[p];
    if (s.passed === on) return;   // nothing changed: the bubble stays where it is
    s.passed = on;
    s.bubble.classList.remove('pop');
    if (on) s.bubble.classList.add('pop');
    s.avWrap.replaceChildren(s.av, ...(on ? [s.mark] : []));
  }

  // the player that passes flashes for a moment
  function flashPass(p) {
    const seat = seats[p];
    seat.classList.add('passing');
    setTimeout(() => seat.classList.remove('passing'), 700);
  }

  // the cards fly from the player to the middle of the table, like in a real game
  function flyIn(zoneEl, seatEl) {
    const cards = [...zoneEl.querySelectorAll('.card')];
    if (!cards.length) return;
    const zr = zoneEl.getBoundingClientRect();
    const sr = seatEl.getBoundingClientRect();
    if (!zr.width || !sr.width) return;
    const dx = (sr.left + sr.width / 2) - (zr.left + zr.width / 2);
    const dy = (sr.top + sr.height / 2) - (zr.top + zr.height / 2);
    const sc = Math.max(0.3, sr.width / zr.width);
    cards.forEach((el, i) => {
      el.animate(
        [{ transform: `translate(${dx}px, ${dy}px) scale(${sc})`, opacity: 0.15 }, { transform: 'none', opacity: 1 }],
        { duration: FLY_MS, delay: i * 20, easing: 'cubic-bezier(.2,.8,.3,1)', fill: 'backwards' });
    });
  }

  function draw(k, animate) {
    const st = steps[k];
    for (let p = 0; p < 4; p++) {
      drawSeat(p, st, k);
      drawZone(p, st, animate);
    }
    drawPasses(st);   // the 「过」 of the player who passed last
    // The plays are drawn in the order they came in, and the newest one last: the places can
    // overlap, and the play that came last must not be covered by the one before it.
    for (const p of st.order) board.insertBefore(zones[p], center);
    center.replaceChildren(
      h('div', {}, T('打 {r}', { r: rec.level_name || '' })),
      h('div', { class: 'dim' }, T('第 {n} 轮', { n: st.trick + 1 })));
    fitZones();
  }

  // The played cards are **as big as the room they are in** (the same as on the table):
  // the east and the west place have what is between the middle of the board and their
  // own edge; a long play (a ten-card straight) is scaled down instead of running over
  // the edge of the window.
  function fitZones() {
    const br = board.getBoundingClientRect();
    const bw = br.width || board.clientWidth || 0;
    if (!bw) return;                 // no layout (unit tests) ⇒ nothing to fit
    const gap = 6;
    // 1. every pile back to its natural size (so we measure the natural width)
    for (const p of [0, 1, 2, 3]) {
      const fan = zones[p].querySelector('.cards');
      if (fan && fan.style && typeof fan.style.removeProperty === 'function') {
        fan.style.removeProperty('--pcw');
        fan.style.removeProperty('--pch');
        fan.style.removeProperty('--fan-max');
      }
    }
    const mid = br.left + bw / 2;
    for (const p of [0, 1, 2, 3]) {
      const el = zones[p];
      const fan = el.querySelector('.cards');
      if (!fan) continue;
      const zr = el.getBoundingClientRect();
      if (!zr.width) continue;
      let avail = bw - 24;                   // north and south: the whole width
      if (p === 1) avail = zr.right - mid - gap;    // east: it grows to the left
      else if (p === 3) avail = mid - zr.left - gap; // west: it grows to the right
      if (avail > 0) fitFan(fan, avail, vp.rvPcw);
    }
  }

  return { el: board, draw };
}

export function openReview(rec, opts = {}) {
  const moves = rec.moves || [];
  const steps = reviewSteps(rec, moves);
  // the layout of the four hands, read off the play history (worked out once)
  const layouts = seatLayouts(rec, moves);
  const box = h('div', { class: 'review' });

  // the close button in the corner: the window is a modal, so this is the way out
  // (the ESC key does the same)
  const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
  box.appendChild(h('h2', {}, T('复盘')));
  box.appendChild(h('div', { class: 'sub' }, roundTitle(rec) + (rec.created_at ? ' · ' + fileTime(rec) : '')));
  if (rec.note) box.appendChild(h('div', { class: 'review-note' }, rec.note));
  // the note of an automatic record already says who came first (see history.auto_note),
  // so the ranking is only written out when it is not in the note already
  // (the note is written by the server, so it is Chinese in every language)
  if (rec.result && !(rec.note || '').includes('最终排名')) {
    const order = rec.result.order || [];
    const line = order.map((p, i) => `${PLACES[i]} ${seatName(rec, p)}`).join(T(' · '));
    box.appendChild(h('div', { class: 'review-note' }, T('最终排名：{r}', { r: line })));
  }

  const board = reviewBoard(rec, steps, moves, layouts);
  box.appendChild(board.el);
  if (!moves.length) box.appendChild(h('div', { class: 'review-note' }, T('这个文件里没有出牌历史。')));

  // What the AI thought of the move of this step, and a place to write a note about it.
  // The notes go into the record file, so they travel with the record.
  const aiByIndex = new Map();
  for (const e of (rec.ai_log || [])) aiByIndex.set(Number(e.i), e);
  const noteMap = Object.assign({}, rec.notes || {});
  let noteIndex = -1;
  const aiHead = h('div', { class: 'ai-head' });
  const aiBox = h('div', { class: 'ai-why' });
  const noteBox = createNoteBox({
    placeholder: T('给这一步写点点评…'),
    onSave: async (text) => {
      if (noteIndex < 0) return;
      try {
        await saveNote(noteIndex, text);
        if (text) noteMap[String(noteIndex)] = text;
        else delete noteMap[String(noteIndex)];
        toast(T('点评已保存'));
      } catch (e) {
        toast(tr(e.message), 'err');
      }
    },
  });
  // 窗口下面那一块（AI 的想法、点评框、步进条）：比窗口窄一点，居中，看起来更聚拢
  const bottom = h('div', { class: 'review-bottom' });
  bottom.appendChild(h('div', { class: 'ai-box' }, aiHead, aiBox, noteBox.el));
  box.appendChild(bottom);

  // Where a note goes: a record that is a file on the server gets it in that file; the
  // round that just ended on a table gets it in that table's record file.
  async function saveNote(i, text) {
    if (rec.file) {
      await api.post('/api/history/note', { name: rec.file, i, text });
      return;
    }
    if (opts.roomId && opts.token) {
      await api.post('/api/room/note', { room: opts.roomId, token: opts.token, i, text });
      return;
    }
    throw new Error(T('这一局没有存成文件，点评存不了'));
  }

  const counter = h('span', { class: 'dim' });
  const slider = h('input', { type: 'range', min: 0, max: moves.length, value: 0 });
  let k = 0;

  function show(step, animate) {
    k = Math.max(0, Math.min(moves.length, step));
    slider.value = k;
    board.draw(k, animate);
    counter.textContent = `${k} / ${moves.length}`;
    showStep();
  }

  // The panel under the table: whose move it is, what the AI thought of it, and the
  // note the player can write about this step.
  function showStep() {
    const mv = k > 0 ? moves[k - 1] : null;
    const idx = mv ? (mv.i == null ? k - 1 : Number(mv.i)) : -1;
    noteIndex = idx;
    aiBox.replaceChildren();
    if (!mv) {
      aiHead.textContent = '';
      noteBox.el.style.display = 'none';
      return;
    }
    noteBox.el.style.display = '';
    const who = seatName(rec, mv.seat) || T('玩家');
    const what = mv.pass ? T('过') : tr(mv.desc || '');
    const ent = aiByIndex.get(idx);
    // AI 走的那一手：服务器记着它是第几轮（墩）
    aiHead.textContent = ent && ent.trick
      ? T('第 {t} 轮 · 第 {n} 手 · {who} · {what}', { t: ent.trick, n: idx + 1, who, what })
      : T('第 {n} 手 · {who} · {what}', { n: idx + 1, who, what });
    if (ent) {
      // 备选只列两条（完整的三条在牌桌的「AI 决策记录」里）—— 窗口要放得下
      whyLines(ent, 2).forEach((line, i) => {
        aiBox.appendChild(h('div', { class: i === 0 ? 'why-lead' : (i === 1 ? 'why-line' : 'why-alt') }, line));
      });
    } else if (isAiSeat(rec, mv.seat)) {
      aiBox.appendChild(h('div', { class: 'muted' }, T('这一步没有留下记录。')));
    }
    noteBox.text = noteMap[String(idx)] || '';
  }
  // The players take over one after the other: every play gets STEP_MS of its own, so that
  // one play can be read before the next one comes. The space bar starts and stops it.
  let playing = false;
  let timer = null;
  const playLabel = document.createTextNode(T('播放'));
  const playBtn = h('button', { class: 'btn small', onclick: () => toggle() }, playLabel);

  // How long the next step waits: a pass gets more time than a play, so that the bubbles
  // of the players who pass one after the other do not come without a break in between.
  function stepDelay() {
    const mv = k > 0 ? moves[k - 1] : null;   // the move that is on the table right now
    return mv && mv.pass ? PASS_STEP_MS : STEP_MS;
  }

  function schedule() {
    if (!playing) return;
    timer = setTimeout(() => {
      timer = null;
      if (!playing) return;
      if (k >= moves.length) { setPlaying(false); return; }
      show(k + 1, true);
      schedule();
    }, stepDelay());
  }
  function setPlaying(on) {
    playing = on;
    if (!on && timer) { clearTimeout(timer); timer = null; }
    playLabel.textContent = playing ? T('暂停') : T('播放');
    playBtn.className = 'btn small' + (playing ? '' : ' primary');
    if (on) schedule();
  }
  function toggle() {
    if (playing) { setPlaying(false); return; }
    if (k >= moves.length) show(0, false);   // play it again from the start
    if (k < moves.length) show(k + 1, true);  // the first play comes right away ...
    setPlaying(true);                         // ... the next ones keep their time
  }
  // a jump keeps the rhythm: the next play still comes after its time
  function reschedule() {
    if (timer) { clearTimeout(timer); timer = null; }
    if (playing) schedule();
  }
  const next = () => { show(k + 1, true); reschedule(); };
  const prev = () => { show(k - 1, false); reschedule(); };
  const jump = (i) => { show(i, false); reschedule(); };
  slider.oninput = () => jump(+slider.value);

  bottom.appendChild(h('div', { class: 'review-step' },
    h('button', { class: 'btn small', onclick: prev }, T('上一步')),
    slider,
    h('button', { class: 'btn small', onclick: next }, T('下一步')),
    playBtn,
    counter));
  bottom.appendChild(h('div', { class: 'review-hint' }, T('按空格键播放或暂停，每手牌之间会停一下')));

  // the space bar starts and stops the replay, the arrow keys go back and forth, and the
  // ESC key closes the window (it is a modal: clicking outside does not close it)
  const onKey = (e) => {
    if (e.key === 'Escape' || e.key === 'Esc') { e.preventDefault(); e.stopPropagation(); m.close(); return; }
    if (e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA')) return;
    if (e.key === ' ' || e.code === 'Space') { e.preventDefault(); e.stopPropagation(); toggle(); }
    else if (e.key === 'ArrowRight') { e.preventDefault(); e.stopPropagation(); next(); }
    else if (e.key === 'ArrowLeft') { e.preventDefault(); e.stopPropagation(); prev(); }
  };
  const cleanup = () => {
    document.removeEventListener('keydown', onKey);
    setPlaying(false);
  };
  const m = modal(box, { onClose: cleanup, dismissible: false });
  // the close button belongs to the frame of the window, not to the content that scrolls
  m.el.querySelector('.modal').appendChild(closeBtn);
  closeBtn.onclick = () => m.close();
  widen(m);
  // 回到牌桌：窗框左上角的返回箭头（箭头在窗框上，内容滚动了它也还在 —— 放在底下的按钮
  // 在矮屏上会被滚动条挡住，看着就像「没了」）
  const playToTable = () => {
    m.close();
    if (opts.roomId) playBackByRecord(rec, opts);
    else if (opts.onPlayBack) {
      // 有文件名就报文件名（服务端知道那份记录在哪儿 ⇒ 点评写回那个文件，不另写一份）
      opts.onPlayBack(rec.file ? { name: rec.file } : { content: JSON.stringify(rec) });
    }
    else toast(T('手上没有牌桌，先开一桌吧'), 'err');
  };
  if (opts.roomId || opts.onPlayBack) {
    const label = opts.roomId ? T('回放到牌桌') : T('开一桌回放这一局');
    const back = h('button', { class: 'modal-act', title: label, 'aria-label': label, onclick: playToTable, html: BACK_ICON });
    m.el.querySelector('.modal').appendChild(back);
  }
  document.addEventListener('keydown', onKey);
  show(0, false);
  return m;   // the caller can close the window (the table closes it when the next round starts)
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
// opts.roomId / opts.token: the table the device is sitting at — with them every round
// can be played back on that table (the table itself has no import button any more).
export async function historyPanel(opts = {}) {
  const box = h('div', { class: 'panel' });
  box.appendChild(h('h2', {}, T('牌局记录')));
  const list = h('div', { class: 'result-list' });
  const bar = h('div', { class: 'hist-bar' });
  box.append(bar, list);
  // 「最热」= 赞多的在前，一样多新的在前（综合排序）；「最新」= 纯按时间
  let sort = 'hot';
  // the page the list is on: it survives a reload (a like, a delete) — otherwise the list
  // would fall back to the first page every time it is read again.
  // `sort` says which order the page belongs to: a new order starts at the first page
  const pageState = { page: 0, sort: 'hot' };
  const drawBar = () => {
    const btn = (key, text) => h('button', {
      class: 'btn small' + (sort === key ? ' primary' : ''),
      onclick: () => { if (sort === key) return; sort = key; drawBar(); reload(); },
    }, text);
    bar.replaceChildren(
      h('span', { class: 'dim' }, T('排序')),
      btn('hot', T('最热')),
      btn('time', T('最新')),
    );
  };
  const reload = async () => {
    list.replaceChildren(h('div', { class: 'muted' }, T('正在读取…')));
    let data;
    try {
      data = await api.get('/api/history?sort=' + encodeURIComponent(sort));
    } catch (e) {
      list.replaceChildren(h('div', { class: 'muted' }, tr(e.message)));
      return;
    }
    const files = data.files || [];
    if (!files.length) {
      list.replaceChildren(h('div', { class: 'muted' }, T('还没有保存过牌局。开桌时打开「记录牌局历史」，每一局结束后就会存到这里。')));
      return;
    }
    // a new order ⇒ the first page again (the same order ⇒ the page stays where it was)
    if (pageState.sort !== sort) { pageState.sort = sort; pageState.page = 0; }
    list.replaceChildren(pagedList(files, {
      ...opts,
      isAdmin: !!opts.isAdmin,
      onLiked: sort === 'hot' ? () => reload() : null,   // 赞了之后「最热」要重排
      onDelete: async (f) => {
        if (!confirm(T('删掉这一局的记录？删了就找不回来了。'))) return;
        try {
          await api.post('/api/history/delete', { name: f.name });
          toast(T('已删除'));
          reload();
        } catch (e) { toast(tr(e.message), 'err'); }
      },
    }, pageState));
  };
  drawBar();
  await reload();
  return box;
}

// the record windows need more room than the usual dialog
function widen(m) {
  const box = m.el && m.el.querySelector('.modal');
  if (box) box.classList.add('wide');
}
