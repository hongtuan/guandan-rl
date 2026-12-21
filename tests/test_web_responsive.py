"""界面自适应：自动认设备（分辨率 + 横竖屏），出牌区和手牌按「地方」摆。

- `web/js/viewport.js`：**设备档案** —— 视口多大、横着还是竖着、手机还是平板还是桌面；
  算出来的尺寸写进 :root 的 CSS 变量（CSS 和 JS 读同一套数）；
  版面**真的**变了才通知订阅者（浏览器地址栏收放不算）。
- `fitFan()`：一摞牌（叠着放的出牌）摆进一块地方 —— 放不下就按比例缩小，
  缩到下限还是放不下就换行（两摞）。
- `table.js::fitZones()`：出牌区按**实测**的地方缩放（窄屏上东家的牌不再压到头像上）。
- `handLayout()`：手牌的牌宽由空间决定（大屏上更大），行数算出来而不是猜的。

这些用例用 node 真跑一遍前端模块（和 test_tape_playback.py 同一套路）。
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from test_tape_playback import STUB

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
CSS = os.path.join(os.path.dirname(JS_DIR), "css", "app.css")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark_node = pytest.mark.skipif(not node, reason="node is not installed")


def js(name):
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def css():
    with open(CSS, encoding="utf-8") as f:
        return f.read()


def modules(tmp_path, names):
    """The javascript modules as .mjs (node has to load them as modules)."""
    for name in names:
        src = open(os.path.join(JS_DIR, name + ".js"), encoding="utf-8").read()
        for other in names:
            src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
        (tmp_path / (name + ".mjs")).write_text(src)
    return tmp_path


# ============================================================== the device profile
# A stub with just enough for viewport.js: a window, a document element whose style
# remembers what was written into it, and a way to fire the events.
PROFILE_STUB = r"""
class Style {
  constructor() { this.props = {}; }
  setProperty(k, v) { this.props[k] = v; }
  removeProperty(k) { delete this.props[k]; }
}
globalThis.__style = new Style();
globalThis.__size = { w: 1200, h: 900 };
globalThis.__fire = (k) => { for (const fn of (globalThis.window.listeners[k] || [])) fn(); };
globalThis.document = {
  documentElement: {
    get style() { return globalThis.__style; },
    get clientWidth() { return globalThis.__size.w; },
    get clientHeight() { return globalThis.__size.h; },
  },
  addEventListener() {}, removeEventListener() {},
};
globalThis.window = {
  innerWidth: 1200, innerHeight: 900, devicePixelRatio: 2,
  listeners: {},
  addEventListener(k, fn) { (globalThis.window.listeners[k] = globalThis.window.listeners[k] || []).push(fn); },
  removeEventListener() {},
  matchMedia: () => ({ matches: false, addEventListener() {} }),
};
globalThis.screen = { width: 1200, height: 900 };
"""

PROFILE_CHECK = r"""
const { vp } = await import(process.argv[2]);

// ---- 1. a phone in portrait
globalThis.__size = { w: 360, h: 740 };
vp.refresh();
console.log(JSON.stringify({
  phase: 'phone-portrait',
  orient: vp.orient, form: vp.form, short: vp.short,
  pcw: vp.pcw, rectW: vp.rectW,
  cssOrient: globalThis.__style.props['--vp-orient'],
  cssPcw: globalThis.__style.props['--pcw'],
  cssRectW: globalThis.__style.props['--rect-w'],
}));

// ---- 2. the same phone turned sideways: landscape and short
globalThis.__size = { w: 740, h: 360 };
vp.refresh();
console.log(JSON.stringify({
  phase: 'phone-landscape',
  orient: vp.orient, form: vp.form, short: vp.short,
  pcw: vp.pcw,
}));

// ---- 3. a big screen: the cards grow
globalThis.__size = { w: 1920, h: 1080 };
vp.refresh();
console.log(JSON.stringify({
  phase: 'desktop',
  orient: vp.orient, form: vp.form, short: vp.short,
  pcw: vp.pcw, grow: Math.round(vp.grow * 100) / 100,
}));

