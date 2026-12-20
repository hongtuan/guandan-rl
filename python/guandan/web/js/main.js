import { cardEl } from './cards.js';
import { sound } from './sound.js';
import { mountTable } from './table.js';
import { mountTrain } from './train.js';

import { api, toast, h, seatStore, nameStore, modal, fillModelSelect, getMe, adminToken, host, wxState, setWx, wxLogin, wxLoginByCode } from './util.js';
import { openSwap } from './swap.js';
import { T, tr } from './i18n.js';
import { historyPanel } from './history.js';

const SEAT_POS = ['下南', '右东', '上北', '左西'];
const app = document.getElementById('app');
let cleanup = null;
document.title = T('掼蛋搭子');
document.addEventListener('pointerdown', () => sound.unlock(), { once: true });

// "this computer" / "this phone": the device that runs the server
const dev = () => T(host.device);

// ---------------------------------------------------------------- home
async function viewHome() {
  const fan = h('div', { class: 'fan', 'aria-hidden': 'true' });
  const fanCards = [1, 52, 52, 53, 53];
  fanCards.forEach((t, i) => {
    const c = cardEl(t, { level: 0 });
    const ang = (i - 2) * 13;
    c.style.transform = `translateX(-50%) rotate(${ang}deg)`;
    c.style.animationDelay = `${0.1 + i * 0.06}s`;
    fan.appendChild(c);
  });
  const joinSlot = h('div');
  const historySlot = h('div', { class: 'home-history' });
  // the table the saved rounds were listed for (the list is read again for another table)
  let historyRoom = null;
  // the version of the program, under the name (the foot of the page is gone)
  const tagline = h('p', { class: 'tagline' }, '');
  const me = await getMe();
  setWx(me);
  const canCreate = me.admin || me.guest_create;
  app.replaceChildren(h('div', { class: 'home' }, h('div', { class: 'home-inner' },
    fan,
    h('h1', { class: 'brand' }, T('掼蛋')),
    h('p', { class: 'subtitle' }, T('掼蛋搭子 —— 在线掼蛋，人机同乐')),
    tagline,
    h('div', { class: 'home-actions' },
      canCreate ? h('a', { class: 'btn primary', href: '#/play' }, T('开一桌'))
        : h('button', { class: 'btn primary', title: T('房主没有开放其他设备开桌'), onclick: () => toast(T('房主没有开放其他设备开桌，请让房主开桌后扫码加入'), 'err') }, T('开一桌')),
      me.train !== false && (me.admin || me.guest_train) ? h('a', { class: 'btn', href: '#/train' }, T('训练中心')) : null,
    ),
    joinSlot,
    historySlot,
    h('div', { class: 'home-perm' }, ...wxLinks(me)),
    h('div', { class: 'home-perm' }, ...permLinks(me)),
  )));
  let timer = 0;
  let stopped = false;
  // the number of the list that is being read: only the newest answer goes on the page
  let historyGen = 0;
  window.addEventListener('hashchange', () => { stopped = true; clearTimeout(timer); }, { once: true });
  async function refresh() {
    if (stopped) return;
    try {
      const { rooms, max } = await api.get('/api/rooms');
      seatStore.keep(rooms.map((r) => r.id));
      joinSlot.replaceChildren(...(rooms.length ? [tableList(rooms, max, refresh)] : []));
    } catch {}
    const mine = seatStore.get();
    // the table the list belongs to ('' when this device sits nowhere)
    // ⚠️ both sides have to be built the same way: '' against undefined says "different"
    //    every time ⇒ the list would be built again on every poll and the page it is on
    //    would fall back to the first one
    const mineRoom = (mine || {}).room || '';
    if (!historySlot.childNodes.length || historyRoom !== mineRoom) {
      // the saved rounds are read once (they only change when a round is saved); the list is
      // read again when the device sits at another table, because a round can be played
      // back on that table
      historyRoom = mineRoom;
      const gen = ++historyGen;
      historyPanel({
        ...(mine ? { roomId: mine.room, token: mine.token } : {}),
        onReplay: replayRecord,
        onPlayBack: playBackRecord,     // 手上没有牌桌也能回放（开一桌新的）
        onPlay: mine ? () => { location.hash = `#/table/${mine.room}`; } : null,
        isAdmin: !!(me.admin || me.wx_admin),   // 系统管理员可以删牌局记录
      })
        .then((p) => { if (!stopped && gen === historyGen) historySlot.replaceChildren(p); })
        .catch(() => {});
    }
    if (!stopped) timer = setTimeout(refresh, 3000);
  }
  refresh();
  try {
    const info = await api.get('/api/info');
    tagline.textContent = `v${info.version}`;
    // 服务器换了版本：这个页面上的代码还是旧的（网页换页不重载，模块还在内存里）
    // ⇒ 说一声，让人刷新一下，不然会以为改了没生效
    const seen = localStorage.getItem('gd_version');
    if (seen && seen !== info.version) {
      toast(T('程序更新了（{v}），刷新一下页面（Ctrl+F5）', { v: info.version }), '', 7000);
    }
    localStorage.setItem('gd_version', info.version);
  } catch (e) {
    tagline.textContent = T('无法连接服务：') + tr(e.message);
  }
}

