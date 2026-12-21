import { cardEl, columns, withIds, sortCards, playCards, cardName, RANKS, SUITS, rankOf, arrangeCandidates, arrangeHand, cardCounter, straightFlushes, suitSvg, PLAY_COLUMNS, playedKinds, handPower, powerSummary, shrinkGroups, frozenArrange } from './cards.js';
import { inferLayout, playsOfSeat, columnCards, splitRows, rowWidth, cardWidth, handAt } from './replay.js';
import { vp, fitFan } from './viewport.js';
import { tributeBox } from './tribute.js';
import { openSwap, askSwap } from './swap.js';
import { openReview } from './history.js';
import { sound } from './sound.js';
import { api, toast, h, seatStore, modal, wsAuth } from './util.js';
import { isRevealHotkey, twoFingerHold } from './reveal.js';
import { createCommentBox } from './comment.js';
import { whyLines, reasonText } from './why.js';
import { T, tr, isEn } from './i18n.js';

const PLACE = ['头游', '二游', '三游', '末游'];
const BOMB_WORD = { 8: '炸弹', 9: '同花顺', 10: '天王炸' };
const DIR = ['bottom', 'right', 'top', 'left'];

// The button next to an AI's avatar opens its decision log: a log (a page with lines on it),
// not a question mark — the mark of a puzzle, not of a record.
const AI_LOG_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" ' +
  'stroke-width="2.1" stroke-linecap="round"><rect x="4.5" y="3.5" width="15" height="17" rx="2.5"/>' +
  '<path d="M8.5 9h7M8.5 13h7M8.5 17h4"/></svg>';

// The eye next to a player's picture: 「他出过的牌」—— an eye, not a magnifier.
const EYE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M2.4 12S6 6.2 12 6.2 21.6 12 21.6 12 18 17.8 12 17.8 2.4 12 2.4 12z"/>' +
  '<circle cx="12" cy="12" r="2.7"/></svg>';

// The little arrow that folds a panel away (记牌器 / 出牌统计): it points down while the
// panel is open (click = fold it away) and to the right once it is folded (click = open it).
const FOLD_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" ' +
  'stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"><path d="M6 9.5l6 6 6-6"/></svg>';

// 还贡（进贡/还贡）不是出牌：它只是把一张牌换到别人手里（引擎的 kind 11）。
const KIND_RETURN = 11;

