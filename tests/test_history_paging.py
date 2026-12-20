"""首页「牌局记录」列表的翻页。

两个毛病（2026-12-20 用户报：翻到第 2 页，过一会儿又跳回第 1 页）：

① **首页每 3 秒轮询一次牌桌**，轮询时把记录列表**重建**了一遍 ——
   比较「这张列表是给哪张牌桌读的」时，一边是 `''`（没坐牌桌）、
   一边是 `undefined`（`(seatStore.get() || {}).room`）⇒ 两者**永远不相等**
   ⇒ 每次轮询都重建列表 ⇒ 重建出来的列表翻页又回到第 1 页；
② 列表**重新读一遍**（点赞 / 删除）之后，翻页也回到第 1 页。

不依赖 PyTorch（只跑前端模块）。
"""
import json
import os
import re
import shutil
import subprocess

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
node = shutil.which("node") or shutil.which("nodejs")
pytestmark = pytest.mark.skipif(not node, reason="node is not installed")


def _modules(tmp_path, names=None):
    """The javascript modules as .mjs (node has to load them as modules)."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    all_names = [n[:-3] for n in os.listdir(JS_DIR) if n.endswith(".js")]
    for name in all_names:
        src = open(os.path.join(JS_DIR, name + ".js"), encoding="utf-8").read()
        if name == "i18n.js":
            # the dictionaries are not needed here (the text stays as it is)
            src = src.replace("import MAIN from './lang_main.js';", "const MAIN = {};")
            src = src.replace("import TABLE from './lang_table.js';", "const TABLE = {};")
            src = src.replace("import TRAIN from './lang_train.js';", "const TRAIN = {};")
        src = re.sub(r"from '\./([a-z0-9_]+)\.js'", r"from './\1.mjs'", src)
        (tmp_path / (name + ".mjs")).write_text(src)
    return tmp_path


# A DOM stub with just enough for the page to draw itself.
STUB = r"""
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; this.dataset = {};
                      this.html = ''; this.value = ''; this.checked = false; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  append(...cs) { this.children.push(...cs.flat().filter(Boolean)); }
  replaceChildren(...cs) { this.children = cs.flat().filter((c) => c !== null && c !== undefined); }
  addEventListener(type, fn) { if (type === 'click') this.onclick = fn; }
  removeEventListener() {}
  remove() {}
  focus() {}
  set innerHTML(v) { this.html = v; }
  get innerHTML() { return this.html; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
  get firstChild() { return this.children[0] || null; }
  get childNodes() { return this.children; }
  get classList() {
    const self = this;
    const parts = () => String(self.className || '').split(/\s+/).filter(Boolean);
    return {
      contains: (c) => parts().includes(c),
      add: (c) => { if (!parts().includes(c)) self.className = parts().concat([c]).join(' '); },
      remove: (c) => { self.className = parts().filter((x) => x !== c).join(' '); },
      toggle: (c, on) => { const has = parts().includes(c);
        if (on === undefined) { if (has) self.classList.remove(c); else self.classList.add(c); }
        else if (on) self.classList.add(c); else self.classList.remove(c); },
    };
  }
}
globalThis.Element = class Element { };
globalThis.Node = N;
const app = new N('div');
const toasts = new N('div');
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: (id) => (id === 'app' ? app : (id === 'toasts' ? toasts : null)),
  addEventListener: () => {},
  body: new N('body'),
  documentElement: new N('html'),
  title: '',
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }),
                      addEventListener: (type, fn) => { if (type === 'hashchange') globalThis.__onHash = fn; },
                      location: { hash: '' } };
