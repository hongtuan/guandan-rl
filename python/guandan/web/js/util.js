// Shared helpers
import { T, tr } from './i18n.js';

// older phone browsers / Android WebViews (before Chrome 86) lack replaceChildren
if (!Element.prototype.replaceChildren) {
  Element.prototype.replaceChildren = function (...nodes) { this.textContent = ''; this.append(...nodes); };
}

// this browser's id (tables it opens belong to it) and, after "房主登录", its host token
function randomId() {
  try {
    const a = new Uint8Array(12);
    crypto.getRandomValues(a); // works on plain http too (crypto.randomUUID does not)
    return [...a].map((x) => x.toString(16).padStart(2, '0')).join('');
  } catch { return Math.random().toString(36).slice(2) + Date.now().toString(36); }
}
export const device = (() => {
  try {
    let d = localStorage.getItem('gd_device');
    if (!d) { d = randomId(); localStorage.setItem('gd_device', d); }
    return d;
  } catch { return randomId(); }
})();
export const adminToken = {
  get() { try { return localStorage.getItem('gd_admin') || ''; } catch { return ''; } },
  set(v) { try { localStorage.setItem('gd_admin', v); } catch {} },
  clear() { try { localStorage.removeItem('gd_admin'); } catch {} },
};
function authHeaders(extra = {}) {
  const hd = { 'X-Guandan-Device': device, ...extra };
  const t = adminToken.get();
  if (t) hd['X-Guandan-Admin'] = t;
  return hd;
}
// the same for the WebSocket (browsers cannot set its headers)
export function wsAuth() {
  const t = adminToken.get();
  return 'device=' + encodeURIComponent(device) + (t ? '&admin=' + encodeURIComponent(t) : '');
}
// what runs the server: 电脑, or 手机 in the Android app (set from /api/me)
export const host = { device: '电脑' };
// {admin, local, pin_set, guest_create, guest_train, train?, host_device?}
export async function getMe() {
  try {
    const me = await api.get('/api/me');
    if (me.host_device) host.device = me.host_device;
    return me;
  } catch { return { admin: false, local: false, pin_set: false, guest_create: true, guest_train: false }; }
}

export const api = {
  async get(url) {
    const r = await fetch(url, { cache: 'no-store', credentials: 'same-origin', headers: authHeaders() });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    return r.json();
  },
  async post(url, body = {}) {
    const r = await fetch(url, { method: 'POST', credentials: 'same-origin', headers: authHeaders({ 'Content-Type': 'application/json' }), body: JSON.stringify(body) });
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
    return r.json();
  },
};

// 微信登录：服务器配了微信才有这个入口，没配的话界面上什么都不出现
export const wxState = { configured: false, logged_in: false, nickname: '', avatar: '', tables: [] };

export function setWx(me) {
  const w = (me && me.wx) || {};
  wxState.configured = !!w.configured;
  wxState.logged_in = !!w.logged_in;
  wxState.nickname = w.nickname || '';
  wxState.avatar = w.avatar || '';
  wxState.tables = (me && me.tables) || [];
  return wxState;
}

// 跳去微信授权页。
// 授权得由玩家自己点一下才开始：微信 2022 年 7 月起把「不是玩家主动发起的」
// snsapi_userinfo 降级成网页快照页模式，那样拿到的昵称不是真人。所以这里先
// 弹一句说明，玩家点了才真的跳过去（也不走服务端的 302 转发）。
// 微信网页授权**只能在微信客户端里打开** —— 在电脑浏览器里点链接，微信会提示
// 「请在微信客户端打开链接」。所以电脑端走的是「手机确认、电脑接手」：
// 电脑上出一个二维码，手机用微信扫一下（在微信里静默授权，用户无感知），
// 身份就回到电脑上了。
export function isWeChatBrowser() {
  return /micromessenger/i.test(navigator.userAgent || '');
}

// 备用登录：出一个 6 位码。两种送达方式 —— 手机扫二维码（在微信里静默授权），
// 或者在微信里给测试号发这串码。服务器认出他之后，这个浏览器就登录好了。
export function wxLoginByCode({ scan = false, next = '#/' } = {}) {
  let m, timer = 0;
  const codeBox = h('div', { class: 'wx-code' }, '······');
  const qr = h('img', { class: 'wx-qr', alt: 'QR' });
  const status = h('div', { class: 'dim' }, T('正在取码…'));
  const btn = h('button', { class: 'btn primary', disabled: true }, scan ? T('我已扫码') : T('我已发送'));
  let code = '';
  const handoffUrl = () => location.origin + '/api/wechat/handoff?code=' + encodeURIComponent(code);
  async function poll() {
    if (!code) return;
    try {
      const r = await api.get('/api/wxlogin/check/' + encodeURIComponent(code));
      if (r.ok) {
        clearInterval(timer);
        status.textContent = T('认出来了，正在进去…');
        btn.disabled = false;
        setTimeout(() => { location.hash = next; location.reload(); }, 500);
        return;
      }
    } catch {}
    status.textContent = scan ? T('还没扫，或者还没扫成功，再扫一次试试')
      : T('还没收到消息，再等等，或者确认码发对了');
  }
  const start = async () => {
    try {
      const r = await api.post('/api/wxlogin/code');
      code = r.code;
      codeBox.textContent = code;
      if (scan) {
        qr.src = '/api/qr?text=' + encodeURIComponent(handoffUrl());
        status.textContent = T('用手机微信扫上面的二维码，在微信里点一下「允许」就自动连上这台电脑');
      } else {
        const wxid = r.wxid;
        status.textContent = wxid
          ? T('在微信里搜索并关注 {w}，给它发一条消息，内容就是上面这串码', { w: wxid })
          : T('在微信里给测试号发一条消息，内容就是上面这串码');
      }
      btn.disabled = false;
      timer = setInterval(poll, 2500);
    } catch (e) { status.textContent = tr(e.message); }
  };
  btn.addEventListener('click', poll);
  const box = h('div', {}, h('h2', {}, scan ? T('微信扫码登录') : T('发消息登录')),
    h('p', { class: 'sub' }, scan
      ? T('微信授权只能在微信里打开：手机扫这个码，在微信里点一下「允许」，这台电脑就登录好了。')
      : T('这条路不用授权弹窗：给测试号发一串码，服务器就认出你了。')),
    scan ? qr : null, codeBox, status,
    h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => { clearInterval(timer); m.close(); } }, T('取消')),
      btn));
  m = modal(box, { onClose: () => { clearInterval(timer); } });
  start();
}