// ---- 4. a change is told to the subscribers ...
let told = 0;
const stop = vp.onChange(() => { told++; });
// ... a turn of the screen tells them
globalThis.__size = { w: 1080, h: 1920 };
globalThis.__fire('resize');
await new Promise((r) => setTimeout(r, 250));
const afterTurn = told;
// ... but a few pixels (the address bar sliding in and out, a scrollbar) do not
globalThis.__size = { w: 1080, h: 1916 };
globalThis.__fire('resize');
await new Promise((r) => setTimeout(r, 250));
const afterBar = told;
stop();
console.log(JSON.stringify({
  phase: 'changes',
  afterTurn, afterBar,
  orient: vp.orient,
}));
process.exit(0);
"""


def test_the_device_profile_knows_the_screen_and_the_orientation(tmp_path):
    """档案认得出：横着还是竖着、手机还是平板还是桌面、牌该多大。"""
    mod = modules(tmp_path, ["viewport"])
    script = tmp_path / "check_profile.mjs"
    script.write_text(PROFILE_STUB + PROFILE_CHECK)
    res = subprocess.run([node, str(script), str(mod / "viewport.mjs")],
                         capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = [json.loads(line) for line in res.stdout.splitlines() if line.strip().startswith("{")]
    by = {o["phase"]: o for o in out}

    phone = by["phone-portrait"]
    assert phone["orient"] == "portrait", phone
    assert phone["form"] == "phone", phone
    assert phone["short"] is False, phone
    assert phone["pcw"] == 40, phone          # the same as before this change

    turned = by["phone-landscape"]
    assert turned["orient"] == "landscape", turned
    assert turned["short"] is True, turned
    assert turned["pcw"] < phone["pcw"], (turned, phone)   # a short screen ⇒ smaller cards

    desk = by["desktop"]
    assert desk["form"] == "desktop", desk
    assert desk["pcw"] > phone["pcw"], (desk, phone)       # a big screen ⇒ bigger cards

    # the sizes are written into :root (so the CSS reads the same numbers)
    assert phone["cssOrient"] == "portrait", phone
    assert phone["cssPcw"] == f"{phone['pcw']}px", phone
    assert phone["cssRectW"] == f"{phone['rectW']}px", phone


def test_only_a_real_change_is_told_to_the_subscribers(tmp_path):
    """转屏 ⇒ 通知；浏览器地址栏收放（差几个像素）⇒ 不通知。"""
    mod = modules(tmp_path, ["viewport"])
    script = tmp_path / "check_change.mjs"
    script.write_text(PROFILE_STUB + PROFILE_CHECK)
    res = subprocess.run([node, str(script), str(mod / "viewport.mjs")],
                         capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = [json.loads(line) for line in res.stdout.splitlines() if line.strip().startswith("{")]
    changes = [o for o in out if o["phase"] == "changes"][0]
    assert changes["afterTurn"] == 1, changes      # the turn of the screen
    assert changes["afterBar"] == 1, changes       # the address bar: no new notice
    assert changes["orient"] == "portrait", changes


# ============================================================== a pile of cards
FAN_CHECK = r"""
const { fitFan } = await import(process.argv[2]);

function pile(n) {
  return { children: Array.from({ length: n }, (_, i) => ({ i })),
           style: { props: {}, setProperty(k, v) { this.props[k] = v; },
                     removeProperty(k) { delete this.props[k]; } } };
}

// 1. it fits ⇒ nothing is done
let p = pile(3);
let r = fitFan(p, 200, 40);
console.log(JSON.stringify({ phase: 'fits', pcw: r.pcw, wrapped: r.wrapped,
                             css: p.style.props['--pcw'] || null }));

// 2. it does not fit ⇒ the cards of **this** pile are scaled down
p = pile(5);
r = fitFan(p, 100, 40);
console.log(JSON.stringify({ phase: 'scaled', pcw: r.pcw, wrapped: r.wrapped,
                             css: p.style.props['--pcw'] || null,
                             max: p.style.props['--fan-max'] || null }));

// 3. even the smallest cards do not fit ⇒ it wraps onto two rows
p = pile(10);
r = fitFan(p, 60, 40);
console.log(JSON.stringify({ phase: 'wrapped', pcw: r.pcw, rows: r.rows, wrapped: r.wrapped,
                             css: p.style.props['--pcw'] || null,
                             max: p.style.props['--fan-max'] || null }));