globalThis.location = { hash: '#/', href: 'http://x/#/' };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node' }, configurable: true });
globalThis.alert = () => {};
globalThis.confirm = () => true;
globalThis.__histCalls = 0;
globalThis.fetch = async (url, opts) => {
  const u = String(url).split('?')[0];
  if (u === '/api/history') {
    globalThis.__histCalls++;
    return { ok: true, status: 200, json: async () => ({ dir: '/tmp', sort: 'hot', files: globalThis.__files }) };
  }
  if (u === '/api/history/like') {
    return { ok: true, status: 200, json: async () => ({ likes: 1, liked: true }) };
  }
  if (u === '/api/history/delete') {
    try { globalThis.__deleted = JSON.parse(opts.body).name; } catch {}
    globalThis.__files = globalThis.__files.filter((f) => f.name !== globalThis.__deleted);
    return { ok: true, status: 200, json: async () => ({}) };
  }
  const body = { '/api/models': [], '/api/rooms': { rooms: [], max: 8 },
                 '/api/info': { version: '1.16.5' },
                 '/api/me': { admin: false, local: true, train: true } }[u];
  if (!body) return { ok: false, status: 404, statusText: 'not found', json: async () => ({}) };
  return { ok: true, status: 200, json: async () => body };
};
globalThis.__app = app;
globalThis.__files = [];
for (let i = 1; i <= 6; i++) {
  globalThis.__files.push({ name: 'gdh_2026_12_20_10_0' + i + '_00.json', size: 1, mtime: i, likes: 0,
                            liked: false, created_at: '2026-12-20T10:0' + i + ':00:00',
                            round_no: i, level_name: '2', seats: ['甲', '乙'] });
}
"""

# the helpers both scripts use
HELPERS = r"""
function walk(n, out = []) { out.push(n); for (const c of n.children || []) walk(c, out); return out; }
function textOf(n) { return walk(n).map((x) => (x.tagName === '#TEXT' ? x.text : (x.text || ''))).join(' '); }
function navOf(root) {
  return walk(root).find((n) => String(n.className || '').split(' ').includes('rv-pages')) || null;
}
function navText(root) { const nav = navOf(root); return nav ? textOf(nav) : null; }
function clickByText(root, cls, text) {
  const nav = navOf(root);
  const btn = (nav ? nav.children : []).find((c) => textOf(c).trim() === text);
  if (btn && btn.onclick) { btn.onclick({}); return true; }
  return false;
}
"""


def _run(tmp_path, script, module, timeout=120):
    path = tmp_path / "check.mjs"
    path.write_text(STUB + HELPERS + script)
    out = subprocess.run([node, str(path), str(module)], capture_output=True, text=True,
                         timeout=timeout, cwd=str(tmp_path))
    assert out.returncode == 0, out.stdout + out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


# ------------------------------------------------------------------ 列表自己
LIST_SCRIPT = r"""
const { historyPanel } = await import(process.argv[2]);
const box = await historyPanel({});
const before = navText(box);
// go to the second page
const clicked = clickByText(box, 'rv-pages', '下一页');
await new Promise((r) => setTimeout(r, 50));
const afterClick = navText(box);
// the list is read again (a like) — the page has to stay where it was
const like = walk(box).find((n) => String(n.className || '').split(' ').includes('like'));
if (like && like.onclick) like.onclick({});
await new Promise((r) => setTimeout(r, 200));
const afterLike = navText(box);
console.log(JSON.stringify({ before, clicked, afterClick, afterLike }));
process.exit(0);
"""


def test_the_record_list_keeps_the_page_when_it_is_read_again(tmp_path):
    """翻到第 2 页之后，列表重新读一遍（点赞）还是第 2 页。"""
    mod = _modules(tmp_path / "js") / "history.mjs"
    got = _run(tmp_path, LIST_SCRIPT, mod)
    assert got["before"] and "1 / 2" in got["before"], got     # six records, five on a page
    assert got["clicked"] is True, got
    assert "2 / 2" in got["afterClick"], got                   # the click worked
    assert got["afterLike"] == got["afterClick"], got          # a like did not throw us back


SORT_SCRIPT = r"""
const { historyPanel } = await import(process.argv[2]);
const box = await historyPanel({});
clickByText(box, 'rv-pages', '下一页');
await new Promise((r) => setTimeout(r, 50));
const before = navText(box);
// a new order (最新) — the list starts at the first page again
const bar = walk(box).find((n) => String(n.className || '').split(' ').includes('hist-bar'));
const buttons = (bar.children || []).filter((c) => c.tagName === 'BUTTON');
if (buttons[1] && buttons[1].onclick) buttons[1].onclick({});
await new Promise((r) => setTimeout(r, 200));
const after = navText(box);
console.log(JSON.stringify({ before, after }));
process.exit(0);
"""


def test_a_new_order_starts_at_the_first_page(tmp_path):
    """换了排序（最热 → 最新）就是另一份名单 ⇒ 从第 1 页开始。"""
    mod = _modules(tmp_path / "js") / "history.mjs"
    got = _run(tmp_path, SORT_SCRIPT, mod)
    assert "2 / 2" in got["before"], got
    assert "1 / 2" in got["after"], got


DELETE_SCRIPT = r"""
for (let i = 7; i <= 11; i++) {
  globalThis.__files.push({ name: 'gdh_2026_12_20_11_0' + i + '_00.json', size: 1, mtime: i, likes: 0,
    liked: false, created_at: '2026-12-20T11:0' + i + ':00:00', round_no: i, level_name: '2', seats: ['甲'] });
}
const { historyPanel } = await import(process.argv[2]);
const box = await historyPanel({ isAdmin: true });
// to the last page (eleven records, five on a page ⇒ three pages)
clickByText(box, 'rv-pages', '下一页');
await new Promise((r) => setTimeout(r, 50));
clickByText(box, 'rv-pages', '下一页');
await new Promise((r) => setTimeout(r, 50));
const before = navText(box);
// delete the only record of that page — the page has to step back, not show nothing
const del = walk(box).find((n) => String(n.className || '').split(' ').includes('danger'));
if (del && del.onclick) del.onclick({});
await new Promise((r) => setTimeout(r, 250));
const after = navText(box);
const rows = walk(box).filter((n) => String(n.className || '').split(' ').includes('hist-row')).length;
console.log(JSON.stringify({ before, after, rows, left: globalThis.__files.length }));
process.exit(0);
"""


def test_the_page_steps_back_when_the_list_gets_shorter(tmp_path):
    """最后一页的那条记录被删了 ⇒ 页码往回退一步（不是停在空页上）。"""
    mod = _modules(tmp_path / "js") / "history.mjs"
    got = _run(tmp_path, DELETE_SCRIPT, mod)
    assert "3 / 3" in got["before"], got
    assert "2 / 2" in got["after"], got
    assert got["rows"] > 0, got            # the page is not empty
    assert got["left"] == 10, got          # the record was deleted


# ------------------------------------------------------------------ 首页
HOME_SCRIPT = r"""
await import(process.argv[2]);
await new Promise((r) => setTimeout(r, 200));
const callsAfterFirst = globalThis.__histCalls;
// the home page polls the tables every three seconds: the list must not be read again
await new Promise((r) => setTimeout(r, 6500));
const callsAfterPolls = globalThis.__histCalls;
// go to the second page and wait for another poll
const root = globalThis.__app;
const clicked = clickByText(root, 'rv-pages', '下一页');
await new Promise((r) => setTimeout(r, 50));
const pageAfterClick = navText(root);
await new Promise((r) => setTimeout(r, 3200));
const pageAfterPoll = navText(root);
console.log(JSON.stringify({ callsAfterFirst, callsAfterPolls, clicked, pageAfterClick, pageAfterPoll }));
process.exit(0);
"""


def test_the_home_page_does_not_read_the_record_list_again_on_every_poll(tmp_path):
    """首页轮询牌桌的时候**不重建**记录列表 —— 重建一次，翻页就回到第 1 页。"""
    mod = _modules(tmp_path / "js") / "main.mjs"
    got = _run(tmp_path, HOME_SCRIPT, mod)
    assert got["callsAfterFirst"] == 1, got          # read once
    assert got["callsAfterPolls"] == 1, got          # and not again on every poll
    assert got["clicked"] is True, got
    assert "2 / 2" in got["pageAfterClick"], got      # the click worked
    assert got["pageAfterPoll"] == got["pageAfterClick"], got   # the poll did not throw it back
