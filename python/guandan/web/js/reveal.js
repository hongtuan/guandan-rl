// 明牌的隐藏入口：PC 热键 + 手机双指长按。
//
// 工具栏里的「明牌/盖牌」按钮默认是隐藏的（table.js 的 SHOW_REVEAL_BTN），
// 想切明牌就用下面这两条路之一：
//   · PC    —— Alt+R
//   · 手机  —— 双指长按牌桌桌面 0.8 秒
//
// 这两样单独成模块，是为了能脱离浏览器单独测（tests/test_web_reveal.py 用 node 驱动）。

// PC：Alt+R。
// 用 e.code 判定而不是 e.key：中文输入法、以及 macOS 上 Option+R 产生的 ®
// 都会改写 e.key，用 e.key 的话这个快捷键在那些环境下会失效。
export function isRevealHotkey(e, { modalOpen = false } = {}) {
  if (!e || e.code !== 'KeyR') return false;
  if (!e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return false;
  if (e.repeat) return false;               // 长按的自动重复不算
  if (modalOpen) return false;              // 弹窗打开时不抢按键
  const t = e.target;
  const tag = t && t.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return false;
  if (t && t.isContentEditable) return false;
  return true;
}

// 手机：双指长按 ms 毫秒触发一次。
//   · 只认触摸 —— 鼠标走热键
//   · targetOk 用来限定有效区域（table.js 只让牌桌桌面的空白处算数）
//   · 手指移动超过 slop 像素就算滑走了，取消
//   · 抬起到只剩一指就取消
// 返回一个清理函数（离开牌桌时调用）。
export function twoFingerHold(el, { ms = 800, slop = 24, targetOk, onFire } = {}) {
  const pointers = new Map();
  let timer = 0;
  let fired = false;
  const ok = targetOk || (() => true);

  const cancel = () => { clearTimeout(timer); timer = 0; pointers.clear(); fired = false; };
  const start = () => {
    clearTimeout(timer);
    fired = false;
    timer = setTimeout(() => { timer = 0; fired = true; onFire && onFire(); }, ms);
  };
  const down = (e) => {
    if (e.pointerType === 'mouse') return;
    if (!ok(e.target)) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 2) {
      start();
      if (e.preventDefault) e.preventDefault();   // 别让浏览器去做双指缩放
    }
  };
  const move = (e) => {
    const p = pointers.get(e.pointerId);
    if (!p) return;
    if (Math.abs(e.clientX - p.x) > slop || Math.abs(e.clientY - p.y) > slop) { cancel(); return; }
    p.x = e.clientX; p.y = e.clientY;
  };
  const up = (e) => {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) { clearTimeout(timer); timer = 0; }
    if (fired) { fired = false; pointers.clear(); }
  };

  el.addEventListener('pointerdown', down);
  el.addEventListener('pointermove', move);
  el.addEventListener('pointerup', up);
  el.addEventListener('pointercancel', up);
  return () => {
    cancel();
    el.removeEventListener('pointerdown', down);
    el.removeEventListener('pointermove', move);
    el.removeEventListener('pointerup', up);
    el.removeEventListener('pointercancel', up);
  };
}
