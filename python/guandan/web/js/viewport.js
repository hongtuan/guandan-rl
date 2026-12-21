// 设备档案：这块界面怎么知道自己长什么样（屏幕多大、横着还是竖着）。
//
// 以前「认设备」全靠 CSS 的 @media 断点 + 一条 matchMedia('(max-height: 520px)')：
//   · 断点各管各的（大屏和矮屏的规则会同时命中，后写的赢）；
//   · 牌的大小是每档一个固定值（54 / 40 / 36px），**不看这一手有几个牌**、
//     也不看那块地方实际有多宽 ⇒ 大屏上小得可怜，窄屏上冲出屏幕；
//   · 旋转屏幕时 JS 收不到通知（matchMedia 只读不监听）⇒ 版面是旧的。
//
// 现在统一到这一个模块：
//   · 视口的大小（clientWidth/Height → innerWidth/Height）；
//   · 横竖屏**按视口判**（screen.orientation 是「屏幕」的朝向：桌面上竖着的窗口、
//     平板分屏，都和视口对不上）；
//   · 形态：手机 / 平板 / 桌面（按短边分）；
//   · 算出来的尺寸写进 :root 的 CSS 变量 ⇒ **CSS 和 JS 读同一套数**；
//   · 版面**真的**变了才通知订阅者（浏览器地址栏收放不算）。
//
// ⚠️ 这个模块不能假设自己在浏览器里：单元测试用 node 跑前端（那儿没有
// visualViewport、没有 getComputedStyle），所以每处都留了兜底。

// 牌叠着放：后面那张盖住前面那张的 52% ⇒ 一手 n 张牌的宽度 = 牌宽 × (0.48n + 0.52)
export const FAN_OVERLAP = 0.48;
// 比这更小就不是一张牌了（看不清、也点不着）
export const PCW_MIN = 26;
// 「矮屏」的界线 —— 和 CSS 里的 max-height: 520px 是同一个数
const SHORT_H = 520;

const listeners = new Set();

const state = {
  w: 0, h: 0,              // 视口的大小
  orient: 'portrait',      // portrait | landscape
  form: 'desktop',         // phone | tablet | desktop
  short: false,            // 矮屏（横着的手机）：和 CSS 的 max-height: 520px 一个口径
  dpr: 1,
  grow: 1,                 // 大屏上牌放大的倍数
  pcw: 54, pch: 76,        // 打出去的牌（出牌区）
  mcw: 24, mch: 34,        // 座位上那家的小牌
  rectW: 180, rectH: 54,   // 桌面中央那个矩形
  rvPcw: 44, rvPch: 62,    // 复盘窗口（一个弹窗）里的出牌
};

// ---------------------------------------------------------------- 读视口
function readSize() {
  const win = typeof window !== 'undefined' ? window : {};
  const doc = (typeof document !== 'undefined' && document.documentElement) || null;
  // clientWidth/Height 是**版式视口**（这个界面是 position:fixed; inset:0，
  // 铺的就是它）；拿不到再退到 innerWidth/Height。
  const w = Math.round((doc && doc.clientWidth) || win.innerWidth || 800);
  const h = Math.round((doc && doc.clientHeight) || win.innerHeight || 600);
  return { w: Math.max(1, w), h: Math.max(1, h) };
}

// ---------------------------------------------------------------- 这块屏幕长什么样
function classify(w, h) {
  const short = h < SHORT_H;                        // 矮屏（横着的手机）
  const side = Math.min(w, h);
  const form = side < 520 ? 'phone' : side < 900 ? 'tablet' : 'desktop';
  const orient = w >= h ? 'landscape' : 'portrait';
  return { short, form, orient };
}