// 4. the smallest card is not undercut
p = pile(10);
r = fitFan(p, 30, 40);
console.log(JSON.stringify({ phase: 'floor', pcw: r.pcw, wrapped: r.wrapped }));
process.exit(0);
"""


def test_a_pile_of_cards_is_scaled_down_to_fit(tmp_path):
    """一摞牌放不下 ⇒ 缩小这一摞；缩到下限 ⇒ 换行；下限不破。"""
    mod = modules(tmp_path, ["viewport"])
    script = tmp_path / "check_fan.mjs"
    script.write_text(FAN_CHECK)
    res = subprocess.run([node, str(script), str(mod / "viewport.mjs")],
                         capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = [json.loads(line) for line in res.stdout.splitlines() if line.strip().startswith("{")]
    by = {o["phase"]: o for o in out}

    assert by["fits"]["pcw"] == 40, by["fits"]           # it fits ⇒ the size stays
    assert by["fits"]["css"] is None, by["fits"]         # and nothing is written

    scaled = by["scaled"]
    assert scaled["pcw"] < 40, scaled                    # the cards got smaller
    assert scaled["css"] == f"{scaled['pcw']}px", scaled  # and that is written on the pile

    wrapped = by["wrapped"]
    assert wrapped["wrapped"] is True, wrapped          # it does not fit ⇒ two rows
    assert wrapped["rows"] >= 2, wrapped
    assert wrapped["max"], wrapped                      # the width it may take

    assert by["floor"]["pcw"] >= 26, by["floor"]        # the floor is not undercut


# ============================================================== the table really drawn
# The DOM stub of test_tape_playback.py — plus a layout that is real: the board is a
# phone in portrait (360 wide), the east player stands at the right edge.
TABLE_CHECK = r"""
const { mountTable } = await import(process.argv[2]);
const { vp } = await import(process.argv[3]);

// the styles are recorded (the stub throws them away)
const origCreate = globalThis.document.createElement;
globalThis.document.createElement = (t) => {
  const n = origCreate(t);
  n.style = { props: {}, setProperty(k, v) { this.props[k] = v; },
              removeProperty(k) { delete this.props[k]; } };
  return n;
};

// a layout that is real: a phone in portrait (360 wide)
function fanWidth(n) {
  const fan = n.querySelector ? n.querySelector('.cards') : null;
  const cnt = fan && fan.children ? fan.children.length : 0;
  if (!cnt) return 0;
  return vp.pcw * (0.48 * cnt + 0.52);
}
// the strip under the table (the room the hand has)
Object.defineProperty(globalThis.Node.prototype, 'clientWidth', {
  configurable: true,
  get() { return String(this.className || '').split(' ').includes('hand-wrap') ? globalThis.__handWidth : 0; },
});
globalThis.__handWidth = 1900;

globalThis.Node.prototype.getBoundingClientRect = function () {
  const cls = String(this.className || '').split(' ');
  const w = fanWidth(this);
  const dir = cls.find((c) => ['top', 'bottom', 'left', 'right'].includes(c));
  if (cls.includes('board')) return { left: 0, top: 0, right: 360, bottom: 440, width: 360, height: 440 };
  if (cls.includes('center-box')) return { left: 132, top: 190, right: 228, bottom: 244, width: 96, height: 54 };
  if (cls.includes('zone')) {
    if (dir === 'right') return { left: 232, top: 190, right: 232 + w, bottom: 244, width: w, height: 54 };
    if (dir === 'left') return { left: 232 - w, top: 190, right: 232, bottom: 244, width: w, height: 54 };
    return { left: 180 - w / 2, top: 100, right: 180 + w / 2, bottom: 154, width: w, height: 54 };
  }
  if (cls.includes('seat')) {
    if (dir === 'right') return { left: 302, top: 150, right: 350, bottom: 250, width: 48, height: 100 };
    if (dir === 'left') return { left: 10, top: 150, right: 58, bottom: 250, width: 48, height: 100 };
    return { left: 150, top: 0, right: 210, bottom: 60, width: 60, height: 60 };
  }
  return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
};

globalThis.WebSocket = class {
  constructor(url) { this.url = url; this.readyState = 1; globalThis.__ws = this; }
  send() {}
  close() { this.readyState = 3; }
};

const app = document.createElement('div');
mountTable(app, 'testroom', true);
await new Promise((r) => setTimeout(r, 50));