// ---------------------------------------------------------------- 微信登录
// 服务器没配微信就整个不出现；游客照玩，只是不会被记住。
function wxLinks(me) {
  const w = (me && me.wx) || {};
  if (!w.configured) return [];
  const link = (text, fn) => h('a', { href: '#', onclick: (e) => { e.preventDefault(); fn(); } }, text);
  if (!w.logged_in) {
    return [h('span', { class: 'dim' }, T('用微信登录，记住你开的牌桌')),
      link(T('微信登录'), () => wxLogin('#/')),
      link(T('发消息登录'), () => wxLoginByCode({ scan: false }))];
  }
  return [h('span', {}, T('已微信登录：{n}', { n: w.nickname || T('微信用户') })),
    link(T('改昵称'), () => wxRename(w)),
    link(T('退出微信登录'), async () => { try { await api.post('/api/wechat/logout'); } catch {} route(); })];
}

function wxRename(w) {
  let m;
  const input = h('input', { type: 'text', value: w.nickname || '', maxlength: 20, placeholder: T('你的昵称') });
  const go = async () => {
    try {
      const r = await api.post('/api/nickname', { name: input.value });
      m.close();
      toast(T('昵称已改成：{n}', { n: r.nickname }));
      route();
    } catch (e) { toast(tr(e.message), 'err'); }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  const box = h('div', {}, h('h2', {}, T('改昵称')),
    h('div', { class: 'sub' }, T('这个名字是别的玩家在桌上看到的。')),
    h('div', { class: 'field', style: { margin: '12px auto 0', maxWidth: '240px' } }, input),
    h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn primary', onclick: go }, T('保存'))));
  m = modal(box, { onClose: () => {} });
  setTimeout(() => input.focus(), 50);
}

// 回到自己的座位：服务器认得这个微信账号在这张桌上坐着，把座位凭证拿回来
// （换了手机、清了浏览器缓存都能回来）。
async function joinSeat(roomId, seat) {
  try {
    const r = await api.post('/api/room/join', { room: roomId, seat });
    seatStore.set({ room: r.room, seat: r.seat, token: r.token });
    location.hash = `#/table/${r.room}`;
  } catch (e) { toast(tr(e.message), 'err'); }
}

// ---------------------------------------------------------------- permissions
// 房主 (the host computer, or a device logged in with the host password) manages everything;
// other devices manage only the tables they opened
function permLinks(me) {
  const link = (text, fn) => h('a', { href: '#', onclick: (e) => { e.preventDefault(); fn(); } }, text);
  if (me.admin || me.wx_admin) {
    const who = me.wx_admin && !me.admin
      ? T('你是系统管理员：可以清理牌局记录')
      : (me.local ? T('你是房主（运行游戏的{d}）', { d: dev() }) : T('你已用房主密码登录'));
    return [h('span', {}, who),
      link(T('权限设置'), () => permSettings(me)),
      me.local ? null : (me.admin ? link(T('退出房主'), async () => { try { await api.post('/api/perm/logout'); } catch {} adminToken.clear(); route(); }) : null)].filter(Boolean);
  }
  return [h('span', {}, me.guest_create ? T('你是普通玩家：可以加入、观战，管理自己开的牌桌') : T('你是普通玩家：可以加入、观战')),
    me.pin_set ? link(T('房主登录'), permLogin) : null].filter(Boolean);
}

function permLogin() {
  let m;
  const input = h('input', { type: 'password', inputmode: 'numeric', autocomplete: 'off', placeholder: T('房主密码'), maxlength: 32 });
  const go = async () => {
    try {
      const r = await api.post('/api/perm/login', { pin: input.value });
      adminToken.set(r.token);
      m.close();
      toast(T('已用房主密码登录，这台设备现在可以管理所有牌桌'));
      route();
    } catch (e) { toast(tr(e.message), 'err'); }
  };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
  const box = h('div', {}, h('h2', {}, T('房主登录')),
    h('div', { class: 'sub' }, host.device === '电脑'
      ? T('输入在运行游戏的{d}上设置的房主密码，这台设备就能管理所有牌桌和训练中心。', { d: dev() })
      : T('输入在运行游戏的{d}上设置的房主密码，这台设备就能管理所有牌桌。', { d: dev() })),
    h('div', { class: 'field', style: { margin: '12px auto 0', maxWidth: '240px' } }, input),
    h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: () => m.close() }, T('取消')), h('button', { class: 'btn primary', onclick: go }, T('登录'))));
  m = modal(box, { onClose: () => {} });
  setTimeout(() => input.focus(), 50);
}