// ---------------------------------------------------------------- 牌该多大
//
// 原则：**手机不动，别的按屏幕放大**。
// 手机上桌面（出牌区围着中央那个矩形）比手牌更需要地方 ⇒ 手牌保持小；
// 大屏上什么都不缺 ⇒ 牌大一点看着才不寒碜（4K 屏不是隔着三英尺看的）。
function sizes(p, w, h) {
  const side = Math.min(w, h);
  const grow = p.form === 'phone' ? 1 : Math.min(1.3, Math.max(1, side / 900));
  let pcw = p.short ? 34 : p.form === 'phone' ? 40 : p.form === 'tablet' ? 50 : 54;
  let mcw = p.short ? 16 : p.form === 'phone' ? 18 : 24;
  if (!p.short) { pcw = Math.round(pcw * grow); mcw = Math.round(mcw * grow); }
  const pch = Math.round(pcw * 1.4);
  const mch = Math.round(mcw * 1.42);
  // 中央那个矩形：窄屏上小一点（东西两家的出牌区才有地方），
  // 大屏上大一点（出牌区围着它摆，它小了就都挤在屏幕正中间 ——
  // 用户要的是「给中心区域留出更多空间」）。
  const rectW = Math.round(Math.min(280, Math.max(96, w * 0.24)));
  const rectH = Math.round(Math.min(66, Math.max(46, h * 0.06)));
  // The review window (a dialog): its board is as wide as the dialog ⇒ narrow window,
  // small cards.
  const rvPcw = Math.round(Math.min(46, Math.max(28, w * 0.09)));
  const rvPch = Math.round(rvPcw * 1.4);
  return { pcw, pch, mcw, mch, rectW, rectH, rvPcw, rvPch, grow };
}

// ---------------------------------------------------------------- 把尺寸告诉 CSS
//
// 内联在 :root 上 ⇒ 比任何 @media 都管用（媒体查询只当 JS 还没跑时的兜底）。
function publish() {
  const el = (typeof document !== 'undefined' && document.documentElement) || null;
  if (!el || !el.style || typeof el.style.setProperty !== 'function') return;
  const s = el.style;
  s.setProperty('--vp-w', `${state.w}px`);
  s.setProperty('--vp-h', `${state.h}px`);
  s.setProperty('--vp-dpr', String(state.dpr));
  s.setProperty('--vp-orient', state.orient);
  s.setProperty('--vp-form', state.form);
  s.setProperty('--vp-short', state.short ? '1' : '0');
  s.setProperty('--pcw', `${state.pcw}px`);
  s.setProperty('--pch', `${state.pch}px`);
  s.setProperty('--mcw', `${state.mcw}px`);
  s.setProperty('--mch', `${state.mch}px`);
  s.setProperty('--rect-w', `${state.rectW}px`);
  s.setProperty('--rect-h', `${state.rectH}px`);
  s.setProperty('--vp-rv-pcw', `${state.rvPcw}px`);
  s.setProperty('--vp-rv-pch', `${state.rvPch}px`);
}

// 版面变了没有？—— 转屏、拖窗口算；几个像素的变化不算（滚动条、舍入）。
//
// ⚠️ 量的是**版式视口**（documentElement.clientWidth/Height）：这个界面是
// position:fixed; inset:0，铺的就是它 ⇒ 浏览器地址栏收放（只改「可视视口」）
// 与版面无关，不该惊动界面。
let last = null;
function changed(a, b) {
  if (!a) return true;
  return a.orient !== b.orient || a.form !== b.form || a.short !== b.short
    || Math.abs(a.w - b.w) > 6 || Math.abs(a.h - b.h) > 6;
}

// ---------------------------------------------------------------- 档案本体
export const vp = {
  get w() { return state.w; },
  get h() { return state.h; },
  get orient() { return state.orient; },
  get form() { return state.form; },
  get short() { return state.short; },
  get dpr() { return state.dpr; },
  get grow() { return state.grow; },
  get pcw() { return state.pcw; },
  get pch() { return state.pch; },
  get mcw() { return state.mcw; },
  get mch() { return state.mch; },
  get rectW() { return state.rectW; },
  get rectH() { return state.rectH; },
  get rvPcw() { return state.rvPcw; },
  get rvPch() { return state.rvPch; },
  // 订阅版面的变化（转屏、拖窗口）。返回一个「取消订阅」的函数。
  onChange(cb) {
    listeners.add(cb);
    return () => listeners.delete(cb);
  },
  // 重新量一次（模块加载时自动来一次）
  refresh() {
    const { w, h } = readSize();
    const p = classify(w, h);
    const sz = sizes(p, w, h);
    const dpr = (typeof window !== 'undefined' && window.devicePixelRatio) || 1;
    const before = last;
    Object.assign(state, { w, h, dpr, ...p, ...sz });
    publish();
    last = { w, h, orient: state.orient, form: state.form, short: state.short };
    if (changed(before, last)) {
      for (const cb of Array.from(listeners)) {
        try { cb(vp); } catch (e) { /* 一个订阅者坏了不该带倒别人 */ }
      }
    }
    return vp;
  },
};