function state(over) {
  return Object.assign({
    type: 'state', seq: 1, room: 'testroom', mode: 'real', length: 'quick',
    points: [0, 0], think: 'fast', scoring: 'none', totals: [0, 0], status: 'playing',
    you: -1, phase: 1, current: 0, level: 0, wild: 0, team_level: [0, 0], banker: 0,
    round_no: 1, match_no: 1, score: [0, 0], a_fail: [0, 0], is_leading: true,
    counts: [27, 27, 27, 27], finished: [],
    seats: [{ name: '玩家', kind: 'human', connected: true, taken: true, ready: true },
            { name: 'AI 东', kind: 'human', connected: true, taken: true, ready: true },
            { name: 'AI 北', kind: 'ai', connected: true, taken: true, ready: true },
            { name: 'AI 西', kind: 'ai', connected: true, taken: true, ready: true }],
    paused: false, pause_by: null, trick: {}, tribute: [], pending_returns: [],
    anti_tribute: false, tribute_leaders: [], tribute_jokers: [], deadline: null,
    server_time: Date.now(), timeout: 0, unlimited: true, warn_at: 5,
    event: { type: 'deal' }, hands: {}, revealed: false, hint_available: false,
    tape: false, tape_paused: false, tape_ai: [], last_move: null, limited: false,
    played: [[], [], [], []], leads: [0, 0, 0, 0], kind_counts: [[], [], [], []],
    bombs: [], multiplier: 1,
  }, over || {});
}
function feed(s) { globalThis.__ws.onmessage({ data: JSON.stringify(s) }); }