function permSettings(me) {
  let m;
  const st = { guest_create: me.guest_create, guest_train: me.guest_train, record_history: me.record_history !== false,
               require_login: !!me.require_login, guest_restrict: me.guest_restrict !== false,
               admins: (me.admins || []).slice() };
  const check = (key, text, sub) => {
    const cb = h('input', { type: 'checkbox', onchange: (e) => { st[key] = e.target.checked; } });
    cb.checked = !!st[key];
    return h('label', { class: 'perm-row' }, cb, h('span', {}, h('b', {}, text), h('span', { class: 'dim' }, sub)));
  };
  // 系统管理员：登录过微信的人，勾上就是
  const adminBox = h('div', { class: 'perm-list' }, h('span', { class: 'dim' }, T('正在读取…')));
  api.get('/api/accounts').then((r) => {
    const users = r.users || [];
    if (!users.length) {
      adminBox.replaceChildren(h('span', { class: 'dim' }, T('还没有人登录过微信。')));
      return;
    }
    adminBox.replaceChildren(...users.map((u) => {
      const cb = h('input', { type: 'checkbox', onchange: (e) => {
        const set = new Set(st.admins);
        if (e.target.checked) set.add(u.uid); else set.delete(u.uid);
        st.admins = [...set];
      } });
      cb.checked = st.admins.indexOf(u.uid) >= 0;
      return h('label', { class: 'perm-row' }, cb,
        h('span', {}, h('b', {}, u.nickname || u.uid), h('span', { class: 'dim' }, u.uid)));
    }));
  }).catch(() => { adminBox.replaceChildren(h('span', { class: 'dim' }, T('读不到登录过的人。'))); });
  const pin = h('input', { type: 'password', inputmode: 'numeric', autocomplete: 'new-password', maxlength: 32,
    placeholder: me.pin_set ? T('已设置（留空不改）') : T('至少 4 位，不设就只有这台{d}是房主', { d: dev() }) });
  const save = async (body) => {
    try {
      await api.post('/api/perm/settings', body);
      m.close();
      toast(T('权限设置已保存'));
      route();
    } catch (e) { toast(tr(e.message), 'err'); }
  };
  const box = h('div', { style: { textAlign: 'left' } }, h('h2', { style: { textAlign: 'center' } }, T('权限设置')),
    h('div', { class: 'sub', style: { textAlign: 'center' } }, me.train === false
      ? T('运行游戏的这台{d}始终是房主，可以管理所有牌桌。', { d: dev() })
      : T('运行游戏的这台{d}始终是房主，可以管理所有牌桌、使用训练中心。', { d: dev() })),
    h('div', { class: 'perm-list' },
      check('guest_create', T('其他设备可以开桌'), T('手机等设备可以自己开一桌，并且只能管理（暂停、结束、关闭）自己开的牌桌')),
      me.train === false ? null : check('guest_train', T('其他设备可以使用训练中心'), T('关闭时只有房主能开始、停止训练和整理模型')),
      check('record_history', T('自动记录每局牌到服务端'), T('每一局牌结束时在服务器的 playHistory 目录里存一个文件（开桌时还可以单独关掉）')),
      check('require_login', T('必须微信登录才能玩'), T('打开后开桌和入座都要先微信登录（局域网的地址不受影响 —— 微信登录在局域网里用不了）')),
      check('guest_restrict', T('限制游客用辅助功能'), T('没微信登录的人不能用记牌器、出牌统计、重新发牌、重玩这局和明牌（房主和局域网不受影响）'))),
    h('div', { class: 'field', style: { marginTop: '12px' } },
      h('label', {}, T('系统管理员')), adminBox,
      h('span', { class: 'hint' }, T('勾上的人（微信登录过的）就是系统管理员：可以删除牌局记录来清理数据。认的是微信的 uid，换手机还是同一个人。'))),
    h('div', { class: 'field', style: { marginTop: '12px' } }, h('label', {}, T('房主密码')), pin,
      h('span', { class: 'hint' }, T('其他设备在首页点“房主登录”输入它，就和这台{d}一样是房主。修改或清除密码会让已登录的设备全部退出。', { d: dev() }))),
    h('div', { class: 'actions' },
      me.pin_set ? h('button', { class: 'btn danger', onclick: () => save({ ...st, pin: '' }) }, T('清除密码')) : null,
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn primary', onclick: () => save(pin.value ? { ...st, pin: pin.value } : st) }, T('保存'))));
  m = modal(box, { onClose: () => {} });
}

const DIRS = ['南', '东', '北', '西'];
const LV = ['2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K', 'A'];

function tableStatus(r) {
  if (r.status === 'waiting') return ['wait', T('等人加入（{a}/{b}）', { a: r.connected, b: r.humans })];
  if (r.pause_by) return ['pause', T('已暂停（{who}）', { who: tr(r.pause_by) })];
  if (r.paused) return ['pause', r.humans ? T('已暂停：玩家都离开了') : T('已暂停：没人观战')];
  return ['play', T('进行中')];
}

function tableList(rooms, max, refresh) {
  const box = h('div', { class: 'tables' },
    h('div', { class: 'tables-head' }, h('b', {}, T('牌桌（{n}/{max}）', { n: rooms.length, max })),
      h('span', { class: 'dim' }, T('离开牌桌就自动暂停，回来从原处接着打；可以同时开几桌'))));
  for (const r of rooms) {
    const mine = seatStore.get(r.id);
    const [cls, text] = tableStatus(r);
    const players = r.seats.map((st, i) => st.kind === 'ai' ? null
      : h('span', { class: 'pl' + (st.connected ? ' on' : '') }, `${T(DIRS[i])} ${st.taken ? tr(st.name) : T('空位')}`)).filter(Boolean);
    const ais = r.seats.filter((st) => st.kind === 'ai').length;
    const prog = r.status === 'waiting' ? T('还没开始')
      : r.length === 'quick' ? T('第 {n} 副 · 打 {lv} · 积分 {a} : {b}', { n: r.round_no, lv: LV[r.level], a: r.points[0], b: r.points[1] })
        : T('第 {m} 场第 {n} 局 · 南北 {a} / 东西 {b}', { m: r.match_no, n: r.round_no, a: LV[r.team_level[0]], b: LV[r.team_level[1]] });
    const free = r.seats.some((st) => st.kind === 'human' && !st.taken);
    // the seat this WeChat account holds on this table (the browser may not know it yet)
    const myTable = wxState.tables.find((t) => t.room === r.id);
    const enter = mine && mine.token
      ? h('a', { class: 'btn small primary', href: `#/table/${r.id}` }, T('回到座位'))
      : myTable && myTable.seat != null
        ? h('button', { class: 'btn small primary', onclick: () => joinSeat(r.id, myTable.seat) }, T('回到座位'))
        : free ? h('a', { class: 'btn small primary', href: `#/join/${r.id}` }, T('加入'))
          : null;
    const watch = h('a', { class: 'btn small', href: `#/table/${r.id}/watch` }, T('观战'));
    // 暂停只有管得了这张桌的人能按；关闭多一样人 —— 系统管理员
    // （兜底：玩家都离开了的桌不会自己消失，得有人能把它收掉）
    const manage = [
      r.can_manage && r.status === 'playing' ? h('button', { class: 'btn small', onclick: async () => {
        try { await api.post('/api/room/pause', { room: r.id, paused: !r.pause_by }); refresh(); } catch (e) { toast(tr(e.message), 'err'); }
      } }, r.pause_by ? T('继续') : T('暂停')) : null,
      (r.can_close || r.can_manage) ? h('button', { class: 'btn small danger', onclick: () => closeTable(r, refresh) }, T('关闭')) : null,
    ];
    box.appendChild(h('div', { class: 'table-card' },
      h('div', { class: 'tc-top' },
        h('b', {}, `${r.mode === 'teach' ? T('教学') : T('实战')} · ${r.length === 'quick' ? T('快速模式') : T('竞技（打到 A）')}`),
        h('span', { class: 'chip ' + cls }, text)),
      h('div', { class: 'tc-line' }, ...players, ais ? h('span', { class: 'pl ai' }, `AI ×${ais}`) : null,
        r.spectators ? h('span', { class: 'dim' }, T('{n} 人观战', { n: r.spectators })) : null),
      h('div', { class: 'tc-line dim' }, prog),
      h('div', { class: 'tc-actions' }, enter, watch, ...manage)));
  }
  return box;
}

function closeTable(r, refresh) {
  let m;
  const box = h('div', {}, h('h2', {}, T('关闭这张牌桌？')),
    h('div', { class: 'sub' }, T('牌桌会结束，桌上的玩家会回到首页。')),
    h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn danger', onclick: async () => {
        m.close();
        try { await api.post('/api/room/close', { room: r.id }); refresh(); } catch (e) { toast(tr(e.message), 'err'); }
      } }, T('关闭'))));
  m = modal(box, { onClose: () => {} });
}