// 模块加载时就量一次（页面还没画东西的时候，尺寸变量已经是对的）
vp.refresh();

// ---------------------------------------------------------------- 尺寸变了要重排
//
// 手机上浏览器地址栏收放会改「可视视口」—— 那不是版面变了（这个界面铺的是
// 版式视口），别去重排。
// 120ms 去抖 + 只在真的变了才通知 ⇒ 地址栏收放不打扰界面。
let timer = null;
function schedule() {
  if (timer) clearTimeout(timer);
  timer = setTimeout(() => { timer = null; vp.refresh(); }, 120);
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('resize', schedule);
  window.addEventListener('orientationchange', schedule);
  // 屏幕转了（比 resize 可靠）
  try {
    const so = window.screen && window.screen.orientation;
    if (so && typeof so.addEventListener === 'function') {
      so.addEventListener('change', schedule);
    }
  } catch (e) { /* 老浏览器没有这一套 */ }
  // 真实可用区变了（地址栏、输入法）
  try {
    const vv = window.visualViewport;
    if (vv && typeof vv.addEventListener === 'function') {
      vv.addEventListener('resize', schedule);
    }
  } catch (e) { /* 没有就算了 */ }
}

// ---------------------------------------------------------------- 一摞牌摆进一块地方
//
// 一手 n 张牌叠着放有多宽：pcw × (0.48n + 0.52)（第一张全露，后面每张露 48%）。
// 地方不够 ⇒ 把牌按比例缩小（缩小的是**这一摞**，不影响别的出牌区）；
// 缩到下限还是不够 ⇒ 限宽，让它换行（两摞摆着）。
//
//   el     —— 装牌的那个盒子（.zone .cards）
//   avail  —— 这块地方有多宽（像素）
//   pcw    —— 一张牌自然多宽（像素；缩小之前的那个）
//   opts   —— { min }（牌宽的下限）
//
// 缩小是把这个盒子的 --pcw / --pch 改小 ⇒ 牌和牌之间的叠法（--pcw 的一半）
// 跟着一起缩 ⇒ 整摞牌等比变小，不会散架。
export function fitFan(el, avail, pcw, opts = {}) {
  const min = opts.min || PCW_MIN;
  if (!el || !avail || avail <= 0 || !pcw) return null;
  const cards = el.children ? el.children.length : 0;
  if (!cards) return null;
  const style = el.style;
  const set = (k, v) => {
    if (!style) return;
    if (v === null) { if (typeof style.removeProperty === 'function') style.removeProperty(k); return; }
    if (typeof style.setProperty === 'function') style.setProperty(k, v);
  };
  const widthOf = (w) => w * (FAN_OVERLAP * cards + (1 - FAN_OVERLAP));
  if (widthOf(pcw) <= avail) {
    // 摆得下 ⇒ 不用动（也别把上一次缩小的尺寸留着）
    set('--pcw', null);
    set('--pch', null);
    set('--fan-max', null);
    return { pcw, rows: 1, wrapped: false };
  }
  // 缩到放得下
  let want = Math.max(min, Math.floor(avail / (FAN_OVERLAP * cards + (1 - FAN_OVERLAP))));
  if (want > pcw) want = pcw;
  // 到下限还是放不下 ⇒ 换行
  const wrapped = widthOf(min) > avail;
  set('--pcw', want < pcw ? `${want}px` : null);
  set('--pch', want < pcw ? `${Math.round(want * 1.4)}px` : null);
  // 换行时给的宽度要**减掉最后一张牌多出来的那半个**（每行的最后一张是全的，
  // 后面那张盖住它的那一半不算数）⇒ 不然每行都会探出去一点。
  const wrapW = Math.floor(avail - min * (1 - FAN_OVERLAP));
  set('--fan-max', wrapped ? `${Math.max(0, wrapW)}px` : null);
  const per = wrapped ? Math.max(2, Math.floor(wrapW / (min * FAN_OVERLAP)) + 1) : cards;
  return { pcw: want, rows: Math.ceil(cards / per), wrapped };
}