function byClass(cls) {
  let found = null;
  const walk = (n) => {
    if (found || !n) return;
    if (String(n.className || '').split(' ').includes(cls)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(app);
  return found;
}
function zoneOf(dir) {
  let found = null;
  const walk = (n) => {
    if (found || !n) return;
    const cls = String(n.className || '').split(' ');
    if (cls.includes('zone') && cls.includes(dir)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(app);
  return found;
}

// ---- 1. the east player plays five cards: the pile does not fit between the centre
//         rectangle and that player's picture ⇒ the pile is scaled down / wrapped
feed(state({ trick: { 1: { cards: [0, 4, 8, 12, 16], kind: 3, desc: '顺子' } } }));
const east = zoneOf('right');
const fan = east ? east.querySelector('.cards') : null;
const props = fan && fan.style && fan.style.props ? fan.style.props : {};
console.log(JSON.stringify({
  phase: 'east',
  cards: fan ? fan.children.length : 0,
  pcw: props['--pcw'] || null,
  max: props['--fan-max'] || null,
}));

// ---- 2. one card fits ⇒ nothing is scaled
feed(state({ seq: 2, trick: { 1: { cards: [0], kind: 0, desc: '单张' } } }));
const east2 = zoneOf('right');
const fan2 = east2 ? east2.querySelector('.cards') : null;
const props2 = fan2 && fan2.style && fan2.style.props ? fan2.style.props : {};
console.log(JSON.stringify({
  phase: 'east-one',
  cards: fan2 ? fan2.children.length : 0,
  pcw: props2['--pcw'] || null,
}));

// ---- 3. the screen is turned ⇒ the table is drawn again
const zoneBefore = zoneOf('right');
const kidBefore = zoneBefore ? zoneBefore.children[0] : null;
globalThis.window.innerWidth = 740;
globalThis.window.innerHeight = 360;
for (const fn of (globalThis.window.listeners.resize || [])) fn();
await new Promise((r) => setTimeout(r, 250));
const zoneAfter = zoneOf('right');
const kidAfter = zoneAfter ? zoneAfter.children[0] : null;
console.log(JSON.stringify({
  phase: 'turned',
  redrawn: !!(kidBefore && kidAfter && kidBefore !== kidAfter),
  short: vp.short,
  orient: vp.orient,
}));

// ---- 4. the hand at the bottom: bigger cards on a big screen
function handWidth() {
  const el = byClass('hand');
  return el && el.style && el.style.props ? (el.style.props['--cw'] || null) : null;
}
globalThis.__handWidth = 1900;
globalThis.window.innerWidth = 1920;
globalThis.window.innerHeight = 1080;
for (const fn of (globalThis.window.listeners.resize || [])) fn();
await new Promise((r) => setTimeout(r, 300));
feed(state({ seq: 3, you: 0, hand: [0, 4, 8, 12, 16, 20, 24, 28, 32, 36] }));
await new Promise((r) => setTimeout(r, 60));
const big = handWidth();

globalThis.__handWidth = 324;
globalThis.window.innerWidth = 360;
globalThis.window.innerHeight = 740;
for (const fn of (globalThis.window.listeners.resize || [])) fn();
await new Promise((r) => setTimeout(r, 300));
feed(state({ seq: 4, you: 0, hand: [0, 4, 8, 12, 16, 20, 24, 28, 32, 36] }));
await new Promise((r) => setTimeout(r, 60));
const small = handWidth();
console.log(JSON.stringify({ phase: 'hand', big, small }));
process.exit(0);
"""


def test_the_played_cards_are_scaled_to_the_room_they_have(tmp_path):
    """窄屏上：东家出的牌放不下 ⇒ 这一摞牌按比例缩小（放不下就换行）；
    放得下 ⇒ 不动。"""
    names = ["cards", "tribute", "history", "sound", "util", "reveal", "comment", "why", "swap",
             "i18n", "lang_main", "lang_table", "lang_train", "replay", "viewport", "table"]
    mod = modules(tmp_path, names)
    script = tmp_path / "check_table.mjs"
    script.write_text(STUB + TABLE_CHECK)
    res = subprocess.run([node, str(script), str(mod / "table.mjs"), str(mod / "viewport.mjs")],
                         capture_output=True, text=True, timeout=90)
    assert res.returncode == 0, res.stdout + res.stderr
    out = [json.loads(line) for line in res.stdout.splitlines() if line.strip().startswith("{")]
    by = {o["phase"]: o for o in out}

    east = by["east"]
    assert east["cards"] == 5, east
    assert east["pcw"], "the pile was not scaled down although it does not fit"
    assert int(east["pcw"].replace("px", "")) <= 40, east

    one = by["east-one"]
    assert one["cards"] == 1, one
    assert one["pcw"] is None, "a play that fits was scaled down anyway"

    turned = by["turned"]
    assert turned["redrawn"], "the table was not drawn again after the screen was turned"
    assert turned["orient"] == "landscape", turned
    assert turned["short"] is True, turned

    # the hand at the bottom: bigger cards on a big screen
    hand = by["hand"]
    assert hand["big"], hand
    assert hand["small"], hand
    assert int(hand["big"].replace("px", "")) > int(hand["small"].replace("px", "")), \
        "the hand is the same size on a big screen and on a phone" 


# ============================================================== the wiring
def test_the_table_and_the_css_use_the_profile():
    """表格接上了档案；CSS 里出牌区能换行、牌型标签不再被藏起来。"""
    src = js("table.js")
    assert "from './viewport.js'" in src, "the table does not know the device profile"
    assert "vp.onChange(" in src, "the table does not redraw itself when the device changes"
    assert "function fitZones()" in src, "the played cards are not fitted to their room"
    assert "fitZones();" in src, "fitZones is never called"
    # the hand: the size comes from the room, the rows are worked out
    layout = src[src.index("function handLayout(cols)"):src.index("// " + "-" * 60 + " the frozen arrangement")]
    assert "vp.h" in layout and "vp.w" in layout, "the hand still measures the window itself"
    assert "perByWidth" in layout, "the number of rows is still guessed"

    style = css()
    plain = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)
    bodies = {}
    for sel, body in rules:
        bodies.setdefault(sel.strip(), []).append(body.strip())

    # the played cards may be wrapped onto two rows
    cards = bodies[".zone .cards"][0]
    assert "flex-wrap: wrap" in cards, cards
    # the name of the combination is not hidden on a narrow screen any more
    assert ".zone .desc { display: none !important; }" not in style, \
        "the name of the combination is hidden on narrow screens"
    # the size of the cards is written into :root by the profile (not by the media queries)
    root = bodies[":root"][0]
    assert "--pcw" in root and "--rect-w" in root, root


def test_the_css_falls_back_to_the_old_sizes_before_the_javascript_runs():
    """JS 还没跑的时候，CSS 自己有一套兜底的尺寸（不然第一帧是散的）。"""
    style = css()
    plain = re.sub(r"/\*.*?\*/", "", style, flags=re.S)
    rules = re.findall(r"([^{}]+)\{([^{}]*)\}", plain)
    root = [body for sel, body in rules if sel.strip() == ":root"][0]
    assert "--pcw: 54px" in root, root
    assert "--pch: 76px" in root, root
    assert "--mcw: 24px" in root, root
    assert "--rect-w" in root and "--rect-h" in root, root