// 重玩一局：按记录开一张新牌桌，把这一局摆回去重新打一遍 —— 同样的手牌、同样的级牌，
// AI 重新想，桌上的人（这台设备）重新打。
//
// **重玩之前先分配手牌**（换牌重玩）：面板上可以把这局的手牌重新分给四个位置，
// 分好了才开桌重打；进贡/还贡按新手牌重做一遍。
async function replayRecord(name) {
  try {
    const rec = await api.get('/api/history/' + encodeURIComponent(name));
    const h = await api.post('/api/history/hands', { name });
    openSwap({
      hands: h.hands,
      level: h.level,
      onConfirm: async (perm) => {
        if (!perm) return;                 // the panel was closed
        try {
          await loadTheRecord(name, rec, perm);
        } catch (e) {
          toast(tr(e.message), 'err');
        }
      },
    });
  } catch (e) {
    toast(tr(e.message), 'err');
  }
}

// 按记录开一张新牌桌，把这一局摆回去重新打一遍（`perm` 是分配好的手牌）。
async function loadTheRecord(name, rec, perm) {
  const t = rec.table || {};
  const who = nameStore.get() || T('房主');
  const seats = (rec.seats || []).map((s, i) => (i === 0
    ? { kind: 'human', name: who }
    : { kind: 'ai', name: s.name || '' }));
  while (seats.length < 4) seats.push({ kind: 'ai' });
  const r = await api.post('/api/room/create', {
    mode: t.mode === 'teach' ? 'teach' : 'real',
    length: t.length === 'quick' ? 'quick' : 'full',
    think: t.think || 'fast',
    scoring: t.scoring || 'none',
    timeout: t.timeout || 0,
    seats,
    host_plays: true,
    name: who,
  });
  // the record as the round that is played again (the AI thinks again)
  await api.post('/api/room/load', {
    room: r.room, token: r.token, name, replay: true,
    perm: perm || undefined,
  });
  if (r.token) seatStore.set({ room: r.room, seat: r.seat, token: r.token });
  location.hash = `#/table/${r.room}`;
}