export function wxLogin(next) {
  // 不在微信里 ⇒ 授权页根本打不开，改成「手机扫码、电脑接手」
  if (!isWeChatBrowser()) {
    wxLoginByCode({ scan: true, next: next || '#/' });
    return;
  }
  let m;
  const go = async () => {
    try {
      const r = await api.get('/api/wechat/auth_url?next=' + encodeURIComponent(next || '#/'));
      location.href = r.url;
    } catch (e) { toast(tr(e.message), 'err'); }
  };
  const box = h('div', {}, h('h2', {}, T('微信登录')),
    h('p', { class: 'sub' }, T('微信登录会读取你的微信昵称和头像，用来显示你的玩家名称，并记住你开的牌桌。这些信息只存在这台服务器上。')),
    h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn primary', onclick: go }, T('微信登录'))));
  m = modal(box, { onClose: () => {} });
}

export function toast(msg, kind = '', ms = 2600) {
  const layer = document.getElementById('toasts');
  const t = document.createElement('div');
  t.className = 'toast' + (kind ? ' ' + kind : '');
  if (msg instanceof Node) t.appendChild(msg); else t.textContent = msg;
  layer.appendChild(t);
  while (layer.children.length > 4) layer.firstChild.remove();
  setTimeout(() => { t.classList.add('out'); setTimeout(() => t.remove(), 320); }, ms);
}

export function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style' && typeof v === 'object') Object.assign(el.style, v);
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'html') el.innerHTML = v;
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.appendChild(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

// this device's seats, one per table: {room id: {room, seat, token}}; "current" is the table
// it used last (old versions kept a single seat under gd_seat)
const SEATS = 'gd_seats';
function loadSeats() {
  try {
    const v = JSON.parse(localStorage.getItem(SEATS) || 'null');
    if (v && typeof v === 'object') return v;
  } catch {}
  try {
    const o = JSON.parse(localStorage.getItem('gd_seat') || 'null');
    if (o && o.room) return { [o.room]: o };
  } catch {}
  return {};
}
export const seatStore = {
  get(room) {
    const id = room || this.current();
    return (id && loadSeats()[id]) || null;
  },
  set(v) {
    const all = loadSeats();
    all[v.room] = v;
    try { localStorage.setItem(SEATS, JSON.stringify(all)); localStorage.setItem('gd_room', v.room); } catch {}
  },
  current() {
    try { return localStorage.getItem('gd_room') || ((JSON.parse(localStorage.getItem('gd_seat') || 'null') || {}).room) || null; } catch { return null; }
  },
  keep(ids) { // forget seats of tables that no longer exist
    const all = loadSeats();
    let changed = false;
    for (const k of Object.keys(all)) if (!ids.includes(k)) { delete all[k]; changed = true; }
    if (changed) try { localStorage.setItem(SEATS, JSON.stringify(all)); } catch {}
  },
};
export const nameStore = {
  get() { try { return localStorage.getItem('gd_name') || ''; } catch { return ''; } },
  set(v) { try { localStorage.setItem('gd_name', v); } catch {} },
};

// A dialog on top of the page. `dismissible: false` makes it a real modal: clicking
// outside does not close it, only the close button or the ESC key do.
export function modal(content, { onClose, wide, dismissible = true } = {}) {
  const back = h('div', { class: 'modal-back' });
  const box = h('div', { class: 'modal' + (wide ? ' wide' : ''), role: 'dialog' });
  box.appendChild(content);
  back.appendChild(box);
  document.body.appendChild(back);
  // closing twice must not run onClose twice (the window would save or send twice)
  let closed = false;
  const close = () => {
    if (closed) return;
    closed = true;
    back.remove();
    onClose && onClose();
  };
  if (dismissible) back.addEventListener('click', (e) => { if (e.target === back && onClose) close(); });
  return { close, el: back };
}


// Model <select> grouped as 内置 / 模型库 / 训练, showing display names.
export function modelLabel(m) {
  return tr(m.label) || `${tr(m.source)}${T('：')}${m.id.split('/').slice(-1)[0]}`;
}
export function fillModelSelect(sel, models, value) {
  const groups = new Map();
  for (const m of models) {
    const g = m.group || m.source || '';
    if (!groups.has(g)) groups.set(g, []);
    groups.get(g).push(m);
  }
  for (const [g, list] of groups) {
    const og = h('optgroup', { label: tr(g) });
    for (const m of list) og.appendChild(h('option', { value: m.id, selected: m.id === value }, modelLabel(m)));
    sel.appendChild(og);
  }
  return sel;
}