const pref = {
  get(k, d) { try { const v = localStorage.getItem('gd_' + k); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { try { localStorage.setItem('gd_' + k, JSON.stringify(v)); } catch {} },
};

// landscape phones: see renderActions (same breakpoint as the short-screen CSS).
// The device profile (web/js/viewport.js) knows it too — one number for both sides:
// "矮屏" = 高不到 520px（横着拿的手机）。
const compact = () => vp.short;

// 底部那手牌（南家的牌）**缩小一档**：少占纵向空间 ⇒ 桌面中央（出牌区围着中央
// 那个矩形摆）宽敞得多。0.7 = 小三成。
const HAND_SHRINK = 0.7;

// 明牌按钮：默认**隐藏**（工具栏里不再有「明牌/盖牌」）。
// 改成 true 就把按钮放回去 —— 热键和手势这两条隐藏入口始终可用，
// 三条路走的都是同一个 toggleReveal()。
const SHOW_REVEAL_BTN = false;

export function mountTable(app, roomId, watch) {
  // watch: open the table as a spectator even if this device has a seat there
  const mine = seatStore.get(roomId);
  const seat = (!watch && mine && mine.token) ? mine : { room: roomId, seat: -1, token: null };
  if (seat.token) seatStore.set(seat); // remember it as this device's current table
  // 上一次留下的「出过的牌」小窗口（换桌了）别留在屏幕上
  if (document.querySelectorAll) {
    for (const old of document.querySelectorAll('.play-pop')) old.remove();
  }
  const S = {
    s: null, prev: null, ws: null, closed: false, retry: 0,
    sel: new Set(), desc: true, reveal: false, hints: null, hintsSeq: -1,
    arrange: pref.get('arrange', false), counter: pref.get('counter', false), stats: pref.get('stats', false), custom: [], sfPick: {},
    // 两个面板**收起来**了没有（小屏幕上一个记牌器、一个出牌统计占的地方不小）
    counterFold: pref.get('counterFold', false), statsFold: pref.get('statsFold', false),
    planId: pref.get('arrangePlan', ''),
    arranged: null,   // the frozen arrangement: {key, groups} — see arrangedGroups()
    passQueue: [],    // the seats whose 过 bubble is waiting for its turn
    passDone: {},     // the seats whose 过 bubble is already out (this trick)
    passAt: 0,        // when the next 过 bubble may show
    passTimer: null,  // the timer that lets the next bubble out
    passMark: {},     // the seats whose 过 bubble is on the table right now (by seat number)
    passLast: -1,     // the seat whose 过 bubble is on the table (the one who passed last)
    zoneOrder: '',    // the order the plays were drawn in (the zones are stacked in it)
    tapeSteps: null,  // the moves of the recording (the progress bar needs them)
    tapeAsked: false, // ... asked for them yet?
    tapeSig: '',      // the signature of the recording (the hands it was dealt) — a new
                      // recording means new steps and a new layout
    tapeDoneShown: false,   // the 「回放完成」 screen was shown (once per recording)
    tapeLayout: {},   // the layout of every seat, read off the play history (see replay.js)
    tapeWin: null,    // the progress window (while it is open the playback stays put)
    aiLogWin: null,   // the window with the AI's decisions (same: the playback stays put)
    handVis: {},      // 座位 → 这家的手牌摆不摆出来（回放时复选框管的：没选过就是默认值）
    playPop: null,    // 「他出过的牌」的小窗口 {seat, el, r}（r = 这个座位在桌上的第几个）
    held: null, heldTimer: null, offset: 0, lastTick: -1, raf: 0, busy: false,
    reviewKey: null, resultShown: null, modal: null, layout: null, lastTurnKey: null,
    reviewModal: null,   // the 复盘 window of the round that just ended
    commentBox: null,   // the comment the player writes on the round that just ended
    canManage: false,   // the host / the device that opened this table
    canClose: false,    // ... and the system administrator on top of that
    swap: null,         // the 换牌重玩 panel (the one who allocates the hands)
    swapAsk: null,      // the dialog that asks the other players to agree
  };

  // ------------------------------------------------------------ skeleton
  const backBtn = h('button', { class: 'btn small icon', title: T('离开牌桌'), 'aria-label': T('离开牌桌'), onclick: leave }, T('离开'));
  const soundLabel = () => (sound.enabled ? '♪' : '♪̸');
  const soundBtn = h('button', { class: 'btn small icon' + (sound.enabled ? '' : ' muted'), title: T('音效开关'), 'aria-label': T('音效开关'), onclick: () => { sound.toggle(); soundBtn.textContent = soundLabel(); soundBtn.classList.toggle('muted', !sound.enabled); } }, soundLabel());
  const lvBox = h('div', { class: 'lvbox' });
  const meta = h('div', { class: 'meta' });
  const helpBtn = h('button', { class: 'btn small icon', title: T('规则与操作'), 'aria-label': T('规则与操作'), onclick: showHelp }, '?');
  const pauseBtn = h('button', { class: 'btn small icon', title: T('暂停'), 'aria-label': T('暂停牌桌'), onclick: () => send({ action: 'pause' }) }, '⏸');
  // 录像回放专用的暂停键（和「暂停牌桌」不是一回事：它只停回放，计时也一起冻住）
  const tapeBtn = h('button', { class: 'btn small icon', title: T('暂停回放'), 'aria-label': T('暂停回放'), onclick: () => toggleTape() }, '⏸');
  // 关闭整张牌桌：房主 / 开桌的人 / 系统管理员都能按。
  // 「玩家都离开了」的牌桌**不会自己消失**（人家回来还要接着打）——
  // 系统管理员在这儿兜底把它收掉。
  // （默认藏着：能不能关是服务端说了算，权限没读到之前不给人看）
  const closeBtn = h('button', { class: 'btn small icon', style: { display: 'none' }, title: T('关闭牌桌'), 'aria-label': T('关闭牌桌'), onclick: closeTable }, '✕');
  // the host deals again at the same level
  const redealBtn = h('button', { class: 'btn small icon', title: T('重新发牌'), 'aria-label': T('重新发牌'), onclick: redealTable }, '🎲');
  // the host plays the running round again, to see whether the AI thinks the same way
  // (点它先开**换牌分配**的面板：分好手牌才重打)
  const replayBtn = h('button', { class: 'btn small icon', title: T('重玩这局'), 'aria-label': T('重玩这局'), onclick: () => openReplay(false) }, '🔄');
  // full screen hides the phone browser's address bar (more room for the table)
  // the Android app is fullscreen already (its WebView has no fullscreen API)
  const canFull = !/GuandanApp/.test(navigator.userAgent) && !!(document.documentElement.requestFullscreen || document.documentElement.webkitRequestFullscreen);
  const fullBtn = canFull ? h('button', { class: 'btn small icon', title: T('全屏'), 'aria-label': T('全屏'), onclick: toggleFull }, '⛶') : null;
  function toggleFull() {
    const d = document;
    if (d.fullscreenElement || d.webkitFullscreenElement) {
      (d.exitFullscreen || d.webkitExitFullscreen).call(d);
      return;
    }
    const el = d.documentElement;
    const req = el.requestFullscreen || el.webkitRequestFullscreen;
    Promise.resolve(req.call(el, { navigationUI: 'hide' })).then(() => {
      try { screen.orientation && screen.orientation.lock && screen.orientation.lock('landscape').catch(() => {}); } catch {}
    }).catch(() => {});
  }
  // 记牌器（回放时一直开着）：面板顶上有一个小箭头 —— 收起来 / 展开。
  // 收起来的时候面板只剩下那个小按钮（不占地方了）。
  const counterEl = h('div', { class: 'counter', title: T('记牌器：其他三家手里还剩的牌（不含已出的牌和你的手牌）') });
  const counterBody = h('div', { class: 'counter-body' });
  const counterToggle = h('button', {
    class: 'panel-toggle counter-toggle', title: T('折叠记牌器'), 'aria-label': T('折叠记牌器'),
    'aria-expanded': 'true', onclick: () => toggleCounterFold(), html: FOLD_ICON,
  });
  const counterHead = h('div', { class: 'counter-head' },
    counterToggle, h('span', { class: 'counter-title' }, T('记牌器')));
  counterEl.append(counterHead, counterBody);
  // The playback notice stands in the top bar, **after the level plaque** (in the middle of
  // the top bar): on the left it was covered by the card counter's panel, and in the middle
  // of the table it covered the plays.
  const tapeTag = h('span', { class: 'tape-tag', role: 'status', style: { display: 'none' } },
    h('span', { class: 'full' }, T('对战回放')), h('span', { class: 'short' }, T('回放')));
  const topbar = h('div', { class: 'topbar' }, backBtn, h('div', { class: 'grow' }, lvBox, tapeTag), meta, redealBtn, replayBtn, pauseBtn, tapeBtn, closeBtn, fullBtn, helpBtn, soundBtn, counterEl);
  const board = h('div', { class: 'board' });
  const seatEls = DIR.map((d) => h('div', { class: `seat ${d}` }));
  const zoneEls = DIR.map((d) => h('div', { class: `zone ${d}` }));
  // The picture of a player and the 「过」 that hangs next to it. The wrapper is built once
  // (the picture inside it is new every time — the seat is drawn again on every state),
  // the pill is put in and taken out again: it belongs to the player who passed.
  const avWraps = DIR.map(() => h('div', { class: 'av-wrap' }));
  // 每个座位的头像（每次重画座位都会换一个新的 ⇒ 「出过的牌」的小窗口
  // 摆位置的时候现取）
  const avatars = DIR.map(() => null);
  const passMarks = DIR.map(() => {
    const bubble = h('div', { class: 'pass-bubble' }, T('过'));
    return { mark: h('div', { class: 'pass-mark' }, bubble), bubble };
  });
  const centerMsg = h('div', { class: 'center-msg' });
  // 桌面中央那个矩形（提示、计时放在里面），四家的出牌区围着它摆
  const centerBox = h('div', { class: 'center-box' });
  // the player's own chip (the avatar and the name) moves in here while it is their turn, so
  // that it stands right in front of the action buttons
  const meSlot = h('div', { class: 'me-slot' });
  const actionbar = h('div', { class: 'actionbar' }, meSlot);
  const toolsEl = h('div', { class: 'hand-bar' });
  // landscape phones: the open hands (明牌) of west / north / east get a band of their own under
  // the players and their plays, instead of piling up under each seat
  const openSlots = [h('div', { class: 'oh-w' }), h('div', { class: 'oh-n' }), h('div', { class: 'oh-e' })];
  const openEl = h('div', { class: 'open-hands' }, ...openSlots);
  board.append(...zoneEls, ...seatEls, openEl, centerMsg, centerBox, actionbar);
  const hand = h('div', { class: 'hand' });
  // 录像回放时底部这手牌**另起一个盒子**：和其它三家一样摊成两行，
  // 不是玩牌界面那套（竖着叠的牌列、拖拽选牌、换理法）
  const handReplay = h('div', { class: 'mini-hand rows replay-hand' });
  const handWrap = h('div', { class: 'hand-wrap' }, hand, handReplay);
  const side = h('div', { class: 'side-panel' });
  const root = h('div', { class: 'gt' }, topbar, board, handWrap, toolsEl, side);
  app.replaceChildren(root);

  // ------------------------------------------------------------ socket
  function connect() {
    if (S.closed) return;
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    const qs = [wsAuth()];
    if (roomId) qs.push('room=' + encodeURIComponent(roomId));
    if (seat.token) qs.push('token=' + encodeURIComponent(seat.token));
    const q = '?' + qs.join('&');
    const ws = new WebSocket(`${proto}://${location.host}/ws${q}`);
    S.ws = ws;
    ws.onopen = () => { S.retry = 0; };
    ws.onmessage = (e) => {
      let m;
      try { m = JSON.parse(e.data); } catch { return; }
      onMessage(m);
    };
    ws.onclose = () => {
      if (S.closed || S.away) return;
      S.retry++;
      if (S.retry === 2) toast(T('连接中断，正在重连…'), 'err');
      setTimeout(connect, Math.min(4000, 500 * S.retry));
    };
  }
  function send(obj) {
    if (S.ws && S.ws.readyState === 1) S.ws.send(JSON.stringify(obj));
    else toast(T('未连接到主机'), 'err');
  }

  // 点「出过的牌」小窗口的外面 ⇒ 关掉它。
  // 点眼睛按钮不算（那个按钮自己管开关：再点一下就收起来）。
  document.addEventListener('click', (e) => {
    const pop = S.playPop;
    if (!pop) return;
    const t = e.target;
    if (!t) return;
    if (typeof pop.el.contains === 'function' && pop.el.contains(t)) return;
    if (typeof t.closest === 'function' && t.closest('.plays-btn')) return;
    closePlays();
  }, true);

  function onMessage(m) {
    if (m.type === 'state') return onState(m);
    if (m.type === 'error') {
      S.busy = false;
      renderActions();
      toast(tr(m.message), 'err');
      if (m.fatal) {
        S.closed = true;
        setTimeout(() => { location.hash = '#/'; }, 1500);
      }
      return;
    }
    if (m.type === 'closed') { // the table was ended (by a player or the host)
      S.closed = true;
      if (S.modal) S.modal.close();
      toast(m.message ? tr(m.message) : T('牌桌已关闭'));
      setTimeout(() => { location.hash = '#/'; }, S.ending ? 200 : 1500);
      return;
    }
    if (m.type === 'choose') { S.busy = false; return chooseDialog(m.options); }
    if (m.type === 'hints') { S.hints = m.hints; S.hintsSeq = m.seq; return renderSide(); }
    if (m.type === 'tape_info') {
      // 录像的每一手（进度条上标出来：谁出的、出了什么）
      S.tapeSteps = m.steps || [];
      // 出牌历史到了 ⇒ 逆推出来的理法才算得出来 ⇒ 把各家的手牌重画一遍
      renderSeats();
      renderHand();
      return;
    }
    // somebody at the table is slow: the other players get a nudge
    if (m.type === 'timeout_warn') {
      if (you() >= 0 && m.player !== you()) {
        toast(T('{name} 只剩 {n} 秒', { name: nameOf(m.player), n: m.remain }), 'err');
        sound.tick();
      }
      return;
    }
    if (m.type === 'timeout') {
      toast(T('{name} 超时，系统代过牌（未使用 AI 决策）', { name: nameOf(m.player) }), 'err');
      return;
    }
    if (m.type === 'redeal') {
      toast(T('重新发牌中…'), '');
      return;
    }
    if (m.type === 'replay') {
      toast(T('重玩这局中…'), '');
      return;
    }
    // 换牌重玩：**重玩之前**的手牌分配面板（分配的人）、别人的同意、取消、开始
    if (m.type === 'swap_open') {
      if (S.swap) S.swap.cancel();
      S.swap = openSwap({
        hands: m.hands, level: m.level, need: m.need || [],
        onConfirm: (perm) => {
          if (!perm) {                             // the panel was closed
            send({ action: 'swap_cancel' });       // let somebody else allocate
            return;
          }
          send({ action: 'swap_replay', perm, ended: !!m.ended });
        },
      });
      return;
    }
    if (m.type === 'swap_state') {
      if (S.swap) S.swap.state(m);
      return;
    }
    if (m.type === 'swap_ask') {
      if (S.swapAsk) S.swapAsk.close();
      S.swapAsk = askSwap(m, send);
      return;
    }
    if (m.type === 'swap_cancel') {
      if (S.swap) { S.swap.cancel(); S.swap = null; }
      if (S.swapAsk) { S.swapAsk.close(); S.swapAsk = null; }
      toast(m.reason ? tr(m.reason) : T('换牌重玩取消了'), '');
      return;
    }
    if (m.type === 'swap_replay') {
      toast(T('换牌重玩中…'), '');
      return;
    }
    if (m.type === 'ai_log') {
      // 回放时看决策记录：回放保持暂停（窗口里的「当前第几手」不能转眼就过时）
      if (S.s && S.s.tape) send({ action: 'tape_pause', on: true });
      showAiLog(m.seat, m.log, m.name, m.shown);
      return;
    }
    if (m.type === 'ai_timeout') {
      toast(T('AI 思考超时，已按快速策略出牌'), 'err');
      return;
    }
  }

  // ------------------------------------------------------------ helpers
  const you = () => (S.s ? S.s.you : -1);
  const base = () => (you() >= 0 ? you() : 0);
  const relOf = (p) => (p - base() + 4) % 4;
  const ourTeam = () => base() % 2;
  const nameOf = (p) => (S.s && S.s.seats[p] ? (S.s.seats[p].name ? tr(S.s.seats[p].name) : T('玩家{n}', { n: p + 1 })) : '');
  const isPaused = () => !!(S.s && (S.s.paused || S.s.pause_by));
  const myTurn = () => S.s && you() >= 0 && !isPaused() && S.s.current === you() && S.s.status === 'playing' && (S.s.phase === 0 || S.s.phase === 1);
  const myHand = () => (S.s ? (you() >= 0 ? S.s.hand || [] : S.s.hands['0'] || []) : []);
  // After going out in a real game the server shows you your partner's hand. It is drawn where
  // your own hand was, in the same layout (read-only), instead of as a strip of small cards.
  // Returns the partner's seat, or -1.
  const mateSeat = () => {
    const s = S.s;
    if (!s || you() < 0 || s.mode === 'teach' || s.status !== 'playing' || s.phase >= 2 || (s.hand || []).length) return -1;
    const p = (you() + 2) % 4;
    const hd = s.hands && s.hands[String(p)];
    return hd && hd.length ? p : -1;
  };
  const shownHand = () => (mateSeat() >= 0 ? S.s.hands[String(mateSeat())] : myHand());

  // ------------------------------------------------------------ state
  function onState(s) {
    const prev = S.s;
    S.offset = s.server_time - Date.now();
    const ev = s.event || {};
    // a state can be sent again without anything happening (a player joins, pauses, gets ready):
    // animate and announce only events that were not shown yet
    const isNew = !prev || (s.seq !== prev.seq && (ev.id == null || !prev.event || prev.event.id !== ev.id));
    let flyFrom = null;
    if (isNew && prev && ev.type === 'play' && ev.player === you()) flyFrom = captureHandRects(ev.cards);
    // 换牌重玩（ev.swap）：手牌整个换了 ⇒ 当新的一局处理（选中的牌、理的牌都作废）
    const newRound = !prev || prev.round_no !== s.round_no || prev.match_no !== s.match_no || (prev.phase >= 2 && s.phase < 2) || (isNew && (ev.redeal || ev.swap));
    S.prev = prev;
    S.s = s;
    // 回放：向服务端要一份录像的每一手（进度条上标出来：谁出的、出了什么）
    // 换了一段录像（开局那四手变了）⇒ 缓存作废，重新要一份
    const tapeSig = s.tape && s.tape_hands
      ? s.tape_hands.map((x) => (x || []).join(',')).join('|') : '';
    if (tapeSig !== S.tapeSig) {
      S.tapeSig = tapeSig;
      S.tapeSteps = null;
      S.tapeLayout = {};
      S.tapeAsked = false;
      S.tapeDoneShown = false;   // a new recording ⇒ the 「回放完成」 screen can show again
    }
    if (s.tape && !S.tapeAsked) {
      S.tapeAsked = true;
      send({ action: 'tape_info' });
    }
    if (!s.tape) {
      S.tapeAsked = false;
      S.tapeSteps = null;
      S.tapeLayout = {};
      // 回放放完了 ⇒ 进度条没有用了，关掉
      if (S.tapeWin) { S.tapeWin.close(); S.tapeWin = null; }
      closePlays();   // 「出过的牌」的小窗口也是回放的东西
    }
    if (newRound) {
      S.sel.clear();
      S.custom = [];
      S.arranged = null;   // a new round: the arrangement is worked out again
      S.hints = null;
      S.held = null;
      if (S.modal) { S.modal.close(); S.modal = null; }
      if (S.reviewModal) { S.reviewModal.close(); S.reviewModal = null; }
      if (S.swap) { S.swap.cancel(); S.swap = null; }        // 换牌重玩的面板
      if (S.swapAsk) { S.swapAsk.close(); S.swapAsk = null; }  // 问别人同不同意的那一框
      S.resultShown = null;
      S.passQueue = [];           // a new round: the bubbles of the old one are gone
      S.passDone = {};
      S.passMark = {};
      S.passLast = -1;
      clearTimeout(S.passTimer);
      S.passTimer = null;
      S.passAt = 0;
    }
    if (isNew && prev && ev.type === 'play') S.sel.clear();
    if (S.hints && (s.current !== you() || s.seq !== S.hintsSeq)) S.hints = null;
    // The passes of a trick are shown one after another (see releasePass): the AIs often
    // pass at the same time — they answer a big play at once — and the bubbles popping up
    // together reads badly.
    // The *event* says what happened. The trick on the server cannot be used for this:
    // it is emptied when the trick is over (the last pass is not even in it any more) and
    // a seat's entry is overwritten when he plays again — so two states cannot be compared.
    if (isNew) {
      const before = (prev && prev.trick) || {};
      if (ev.type === 'pass' && ev.player != null) queuePass(ev.player);
      if (ev.type === 'play') {
        // a play: the passes that follow wait for the cards to land
        S.passAt = Math.max(S.passAt, Date.now() + PASS_AFTER_PLAY);
        if (!Object.keys(before).length) {
          // a new trick (the table was empty): the bubbles of the old one are gone
          S.passDone = {};
          S.passQueue = [];
          S.passLast = -1;
        }
      }
    }
    // a pass that is on the table but has no bubble yet (several moves in one state)
    for (const k of Object.keys(s.trick || {})) {
      const t = s.trick[k];
      if (t && t.pass_) queuePass(+k);
    }
    if (S.passQueue.length && !S.passTimer) S.passTimer = setTimeout(releasePass, 0);
    // keep the finished trick visible for a moment
    if (isNew && ev.trick_end && prev) {
      const keep = { ...(prev.trick || {}) };
      // the trick ends with the last pass (everybody else passed) or with a play (the
      // player went out) — the server empties the trick, so the last move is put back
      if (ev.type === 'pass') keep[String(ev.player)] = { pass_: true };
      else if (ev.cards) keep[String(ev.player)] = { cards: ev.cards, kind: ev.kind, key: ev.key, desc: ev.desc };
      S.held = keep;
      clearTimeout(S.heldTimer);
      // the bubbles that are still queued need the trick to stay on the table
      const wait = Math.max(0, S.passAt - Date.now()) + S.passQueue.length * PASS_GAP + 500;
      S.heldTimer = setTimeout(() => { S.held = null; renderSeats(); renderZones(); }, Math.max(1100, wait));
      if (ev.jiefeng) toast(T('接风：{name} 获得出牌权', { name: nameOf(ev.leader) }));
    } else if (isNew && ev.type === 'play') {
      S.held = null;
    }
    S.busy = false;
    render();
    if (isNew && prev) animateEvent(ev, prev, flyFrom);
    if (isNew && !prev && s.status === 'playing' && ev.type === 'deal') animateDeal();
    const turnKey = `${s.seq}`;
    if (myTurn() && prev && !(prev.current === you() && prev.phase === s.phase && prev.status === s.status) && S.lastTurnKey !== turnKey) {
      S.lastTurnKey = turnKey;
      sound.turn();
    }
    if (s.review && s.review.seat === you()) {
      const k = JSON.stringify(s.review);
      if (k !== S.reviewKey) { S.reviewKey = k; showReview(s.review); }
    }
    if (s.phase >= 2 && s.result) {
      const key = `${s.match_no}-${s.round_no}-${s.phase}`;
      if (S.resultShown !== key) {
        S.resultShown = key;
        if (S.commentBox) S.commentBox.text = '';   // every round gets its own comment
        setTimeout(() => { if (S.s && S.s.phase >= 2) showResult(); }, isNew && prev ? 1300 : 100);
      } else if (S.modal && S.modal.update) S.modal.update();
    } else if (s.tape && s.tape_done) {
      // 录像放完了，但这一局没有结果（录像是断的）⇒ 也给一屏「回放完成」
      showTapeDone();
    }
  }

  // ------------------------------------------------------------ render
  function render() {
    const s = S.s;
    if (!s) return;
    // 「关闭牌桌」：房主 / 开桌的人 / 系统管理员（谁有权关，服务端说了算）
    closeBtn.style.display = S.canClose ? '' : 'none';
    renderTop();
    centerMsg.classList.toggle('waiting', s.status === 'waiting');
    if (s.status === 'waiting') return renderWaiting();
    renderSeats();
    if (S.playPop) placePop();   // 座位重画了 ⇒ 小窗口跟着挪（图标动过了）
    placeZones();     // 横屏：出牌区挨着自己那个头像（先挪位置，再按新位置缩牌）
    renderZones();    // （它最后会调 fitZones()：按出牌区实际占的地方缩牌）
    renderCenter();
    renderPause();
    renderActions();
    renderHand();
    renderCounter();
    renderSide();
    // 回放进度窗口开着的时候，窗口里的进度跟着回放走
    if (S.tapeWin && S.tapeWin.sync) S.tapeWin.sync();
  }

  function renderCounter() {
    const s = S.s;
    // 回放：记牌器**一直开着**（回放就是来看牌的），每一手都在更新
    const tape = !!(s && s.tape);
    const on = (S.counter || tape) && s && s.status === 'playing' && (you() >= 0 || tape) && s.played;
    counterEl.classList.toggle('on', !!on);
    topbar.classList.toggle('counter-on', !!on);
    if (!on) { counterBody.replaceChildren(); return; }
    // 收起来了 ⇒ 面板上只剩那个小箭头（表不画了，也不占地方了）
    const folded = !!S.counterFold;
    counterEl.classList.toggle('folded', folded);
    counterToggle.classList.toggle('folded', folded);
    counterToggle.setAttribute('aria-expanded', folded ? 'false' : 'true');
    counterToggle.setAttribute('title', folded ? T('展开记牌器') : T('折叠记牌器'));
    counterToggle.setAttribute('aria-label', folded ? T('展开记牌器') : T('折叠记牌器'));
    if (folded) { counterBody.replaceChildren(); return; }
    // a table: the ranks in the header, the cards that are left below them
    const rows = cardCounter(myHand(), s.played, s.level);
    const cls = (c) => 'cc' + (c.level ? ' lv' : '') + (c.wild ? ' wild' : '')
      + (c.joker ? ' jk' : '') + (c.big ? ' big' : '');
    const title = (c) => c.wild ? T('逢人配（红桃级牌）')
      : c.joker ? (c.big ? T('大王') : T('小王'))
        : c.level ? T('{r} 级牌', { r: RANKS[s.level] }) : c.label;
    const head = h('tr', {},
      h('th', { class: 'corner' }, T('牌点')),
      ...rows.map((c) => h('th', { class: cls(c), title: title(c) }, c.label)));
    const body = h('tr', {},
      h('th', { class: 'corner' }, T('剩余')),
      ...rows.map((c) => h('td', { class: cls(c) + (c.left === 0 ? ' zero' : ''), title: title(c) }, String(c.left))));
    counterBody.replaceChildren(h('table', {}, h('thead', {}, head), h('tbody', {}, body)));
  }

  // 记牌器：收起来 / 展开（小屏幕上那两个面板占的地方不小）
  function toggleCounterFold() {
    S.counterFold = !S.counterFold;
    pref.set('counterFold', S.counterFold);
    renderCounter();
  }

  function renderTop() {
    const s = S.s;
    const ot = ourTeam();
    const lv = (t) => RANKS[s.team_level[t]];
    const prevLevel = S.prev ? S.prev.level : s.level;
    const plaque = h('div', { class: 'plaque' + (prevLevel !== s.level ? ' pulse' : '') },
      h('div', { class: 'big' }, T('打 '), h('span', { class: 'n' }, RANKS[s.level])),
      h('div', { class: 'sub' }, T('红桃{r} 逢人配', { r: RANKS[s.level] })));
    const multBadge = s.scoring && s.scoring !== 'none'
      ? h('div', { class: 'mult' + (S.prev && S.prev.multiplier !== s.multiplier && s.multiplier > 1 ? ' pulse' : ''), title: T('本局倍数') }, h('span', {}, T('倍数')), h('b', {}, `×${s.multiplier}`))
      : null;
    if (s.length === 'quick') {
      lvBox.replaceChildren(...[plaque, multBadge].filter(Boolean));
    } else {
      lvBox.replaceChildren(
        h('div', { class: 'teamlv ours' + (s.banker === ot ? ' banker' : '') }, h('span', {}, T('我方')), h('b', {}, lv(ot))),
        plaque,
        h('div', { class: 'teamlv' + (s.banker === 1 - ot ? ' banker' : '') }, h('span', {}, T('对方')), h('b', {}, lv(1 - ot))),
        ...(multBadge ? [multBadge] : []));
    }
    const quick = s.length === 'quick';
    const modeName = s.mode === 'teach' ? (quick ? T('教学快速') : T('教学竞技')) : (quick ? T('实战快速') : T('实战竞技'));
    const scored = s.scoring && s.scoring !== 'none';
    const line2 = quick
      ? T('积分 {a} : {b}', { a: s.points[ot], b: s.points[1 - ot] })
      : T('第 {n} 场  胜场 {a} : {b}', { n: s.match_no, a: s.score[ot], b: s.score[1 - ot] }) + (scored ? T('  总分 {a} : {b}', { a: s.totals[ot], b: s.totals[1 - ot] }) : '');
    meta.replaceChildren(h('div', {}, h('b', {}, modeName), T('  第 {n} 局', { n: s.round_no })), h('div', {}, line2 + (s.think === 'deep' ? T('  AI 推演搜索') : '') + '  ' + limitText(s)));
    // only the host may deal again or play the round once more
    // 受限的游客（没微信登录）：重新发牌和重玩这局不给用 —— 按钮直接不出现
    // 录像回放时也不给：这一局不是自己打的，发牌/重玩对它没有意义
    tapeTag.style.display = s.tape ? '' : 'none';
    // 回放时顶栏挤 ⇒ 窄屏上那行「实战快速 第几局」让位给回放提示（级牌信息不动）
    topbar.classList.toggle('tape-on', !!s.tape);
    const may = s.status === 'playing' && S.canManage && !s.limited && !s.tape;
    redealBtn.style.display = may ? '' : 'none';
    // 重玩（先分配手牌）：桌上的**任意**真人玩家都能发起，不只房主 ——
    // 原样重玩还是房主的特权（服务端说了算），换了手牌则要别的玩家点头。
    replayBtn.style.display = canReplay() ? '' : 'none';
    // 录像回放：顶栏的 ⏸ 变成「暂停回放」（两个暂停键别挤在一起）
    tapeBtn.style.display = s.tape ? '' : 'none';
    tapeBtn.textContent = s.tape_paused ? '▶' : '⏸';
    tapeBtn.title = s.tape_paused ? T('继续回放') : T('暂停回放');
    tapeBtn.setAttribute('aria-label', tapeBtn.title);
    pauseBtn.style.display = s.tape ? 'none' : '';
  }

  // How long a human player may think: "不限时" or the number of seconds.
  const limitText = (s) => (s && s.timeout > 0 ? T('出牌 {n} 秒', { n: s.timeout }) : T('不限时'));

  function renderWaiting() {
    const s = S.s;
    pauseBtn.style.display = 'none';
    seatEls.forEach((e) => e.replaceChildren());
    zoneEls.forEach((e) => e.replaceChildren());
    S.passMark = {};             // the bubbles of the old round are gone with the seats
    actionbar.replaceChildren();
    toolsEl.replaceChildren();
    centerBox.replaceChildren();
    // 等待中：中央那个矩形让位给「等待玩家加入」的面板
    board.classList.add('msg-on');
    hand.replaceChildren();
    hand.style.height = '0px';
    const list = h('div', { class: 'seat-list' });
    s.seats.forEach((st, i) => {
      list.appendChild(h('div', { class: 'seat-row' },
        h('span', { class: 'pos' }, T(['南', '东', '北', '西'][i])),
        h('span', { class: 'nm' }, st.kind === 'ai' ? tr(st.name) : (st.connected ? tr(st.name) : T('等待加入…'))),
        h('span', { class: 'dot' + (st.connected ? ' on' : '') })));
    });
    const box = h('div', { class: 'panel wait-panel', style: { pointerEvents: 'auto', textAlign: 'left' } },
      h('h2', {}, T('等待玩家加入')),
      h('div', { class: 'wait-grid' },
        h('div', {}, h('p', { class: 'muted', style: { marginTop: 0 } }, T('让朋友连接同一个 WiFi，用手机或电脑浏览器打开：')),
          h('div', { class: 'url-big', id: 'lanurl' }, '…'), list),
        h('div', { class: 'qr', id: 'qrbox' })),
      h('div', { style: { marginTop: '14px', display: 'flex', gap: '10px', flexWrap: 'wrap' } },
        S.canManage ? h('button', { class: 'btn small', onclick: () => api.post('/api/room/fill_ai', { room: s.room }).catch((e) => toast(tr(e.message), 'err')) }, T('空位由 AI 补上，直接开始')) : null,
        h('button', { class: 'btn small', onclick: () => { location.hash = '#/'; } }, T('返回首页'))));
    centerMsg.replaceChildren(box);
    centerMsg.style.pointerEvents = 'auto';
    api.get('/api/info').then((info) => {
      const url = (info.lan_urls && info.lan_urls[0]) || location.origin + '/';
      const u = url + '#/join/' + s.room;
      const el = document.getElementById('lanurl');
      if (el) el.textContent = u;
      const q = document.getElementById('qrbox');
      if (q) q.replaceChildren(h('img', { src: '/api/qr?text=' + encodeURIComponent(u), alt: T('扫码加入') }));
    }).catch(() => {});
  }

  function ringSvg() {
    const r = 30;
    const c = 2 * Math.PI * r;
    const wrap = document.createElement('div');
    wrap.innerHTML = `<svg class="ring" viewBox="0 0 66 66" aria-hidden="true"><circle class="bg" cx="33" cy="33" r="${r}"/><circle class="fg" cx="33" cy="33" r="${r}" stroke-dasharray="${c}" stroke-dashoffset="0"/></svg>`;
    return wrap.firstChild;
  }

  // The cards a player has left, in the columns of their layout.
  //
  // 录像回放里，这些列是**从出牌历史逆推**出来的（replay.js::inferLayout）：
  // 每一手出牌就是「这几张捏在一起、当一个整体打出去」⇒ 那就是当时的一列。
  // 逆推出来的理法**只算一次**，回放往前走的时候列只减牌、不挪位 ⇒
  // 剩下的牌和出牌历史对得上，也看得出这个人当时是怎么打算的。
  //
  // 没有录像（正常打的一局）：按玩牌界面那一套 —— 八种理法里牌力最强的那种。
  function handColumnsOf(seat, cards, level) {
    const layout = tapeLayout(seat, level);
    if (layout) {
      // 磁带放到第几手了：打出去的那几手对应的列就空了（列不挪位）
      return handAt(layout, cards, (S.s && S.s.tape_pos) || 0);
    }
    // 出牌历史还没到（tape_info 是异步的）⇒ 先按**开局那手**摆（打出去的牌从
    // 原来那一列里去掉），等历史到了再换成逆推出来的理法。
    const init = (S.s && S.s.tape_hands && S.s.tape_hands[seat]) || null;
    if (init && init.length) {
      const sh = shrinkGroups(startLayout(seat, init, level), cards, level);
      return { groups: sh.groups, miss: sh.miss };
    }
    const cands = arrangeCandidates(cards, level);
    return { groups: cands.length ? cands[0].groups : arrangeHand(cards, level), miss: [] };
  }

  // The arrangement of the hand a player had at the start of the round — the fallback for
  // the moment before the play history arrives: it does not change while the recording plays
  // back, only the cards that were played leave the columns.
  function startLayout(seat, base, level) {
    S.tapeLayout = S.tapeLayout || {};
    const key = `fallback|${seat}|${level}`;
    const hand = base.join(',');
    const hit = S.tapeLayout[key];
    if (hit && hit.hand === hand) return hit.groups;
    const cands = arrangeCandidates(base, level);
    const groups = cands.length ? cands[0].groups : arrangeHand(base, level);
    S.tapeLayout[key] = { hand, groups };
    return groups;
  }

  // 录像回放里这一家的理法（从出牌历史逆推出来的列）：只算一次，缓存起来。
  // 出牌历史还没到（tape_info 是异步的）⇒ 先摆不出来，等到了再摆。
  function tapeLayout(seat, level) {
    const s = S.s;
    if (!s || !s.tape) return null;
    const init = (s.tape_hands && s.tape_hands[seat]) || null;
    if (!init || !init.length) return null;
    const steps = S.tapeSteps || [];
    if (!steps.length) return null;
    S.tapeLayout = S.tapeLayout || {};
    const key = `${seat}|${level}`;
    const hand = init.join(',');
    const hit = S.tapeLayout[key];
    if (hit && hit.hand === hand) return hit.groups;
    const groups = inferLayout(init, playsOfSeat(steps, seat), level);
    S.tapeLayout[key] = { hand, groups };
    return groups;
  }

  // The remaining cards of a player, drawn as the columns of their layout — **at most two
  // lines** (the seat is not wide). The columns are told apart by the space between them
  // (the last card of a column does not lie over the next one) — no labels: they take room
  // and the cards are the point.
  //
  // `seatEl` / `slotEl`: where the cards are drawn — the width of a line comes from there.
  function handRow(seat, cards, level, seatEl, slotEl) {
    const box = h('div', { class: 'mini-hand rows' });
    const { groups, miss } = handColumnsOf(seat, cards, level);
    const width = rowWidth(seatEl, slotEl);
    const { rows, adv } = splitRows(groups, width, cardWidth(seatEl || slotEl));
    const lines = [];
    for (const cols of rows) {
      const line = h('div', { class: 'mini-row' });
      // how far every card goes: the cards overlap as much as they have to, so that the
      // line fits into the seat
      line.style.setProperty('--adv', `${adv}px`);
      for (const el of columnCards(cols, level, { end: true })) line.appendChild(el);
      lines.push(line);
    }
    // the cards that no column took (there are none — unless the tribute moved one):
    // they go on the last line, not on a line of their own
    if (miss.length) {
      const line = lines[lines.length - 1] || h('div', { class: 'mini-row' });
      for (const t of miss) line.appendChild(cardEl(t, { level, size: 'm' }));
      if (!lines.length) lines.push(line);
    }
    box.replaceChildren(...lines);
    return box;
  }

  // ------------------------------------------------------------ 回放：手牌开关 + 出过的牌

  // 录像里这个座位是真人还是 AI（桌上现在坐的是谁不算数 —— 录像里才是当时的人）。
  // 不知道（老记录没有座位信息）⇒ 空字符串。
  function seatKind(p) {
    const s = S.s;
    const kinds = (s && s.tape_kinds) || [];
    return kinds[p] || '';
  }

  // 回放时：这家的手牌摆不摆出来（复选框管这件事）。
  // 默认：**真人开着，AI 关着** —— AI 的牌想看的时候自己点开。
  // 「不知道是真人还是 AI」的时候开着（老记录：别把牌藏起来）。
  function handVisible(p) {
    if (S.handVis[p] !== undefined) return !!S.handVis[p];
    return seatKind(p) !== 'ai';
  }

  // 录像里的座位名字（回放时桌上坐的是现在这张桌的人，名字要写录像里的那个）
  function tapeName(p) {
    const s = S.s;
    const names = (s && s.tape_names) || {};
    return names[String(p)] || names[p] || nameOf(p);
  }

  // 复选框：勾上就摆出这家的手牌，不勾就收起来。
  function handToggle(p) {
    const cb = h('input', {
      type: 'checkbox', class: 'hand-toggle',
      title: T('显示这家手里的牌'), 'aria-label': T('显示这家手里的牌'),
    });
    cb.checked = handVisible(p);
    cb.addEventListener('change', (e) => {
      S.handVis[p] = !!(e.target && e.target.checked);
      renderSeats();
      renderHand();
    });
    return cb;
  }

  // 「他出过的牌」：点眼睛按钮弹出来的小窗口（挨着那个图标摆，可以盖住别的）。
  function togglePlays(p, r) {
    if (S.playPop && S.playPop.seat === p) { closePlays(); return; }
    closePlays();
    const s = S.s;
    const level = s ? s.level : 0;
    const shown = (s && s.tape_shown) || 0;   // 回放已经放到第几手
    const box = h('div', { class: 'play-pop' });
    box.appendChild(h('div', { class: 'pp-head' }, T('{name} 出过的牌', { name: tapeName(p) })));
    const list = h('div', { class: 'pp-list' });
    // 录像里的每一手（tape_info 给的）：这一家打出去的那些，按出牌顺序排
    const plays = (S.tapeSteps || []).filter((m) => m.seat === p && !m.pass
      && (m.cards || []).length && m.kind !== KIND_RETURN);
    if (!S.tapeSteps) {
      list.appendChild(h('div', { class: 'pp-empty' }, T('出牌历史还没到')));
    } else if (!plays.length) {
      list.appendChild(h('div', { class: 'pp-empty' }, T('他还没有出过牌')));
    }
    for (const mv of plays) {
      // 回放到哪儿了：已经放过的正常，没放到的淡下去，正在放的那一手标出来
      const now = mv.i === shown - 1;
      const future = mv.i >= shown;
      const row = h('div', { class: 'pp-row' + (now ? ' now' : '') + (future ? ' future' : '') });
      row.appendChild(h('span', { class: 'pp-no' }, T('第 {n} 手', { n: mv.i + 1 })));
      row.appendChild(h('span', { class: 'pp-desc' }, tr(mv.desc || '')));
      if (now) row.appendChild(h('span', { class: 'pp-now-tag' }, T('回放中')));
      const cards = h('span', { class: 'pp-cards' });
      // 牌按出牌时摆的顺序排（和桌上摆出来的那一手一样）
      const shown_cards = (typeof mv.kind === 'number' && mv.kind > 0 && mv.kind < 11)
        ? playCards(mv.cards, level, mv.kind, mv.key || 0) : mv.cards;
      for (const t of shown_cards) cards.appendChild(cardEl(t, { level, size: 'm' }));
      row.appendChild(cards);
      list.appendChild(row);
    }
    box.appendChild(list);
    document.body.appendChild(box);
    S.playPop = { seat: p, el: box, r };
    placePop();
  }

  // 关掉「出过的牌」的小窗口
  function closePlays() {
    if (!S.playPop) return;
    const { el } = S.playPop;
    S.playPop = null;
    el.remove();
  }

  // 小窗口摆在哪儿：挨着那个玩家的图标（朝着桌子中间那一侧），
  // 放不下就往屏幕里挪 —— 它可以盖住别的东西（那是故意的）。
  function placePop() {
    const pop = S.playPop;
    if (!pop) return;
    const el = pop.el;
    const anchor = avatars[pop.r];
    const a = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
    const w = el.offsetWidth || 240;
    const hgt = el.offsetHeight || 160;
    const vw = vp.w || 800;
    const vh = vp.h || 600;
    let x = 0, y = 0;
    if (a) {
      // 座位在桌子的哪一边（DIR：下、右、上、左）
      const dir = DIR[pop.r] || 'bottom';
      if (dir === 'top') { x = a.left + a.width / 2 - w / 2; y = a.bottom + 8; }
      else if (dir === 'bottom') { x = a.left + a.width / 2 - w / 2; y = a.top - hgt - 8; }
      else if (dir === 'left') { x = a.right + 8; y = a.top + a.height / 2 - hgt / 2; }
      else { x = a.left - w - 8; y = a.top + a.height / 2 - hgt / 2; }
    }
    x = Math.max(6, Math.min(x, vw - w - 6));
    y = Math.max(6, Math.min(y, vh - hgt - 6));
    el.style.left = `${Math.round(x)}px`;
    el.style.top = `${Math.round(y)}px`;
  }

  function renderSeats() {
    const s = S.s;
    const mate = mateSeat();
    board.classList.toggle('revealed', Object.keys(s.hands || {}).some((k) => +k !== base() && +k !== mate) && (s.mode !== 'teach' || S.reveal || you() < 0));
    const band = compact();
    // 回放（竖屏）：桌面中央摆一个矩形，四家的出牌区围着它摆；南家的头像
    // 挪到手牌边上（跟北家一样），不再挂在页面左边。
    // 横屏不动：那边三家在顶上一排，出牌区紧挨着自己的头像。
    const playback = !!(s && s.tape) && !band;
    // 回放（不管横屏竖屏）：图标旁边多两个小东西 —— 手牌的开关、和他出过的牌
    const replay = !!(s && s.tape);
    board.classList.toggle('playback', playback);
    openSlots.forEach((e) => e.replaceChildren());
    for (let r = 0; r < 4; r++) {
      const p = (base() + r) % 4;
      const el = seatEls[r];
      const st = s.seats[p];
      const place = s.finished.indexOf(p);
      const isTurn = s.current === p && (s.phase === 0 || s.phase === 1);
      el.className = `seat ${DIR[r]} ${p % 2 === ourTeam() ? 'team-ours' : 'team-theirs'}${isTurn ? ' turn' : ''}${st.kind === 'ai' ? ' is-ai' : ''}`;
      el.dataset.p = p;
      const avText = st.kind === 'ai' ? T((st.name || 'AI').slice(-1)) : (tr(st.name) || '?').slice(0, 1);
      const av = h('div', { class: 'avatar' + (st.kind === 'ai' ? ' ai' : '') }, avText);
      avatars[r] = av;   // 「出过的牌」的小窗口挨着它摆
      if (isTurn && s.deadline) av.appendChild(ringSvg());
      // the picture stands in a wrapper of its own: the 「过」 hangs next to it
      const avWrap = avWraps[r];
      avWrap.replaceChildren(av);
      // the finishing badge stamps in once; later renders keep it still
      const bkey = `${s.match_no}-${s.round_no}-${p}`;
      S.badges = S.badges || new Set();
      const justDone = place >= 0 && !S.badges.has(bkey);
      if (place >= 0) S.badges.add(bkey);
      // landscape phones: the badge takes the place of the card count (a finished player has no
      // cards left) instead of sticking out over the avatar and the top bar
      const inlineBadge = band && r !== 0 && place >= 0;
      const badge = place >= 0 ? h('span', { class: 'badge' + (place === 0 ? ' p1' : '') + (justDone ? ' new' : '') + (inlineBadge ? ' inline' : '') }, T(PLACE[place])) : null;
      if (badge && !inlineBadge) av.appendChild(badge);
      const cnt = s.counts[p];
      const info = h('div', { class: 'info' },
        h('div', { class: 'nm', title: tr(st.name) }, tr(st.name) + (r === 0 && you() >= 0 && st.name !== '我' ? T('（你）') : '')),
        // 每个人（包括自己）都显示还剩几张：图标在左、数字在右
        inlineBadge ? badge : h('div', { class: 'count' + (cnt > 0 && cnt <= 6 ? ' low' : '') }, h('i', { class: 'cb' }), String(cnt)),
        st.kind === 'human' && !st.connected ? h('div', { class: 'off' }, s.paused || s.status !== 'playing' ? T('离线') : T('离线 · 等待中')) : null);
      const kids = [avWrap];
      // 挨着图标的那几个小东西：回放时是「手牌的开关」和「他出过的牌」，
      // 平时是「AI 决策记录」。它们**排成一行**（座位竖着摆的时候也是一行，
      // 不然座位会长得过高）。
      const tools = [];
      // 回放：这家的手牌摆不摆出来（复选框管这件事）
      if (replay) tools.push(handToggle(p));
      // 回放：他出过的牌（点一下弹一个小窗口，按出牌顺序排）
      if (replay) {
        tools.push(h('button', {
          class: 'plays-btn',
          title: T('看他出过的牌'),
          'aria-label': T('看他出过的牌'),
          onclick: (e) => {
            e.stopPropagation();
            togglePlays(p, r);
          },
          html: EYE_ICON,
        }));
      }
      // what the AI decided and why: a button next to its avatar
      // 回放时也给：按钮下面看的是录像里 AI 当时的决策（不是这一局的）
      const taped = s.tape && (s.tape_ai || []).includes(p);
      if (st.kind === 'ai' || taped) {
        // 回放的时候：决策记录要跟播放进度对得上 ⇒ 只在**暂停**的时候能看
        // （播放着看，窗口里的「当前第几手」转眼就过时了）
        const needPause = !!s.tape && !s.tape_paused;
        tools.push(h('button', {
          class: 'ailog' + (needPause ? ' locked' : ''),
          title: needPause ? T('先暂停回放，才能看 AI 决策记录') : T('AI 决策记录'),
          'aria-label': T('AI 决策记录'),
          onclick: (e) => {
            e.stopPropagation();
            if (needPause) { toast(T('先暂停回放，才能看 AI 决策记录')); return; }
            send({ action: 'ai_log', seat: p });
          },
          html: AI_LOG_ICON,
        }));
      }
      if (tools.length) kids.push(h('div', { class: 'av-tools' }, ...tools));
      kids.push(info);
      const vis = s.hands[String(p)];
      // 回放时：这家的手牌摆不摆出来由复选框说了算（平时是「明牌」说了算）
      const showHand = vis && r !== 0 && p !== mate && (s.mode !== 'teach' || S.reveal || you() < 0)
        && (!replay || handVisible(p));
      if (showHand && vis.length) {
        // the open hands are shown in the columns their owner would arrange them in
        const row = handRow(p, vis, s.level, el, band ? openSlots[3 - r] : null);
        if (band) openSlots[3 - r].appendChild(row); else kids.push(row);
      }
      // The 「过」 of this player: it hangs next to his picture, not in the middle of the
      // table. The pill is put in and taken out again (the seat is drawn again on every
      // state) — so the animation must not start over every time: it plays when the
      // bubble appears.
      const passed = passShown(p);
      const mark = passMarks[r];
      mark.bubble.classList.remove('pop');
      if (passed) {
        if (!S.passMark[p]) mark.bubble.classList.add('pop');
        kids.push(mark.mark);
      }
      S.passMark[p] = passed;
      // The player's own chip: in the playing table it **stands in the middle of the bottom
      // of the table** — the row of the action bar, in the small style (the same one it has
      // while the 提示/过/出牌 buttons are showing) ⇒ it never floats to the bottom-left
      // corner any more.
      // 横屏不一样：那边没有操作栏（按钮在手牌上头的工具栏里）⇒ 轮到你时它进那里，
      // 不是你轮时它藏在座位上（那边座位整个是藏着的）。
      // 回放时也不一样：南家的头像留在座位上（桌面下方正中，挨着 ta 自己的牌）。
      if (r === 0) {
        if (playback) {
          el.replaceChildren(...kids); meSlot.replaceChildren();
        } else if (compact()) {
          if (myTurn()) { meSlot.replaceChildren(...kids); el.replaceChildren(); }
          else { el.replaceChildren(...kids); meSlot.replaceChildren(); }
        } else {
          meSlot.replaceChildren(...kids); el.replaceChildren();
        }
      } else {
        el.replaceChildren(...kids);
      }
    }
  }

  // landscape phones: the left / right plays start right next to that player's chip, measured
  // (names, card counts and the camera cut-out / safe area in full screen move the chips)
  function placeZones() {
    const zl = zoneEls[3], zr = zoneEls[1];
    if (!compact()) { zl.style.left = ''; zr.style.right = ''; return; }
    const br = board.getBoundingClientRect();
    // the seat's box plus whatever sticks out of it (card counter, place badge)
    const span = (el) => {
      let a = Infinity, b = -Infinity;
      for (const e of [el, ...el.querySelectorAll('*')]) {
        const r = e.getBoundingClientRect();
        if (!r.width) continue;
        a = Math.min(a, r.left); b = Math.max(b, r.right);
      }
      return { left: a, right: b, width: b > a ? b - a : 0 };
    };
    const L = span(seatEls[3]);
    const R = span(seatEls[1]);
    if (L.width) zl.style.left = `${Math.round(L.right - br.left + 8)}px`;
    if (R.width) zr.style.right = `${Math.round(br.right - R.left + 8)}px`;
    placeToasts();
  }

  // landscape phones: notices go to the left of your own play, in the row just above your hand.
  // Nothing else is drawn there: the other players' plays are in the band at the top and the
  // hand starts below the table.
  function placeToasts() {
    if (!compact()) { document.body.style.removeProperty('--toast-bottom'); return; }
    const br = board.getBoundingClientRect();
    document.body.style.setProperty('--toast-bottom', `${Math.max(0, Math.round(vp.h - br.bottom + 2))}px`);
  }

  // The passes of a trick come out one after another: the AIs answer a big play at the same
  // time, and the bubbles popping up together reads badly. Each bubble waits until the one
  // before it has had its turn.
  const PASS_GAP = 900;          // between two bubbles (the pop takes 350ms of it)
  const PASS_AFTER_PLAY = 700;   // after a play (the cards fly in for that long)

  // Does the player have a 「过」 bubble on the table right now? Only the player who passed
  // last has one: the bubble of the one before him gives way to the new one, or the two of
  // them would stand next to each other on the table (user 2026-12-19).
  function passShown(p) {
    const s = S.s;
    if (!s) return false;
    if (p !== S.passLast) return false;
    const trick = S.held || s.trick || {};
    const t = trick[String(p)];
    if (!t || !t.pass_) return false;
    return !S.passQueue.includes(p);
  }

  // A seat that passes waits for its turn: the bubble is only drawn once it is let out.
  function queuePass(p) {
    if (S.passDone[p] || S.passQueue.includes(p)) return;
    S.passQueue.push(p);
  }

  function releasePass() {
    S.passTimer = null;
    const s = S.s;
    if (!s) { S.passQueue = []; return; }
    if (!S.passQueue.length) return;
    const wait = Math.max(0, S.passAt - Date.now());
    if (wait > 0) { S.passTimer = setTimeout(releasePass, wait); return; }
    const p = S.passQueue.shift();   // this bubble may show now
    S.passDone[p] = true;
    S.passLast = p;      // his bubble is the one on the table: the one before it gives way
    S.passAt = Date.now() + PASS_GAP;
    renderSeats();    // the bubble hangs next to the picture of the player
    renderZones();
    if (S.passQueue.length) S.passTimer = setTimeout(releasePass, PASS_GAP);
  }

  function renderZones() {
    const s = S.s;
    const trick = S.held || s.trick || {};
    const leadP = s.last_move ? s.last_move.player : -1;
    for (let r = 0; r < 4; r++) {
      const p = (base() + r) % 4;
      const z = zoneEls[r];
      const t = trick[String(p)];
      z.className = `zone ${DIR[r]}` + (S.held ? ' fade' : '') + (!S.held && p === leadP ? ' lead' : '');
      if (r === 0 && (myTurn() || (you() >= 0 && s.phase < 2 && s.current === you()))) {
        // keep my zone visible but small when it's my turn
      }
      if (!t) { z.replaceChildren(); continue; }
      if (t.pass_) {
        // the 「过」 hangs next to the picture of the player (see renderSeats) — the place
        // where the cards are played stays empty
        z.replaceChildren();
        continue;
      }
      const row = h('div', { class: 'cards' });
      for (const c of playCards(t.cards, s.level, t.kind, t.key)) row.appendChild(cardEl(c, { level: s.level, size: 'p' }));
      z.replaceChildren(row, h('div', { class: 'desc' }, tr(t.desc)));
    }
    // The plays are drawn in the order they came in, and the newest one last: in landscape
    // the zones can overlap, and the play that came last must not be covered by the one
    // before it. (The trick is a map on the server and a map has no order — the order comes
    // from the seat numbers: the player to act is the one after the last play, so the play
    // that is further back from him is the older one.)
    const cur = s.current;
    // how many steps back from the player to act a play was made: the bigger the number,
    // the older the play. (A play of the player to act himself can only be the oldest one —
    // he led the trick and the table is still showing it.)
    const back = (p) => { const d = (cur - p + 4) % 4; return d === 0 ? 4 : d; };
    const order = Object.keys(trick).map(Number)
      .sort((a, b) => back(b) - back(a));   // the oldest first
    const key = order.join(',');
    if (key !== S.zoneOrder) {
      S.zoneOrder = key;
      for (const p of order) {
        const z = zoneEls[relOf(p)];
        if (z) board.appendChild(z);   // moving it puts it on top of the ones before it
      }
    }
    fitZones();
  }

  // The played cards are **as big as the room they are in**.
  //
  // The four play areas stand around the centre rectangle: the north and the south one have
  // the whole width of the table, the east and the west one have what is between the
  // rectangle and the player whose picture stands there (that room used to be guessed from
  // the width of the screen ⇒ on a narrow phone the east player's play ran into their
  // picture).
  //
  // Every pile is measured: if it does not fit, the cards of **that pile** are scaled down
  // (the pile overlaps: the next card covers half of the one before ⇒ a play of n cards is
  // pcw × (0.48n + 0.52) wide). If even the smallest cards do not fit, the pile is wrapped
  // onto two rows instead of running off the screen.
  function fitZones() {
    const br = board.getBoundingClientRect();
    const bw = br.width || board.clientWidth || 0;
    if (!bw) return;                 // no layout (unit tests) ⇒ nothing to fit
    const gap = 8;
    const fans = [];
    // 1. every pile back to its natural size (so we measure the natural width)
    for (const z of zoneEls) {
      const fan = z.querySelector('.cards');
      if (!fan) continue;
      fans.push(fan);
      if (fan.style && typeof fan.style.removeProperty === 'function') {
        fan.style.removeProperty('--pcw');
        fan.style.removeProperty('--pch');
        fan.style.removeProperty('--fan-max');
      }
    }
    if (!fans.length) return;
    // 2. the centre rectangle: the east and the west pile start at its edges
    const rect = centerBox.getBoundingClientRect();
    const mid = br.left + bw / 2;
    const rectR = rect.width ? rect.right : mid + vp.rectW / 2;
    const rectL = rect.width ? rect.left : mid - vp.rectW / 2;
    // 3. the players: their pictures are in the way of the east and the west pile
    const seatR = seatEls[1].getBoundingClientRect();
    const seatL = seatEls[3].getBoundingClientRect();
    const eastR = seatR.width ? seatR.left : br.right;
    const westL = seatL.width ? seatL.right : br.left;
    // 横屏：三家在顶上一排 —— 出牌区紧挨着自己的头像（位置由 placeZones 量出来）。
    // 竖屏：四家围着中央那个矩形。
    const band = compact();
    for (let r = 0; r < 4; r++) {
      const z = zoneEls[r];
      const fan = z.querySelector('.cards');
      if (!fan) continue;
      const zr = z.getBoundingClientRect();
      if (!zr.width) continue;
      let avail = bw - 12;           // north and south: the whole width of the table
      if (band) {
        if (r === 1) avail = eastR - mid - gap;              // east: from the middle to the picture
        else if (r === 3) avail = mid - westL - gap;          // west: from the picture to the middle
        else if (r === 2) {
          // north: it grows to the right from the middle — it must not reach the east pile
          const zrE = zoneEls[1].getBoundingClientRect();
          const stop = zrE.width ? Math.min(zrE.left, eastR) : eastR;
          avail = stop - mid - gap;
        }
      } else if (r === 1) {
        avail = eastR - rectR - gap;                          // east: from the rectangle to the picture
      } else if (r === 3) {
        avail = rectL - westL - gap;                          // west: from the picture to the rectangle
      }
      if (avail > 0) fitFan(fan, avail, vp.pcw);
    }
  }

  function renderCenter() {
    const s = S.s;
    centerMsg.style.pointerEvents = 'none';
    const parts = [];
    if (s.phase === 0) {
      const pr = s.pending_returns[0];
      if (pr) {
        const [recv, payer] = pr;
        parts.push(recv === you() ? T('请选一张 10 或以下的牌还给 {name}', { name: nameOf(payer) }) : T('等待 {name} 还贡…', { name: nameOf(recv) }));
      }
    }
    const trib = s.tribute || [];
    const showTrib = trib.length && (s.phase === 0 || (s.phase === 1 && (s.trick && Object.keys(s.trick).length === 0) && s.counts.every((c) => c === 27)));
    if (s.anti_tribute && s.phase === 1 && s.counts.every((c) => c === 27)) parts.push(T('抗贡！进贡方持有两张大王，由头游先出'));
    const box = h('div', { class: 't' });
    for (const p of parts) box.appendChild(h('span', {}, p));
    if (showTrib) {
      for (const t of trib) {
        box.appendChild(h('span', { style: { display: 'inline-flex', alignItems: 'center', gap: '6px' } },
          t.is_return ? T('{name} 还', { name: nameOf(t.from) }) : T('{name} 贡', { name: nameOf(t.from) }), cardEl(t.card, { level: s.level, size: 'm' }), T('给 {name}', { name: nameOf(t.to) })));
      }
    }
    centerMsg.replaceChildren(...(box.childNodes.length ? [box] : []));
    // 中央那个矩形（「回放中…」）和中央的消息（进贡的提示、暂停的框子）会撞在
    // 一起 ⇒ 有消息的时候让消息占着中央（暂停的框子更要紧）。
    board.classList.toggle('msg-on', centerMsg.childNodes.length > 0);
  }

  function renderPause() {
    const s = S.s;
    // 回放时顶栏的 ⏸ 是「暂停回放」，「暂停牌桌」不出现
    pauseBtn.style.display = s.status === 'playing' && !isPaused() && (you() >= 0 || S.canManage) && !s.tape ? '' : 'none';
    if (!isPaused() || s.phase >= 2) return;
    const box = h('div', { class: 'panel pause-box' },
      h('h2', {}, T('牌桌已暂停')),
      h('div', { class: 'sub' }, s.pause_by ? T('{name} 按了暂停，点“继续”从原处接着打。', { name: tr(s.pause_by) })
        : (s.seats.some((st) => st.kind === 'human') ? T('玩家都离开了，他们回来后从原处继续。') : T('没人观战时这桌会暂停。'))),
      s.pause_by && (you() >= 0 || S.canManage) ? h('div', { class: 'actions' }, h('button', { class: 'btn primary', onclick: () => send({ action: 'resume' }) }, T('继续'))) : null);
    centerMsg.replaceChildren(box);
    centerMsg.style.pointerEvents = 'auto';
    board.classList.add('msg-on');   // the pause panel takes the middle of the table
  }

  // ------------------------------------------------------------ 明牌（隐藏入口）
  // 切换「明牌」：显示所有玩家手里的牌，方便观察 AI 的理牌与出牌
  // （AI 始终只看到自己的牌）。教学模式里服务端本来就发全牌，这里是本地开关；
  // 实战模式由服务端按连接发牌，只影响这一个观看者。
  //
  // 三个入口共用这一个函数：工具栏按钮（默认隐藏，SHOW_REVEAL_BTN）、
  // PC 热键（Alt+R）、手机手势（双指长按牌桌桌面 0.8 秒）。
  function toggleReveal() {
    const s = S.s;
    if (!s) return false;
    if (s.limited) return false;      // 受限的游客：静默不动，不提示
    const on = s.mode === 'teach' ? S.reveal : !!s.revealed;
    const next = !on;
    if (s.mode === 'teach') {
      if (you() < 0) return false;   // 教学模式的旁观者本来就看得到全部牌，没什么可切换的
      S.reveal = next;
      renderSeats(); renderActions(); renderHand();
    } else {
      send({ action: 'reveal', on: next });
    }
    toast(next ? T('明牌已开启') : T('明牌已盖上'));
    return true;
  }

  // PC：Alt+R 切换明牌。和轮次无关，所以要放在 onKey 里 !myTurn() 早退**之前**。
  // 用 e.code 判定而不是 e.key：中文输入法、以及 macOS 上 Option+R 产生的 ®
  // 都会改写 e.key，用 e.key 会失效。
  function revealHotkey(e) {
    return isRevealHotkey(e, { modalOpen: !!S.modal });
  }

  // 手机：双指长按牌桌桌面 0.8 秒切换明牌（手机上没有键盘，用组合手势代替热键）。
  // 只在 .board 内的空白处生效，按钮、AI 的问号、输入框都不算，免得误伤出牌这些操作。
  function gestureTargetOk(el) {
    if (!el || !board.contains(el)) return false;
    if (el.closest('button, a, input, textarea, select, .ailog')) return false;
    return true;
  }
  let gestureFired = false;
  const stopGesture = twoFingerHold(board, {
    ms: 800,          // 双指按住多久才算
    slop: 24,         // 手指移动多少像素就算滑走了
    targetOk: gestureTargetOk,
    onFire: () => {
      gestureFired = true;
      if (toggleReveal() && navigator.vibrate) { try { navigator.vibrate(30); } catch {} }
    },
  });
  board.addEventListener('contextmenu', (e) => {
    // 双指长按在移动端会带出系统菜单 / 放大镜，挡掉
    if (gestureFired) { e.preventDefault(); gestureFired = false; }
  });

  // 那行提示（回放中 / 观战中 / 等待…）。
  // 回放的时候它能点：点开进度条，跳到想看的那一手。
  function waitLine(text, s) {
    const tape = !!(s && s.tape);
    return h('span', {
      class: 'wait' + (tape ? ' seek' : ''),
      title: tape ? T('点一下：选择回放进度') : '',
      role: tape ? 'button' : null,
      tabindex: tape ? '0' : null,
      onclick: tape ? openSeek : null,
      // the keyboard can open it too (the space bar belongs to the playback)
      onkeydown: tape ? (e) => { if (e.key === 'Enter') { e.preventDefault(); openSeek(); } } : null,
    }, text);
  }

  // 暂停/继续回放（顶栏的 ⏸、空格键、回放窗口里的键走的是同一条路）
  function toggleTape() {
    const s = S.s;
    if (!s || !s.tape) return;
    send({ action: 'tape_pause', on: !s.tape_paused });
  }

  // 跳到录像的第 n 手
  function seekTo(n) {
    const s = S.s;
    if (!s || !s.tape) return;
    const total = s.tape_total || 0;
    const to = Math.max(0, Math.min(Math.round(n) || 0, total));
    // 跳回去了 ⇒ 「回放完成」那一屏收起来（放完了还会再出来）
    S.tapeDoneShown = false;
    S.resultShown = null;
    if (S.modal) { S.modal.close(); S.modal = null; }
    send({ action: 'tape_seek', to });
  }

  // 回放进度条：点一下那行「回放中…」就能打开，跳到想看的那一手。
  function openSeek() {
    const s = S.s;
    if (!s || !s.tape) return;
    const total = s.tape_total || 0;
    if (!total) { toast(T('这一局没有可以跳的进度')); return; }
    if (S.tapeWin) { S.tapeWin.close(); S.tapeWin = null; }
    const pos = Math.max(0, Math.min(s.tape_pos || 0, total));
    const label = h('div', { class: 'seek-label' });
    const slider = h('input', {
      type: 'range', min: '0', max: String(total), value: String(pos), class: 'seek-range',
      'aria-label': T('回放进度'),
    });
    // 这一手是谁出的、出了什么（录像里的每一手，服务端给）
    const stepText = (n) => {
      const st = (S.tapeSteps || [])[n];
      if (!st) return T('第 {n} 手', { n: n + 1 });
      const who = nameOf(st.seat) || T('玩家{n}', { n: st.seat + 1 });
      return T('{who}：{what}', { who, what: st.pass ? T('过') : tr(st.desc || '') });
    };
    const show = (n) => {
      const at = Math.max(0, Math.min(n, total));
      label.replaceChildren(
        h('b', {}, T('第 {n} 手', { n: at + 1 })),
        h('span', { class: 'dim' }, T('（一共 {m} 手）', { m: total })),
        h('div', { class: 'seek-what' }, stepText(at)));
    };
    let moved = false;
    slider.addEventListener('input', () => { moved = true; show(Number(slider.value)); });
    slider.addEventListener('change', () => { moved = true; seekTo(Number(slider.value)); });
    show(pos);
    const box = h('div', { class: 'seek-box' });
    box.appendChild(h('h2', {}, T('回放进度')));
    box.appendChild(h('div', { class: 'sub' }, T('拖到想看的那一手，跳过去。')));
    box.appendChild(label);
    box.appendChild(slider);
    box.appendChild(h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => win.close() }, T('关闭')),
      h('button', { class: 'btn primary', onclick: () => seekTo(Number(slider.value)) }, T('跳到这一手'))));
    const win = modal(box, { onClose: () => { if (S.tapeWin === win) S.tapeWin = null; } });
    // 右上角的 ✕（跟 AI 决策记录窗口一样）
    const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
    win.el.querySelector('.modal').appendChild(closeBtn);
    closeBtn.onclick = () => win.close();
    // 回放还在放的时候，窗口里的进度跟着走（用户没动过滑块时才动）
    win.sync = () => {
      const p = S.s ? Math.max(0, Math.min(S.s.tape_pos || 0, total)) : pos;
      if (!moved) slider.value = String(p);
      show(Number(slider.value));
    };
    S.tapeWin = win;
  }

  function renderActions() {
    const s = S.s;
    if (!s) return;
    const kids = [];
    board.classList.toggle('myturn', !!myTurn());
    if (s.status !== 'playing') {
      actionbar.replaceChildren(); toolsEl.replaceChildren(); centerBox.replaceChildren();
      return;
    }
    if (isPaused()) {
      actionbar.replaceChildren();
    } else if (myTurn() && s.tape) {
      // 回放中：磁带在放（录像里有他的手牌）⇒ 桌上的人不用出牌
      kids.push(waitLine(T('回放中…'), s));
    } else if (myTurn()) {
      if (s.phase === 0) {
        kids.push(h('span', { class: 'yourturn' }, T('还贡')),
          h('button', { class: 'btn primary', disabled: S.sel.size !== 1 || S.busy, onclick: doReturn }, T('还给他')));
      } else {
        // the order of the buttons: the hint, then the pass, and the play at the end —
        // the pass must not sit where the thumb reaches for the play
        kids.push(
          s.hint_available ? h('button', { class: 'btn', disabled: S.busy, onclick: () => send({ action: 'hint' }) }, T('提示')) : null,
          h('button', { class: 'btn', disabled: s.is_leading || S.busy, onclick: doPass }, T('过')),
          h('button', { class: 'btn primary', disabled: S.sel.size === 0 || S.busy, onclick: doPlay }, T('出牌')));
      }
    } else if (s.phase < 2) {
      const cur = s.current;
      // 回放时统一说「回放中，轮到谁」—— 桌上的人不参与这一局 ⇒ 不说「等待…出牌」
      kids.push(waitLine(s.tape
        ? T('回放中，轮到 {name}', { name: nameOf(cur) })
        : (you() < 0 ? T('观战中，轮到 {name}', { name: nameOf(cur) })
          : s.phase === 0 ? T('等待 {name} 还贡…', { name: nameOf(cur) }) : T('等待 {name} 出牌…', { name: nameOf(cur) })), s));
    }
    // landscape phones (short screens): the table between the top bar and the hand is only about
    // 90 px high, so the play buttons go to the tool bar under the hand (middle) instead of
    // floating above the hand, where large plays of the other players would cover them
    const playKids = kids.filter(Boolean);
    // 倒计时：竖屏摆在桌面中央那个矩形里（跟提示在一处），横屏摆在手牌上头的工具栏里
    const timer = (myTurn() && s.deadline && !s.tape) ? h('span', { class: 'timer-text', id: 'timer' }, '') : null;
    const inBar = compact() && !!myTurn() && playKids.length > 0;
    board.classList.toggle('bar-play', inBar);
    // the player's chip sits in front of the buttons (see renderSeats)
    actionbar.classList.toggle('with-chip', !inBar && !!myTurn());
    if (s.tape && !compact()) {
      // 回放（竖屏）：提示放在桌面中央那个矩形里（点它还是能跳进度），
      // 操作栏空着 —— 四家的出牌区围着中央那个矩形摆（见 app.css 的 .center-box）
      centerBox.replaceChildren(...playKids);
      actionbar.replaceChildren();
    } else if (!compact()) {
      // 玩牌（竖屏）：**跟回放一个机制** —— 提示（和计时）放在桌面中央那个矩形里，
      // 四家的出牌区围着它摆（见 app.css 的 .center-box）；
      // 自己的图标**固定在牌桌底部居中**（操作栏那一行，用那套小图标）——
      // 轮到你时按钮排在它右边，不是你轮时它就自己在那儿。
      centerBox.replaceChildren(...(myTurn() ? (timer ? [timer] : []) : playKids));
      actionbar.replaceChildren(meSlot, ...(myTurn() ? playKids : []));
    } else {
      centerBox.replaceChildren();
      actionbar.replaceChildren(...(inBar ? [] : [meSlot, ...playKids]));
    }
    // tools: a bar under the hand (left: arrange, middle: straight flushes or the play buttons,
    // right: selection tools and switches)
    const L = [], M = [], R = [];
    const mate = mateSeat();
    const cards = shownHand();
    // 录像回放：理法是**定的**（从出牌历史逆推出来的那一套）⇒ 不给「一键理牌 /
    // 换理法 / 理牌 / 重选」—— 回放里这些东西一个都用不上。
    const tape = !!(s && s.tape);
    if (!tape && mate >= 0) {
      // looking at the partner's hand: it can be arranged and sorted like your own, nothing else
      const arranged = S.arrange;
      L.push(h('button', { class: 'btn small' + (arranged ? ' primary' : ''),
        onclick: () => { S.arrange = !arranged; S.arranged = null; pref.set('arrange', S.arrange); renderHand(); renderActions(); } }, arranged ? T('恢复') : T('一键理牌')));
      if (arranged) L.push(...planButtons(cards, s.level));
      else L.push(h('button', { class: 'btn small', onclick: () => { S.desc = !S.desc; renderHand(); renderActions(); } }, S.desc ? T('大→小') : T('小→大')));
      M.push(h('span', { class: 'mate-tag', role: 'status' }, h('i', { class: 'eye' }), T('正在查看队友 {name} 的手牌', { name: nameOf(mate) })));
    } else if (!tape && you() >= 0 && cards.length) {
      const arranged = S.arrange || S.custom.length;
      L.push(h('button', { class: 'btn small' + (arranged ? ' primary' : ''), title: arranged ? T('恢复按点数排列') : T('把炸弹、同花顺、顺子、三带二等组合各放一列（双击一列可整列选中），再可换一种理法'),
        onclick: () => {
          if (arranged) { S.arrange = false; S.custom = []; } else S.arrange = true;
          S.arranged = null;   // the arrangement is worked out again
          pref.set('arrange', S.arrange); S.sel.clear(); renderHand(); renderActions();
        } }, arranged ? T('恢复') : T('一键理牌')));
      if (arranged) {
        L.push(...planButtons(cards, s.level));
        // how strong the hand is as it is laid out (docs/card_score.md)
        const pw = handPowerNow(cards);
        if (pw) {
          const sum = powerSummary(pw);
          L.push(h('span', {
            class: 'power' + (pw.role === '强牌' ? ' strong' : pw.role === '弱牌' ? ' weak' : ''),
            title: T('这手牌：牌力 {n}（正分 {pos}、负分 {neg}）', { n: pw.score, pos: sum.pos, neg: sum.neg })
              + (sum.text ? '：' + sum.text : '')
              + T('（docs/card_score.md 的记分）'),
          }, h('b', {}, String(pw.score)), T(pw.role)));
        }
      }
      else L.push(h('button', { class: 'btn small', onclick: () => { S.desc = !S.desc; renderHand(); renderActions(); } }, S.desc ? T('大→小') : T('小→大')));
      const sf = h('span', { class: 'sfpick', title: T('选出这个花色的同花顺（再点换下一个）') }, h('span', { class: 'lab' }, isEn ? 'Str. flush' : '同花顺'));
      for (let su = 0; su < 4; su++) {
        const list = straightFlushes(cards, s.level, su);
        sf.appendChild(h('button', { class: 'sfb' + (su === 1 || su === 3 ? ' red' : ''), disabled: !list.length, title: SUITS[su], 'aria-label': SUITS[su], onclick: () => pickSF(su), html: suitSvg(su) }));
      }
      if (inBar) R.push(sf); else M.push(sf);
      if (S.sel.size) {
        R.push(h('button', { class: 'btn small', title: T('把选中的牌放成一列'), onclick: groupSelected }, T('理牌')));
        R.push(h('button', { class: 'btn small', onclick: () => { S.sel.clear(); renderHand(); renderActions(); } }, T('重选')));
      }
    }
    // 受限的游客（没微信登录）：记牌器和出牌统计不给用 —— 服务端也不发数据
    // 回放：两个面板**一直开着** ⇒ 没有开关（用户要的就是看着它们更新）
    if (you() >= 0 && s.played && !s.limited && !tape) {
      R.push(h('button', { class: 'btn small' + (S.counter ? ' primary' : ''), title: T('显示其他三家还剩哪些牌'),
        onclick: () => { S.counter = !S.counter; pref.set('counter', S.counter); renderCounter(); renderActions(); } }, T('记牌器')));
      R.push(h('button', { class: 'btn small' + (S.stats ? ' primary' : ''), title: T('显示每家领出几次、出过哪些牌型'),
        onclick: () => { S.stats = !S.stats; pref.set('stats', S.stats); renderSide(); renderActions(); } }, T('出牌统计')));
    }
    // 明牌：教学模式里服务端本来就发全牌，这里是本地开关；实战模式由服务端按连接发牌
    // （只影响这个观看者，AI 始终只看到自己的牌）
    // 按钮默认隐藏（SHOW_REVEAL_BTN = false），改用热键 / 手势触发 toggleReveal()
    if (SHOW_REVEAL_BTN && !(s.mode === 'teach' && you() < 0)) {
      const on = s.mode === 'teach' ? S.reveal : !!s.revealed;
      R.push(h('button', {
        class: 'btn small' + (on ? ' primary' : ''),
        title: T('明牌：显示所有玩家手里的牌，方便观察 AI 的理牌与出牌（AI 仍然看不到别人的牌）'),
        onclick: () => {
          if (s.mode === 'teach') {
            S.reveal = !on;
            renderSeats(); renderActions(); renderHand();
          } else {
            send({ action: 'reveal', on: !on });
          }
        },
      }, on ? T('盖牌') : T('明牌')));
    }
    // landscape phones: the buttons are in the tool bar under the hand, and the player's
    // chip goes with them
    if (inBar) M.push(h('div', { class: 'play-group' }, ...(myTurn() ? [meSlot] : []), ...(timer ? [timer] : []), ...playKids));
    toolsEl.replaceChildren(h('div', { class: 'g l' }, ...L), h('div', { class: 'g m' }, ...M), h('div', { class: 'g r' }, ...R));
    toolsEl.classList.toggle('blank', !(L.length || M.length || R.length));
  }

  // The layouts on offer for this hand. Switching only reorders the display; the cards the
  // player has picked stay picked.
  function planButtons(cards, level) {
    const cands = arrangeCandidates(cards, level);
    if (!cands.find((c) => c.id === S.planId) && cands.length) {
      S.planId = cands[0].id;
      pref.set('arrangePlan', S.planId);
    }
    // the buttons are ranked by the strength of the hand the way of arranging leaves
    // (docs/card_score.md): the strongest one comes first and is the one that is picked by
    // default. The number on the button is that strength.
    const shown = [...cands].sort((a, b) => (b.power - a.power) || (b.score - a.score) || (a.order - b.order));
    return [h('span', { class: 'plans' }, ...shown.map((c) => {
      // the hint says how strong the hand is and where the points are: the positive ones and
      // the negative ones, and what they are for
      const sum = powerSummary(c.pw);
      const tip = T('{name}：牌力 {n}（正分 {pos}、负分 {neg}）', { name: T(c.label) + T(c.wild), n: c.power, pos: sum.pos, neg: sum.neg })
        + (sum.text ? '：' + sum.text : '');
      return h('button', {
      class: 'btn small' + (c.id === S.planId ? ' primary' : ''),
      title: tip,
      onclick: () => {
        S.planId = c.id;
        pref.set('arrangePlan', S.planId);
        S.arranged = null;   // a new way of arranging: the columns are worked out again
        renderHand();
        renderActions();
      },
    }, T(c.label) + T(c.wild), h('span', { class: 'sc' }, String(c.power)));
    }))];
  }

  function groupSelected() {
    if (!S.sel.size) return;
    const types = selectedTypes();
    const take = {};
    for (const t of types) take[t] = (take[t] || 0) + 1;
    S.custom = S.custom.map((g) => g.filter((t) => { if (take[t] > 0) { take[t]--; return false; } return true; })).filter((g) => g.length);
    S.custom.push(types);
    S.arranged = null;   // the player took the hand apart: the columns are worked out again
    S.sel.clear();
    renderHand();
    renderActions();
  }
  function pickSF(suit) {
    const list = straightFlushes(myHand(), S.s.level, suit);
    if (!list.length) return;
    const i = (S.sfPick[suit] || 0) % list.length;
    S.sfPick[suit] = i + 1;
    selectCards(list[i]);
  }

  // ------------------------------------------------------------ hand
  // Hand layout in the style of mobile card apps: one column per rank (or per combination after
  // 理牌), columns stand on a common baseline and grow upwards; every covered card shows a strip
  // with its rank and suit, so each card is a comfortable tap target. On a tall narrow screen
  // the columns wrap into two rows.
  function handLayout(cols) {
    // The size comes from the **room**, not from the screen: the device profile tells us
    // what kind of screen this is (phone / tablet / desktop, portrait / landscape), and the
    // room under the table tells us how much of it the hand may take.
    const vh = vp.h;
    const vw = vp.w;
    const short = vh < 560;
    const n = cols.length;
    // The room the hand has: the strip under the table.
    const W = Math.max(120, handWrap.clientWidth - 16);
    // The smallest card that is still comfortable to tap.
    const cwMin = short ? 30 : 32;
    // How many columns fit into one row (at that smallest size)?
    const perByWidth = Math.max(1, Math.floor((W - cwMin) / (cwMin * 0.78 + 4)));
    // Two rows only when the screen is tall (portrait) and one row would not fit —
    // the number of rows is **worked out**, not guessed.
    const rows = (vp.orient === 'portrait' && n > perByWidth) ? 2 : 1;
    const per = Math.ceil(n / rows);
    const rowCols = Array.from({ length: rows }, (_, r) => cols.slice(r * per, (r + 1) * per));
    const stacks = rowCols.map((rc) => Math.max(1, ...rc.map((c) => c.length)));
    // 底部这手牌**缩小一档**（约 30%）：少占纵向空间 ⇒ 桌面中央（出牌区围着中央
    // 那个矩形摆）宽敞得多。牌还是够点得着的（下限在这儿兜着）。
    // 大屏上再放大一点（手机不动：那边桌面更需要地方）—— vp.grow 就是这个倍数。
    const cap = (short ? Math.min(62, vh * 0.16) : vp.form === 'phone' ? 66 : 92) * HAND_SHRINK * (short ? 1 : vp.grow);
    let cw = Math.max(short ? 34 : 30, Math.min(cap, W / (1 + Math.max(0, per - 1) * 0.78)));
    let ch = cw * 1.4;
    let sy = ch * 0.34;
    // leave the table enough room to show everyone's plays (two bands of played cards on phones).
    // The table needs the centre rectangle and a band of played cards above and below it.
    let boardMin = short ? 112 : Math.max(220, Math.round(vp.rectH + 2 * (vp.pch + 24)));
    // landscape phones: the band of players may sit a little below the top bar (see --band)
    if (compact()) boardMin += Math.max(0, seatEls[2].offsetTop - 6);
    // landscape phones with open hands: the table also holds the band of open hands, and your own
    // play goes below it (the hand gets a little smaller instead of the band covering it)
    if (compact() && board.classList.contains('revealed') && openEl.offsetHeight) {
      const pch = parseFloat(getComputedStyle(board).getPropertyValue('--pch')) || 50;
      boardMin = Math.max(boardMin, openEl.offsetTop + openEl.offsetHeight + pch + 8);
    }
    const avail = vh - topbar.offsetHeight - (toolsEl.offsetHeight || 34) - 8 - boardMin;
    // the hand may not take more than this ⇒ what is left over goes to the table
    const maxH = Math.max((short ? 120 : 160) * HAND_SHRINK, Math.min(vh * (vh < 420 ? 0.44 : 0.48) * HAND_SHRINK, avail));
    // the second row may cover the lower part (big suit pip) of the first row's bottom cards
    let over = 0;
    const total = (c, y) => stacks.reduce((a, m) => a + c + (m - 1) * y, 0) - (rows - 1) * over * c;
    if (rows > 1 && total(ch, sy) > maxH) over = Math.min(0.45, (total(ch, sy) - maxH) / ch);
    if (total(ch, sy) > maxH) {
      const minSy = ch * 0.26;
      const free = stacks.reduce((a, m) => a + m - 1, 0);
      sy = Math.max(minSy, (maxH - total(ch, 0)) / Math.max(1, free));
      if (total(ch, sy) > maxH) {
        const k = maxH / total(ch, sy);
        cw *= k; ch *= k; sy *= k;
      }
    }
    cw = Math.round(cw); ch = Math.round(ch); sy = Math.round(sy);
    const sx = per > 1 ? Math.min(cw + 3, (W - cw) / (per - 1)) : 0;
    const rowTop = [0];
    for (let r = 1; r < rows; r++) rowTop.push(rowTop[r - 1] + ch + (stacks[r - 1] - 1) * sy - over * ch);
    const height = rowTop[rows - 1] + ch + (stacks[rows - 1] - 1) * sy;
    const width = (Math.max(...rowCols.map((rc) => rc.length)) - 1) * sx + cw;
    return { cw, ch, sx, sy, per, stacks, rowTop, height, width };
  }

  // ------------------------------------------------------------ the frozen arrangement
  //
  // The arrangement is worked out once — when the player arranges, changes the way of
  // arranging, or groups cards by hand — and then it stays as it is: while the cards are
  // played, the columns only lose the cards that were played, in the order they were
  // arranged in. A new arrangement is only made when the player asks for one (that is what
  // the player expects: what is arranged stays arranged), or when a card shows up that the
  // arrangement does not cover (the tribute changes the hand at the root).
  const arrangeKey = () => `${mateSeat()}|${S.planId}|${JSON.stringify(S.custom)}`;

  // Whose hand the area at the bottom of the table shows: the viewer's own, or — for a
  // spectator — the south player's.
  const handSeat = () => (you() >= 0 ? you() : 0);

  // The columns as they are now: the manual groups (理牌 on the selected cards) first, then
  // the arranged ones. Also the strength of the hand as it is laid out (docs/card_score.md).
  function arrangedGroups(cards) {
    const s = S.s;
    const left = {};
    for (const t of cards) left[t] = (left[t] || 0) + 1;
    const groups = [];
    const custom = [];
    for (const g of S.custom) {
      const got = [];
      for (const t of g) if (left[t] > 0) { left[t]--; got.push(t); }
      if (got.length) { custom.push(got); groups.push({ kind: '自选', cards: got }); }
    }
    S.custom = custom;
    const rest = [];
    for (const [t, k] of Object.entries(left)) for (let i = 0; i < k; i++) rest.push(+t);
    if (!S.arrange) return { groups, rest, power: null };
    // the arrangement in force: it only changes when the player asks for it (a new way of
    // arranging, or cards grouped by hand) or when a card shows up that it does not cover
    S.arranged = frozenArrange(S.arranged, arrangeKey(), S.planId, rest, s.level);
    // the columns, with the cards that were played taken out
    const sh = shrinkGroups(S.arranged.groups, rest, s.level);
    for (const g of sh.groups) groups.push(g);
    return { groups, rest: sh.miss, power: handPower(groups, s.level) };
  }

  // The strength of the hand as it is laid out (docs/card_score.md); null when the hand is
  // not arranged — there is no layout to count then.
  function handPowerNow(cards) {
    return arrangedGroups(cards).power;
  }

  // Columns to show: manual groups (理牌 on selected cards) first, then the rest either as
  // combinations (一键理牌) or by rank.
  function handColumns(cards) {
    const s = S.s;
    const { groups, rest } = arrangedGroups(cards);
    const cols = [];
    const kinds = [];
    for (const g of groups) {
      // the arranged columns keep their order (a straight has to stay 4-5-6-7-8), only the
      // manual ones are sorted
      const cs = g.kind === '自选' ? sortCards(g.cards, s.level, true) : g.cards;
      cols.push(cs);
      kinds.push(cs.length > 1 ? T(g.kind) : null);
    }
    if (!S.arrange) {
      // not arranged: the rest of the hand is shown by rank
      for (const c of columns(rest, s.level, S.desc)) { cols.push(c); kinds.push(null); }
    } else if (rest.length) {
      // the cards that no column took are shown anyway: the hand must show every card
      cols.push(sortCards(rest, s.level, true));
      kinds.push(null);
    }
    return { cols, kinds };
  }

  function renderHand() {
    const s = S.s;
    const mate = mateSeat();
    const cards = shownHand();
    const interactive = mate < 0 && you() >= 0 && myTurn();
    // 回放：底部这手牌和其它三家**同一种画法**（摊开的两行）——
    // 玩牌界面那套（竖着叠的牌列、牌型标签、拖拽选牌、换理法）在回放里用不上，
    // 回放的理法是**定的**：从出牌历史逆推出来的那一套。
    if (s && s.tape) return renderReplayHand(cards);
    handWrap.classList.remove('replay');
    hand.classList.toggle('disabled', !interactive);
    hand.classList.toggle('arranged', !!(S.arrange || S.custom.length));
    handWrap.classList.toggle('mate', mate >= 0);
    if (mate >= 0) { S.sel.clear(); S.custom = []; }
    if (!cards.length) { hand.replaceChildren(); hand.style.height = '8px'; return; }
    const ids = withIds(cards);
    const byType = {};
    for (const c of ids) (byType[c.t] = byType[c.t] || []).push(c.id);
    for (const id of [...S.sel]) if (!ids.some((c) => c.id === id)) S.sel.delete(id);
    const { cols, kinds } = handColumns(cards);
    const { cw, ch, sx, sy, per, stacks, rowTop, height, width } = handLayout(cols);
    hand.style.width = `${width}px`;
    hand.style.height = `${height}px`;
    hand.style.setProperty('--cw', `${cw}px`);
    hand.style.setProperty('--ch', `${ch}px`);
    hand.style.setProperty('--sy', `${sy}px`);
    const used = {};
    const els = [];
    cols.forEach((col, i) => {
      const row = Math.floor(i / per);
      const x = (i % per) * sx;
      const y0 = rowTop[row] + (stacks[row] - col.length) * sy;  // columns stand on the row's baseline
      col.forEach((t, j) => {
        used[t] = (used[t] || 0);
        const id = byType[t][used[t]++];
        const el = cardEl(t, { level: s.level });
        el.dataset.id = id;
        el.dataset.col = i;
        el.style.left = `${x}px`;
        el.style.top = `${y0 + j * sy}px`;
        el.style.zIndex = String(row * 1000 + i * 10 + j + 1);
        if (S.sel.has(id)) el.classList.add('sel');
        if (kinds[i] && j === col.length - 1) el.dataset.group = kinds[i];
        els.push(el);
      });
    });
    hand.replaceChildren(...els);
    S.layout = { cw, ch };
    placeToasts();  // the hand's height decides where the table ends
  }

  // 录像回放时底部这手牌：和其它三家**一模一样**的摊法（最多两行）。
  // 回放里没有拖拽、没有选牌、没有换理法 —— 理法是从出牌历史逆推出来的那一套，
  // 全程不变。
  function renderReplayHand(cards) {
    const s = S.s;
    handWrap.classList.add('replay');
    handWrap.classList.remove('mate');
    S.sel.clear();
    S.custom = [];
    // 回放：南家（就是屏幕下面那家）的手牌也是复选框管着的
    if (!cards.length || !handVisible(handSeat())) { handReplay.replaceChildren(); return; }
    // the same columns as the other three (the inverse of the play history, or — until the
    // history arrives — the columns of the hand the round started with)
    const { groups, miss } = handColumnsOf(handSeat(), cards, s.level);
    const width = Math.max(200, handWrap.clientWidth - 16);
    // 底部这手牌**放大到出牌区那么大**（用户 2026-12-20）：牌距和行宽都按那个
    // 大小算 —— CSS 里 .replay-hand 把 --mcw / --mch 换成了出牌区的大小。
    const { rows, adv } = splitRows(groups, width, cardWidth(handReplay));
    const lines = [];
    for (const cols of rows) {
      const line = h('div', { class: 'mini-row' });
      line.style.setProperty('--adv', `${adv}px`);
      for (const el of columnCards(cols, s.level, { end: true, size: 'p' })) line.appendChild(el);
      lines.push(line);
    }
    // the cards that no column took (the tribute moved one): they go on the last line
    if (miss.length) {
      const line = lines[lines.length - 1] || h('div', { class: 'mini-row' });
      for (const t of miss) line.appendChild(cardEl(t, { level: s.level, size: 'p' }));
      if (!lines.length) lines.push(line);
    }
    handReplay.replaceChildren(...lines);
    placeToasts();  // the hand's height decides where the table ends
  }

  // drag-select
  let drag = null;
  function cardFromPoint(x, y) {
    const el = document.elementFromPoint(x, y);
    const c = el && el.closest ? el.closest('.hand .card') : null;
    return c && hand.contains(c) ? c : null;
  }
  function setSel(el, on) {
    const id = el.dataset.id;
    if (!id) return;
    if (on) S.sel.add(id); else S.sel.delete(id);
    el.classList.toggle('sel', on);
  }
  hand.addEventListener('pointerdown', (e) => {
    if (you() < 0 || mateSeat() >= 0) return;  // read-only: a spectator, or the partner's hand
    const c = cardFromPoint(e.clientX, e.clientY);
    if (!c) return;
    e.preventDefault();
    const on = !S.sel.has(c.dataset.id);
    const now = Date.now();
    S.tap2 = S.tap1 && S.tap1.id === c.dataset.id && now - S.tap1.t < 450;  // second tap on the same card
    S.tap1 = { id: c.dataset.id, t: now };
    drag = { on, touched: new Set([c.dataset.id]) };
    setSel(c, on);
    sound.select();
    hand.setPointerCapture && hand.setPointerCapture(e.pointerId);
  });
  hand.addEventListener('pointermove', (e) => {
    if (!drag) return;
    const c = cardFromPoint(e.clientX, e.clientY);
    if (c && !drag.touched.has(c.dataset.id)) {
      drag.touched.add(c.dataset.id);
      setSel(c, drag.on);
      sound.select();
    }
  });
  const endDrag = () => { if (drag) { drag = null; renderActions(); } };
  hand.addEventListener('pointerup', endDrag);
  hand.addEventListener('pointercancel', endDrag);
  hand.addEventListener('dblclick', (e) => {
    const c = cardFromPoint(e.clientX, e.clientY);
    // two quick taps on two different cards of one column are two selections, not a double tap
    if (mateSeat() >= 0) return;
    if (!c || !S.tap2 || (S.tap1 && S.tap1.id !== c.dataset.id)) return;
    S.tap2 = false;
    const col = c.dataset.col;
    const all = [...hand.querySelectorAll(`.card[data-col="${col}"]`)];
    const on = !all.every((x) => S.sel.has(x.dataset.id));
    all.forEach((x) => setSel(x, on));
    renderActions();
  });
  hand.addEventListener('contextmenu', (e) => { e.preventDefault(); S.sel.clear(); renderHand(); renderActions(); });

  function selectedTypes() {
    return [...S.sel].map((id) => +id.split(':')[0]);
  }
  function doPlay() {
    if (!S.sel.size) return;
    S.busy = true;
    renderActions();
    send({ action: 'play', cards: selectedTypes() });
  }
  function doPass() {
    S.busy = true;
    S.sel.clear();
    renderHand();
    renderActions();
    send({ action: 'pass' });
  }
  function doReturn() {
    const t = selectedTypes();
    if (t.length !== 1) return toast(T('请选择一张牌'), 'err');
    S.busy = true;
    renderActions();
    send({ action: 'return', card: t[0] });
  }
  function selectCards(types) {
    S.sel.clear();
    const els = [...hand.querySelectorAll('.card')];
    for (const t of types) {
      const el = els.find((x) => +x.dataset.t === t && !S.sel.has(x.dataset.id));
      if (el) S.sel.add(el.dataset.id);
    }
    renderHand();
    renderActions();
  }

  // ------------------------------------------------------------ side panel (hints)
  function renderSide() {
    // the play statistics have a button of their own (出牌统计), next to the counter's
    // 回放：出牌统计**一直开着**（回放就是来看牌的），每一手都在更新
    const tape = !!(S.s && S.s.tape);
    const tbl = ((S.stats || tape) && (you() >= 0 || tape)) ? playTable() : null;
    let hints = null;
    if (S.hints && myTurn()) {
      const s = S.s;
      const box = h('div', { class: 'hints' }, h('h3', {}, h('span', {}, S.s && S.s.think === 'deep' ? T('AI 建议（推演后的期望升级数）') : T('AI 建议（期望升级数）')), h('button', { class: 'btn small', onclick: () => { S.hints = null; renderSide(); } }, T('收起'))));
      S.hints.forEach((m, i) => {
        const v = Math.max(-3, Math.min(3, m.q));
        const w = Math.abs(v) / 3 * 50;
        const bar = h('i', { style: { width: `${w}%`, left: v >= 0 ? '50%' : `${50 - w}%`, background: v >= 0 ? 'var(--brass)' : 'var(--cinnabar-hi)' } });
        const mini = h('div', { class: 'mini' });
        for (const c of sortCards(m.cards, s.level)) mini.appendChild(cardEl(c, { level: s.level, size: 'm' }));
        box.appendChild(h('div', { class: 'hint-row' + (i === 0 ? ' best' : ''), onclick: () => (m.kind === 0 ? doPass() : selectCards(m.cards)) },
          h('span', { class: 'd' }, tr(m.desc)), h('span', { class: 'v' }, (m.q >= 0 ? '+' : '') + m.q.toFixed(2)),
          m.cards.length ? mini : null, h('div', { class: 'bar' }, bar)));
      });
      const below = handWrap.offsetHeight + toolsEl.offsetHeight + 8;
      // never taller than the space between the top bar and the hand (short phone screens: a
      // compact list that scrolls)
      box.style.maxHeight = `${Math.max(72, Math.min(board.offsetHeight + 40, vp.h - below - topbar.offsetHeight - 4))}px`;
      box.style.overflow = 'auto';
      hints = box;
    }
    if (!tbl && !hints) { side.replaceChildren(); side.style.bottom = ''; return; }
    const below = handWrap.offsetHeight + toolsEl.offsetHeight + 8;
    side.style.bottom = `${below}px`;
    side.replaceChildren(...(tbl ? [tbl] : []), ...(hints ? [hints] : []));
    // the table takes its room from the hints, not the other way round
    if (tbl && hints) {
      const room = Math.max(72, Math.min(board.offsetHeight + 40, vp.h - below - topbar.offsetHeight - 4));
      hints.style.maxHeight = `${Math.max(72, room - tbl.offsetHeight)}px`;
    }
  }

  // The card counter's table: how many times each player led this round and how many
  // combinations of each kind they played. The rows are in the order of the seats on the
  // table (下 / 右 / 上 / 左 from where you sit), so a row is a seat.
  function playTable() {
    const s = S.s;
    if (!s || !s.leads || !s.kind_counts || s.status !== 'playing') return null;
    // 收起来了 ⇒ 面板上只剩标题和那个小箭头（表格不画了，也不占地方了）
    const folded = !!S.statsFold;
    const foldBtn = h('button', {
      class: 'panel-toggle plays-toggle' + (folded ? ' folded' : ''),
      title: folded ? T('展开出牌统计') : T('折叠出牌统计'),
      'aria-label': folded ? T('展开出牌统计') : T('折叠出牌统计'),
      'aria-expanded': folded ? 'false' : 'true',
      onclick: () => toggleStatsFold(),
      html: FOLD_ICON,
    });
    const box = h('div', { class: 'plays' + (folded ? ' folded' : '') },
      h('h3', {}, h('span', {}, T('出牌统计')), foldBtn));
    if (folded) return box;
    const head = h('tr', {},
      h('th', { class: 'corner', title: T('玩家') }),      // the corner: the player names sit here
      h('th', { title: T('领出次数：这一局里第一个出牌的人') }, T('领出')),
      ...PLAY_COLUMNS.map((c) => h('th', {}, T(c.label))));
    const rows = [];
    for (let r = 0; r < 4; r++) {
      const p = (base() + r) % 4;
      const mine = r === 0 && you() >= 0;
      const nums = playedKinds(s.kind_counts[p]);
      rows.push(h('tr', { class: mine ? 'ours' : '' },
        h('th', { title: nameOf(p) }, nameOf(p)),
        h('td', { class: 'lead' }, String(s.leads[p] || 0)),
        ...nums.map((n) => h('td', {}, n ? String(n) : ''))));
    }
    box.append(
      // the tribute of this round: the cards that were paid and returned, and who leads
      tributeBox(s, nameOf),
      h('table', {}, h('thead', {}, head), h('tbody', {}, ...rows)));
    return box;
  }

  // 出牌统计：收起来 / 展开（这个面板比记牌器还高，小屏幕上更占地方）
  function toggleStatsFold() {
    S.statsFold = !S.statsFold;
    pref.set('statsFold', S.statsFold);
    renderSide();
  }

  function showReview(rv) {
    if (!rv || rv.rank == null) return;
    const node = rv.rank === 1
      ? h('span', {}, T('AI 点评：与 AI 首选一致（共 {total} 种出法）', { total: rv.total }))
      : rv.searched === false
        ? h('span', {}, T('AI 点评：这一手不在 AI 重点推演的几手之内（AI 估计 {q}）；AI 首选「{best}」期望 {bq}', { q: fmt(rv.chosen_q), best: tr(rv.best.desc), bq: fmt(rv.best.q) }))
        : h('span', {}, T('AI 点评：你的出法在 {total} 种中排第 {rank}，期望 {q}；AI 首选「{best}」期望 {bq}', { total: rv.total, rank: rv.rank, q: fmt(rv.chosen_q), best: tr(rv.best.desc), bq: fmt(rv.best.q) }));
    toast(node, '', 5200);
  }
  const fmt = (q) => (q == null ? '—' : (q >= 0 ? '+' : '') + q.toFixed(2));

  function chooseDialog(options) {
    const s = S.s;
    const box = h('div', {}, h('h2', {}, T('选择牌型')), h('div', { class: 'sub' }, T('这手牌可以有多种打法')));
    const list = h('div', { class: 'result-list' });
    let m;
    for (const o of options) {
      list.appendChild(h('button', { class: 'btn', style: { width: '100%' }, onclick: () => { m.close(); S.busy = true; renderActions(); send({ action: 'play', cards: o.cards, kind: o.kind, key: o.key }); } }, tr(o.desc)));
    }
    box.append(list, h('div', { class: 'actions' }, h('button', { class: 'btn small', onclick: () => m.close() }, T('取消'))));
    m = modal(box, { onClose: () => {} });
    void s;
  }

  // ------------------------------------------------------------ result modal
  // The ESC key of the 「回放完成」 screen (it closes the screen ⇒ back to the home page)
  let resultKeyHandler = null;
  function showResult() {
    const s = S.s;
    if (!s || !s.result) return;
    if (S.modal) S.modal.close();
    if (resultKeyHandler) { document.removeEventListener('keydown', resultKeyHandler); resultKeyHandler = null; }
    const r = s.result;
    const ot = ourTeam();
    const weWin = r.win_team === ot;
    // 录像回放完了：这一屏就是「完成界面」—— 没有「下一局」（不自动开下一局），
    // 关掉它就回首页（不去别的对局）。
    const playback = !!s.tape;
    const box = h('div');
    // the comment on this round. The same box every time the dialog is rebuilt, so that
    // what is typed is not thrown away when a new state comes in.
    if (!S.commentBox) {
      S.commentBox = createCommentBox({ room: roomId, token: seat.token });
    }
    const ta = S.commentBox.ta;
    const fill = () => {
      const s2 = S.s;
      const rr = s2.result || r;
      const title = rr.match_over && s2.length === 'full' ? (weWin ? T('我方过 A，赢下整场！') : T('对方过 A，赢下整场')) : (weWin ? (rr.gain === 3 ? T('我方双上！') : T('我方赢了这一局')) : (rr.gain === 3 ? T('对方双上') : T('对方赢了这一局')));
      const rows = h('div', { class: 'result-list' });
      rr.order.forEach((p, i) => {
        const place = i < 3 || s2.finished.includes(p) ? PLACE[i] : PLACE[3];
        rows.appendChild(h('div', { class: 'result-row' + (p % 2 === ot ? ' ours' : '') },
          h('span', { class: 'pl' }, rr.gain === 3 && i >= 2 ? T('下游') : T(place)),
          h('span', {}, nameOf(p), h('span', { class: 'rd' }, p % 2 === ot ? T('  我方') : T('  对方'))),
          h('span', { class: 'rd' }, p === you() ? T('你') : '')));
      });
      const wt = rr.win_team;
      let change;
      const scoreLine = rr.score != null
        ? h('div', { class: 'scoreline' }, h('span', {}, T('底分 {n}', { n: rr.gain })), h('span', { class: 'x' }, '×'), h('span', {}, T('倍数 {n}', { n: s2.multiplier })), h('span', { class: 'x' }, '='),
          h('b', { class: weWin ? '' : 'neg' }, T('{sign}{n} 分', { sign: weWin ? '+' : '-', n: rr.score })))
        : null;
      const upText = () => (wt === ot ? T('我方升 {n} 级', { n: rr.gain }) : T('对方升 {n} 级', { n: rr.gain }));
      if (s2.length === 'quick') {
        change = h('div', {}, scoreLine, h('div', { class: 'sub' }, rr.score != null
          ? T('总积分 {a} : {b}', { a: s2.points[ot], b: s2.points[1 - ot] })
          : (weWin ? T('我方 +{n} 分　总积分 {a} : {b}', { n: rr.gain, a: s2.points[ot], b: s2.points[1 - ot] })
            : T('对方 +{n} 分　总积分 {a} : {b}', { n: rr.gain, a: s2.points[ot], b: s2.points[1 - ot] }))));
      } else if (scoreLine) {
        change = h('div', {},
          h('div', { class: 'lvchange' }, h('span', {}, RANKS[rr.before[wt]]), h('span', { class: 'arrow' }, upText()), h('span', { class: 'to' }, RANKS[rr.after[wt]])),
          scoreLine, h('div', { class: 'sub' }, T('总分 {a} : {b}', { a: s2.totals[ot], b: s2.totals[1 - ot] })));
      } else {
        change = h('div', {},
          h('div', { class: 'lvchange' }, h('span', {}, RANKS[rr.before[wt]]), h('span', { class: 'arrow' }, upText()), h('span', { class: 'to' }, RANKS[rr.after[wt]])),
          rr.a_reset ? h('div', { class: 'sub' }, T('打 A 三次未过，退回打 2')) : null);
      }
      const readyHumans = s2.seats.filter((x) => x.kind === 'human');
      const waiting = readyHumans.filter((x) => !x.ready).map((x) => tr(x.name));
      const meReady = you() >= 0 && s2.seats[you()].ready;
      const btnText = rr.match_over && s2.length === 'full' ? T('再来一场') : T('下一局');
      // the dialog is rebuilt on every state change: remember whether the player was
      // typing, so that the caret stays where it was
      const hadFocus = document.activeElement === ta;
      box.replaceChildren(...[
        rr.match_over && s2.length === 'full' ? h('div', { class: 'win-banner' }, weWin ? T('胜') : T('负')) : null,
        h('h2', {}, title),
        h('div', { class: 'sub' }, playback ? T('录像放完了。') : T('本局打 {r}', { r: RANKS[s2.level] })),
        rows, change,
        (you() >= 0 || S.canManage) ? S.commentBox.el : null,
        h('div', { class: 'actions' },
          !playback && you() >= 0 ? h('button', { class: 'btn primary', disabled: meReady, onclick: () => { saveComment(); send({ action: 'ready' }); } }, meReady ? T('已准备') : btnText) : null,
          canReview() ? h('button', { class: 'btn', onclick: () => reviewEnded() }, T('复盘')) : null,
          canReplay() ? h('button', { class: 'btn', onclick: () => openReplay(true) }, T('重玩这局')) : null,
          h('button', { class: 'btn' + (playback ? ' primary' : ''), onclick: playback ? goHome : leave }, playback ? T('回首页') : T('离开'))),
        waiting.length && (meReady || you() < 0) ? h('div', { class: 'sub', style: { marginTop: '10px' } }, T('等待：{names}', { names: waiting.join(T('、')) })) : null,
      ].filter(Boolean));
      if (hadFocus) { ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length); }
    };
    fill();
    // closing the dialog puts what was written into the record file of the round
    // 回放完了：这一屏点外面不关，只能点右上角的 ✕ 或者「回首页」
    S.modal = modal(box, { onClose: () => saveComment(), dismissible: !playback });
    S.modal.update = fill;
    if (playback) {
      const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
      S.modal.el.querySelector('.modal').appendChild(closeBtn);
      closeBtn.onclick = goHome;
      resultKeyHandler = (e) => {
        if (e.key === 'Escape' || e.key === 'Esc') { e.preventDefault(); goHome(); }
      };
      document.addEventListener('keydown', resultKeyHandler);
    }
    if (weWin) sound.win(); else sound.lose();
  }

  // 回放完了：关掉「完成」那一屏 ⇒ 回首页（不去别的对局，也不自动开下一局）
  function goHome() {
    if (resultKeyHandler) { document.removeEventListener('keydown', resultKeyHandler); resultKeyHandler = null; }
    if (S.modal) { S.modal.close(); S.modal = null; }
    location.hash = '#/';
  }

  // 回放放完了（这一局没有结果，比如录像是断的）：给一屏「回放完成」，
  // 关掉它回首页 —— 和有结果时的那一屏一样。
  function showTapeDone() {
    if (S.tapeDoneShown) return;
    S.tapeDoneShown = true;
    const box = h('div', {},
      h('h2', {}, T('回放完成')),
      h('div', { class: 'sub' }, T('录像放完了。')),
      h('div', { class: 'actions' },
        h('button', { class: 'btn primary', onclick: goHome }, T('回首页'))));
    const m = modal(box, { dismissible: false });
    S.modal = m;
    const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
    m.el.querySelector('.modal').appendChild(closeBtn);
    closeBtn.onclick = goHome;
    resultKeyHandler = (e) => {
      if (e.key === 'Escape' || e.key === 'Esc') { e.preventDefault(); goHome(); }
    };
    document.addEventListener('keydown', resultKeyHandler);
  }

  // The comment on the round that just ended: it goes into the record file of that round.
  // An empty box is not saved at all.
  function saveComment() {
    if (S.commentBox) S.commentBox.save();
  }

  // ------------------------------------------------------------ animations
  function captureHandRects(cards) {
    const els = [...hand.querySelectorAll('.card')];
    const out = {};
    const used = new Set();
    for (const t of cards) {
      const el = els.find((x) => +x.dataset.t === t && x.classList.contains('sel') && !used.has(x)) || els.find((x) => +x.dataset.t === t && !used.has(x));
      if (el) { used.add(el); (out[t] = out[t] || []).push(el.getBoundingClientRect()); }
    }
    return out;
  }

  function seatCenter(p) {
    const el = seatEls[relOf(p)];
    const av = el.querySelector('.avatar') || el;
    const r = av.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2 };
  }

  function animateEvent(ev, prev, flyFrom) {
    if (!ev || !ev.type) return;
    if (ev.type === 'play') {
      sound.play();
      const z = zoneEls[relOf(ev.player)];
      const cardsEls = [...z.querySelectorAll('.card')];
      if (flyFrom && Object.keys(flyFrom).length) {
        const pool = Object.fromEntries(Object.entries(flyFrom).map(([k, v]) => [k, [...v]]));
        for (const el of cardsEls) {
          const list = pool[el.dataset.t];
          const from = list && list.shift();
          if (!from) continue;
          const to = el.getBoundingClientRect();
          const dx = from.left + from.width / 2 - (to.left + to.width / 2);
          const dy = from.top + from.height / 2 - (to.top + to.height / 2);
          const sc = from.width / to.width;
          el.animate([{ transform: `translate(${dx}px, ${dy}px) scale(${sc})` }, { transform: 'none' }], { duration: 320, easing: 'cubic-bezier(.2,.8,.3,1)' });
        }
      } else {
        const c = seatCenter(ev.player);
        const zr = z.getBoundingClientRect();
        const dx = c.x - (zr.left + zr.width / 2);
        const dy = c.y - (zr.top + zr.height / 2);
        cardsEls.forEach((el, i) => el.animate([{ transform: `translate(${dx}px, ${dy}px) scale(.45)`, opacity: 0.2 }, { transform: 'none', opacity: 1 }], { duration: 360, delay: i * 18, easing: 'cubic-bezier(.2,.8,.3,1)', fill: 'backwards' }));
      }
      if (ev.bomb) boom(T(BOMB_WORD[ev.kind] || BOMB_WORD[8]));
      if (ev.how === 'sys_pass') toast(T('{name} 超时，系统代过牌（未使用 AI 决策）', { name: nameOf(ev.player) }), 'err');
      else if (ev.how === 'sys_min') toast(T('{name} 超时，系统代出最小的一手牌（未使用 AI 决策）', { name: nameOf(ev.player) }), 'err');
      if (ev.finished) {
        const place = S.s.finished.indexOf(ev.player);
        if (place >= 0) toast(T('{name} 出完了：{place}', { name: nameOf(ev.player), place: T(PLACE[place]) }));
      }
    } else if (ev.type === 'pass') {
      sound.pass();
      if (ev.how === 'noplay') toast(T('你没有能管上的牌，已自动过牌'), '');
      else if (ev.how === 'sys_pass') toast(T('{name} 超时，系统代过牌（未使用 AI 决策）', { name: nameOf(ev.player) }), 'err');
    } else if (ev.type === 'deal') {
      animateDeal();
    } else if (ev.type === 'tribute') {
      const trib = (S.s.tribute || []).filter((t) => !t.is_return);
      if (S.s.anti_tribute) toast(T('抗贡！进贡方持有两张大王，免进贡'));
      trib.forEach((t, i) => setTimeout(() => flyCard(t.card, t.from, t.to), i * 350));
    } else if (ev.type === 'return') {
      flyCard(ev.card, ev.from, ev.to);
      if (ev.how === 'sys_return') toast(T('{name} 超时，系统代还贡', { name: nameOf(ev.from) }), 'err');
    }
  }

  function flyCard(t, from, to) {
    const a = seatCenter(from);
    const b = seatCenter(to);
    const el = cardEl(t, { level: S.s.level, size: 'p' });
    el.classList.add('flycard');
    el.style.left = `${a.x - 23}px`;
    el.style.top = `${a.y - 32}px`;
    document.body.appendChild(el);
    sound.play();
    requestAnimationFrame(() => requestAnimationFrame(() => { el.style.transform = `translate(${b.x - a.x}px, ${b.y - a.y}px) rotate(8deg)`; }));
    setTimeout(() => { el.style.opacity = '0'; }, 900);
    setTimeout(() => el.remove(), 1500);
  }

  function animateDeal() {
    sound.deal();
    const hr = hand.getBoundingClientRect();
    const cx = vp.w / 2;
    const cy = vp.h * 0.4;
    [...hand.querySelectorAll('.card')].forEach((el, i) => {
      const r = el.getBoundingClientRect();
      el.style.setProperty('--dx', `${cx - r.left - r.width / 2}px`);
      el.style.setProperty('--dy', `${cy - r.top - r.height / 2}px`);
      el.style.animationDelay = `${i * 22}ms`;
      el.classList.add('dealing');
      setTimeout(() => el.classList.remove('dealing'), 600 + i * 22);
    });
    void hr;
  }

  function boom(word) {
    sound.bomb();
    const layer = h('div', { class: 'boom' }, h('div', { class: 'flash' }), h('div', { class: 'word' }, word));
    document.body.appendChild(layer);
    root.classList.remove('shake');
    void root.offsetWidth;
    root.classList.add('shake');
    setTimeout(() => layer.remove(), 1200);
    setTimeout(() => root.classList.remove('shake'), 600);
  }

  // ------------------------------------------------------------ timer loop
  function tick() {
    S.raf = requestAnimationFrame(tick);
    const s = S.s;
    if (!s || !s.deadline || s.phase >= 2) return;
    const now = Date.now() + S.offset;
    const remain = Math.max(0, (s.deadline - now) / 1000);
    const total = s.timeout > 0 ? s.timeout : 20;
    const ring = seatEls[relOf(s.current)].querySelector('.ring');
    if (ring) {
      const fg = ring.querySelector('.fg');
      const c = 2 * Math.PI * 30;
      fg.setAttribute('stroke-dashoffset', String(c * (1 - remain / total)));
      ring.classList.toggle('warn', remain <= 5);
    }
    const tt = document.getElementById('timer');
    if (tt) {
      const secs = Math.ceil(remain);
      tt.textContent = String(secs);
      tt.classList.toggle('warn', remain <= 5);
      if (myTurn() && remain <= 5 && secs !== S.lastTick && secs > 0) { S.lastTick = secs; sound.tick(); }
    }
  }
  S.raf = requestAnimationFrame(tick);

  // ------------------------------------------------------------ misc
  function redealTable() {
    if (S.s && S.s.limited) return;      // 受限的游客：不能重新发牌
    const box = h('div', {}, h('h2', {}, T('重新发牌？')), h('div', { class: 'sub' }, T('不满意当前发到手的牌，要求重新发牌')));
    const m = modal(box, { onClose: () => {} });
    box.appendChild(h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn primary', onclick: () => { m.close(); send({ action: 'redeal' }); } }, T('确认'))));
  }

  // 重玩之前先分配手牌：让服务端把这一局的手牌发过来，面板拿到手牌才开。
  // `ended` 是刚打完的那一局（结算弹窗里的那个键），否则是正在打的这一局。
  function openReplay(ended) {
    if (S.s && S.s.limited) return;      // 受限的游客：不能重玩这局
    if (S.modal) { S.modal.close(); S.modal = null; }  // the result dialog makes way for the panel
    send({ action: 'swap_open', ended: !!ended });
  }

  // 复盘: look at the round that just ended — the hands at the start, every play of the
  // round and the result (the same window as the saved rounds, but nothing is written
  // to a file).
  function canReview() { return you() >= 0 || !!S.canManage; }

  async function reviewEnded() {
    try {
      const rec = await api.post('/api/room/review', { room: roomId, token: seat.token });
      if (S.reviewModal) { S.reviewModal.close(); S.reviewModal = null; }
      S.reviewModal = openReview(rec, { roomId: roomId, token: seat.token });
    } catch (e) {
      toast(tr(e.message), 'err');
    }
  }

  // What an AI played and why: the button next to its avatar opens this.
  function showAiLog(seat, log, recName, shown) {
    const s = S.s;
    const isTape = !!(s && s.tape);
    // 回放时，录像里的那个人的名字才是对的（桌上的座位名是现在这张桌的）
    const name = recName ? tr(recName) : nameOf(seat);
    // 播放进度：回放已经放到第几手（决策的序号 i 就是第几手，0 起）
    const step = isTape ? (shown || 0) : 0;
    const box = h('div');
    box.appendChild(h('h2', {}, T('{name} 的出牌记录', { name })));
    box.appendChild(h('div', { class: 'sub' }, isTape
      ? T('录像回放：这是当时 AI 这么出的原因（回放已放到第 {n} 手）。', { n: step })
      : T('每一手牌和 AI 这么出的原因。')));
    // 回放时标出「现在放到哪儿」：已经放过的和还没放到的分开，当前那手标出来
    if (isTape) {
      box.appendChild(h('div', { class: 'ai-step' },
        h('span', { class: 'ai-step-now' }, T('当前：第 {n} 手', { n: step })),
        h('span', { class: 'dim' }, T('（回放暂停着看；关掉窗口才能继续放）'))));
    }
    const list = h('div', { class: 'result-list' });
    const entries = (log || []).slice().reverse();
    if (!entries.length) {
      // 回放时窗口是空的，多半是这一局本来就没有 AI 的决策（老版本记的牌局，
      // 或者这一局没有 AI 参与）—— 说清楚，别让人以为功能坏了
      list.appendChild(h('div', { class: 'muted' }, isTape
        ? T('这一局没有留下 AI 的决策记录（老版本记的牌局，或这一局没有 AI 参与）。')
        : T('还没有出牌记录。')));
    }
    for (const e of entries) {
      // 已经放过的手数（i 是这一手在整局里的序号，0 起）
      const i = e.i || 0;
      const now = isTape && i === step - 1;      // 回放现在放到的这一手
      const past = isTape && i < step - 1;       // 已经放过的
      const row = h('div', { class: 'ai-decision' + (now ? ' now' : '') + (isTape && !past && !now ? ' future' : '') });
      // 第几轮 · 第几手
      row.appendChild(h('div', { class: 'ai-when' },
        T('第 {t} 轮 · 第 {n} 手', { t: e.trick || 1, n: i + 1 }),
        now ? h('span', { class: 'ai-now-tag' }, T('回放中')) : null));
      // 出了什么：文字说（不画牌）
      row.appendChild(h('div', { class: 'ai-move' }, aiMoveText(e, s ? s.level : 0)));
      // the conclusion, the numbers behind it and what else the AI weighed
      const why = h('div', { class: 'ai-why' });
      const lines = whyLines(e);
      lines.forEach((line, i) => {
        why.appendChild(h('div', { class: i === 0 ? 'why-lead' : (i === 1 ? 'why-line' : 'why-alt') }, line));
      });
      row.appendChild(why);
      list.appendChild(row);
    }
    box.appendChild(list);
    box.appendChild(h('div', { class: 'actions' }, h('button', { class: 'btn', onclick: () => m.close() }, T('关闭'))));
    const m = modal(box, { onClose: () => { S.aiLogWin = null; } });
    S.aiLogWin = m;   // 窗口开着的时候回放别动（空格键也是）
    // 右上角的 ✕：在窗口的上沿（跟复盘窗口一样），不用滚到底下找「关闭」
    const closeBtn = h('button', { class: 'modal-x', title: T('关闭'), 'aria-label': T('关闭') }, '✕');
    m.el.querySelector('.modal').appendChild(closeBtn);
    closeBtn.onclick = () => m.close();
  }

  // 出的牌用文字说：牌型 + 牌点数花色；没出就是「过」
  function aiMoveText(e, level) {
    const mv = (e || {}).move || {};
    const cards = mv.cards || [];
    if (!cards.length) return T('过');
    const names = sortCards(cards, level).map((c) => cardName(c)).join(' ');
    return T('{desc}：{cards}', { desc: tr(mv.desc || ''), cards: names });
  }

  function showHelp() {
    const lv = S.s ? RANKS[S.s.level] : '2';
    const row = (a, b) => h('div', { class: 'result-row', style: { gridTemplateColumns: isEn ? '7.5em 1fr' : '6em 1fr' } }, h('span', { class: 'pl' }, a), h('span', { class: 'rd', style: { color: 'var(--text)' } }, b));
    const box = h('div', {},
      h('h2', {}, T('规则速查')),
      h('div', { class: 'sub' }, T('本局打 {r}：{r} 排在 A 之上，红桃 {r} 是逢人配，可以当除王以外的任何牌', { r: lv })),
      h('div', { class: 'result-list' },
        row(T('单张对子'), T('大王 > 小王 > 级牌 > A > K … > 2')),
        row(T('三带二'), T('三张同点带一对，比三张的大小')),
        row(T('顺子'), T('正好 5 张，A2345 最小、10JQKA 最大')),
        row(T('三连对'), T('3 个连续对子，如 334455')),
        row(T('钢板'), T('2 个连续三张，如 333444')),
        row(T('炸弹'), T('天王炸 > 6 张以上炸弹 > 同花顺 > 5 张炸弹 > 4 张炸弹')),
        row(T('接风'), T('出完最后一手牌没人要时，由队友接着出')),
        row(T('升级'), T('双上升 3 级，队友三游升 2 级，队友末游升 1 级'))),
      h('div', { class: 'sub', style: { marginTop: '14px', textAlign: 'left' } },
        T('理牌的六种排法（点“理牌”以后，左边一排按钮可以换）：')),
      h('div', { class: 'result-list' },
        row(T('多炸弹'), T('按点数聚拢，炸弹排最前：三张、对子依次，看哪些点数还差一张就能炸')),
        row(T('多同花'), T('每门花色能成的同花顺抽出来放最前，剩下的按点数分列')),
        row(T('多牌型'), T('按牌型分列：炸弹、同花顺、钢板、三连对、顺子、三带二、三张、对子、单张各一列')),
        row(T('少单张'), T('同样按牌型分列，但尽量少留单牌：连牌可以拆对子，必要时连炸弹也拆')),
        row(T('排大小'), T('按牌力分三档：大牌、中牌、小牌，档内从大到小，一列最多 6 张（只是看牌，不是出牌）')),
        row(T('排花色'), T('按花色分列：一门花色一列，该花色的同花顺抽出来，大小王各占一列'))),
      h('div', { class: 'sub', style: { marginTop: '14px', textAlign: 'left' } },
        T('牌桌上的操作（顶栏那一排，从左到右）：')),
      h('div', { class: 'result-list' },
        row(T('🎲 重新发牌'), T('这一局不要了，在同一个级别上重新发牌')),
        row(T('🔄 重玩这局'), T('重打这一局：**先分配手牌**（北/南/西/东 四个入口，选一个位置用谁的手牌），分好了才重打。手牌没动过就是原样重打；换了手牌则别的玩家要点头，进贡/还贡按新手牌重做一遍'))),
      h('div', { class: 'actions' }, h('button', { class: 'btn primary', onclick: () => m.close() }, T('知道了'))));
    const m = modal(box, { onClose: () => {} });
  }

  function leave() {
    const s = S.s;
    closePlays();   // 「出过的牌」的小窗口别留在屏幕上
    let sub = T('之后可以从首页回到这张牌桌。');
    if (s && you() >= 0 && s.status === 'playing') {
      const others = s.seats.some((st, i) => i !== you() && st.kind === 'human' && st.connected);
      sub = others ? T('其他玩家会接着打，轮到你时牌桌会等你回来（不会有人替你出牌）。之后从首页“回到座位”接着打。')
        : T('牌桌会暂停，之后从首页“回到座位”，从原处接着打。');
    } else if (s && you() < 0 && !s.seats.some((st) => st.kind === 'human')) {
      sub = T('没人观战时这桌会暂停，之后从首页“观战”接着看。');
    }
    const box = h('div', {}, h('h2', {}, T('离开牌桌？')), h('div', { class: 'sub' }, sub));
    let m;
    box.appendChild(h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('留下')),
      h('button', { class: 'btn primary', onclick: () => { m.close(); location.hash = '#/'; } }, T('离开')),
      canEnd() ? h('button', { class: 'btn danger', onclick: () => { m.close(); endTable(); } }, T('结束牌桌')) : null));
    m = modal(box, { onClose: () => {} });
  }

  // the host, or the device that opened this table, or the system administrator can end it for good
  function canEnd() { return !!S.canClose; }
  // ... and it can also play the round that just ended again (to compare the AI's thinking)
  function canReplay() {
    // 受限的游客（没微信登录）不能重玩这局
    if (!S.s || S.s.status !== 'playing' || S.s.limited || S.s.tape) return false;
    // 桌上的**任意**真人玩家都能发起（不只房主）：原样重玩还是房主的特权
    // （服务端说了算），换了手牌则要别的玩家点头。
    return you() >= 0 || !!S.canManage;
  }
  // 换牌重玩：重新分配这一局的手牌再打一遍。
  // 桌上的**任意**真人玩家都能发起（不只房主），别的真人玩家要点头同意。
  function canSwap() {
    // 受限的游客（没微信登录）不能换牌重玩
    return you() >= 0 && !!S.s && S.s.status === 'playing' && !S.s.limited && !!S.s.can_swap;
  }
  function loadPerm() {
    api.get('/api/room' + (roomId ? '?id=' + encodeURIComponent(roomId) : '')).then((r) => {
      S.canManage = !!r.can_manage;
      // can_close 是新加的字段（服务端说了算）；旧服务端没有它 ⇒ 房主照旧能关
      S.canClose = !!(r.can_close || r.can_manage);
      if (S.s) render();
    }).catch(() => {});
  }
  function endTable() {
    const s = S.s;
    const others = s && s.seats.some((st, i) => i !== you() && st.kind === 'human' && st.taken);
    const box = h('div', {}, h('h2', {}, T('结束牌桌？')),
      h('div', { class: 'sub' }, others ? T('这张牌桌会关闭，进度不再保留，桌上其他玩家也会回到首页。') : T('这张牌桌会关闭，进度不再保留。')));
    let m;
    box.appendChild(h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => { m.close(); if (fromResult) showResult(); } }, T('取消')),
      h('button', { class: 'btn danger', onclick: () => { m.close(); S.ending = true; send({ action: 'end' }); } }, T('结束牌桌'))));
    const fromResult = !!(S.modal && s && s.phase >= 2);
    if (S.modal) { S.modal.close(); S.modal = null; }
    m = modal(box, { onClose: () => {} });
  }

  // 关闭整张牌桌 —— 走服务端的 /api/room/close（这条路也会把桌子从服务器的登记表里
  // 删掉，服务重启它不会自己回来）。
  // 「玩家都离开了」的桌不会自己消失，系统管理员在这儿兜底把它收掉。
  function closeTable() {
    const s = S.s;
    const rid = roomId || (s && s.room) || '';
    if (!rid) { toast(T('这张牌桌不存在或已经关闭'), 'err'); return; }
    const others = s && s.seats.some((st, i) => i !== you() && st.kind === 'human' && st.taken);
    const box = h('div', {}, h('h2', {}, T('关闭牌桌？')),
      h('div', { class: 'sub' }, others ? T('这张牌桌会关闭，进度不再保留，桌上其他玩家也会回到首页。') : T('这张牌桌会关闭，进度不再保留。')));
    let m;
    box.appendChild(h('div', { class: 'actions' },
      h('button', { class: 'btn', onclick: () => m.close() }, T('取消')),
      h('button', { class: 'btn danger', onclick: async () => {
        m.close();
        S.ending = true;
        try { await api.post('/api/room/close', { room: rid }); }
        catch (e) { toast(tr(e.message), 'err'); S.ending = false; }
      } }, T('关闭'))));
    m = modal(box, { onClose: () => {} });
  }

  // tell the host the real usable screen size of this device (phones differ; this is what the
  // layout has to fit) - at most once a few seconds after it settles
  let sizeTimer = 0;
  const reportSize = () => {
    clearTimeout(sizeTimer);
    sizeTimer = setTimeout(() => {
      api.post('/api/client', {
        w: window.innerWidth, h: window.innerHeight, sw: screen.width, sh: screen.height,
        dpr: window.devicePixelRatio || 1, fullscreen: !!(document.fullscreenElement || document.webkitFullscreenElement),
        ua: navigator.userAgent.slice(0, 200),
      }).catch(() => {});
    }, 2500);
  };
  reportSize();
  const onResize = () => { reportSize(); };
  window.addEventListener('resize', onResize);
  // The layout follows the device: the screen is turned or the window is resized ⇒ the
  // table is drawn again — **whatever state it is in** (waiting for players, paused,
  // finished: the layout is just as wrong there).
  // The device profile (web/js/viewport.js) decides when that is the case: the browser's
  // address bar sliding in and out is **not** a change of the layout ⇒ no redraw.
  const stopViewport = vp.onChange(() => {
    reportSize();
    if (!S.s) return;
    renderSeats();
    placeZones();
    renderZones();
    renderActions();
    renderHand();
  });
  // the key went into a field (the player is typing): the table must not react
  const typing = (e) => !!(e.target && (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA'));
  const onKey = (e) => {
    // 明牌：隐藏入口（PC 热键）。跟轮次无关，所以放在 !myTurn() 早退之前。
    if (revealHotkey(e)) { e.preventDefault(); toggleReveal(); return; }
    // 回放：空格键暂停/继续回放（这时桌上的人不出牌 ⇒ 空格不是「过」）
    if (S.s && S.s.tape && !typing(e)) {
      if (e.key === ' ') {
        e.preventDefault();
        // 窗口开着的时候别动回放（进度条、AI 决策记录：看着的时候它得停着）
        if (!S.tapeWin && !S.aiLogWin) toggleTape();
        return;
      }
      if (e.key === 'Enter') return;   // 回放着呢：桌上的人不出牌
    }
    if (!myTurn() || e.target.tagName === 'INPUT') return;
    if (e.key === 'Enter') doPlay();
    else if (e.key === ' ' && !S.s.is_leading) { e.preventDefault(); doPass(); }
    else if (e.key === 'Escape') { S.sel.clear(); renderHand(); renderActions(); }
  };
  window.addEventListener('keydown', onKey);
  // a phone that goes to the home screen or locks keeps the connection alive for a while; give
  // the seat up after a few seconds so that the table pauses (or the AI plays for you) instead of
  // the turn clock running out, and reconnect when the page is shown again
  let hideTimer = 0;
  const goAway = () => { if (you() >= 0 && S.ws && !S.away) { S.away = true; try { S.ws.close(); } catch {} } };
  const onVis = () => {
    clearTimeout(hideTimer);
    if (document.hidden) hideTimer = setTimeout(() => { if (document.hidden) goAway(); }, 3000);
    else if (S.away) { S.away = false; connect(); }
  };
  const onHide = () => goAway();
  // the Android app tells the page when it goes to the background or comes back (its WebView
  // does not always report it as a hidden page)
  const onApp = (e) => {
    clearTimeout(hideTimer);
    if (e.detail && e.detail.visible === false) goAway();
    else if (S.away) { S.away = false; connect(); }
  };
  document.addEventListener('visibilitychange', onVis);
  window.addEventListener('pagehide', onHide);
  window.addEventListener('gd-app-visibility', onApp);
  loadPerm();
  connect();

  return () => {
    S.closed = true;
    cancelAnimationFrame(S.raf);
    clearTimeout(S.heldTimer);
    stopGesture();
    window.removeEventListener('resize', onResize);
    if (stopViewport) stopViewport();
    window.removeEventListener('keydown', onKey);
    document.removeEventListener('visibilitychange', onVis);
    window.removeEventListener('pagehide', onHide);
    window.removeEventListener('gd-app-visibility', onApp);
    clearTimeout(hideTimer);
    clearTimeout(sizeTimer);
    if (S.modal) S.modal.close();
    try { S.ws && S.ws.close(); } catch {}
    document.querySelectorAll('.modal-back, .flycard, .boom').forEach((x) => x.remove());
  };
}

void cardName; void rankOf;