// 把一局录像放回牌桌：手上没有牌桌就开一桌新的，专门放这一局。
// 这是**回放**（磁带），不是「重玩」—— AI 不用重新想，放的是当时那一局，
// 而且现在能暂停、能看当时 AI 的决策。
async function playBackRecord(body) {
  try {
    const rec = body.content ? JSON.parse(body.content)
      : await api.get('/api/history/' + encodeURIComponent(body.name));
    const t = rec.table || {};
    // 四个座位都用录像里的名字（这是一段录像，不是重新开局）
    const seats = (rec.seats || []).map((s) => ({ kind: 'ai', name: s.name || '' }));
    while (seats.length < 4) seats.push({ kind: 'ai' });
    const r = await api.post('/api/room/create', {
      mode: 'real',
      length: t.length === 'quick' ? 'quick' : 'full',
      think: t.think || 'fast',
      scoring: t.scoring || 'none',
      timeout: t.timeout || 0,
      seats,
      host_plays: false,       // 这台设备只是来看的（旁观 ⇒ 四家的牌都看得见）
      name: nameStore.get() || T('房主'),
    });
    await api.post('/api/room/load', { room: r.room, content: JSON.stringify(rec) });
    location.hash = `#/table/${r.room}`;
  } catch (e) {
    toast(tr(e.message), 'err');
  }
}

// ---------------------------------------------------------------- setup
async function viewSetup() {
  const cfg = { think: 'fast', scoring: 'none', mode: 'real', length: 'full', seats: ['human', 'ai', 'ai', 'ai'], model: '', seatModels: ['', '', '', ''], ai_speed: 1, name: nameStore.get() || T('房主'), hostPlays: true, timeout: 0, recordHistory: true };
  let models = [];
  let tables = { rooms: [], max: 8 };
  let info = {};
  let me = {};
  try { [models, tables, info, me] = await Promise.all([api.get('/api/models'), api.get('/api/rooms'), api.get('/api/info'), getMe()]); } catch (e) { toast(tr(e.message), 'err'); }
  if (!nameStore.get() && !me.admin) cfg.name = T('玩家'); // "房主" is the host computer's default name
  setWx(me);
  if (wxState.logged_in && wxState.nickname) cfg.name = wxState.nickname;   // 登录了就用账号上的名字
  cfg.recordHistory = me.record_history !== false;   // the host's default setting
  if (models.length) cfg.model = models[0].id;

  const root = h('div', { class: 'page' });
  app.replaceChildren(root);

  function modelSelect(value, onchange, small) {
    const sel = h('select', { onchange: (e) => onchange(e.target.value), 'aria-label': T('选择模型') });
    if (small) sel.appendChild(h('option', { value: '' }, T('同默认模型')));
    fillModelSelect(sel, models, value);
    return sel;
  }

  const choice = (on, title, desc, click) => {
    const b = h('button', { class: 'choice' + (on ? ' on' : ''), onclick: click, type: 'button' }, h('b', {}, title), h('span', {}, desc));
    b.dataset.desc = desc;
    return b;
  };
  // a row of choices; on landscape phones only the titles are shown in the row and the
  // description of the chosen one goes on a line below it (see .choice-desc)
  const crow = (attrs, ...btns) => {
    const on = btns.find((b) => b && b.classList.contains('on'));
    return h('div', { class: 'choice-wrap' }, h('div', { class: 'choice-row', ...attrs }, ...btns), h('div', { class: 'choice-desc' }, on ? on.dataset.desc : ''));
  };
  // a group of radio buttons: the options side by side, each with a title and a short line.
  // They take much less room than the cards above.
  const radios = (name, options, current, onpick, many) => h('div', { class: 'radios' + (many ? ' many' : '') },
    ...options.map((o) => {
      const on = o.value === current;
      const input = h('input', { type: 'radio', name, checked: on, onchange: () => { if (!on) onpick(o.value); } });
      return h('label', { class: 'radio' + (on ? ' on' : '') }, input, h('b', {}, o.title), o.desc ? h('span', {}, o.desc) : null);
    }));

  // The settings that do not change from hand to hand are behind the 高级设置 button; the
  // window is drawn again when one of them changes.
  let advBox = null;
  function changed() {
    render();
    if (advBox) advBox.replaceChildren(...advancedPanels());
  }

  // Everything that is not the seats, the length of the game and the name: the mode, the
  // clock, the scoring, the history, how the AI thinks and the model it uses.
  function advancedPanels() {
    const teach = cfg.mode === 'teach';
    const out = [];
    out.push(h('div', { class: 'panel' }, h('h2', {}, T('模式')),
      radios('adv-mode', [
        { value: 'teach', title: T('教学模式'), desc: T('你和三个 AI 对局，可以看 AI 的建议和点评。') },
        { value: 'real', title: T('实战模式'), desc: T('和 AI 或局域网玩家对局，看不到别人的牌。') },
      ], cfg.mode, (v) => { cfg.mode = v; changed(); })));
    out.push(h('div', { class: 'panel' }, h('h2', {}, T('出牌时限')),
      radios('adv-timeout', [
        { value: 0, title: T('不限时'), desc: T('慢慢想') },
        { value: 15, title: T('15 秒') },
        { value: 20, title: T('20 秒') },
        { value: 30, title: T('30 秒') },
        { value: 60, title: T('60 秒') },
      ], cfg.timeout, (v) => { cfg.timeout = v; changed(); }, true),
      h('p', { class: 'dim', style: { fontSize: '12.5px', margin: '10px 0 0' } },
        T('每步出牌的时限，超时后由系统代过牌（不会用 AI 替你出牌）。AI 自己最多想 30 秒，对局中还能改。'))));
    if (cfg.length === 'quick') out.push(h('div', { class: 'panel' }, h('h2', {}, T('计分')),
      radios('adv-scoring', [
        { value: 'none', title: T('只算升级'), desc: T('按升级数结算') },
        { value: 'standard', title: T('标准倍数'), desc: T('炸弹翻倍，封顶 16 倍') },
        { value: 'all', title: T('全炸翻倍'), desc: T('每个炸弹翻倍，封顶 256 倍') },
      ], cfg.scoring, (v) => { cfg.scoring = v; changed(); }, true),
      cfg.scoring !== 'none' ? h('p', { class: 'dim', style: { fontSize: '12.5px', margin: '10px 0 0' } },
        T('倍数只影响每局结算的积分，AI 的打法不变。')) : null));
    // the settings of the server: the history and whether this device only hosts
    const recCb = h('input', { type: 'checkbox', onchange: (e) => { cfg.recordHistory = e.target.checked; } });
    recCb.checked = cfg.recordHistory;
    const hostOnly = h('input', { type: 'checkbox', onchange: (e) => { cfg.hostPlays = !e.target.checked; changed(); } });
    hostOnly.checked = !cfg.hostPlays;
    out.push(h('div', { class: 'panel' }, h('h2', {}, T('服务设置')),
      h('label', { class: 'perm-row' }, recCb,
        h('span', {}, h('b', {}, T('记录牌局历史')),
          h('span', { class: 'dim' }, T('每局结束时在服务器上存一个文件，之后可以导入复盘。')))),
      h('label', { class: 'perm-row' }, hostOnly,
        h('span', {}, h('b', {}, T('这台{d}只做主机', { d: dev() })),
          h('span', { class: 'dim' }, T('开桌的设备不占座位，玩家从手机扫码入座。'))))));
    const spd = h('span', { class: 'dim' }, `${cfg.ai_speed}×`);
    const speed = h('input', { type: 'range', min: 0.5, max: 3, step: 0.25, value: cfg.ai_speed, oninput: (e) => { cfg.ai_speed = +e.target.value; spd.textContent = `${cfg.ai_speed}×`; } });
    out.push(h('div', { class: 'panel' }, h('h2', {}, T('AI 设置')),
      radios('adv-think', [
        { value: 'fast', title: T('神经网络'), desc: T('推荐：多世界推演 + 残局精确搜索，响应快。') },
        { value: 'deep', title: T('深度残局搜索'), desc: T('推演更广、残局搜索从 30 张开始，更强。') },
        { value: 'fused', title: T('规则辅助'), desc: T('规则和网络一起决定（理牌、拆牌代价），两者一致时跳过搜索，更省 CPU。') },
        { value: 'rule', title: T('纯规则'), desc: T('只用规则出牌，不加载模型，最省资源，牌力弱一些。') },
      ], cfg.think, (v) => { cfg.think = v; changed(); }),
      h('div', { class: 'grid2', style: { marginTop: '14px' } },
        h('div', { class: 'field' }, h('label', {}, T('AI 模型')),
          models.length ? modelSelect(cfg.model, (v) => { cfg.model = v; }) : h('div', { class: 'dim' }, T('还没有模型：请先到训练中心训练，或下载 Release 中的模型。'))),
        h('div', { class: 'field' }, h('label', {}, h('span', {}, T('AI 出牌速度') + ' '), spd), speed))));
    return out;
  }

  function openAdvanced() {
    const box = h('div', { class: 'advanced' });
    advBox = box;
    box.replaceChildren(...advancedPanels());
    modal(box, { onClose: () => { advBox = null; }, wide: true });
  }

  function render() {
    const teach = cfg.mode === 'teach';
    if (teach) cfg.seats = ['human', 'ai', 'ai', 'ai'];
    const mini = h('div', { class: 'mini-table' }, h('div', { class: 'center' }, T('牌桌')));
    for (let i = 0; i < 4; i++) {
      const isHuman = cfg.seats[i] === 'human';
      const chip = h('div', { class: `seat-chip sc-${i} team${i % 2}` },
        h('div', { class: 'who' }, h('b', {}, T(SEAT_POS[i])), i % 2 === 0 ? '  ' + T('我方') : '  ' + T('对方')),
      );
      if (teach) {
        chip.appendChild(h('div', {}, i === 0 ? T('你') : 'AI'));
      } else {
        const seg = h('div', { class: 'seg' },
          h('button', { class: isHuman ? 'on' : '', type: 'button', onclick: () => { cfg.seats[i] = 'human'; changed(); } }, T('玩家')),
          h('button', { class: !isHuman ? 'on' : '', type: 'button', onclick: () => { cfg.seats[i] = 'ai'; changed(); } }, 'AI'));
        chip.appendChild(seg);
        if (!isHuman && models.length > 1) chip.appendChild(modelSelect(cfg.seatModels[i], (v) => { cfg.seatModels[i] = v; }, true));
      }
      mini.appendChild(chip);
    }
    const humans = cfg.seats.filter((s) => s === 'human').length;
    // 登录了的玩家，名字由账号说了算（服务器上也是这么记的），不能在这儿乱改
    const locked = wxState.logged_in;
    const nameInput = h('input', { type: 'text', value: cfg.name, maxlength: 20, readonly: locked, oninput: (e) => { cfg.name = e.target.value; } });
    // several tables can run side by side: a new one never ends the others
    const open = (tables && tables.rooms) ? tables.rooms.length : 0;
    const maxRooms = (tables && tables.max) || 8;
    const warn = open >= maxRooms
      ? h('p', { class: 'dim' }, T('已经开了 {n} 桌（最多 {m} 桌），请先在首页关掉不用的牌桌。', { n: open, m: maxRooms }))
      : open > 0 ? h('p', { class: 'dim' }, T('已有 {n} 桌在进行，新开一桌不影响它们（最多同时 {m} 桌）。', { n: open, m: maxRooms })) : null;
    root.replaceChildren(
      h('div', { class: 'nav' }, h('a', { class: 'btn small', href: '#/' }, T('返回')), h('span', { class: 'title' }, T('开一桌')), h('span', { class: 'spacer' })),
      h('div', { class: 'setup' },
        h('div', { class: 'panel' }, h('h2', {}, T('座位')),
          h('p', { class: 'muted', style: { margin: '0 0 6px', fontSize: '13px' } }, teach ? T('教学模式固定为你与三个 AI。') : T('对家是你的队友。设为“玩家”的座位，可由同一 WiFi 下的手机或电脑扫码加入。')),
          mini,
          h('p', { class: 'dim', style: { fontSize: '13px' } }, humans === 0 ? T('四个座位都是 AI：你将以观战者身份旁观（可看到所有手牌）。')
            : !cfg.hostPlays ? T('开桌后用手机扫牌桌上的二维码入座（共 {n} 个玩家座位）。', { n: humans })
            : humans > 1 ? (humans === 2 ? T('需要另外 1 位玩家通过局域网加入后才会开始。') : T('需要另外 {n} 位玩家通过局域网加入后才会开始。', { n: humans - 1 })) : ''),
          // the length of the game and the name of the player stand under the table
          h('div', { class: 'field', style: { marginTop: '14px' } }, h('label', {}, T('玩法长度')),
            radios('length', [
              { value: 'quick', title: T('快速模式'), desc: T('随机级牌，单局结算') },
              { value: 'full', title: T('竞技模式'), desc: T('从 2 打到 A，进贡还贡') },
            ], cfg.length, (v) => { cfg.length = v; changed(); })),
          h('div', { class: 'start-line', style: { marginTop: '14px' } },
            h('span', { class: 'lbl' }, T('你的昵称')),
            nameInput,
            // the two buttons always stay on one line (narrow screens: the whole group
            // moves to the next line, the two of them together)
            h('div', { class: 'start-btns' },
              h('button', { class: 'btn', title: T('模式、出牌时限、计分、服务设置、AI 设置都在这里'), onclick: openAdvanced }, T('高级设置')),
              h('button', { class: 'btn primary', disabled: !models.length, onclick: start }, humans === 0 ? T('开始观战') : T('开桌')))),
          warn,
        ),
      ),
    );
  }

  async function start() {
    nameStore.set(cfg.name);
    try {
      const body = {
        mode: cfg.mode, length: cfg.length, think: cfg.think, scoring: cfg.scoring, model: cfg.model, ai_speed: cfg.ai_speed, name: cfg.name, host_plays: cfg.hostPlays,
        timeout: cfg.timeout, record_history: cfg.recordHistory,
        seats: cfg.seats.map((k, i) => ({ kind: k, model: cfg.seatModels[i] || cfg.model })),
      };
      const r = await api.post('/api/room/create', body);
      if (r.token) seatStore.set({ room: r.room, seat: r.seat, token: r.token });
      location.hash = r.token ? `#/table/${r.room}` : `#/table/${r.room}/watch`;
    } catch (e) {
      toast(tr(e.message), 'err');
    }
  }
  render();
}

// ---------------------------------------------------------------- join (LAN players)
async function viewJoin(roomId) {
  const root = h('div', { class: 'page' });
  app.replaceChildren(root);
  let room;
  let rooms = [];
  async function load() {
    try {
      rooms = (await api.get('/api/rooms')).rooms;
      // 有空位的桌、这台浏览器已经坐着的桌，还有这个微信账号坐着的桌
      // （换了手机登录时，浏览器还不知道自己坐在哪）
      const open = rooms.filter((r) => r.seats.some((st) => st.kind === 'human'
        && (!st.taken || (seatStore.get(r.id) || {}).token))
        || wxState.tables.some((t) => t.room === r.id));
      const id = roomId || (open.length === 1 ? open[0].id : (rooms.length === 1 ? rooms[0].id : null));
      room = id ? (await api.get('/api/room?id=' + encodeURIComponent(id))) : null;
    } catch (e) { room = { exists: false }; }
    render();
  }
  function render() {
    const nav = h('div', { class: 'nav' }, h('a', { class: 'btn small', href: '#/' }, T('返回')), h('span', { class: 'title' }, T('加入牌桌')));
    if (!room && rooms.length) { // several tables: pick one
      root.replaceChildren(nav, h('div', { class: 'panel' }, h('h2', {}, T('选一张牌桌')), tableList(rooms, rooms.length, load)));
      return;
    }
    if (!room || !room.exists) {
      root.replaceChildren(nav, h('div', { class: 'panel' }, h('h2', {}, roomId ? T('这张牌桌已经关闭了') : T('主机还没有开桌')),
        h('p', { class: 'muted' }, T('请在主机上点“开一桌”，把座位设为“玩家”，然后点下面的按钮刷新。')),
        h('button', { class: 'btn', onclick: load }, T('刷新'))));
      return;
    }
    const mine = seatStore.get(room.id);
    // the seat this WeChat account holds on this table (a new phone does not know it yet)
    const myTable = wxState.tables.find((t) => t.room === room.id);
    const locked = wxState.logged_in;
    const nameInput = h('input', { type: 'text', value: wxState.logged_in ? wxState.nickname : nameStore.get(),
      maxlength: 20, readonly: locked, placeholder: T('你的昵称') });
    const list = h('div', { class: 'seat-list' });
    room.seats.forEach((s, i) => {
      let action;
      if (mine && mine.token && mine.seat === i) action = h('a', { class: 'btn small primary', href: `#/table/${room.id}` }, T('回到座位'));
      else if (myTable && myTable.seat === i) action = h('button', { class: 'btn small primary', onclick: () => joinSeat(room.id, i) }, T('回到座位'));
      else if (s.kind === 'human' && !s.taken && !myTable) action = h('button', { class: 'btn small primary', onclick: () => join(i, nameInput.value) }, T('坐这里'));
      else if (s.kind === 'human' && !s.taken) action = h('span', { class: 'dim' }, T('你已经在桌上'));
      else action = h('span', { class: 'dim' }, s.kind === 'ai' ? 'AI' : T('已有人'));
      list.appendChild(h('div', { class: 'seat-row' },
        h('span', { class: 'pos' }, T(DIRS[i])),
        h('span', { class: 'nm' }, s.kind === 'ai' ? tr(s.name) : (s.taken ? tr(s.name) : T('空位')), h('span', { class: 'dim' }, i % 2 === 0 ? '  ' + T('（与南家同队）') : '  ' + T('（与东家同队）'))),
        s.kind === 'human' ? h('span', { class: 'dot' + (s.connected ? ' on' : '') }) : null,
        action));
    });
    root.replaceChildren(nav, h('div', { class: 'panel' },
      h('h2', {}, `${room.mode === 'teach' ? T('教学模式') : T('实战模式')}${T('，')}${room.length === 'quick' ? T('快速模式') : T('竞技模式（打到 A）')}`),
      h('div', { class: 'field', style: { maxWidth: '280px' } }, h('label', {}, T('昵称')), nameInput),
      list,
      h('div', { style: { marginTop: '14px', display: 'flex', gap: '10px' } },
        h('button', { class: 'btn', onclick: load }, T('刷新')),
        h('a', { class: 'btn', href: `#/table/${room.id}/watch` }, T('观战'))),
    ));
  }
  async function join(seat, name) {
    if (!wxState.logged_in) nameStore.set(name);
    try {
      const r = await api.post('/api/room/join', { room: room.id, seat, name });
      seatStore.set({ room: r.room, seat: r.seat, token: r.token });
      location.hash = `#/table/${r.room}`;
    } catch (e) { toast(tr(e.message), 'err'); load(); }
  }
  setWx(await getMe());
  load();
}

// ---------------------------------------------------------------- router
function route() {
  if (cleanup) { try { cleanup(); } catch {} cleanup = null; }
  document.body.classList.remove('in-game');
  const hash = location.hash || '#/';
  const part = hash.split('/'); // #/table/<room>[/watch], #/join/<room>
  if (hash.startsWith('#/play')) viewSetup();
  else if (hash.startsWith('#/join')) viewJoin(part[2] || null);
  else if (hash.startsWith('#/train')) cleanup = mountTrain(app);
  else if (hash.startsWith('#/table')) {
    document.body.classList.add('in-game');
    cleanup = mountTable(app, part[2] || seatStore.current(), part[3] === 'watch');
  } else viewHome();
}
window.addEventListener('hashchange', route);
route();
