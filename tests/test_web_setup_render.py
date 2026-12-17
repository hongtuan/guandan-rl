"""开一桌的页面真的画得出来 / The setup page is really drawn.

`viewSetup` (main.js) is not exported, so the test drives the whole module with a small DOM
stub: it opens the setup page (#/play), checks that the page has the length of the game, the
name and the seats, that the start button opens a table with the match mode, and that the
advanced window holds the other settings.
"""
import json
import os
import shutil
import subprocess

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")

node = shutil.which("node") or shutil.which("nodejs")
pytestmark = pytest.mark.skipif(not node, reason="node is not installed")

# a DOM stub with just enough for the page to draw itself
STUB = r"""
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; this.dataset = {};
                      this.html = ''; this.value = ''; this.checked = false; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  replaceChildren(...cs) { this.children = cs.flat().filter((c) => c !== null && c !== undefined); }
  addEventListener(type, fn) { if (type === 'click') this.onclick = fn; }
  removeEventListener() {}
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
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: (id) => (id === 'app' ? app : null),
  addEventListener: () => {},
  body: new N('body'),
  documentElement: new N('html'),
  title: '',
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {}, removeEventListener: () => {} }),
                      addEventListener: (type, fn) => { if (type === 'hashchange') globalThis.__onHash = fn; },
                      location: { hash: '' } };
globalThis.location = { hash: '#/play', href: 'http://x/#/play' };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node' }, configurable: true });
globalThis.alert = () => {};
globalThis.confirm = () => true;
globalThis.fetch = async (url) => {
  const body = {
    '/api/models': [{ id: 'models/m.pt', label: 'medium', group: '内置', source: '内置' }],
    '/api/rooms': { rooms: [], max: 8 },
    '/api/info': { version: '1.16.5' },
    '/api/me': { admin: true, local: true, train: true, record_history: true },
    '/api/room/create': { room: 'r1', seat: 0, token: 'tk' },
  }[String(url).split('?')[0]];
  if (!body) return { ok: false, status: 404, statusText: 'not found', json: async () => ({}) };
  return { ok: true, status: 200, json: async () => body };
};
globalThis.__app = app;
globalThis.__created = null;
const origFetch = globalThis.fetch;
globalThis.fetch = async (url, opts) => {
  if (String(url).includes('/api/room/create')) {
    globalThis.__created = JSON.parse(opts.body);
  }
  return origFetch(url, opts);
};
"""

CHECK = r"""
await import(process.argv[2]);
await new Promise((r) => setTimeout(r, 300));
const root = globalThis.__app;
// walk the tree
const walk = (n, out = []) => { out.push(n); for (const c of n.children || []) walk(c, out); return out; };
const textOf = (n) => walk(n).map((x) => (x.tagName === '#TEXT' ? x.text : (x.text || ''))).join(' ');
const all = walk(root);
const text = all.map((n) => textOf(n)).join('|');
const tags = all.map((n) => n.tagName).join(',');
const problems = [];
const has = (t) => text.includes(t);
if (!has('开一桌')) problems.push('the setup page did not draw');
if (!has('玩法长度')) problems.push('no length of the game');
if (!has('你的昵称')) problems.push('no name');
if (!has('座位')) problems.push('no seats');
if (!has('高级设置')) problems.push('no advanced settings button');
if (!has('竞技模式')) problems.push('no match mode');
// the advanced settings are not on the page itself
for (const t of ['出牌时限', '计分', '牌局记录', 'AI 思考方式']) {
  if (has(t)) problems.push(t + ' is still on the page');
}
// the match mode is the one that is on
const on = all.filter((n) => (n.className || '').includes('radio') && (n.className || '').includes('on'));
if (!on.length || !on.some((n) => textOf(n).includes('竞技模式'))) problems.push('the match mode is not the default');
// the length of the game is a pair of radio buttons
const radios = all.filter((n) => n.tagName === 'INPUT' && n.attrs && n.attrs.type === 'radio');
if (radios.length < 2) problems.push('the length of the game is not a pair of radio buttons');
// the seats are named after the compass
for (const t of ['下南', '右东', '上北', '左西']) {
  if (!text.includes(t)) problems.push('the seat ' + t + ' is missing');
}
// the WeChat name label is gone (the name field is locked instead)
if (has('用微信昵称')) problems.push('the WeChat name label is still on the page');
// the two buttons sit on one line: they are in the same group
const group = all.find((n) => (n.className || '').includes('start-btns'));
if (!group) problems.push('the buttons are not grouped');
else {
  const gt = textOf(group);
  if (!gt.includes('高级设置') || !gt.includes('开桌')) problems.push('the two buttons are not in the same group');
}
// the start button opens a table
const btn = all.find((n) => n.tagName === 'BUTTON' && textOf(n).trim() === '开桌');
if (!btn) problems.push('no start button');
else {
  const click = btn.onclick;
  if (!click) problems.push('the start button does nothing');
  else { click({}); await new Promise((r) => setTimeout(r, 100)); }
}
const created = globalThis.__created;
if (!created) problems.push('the table was not created');
else {
  if (created.length !== 'full') problems.push('the table was created with length ' + created.length);
  if (created.mode !== 'real') problems.push('the table was created with mode ' + created.mode);
  if (created.host_plays !== true) problems.push('the host does not play');
  if (!created.name) problems.push('no name');
}
// the advanced window opens and holds the other settings
const adv = all.find((n) => n.tagName === 'BUTTON' && textOf(n).trim() === '高级设置');
if (adv && adv.onclick) {
  adv.onclick({});
  await new Promise((r) => setTimeout(r, 100));
  const body = globalThis.document.body;
  const advAll = walk(body);
  const advText = advAll.map((n) => textOf(n)).join('|');
  for (const t of ['模式', '出牌时限', '服务设置', 'AI 设置', 'AI 模型', 'AI 出牌速度', '记录牌局历史', '这台电脑只做主机']) {
    if (!advText.includes(t)) problems.push('the advanced window has no ' + t);
  }
  // the scoring only matters in the quick mode: it appears when the length is changed
  if (advText.includes('计分')) problems.push('the scoring is in the window, but the game is a match');
  const quick = all.find((n) => n.tagName === 'BUTTON' && textOf(n).trim() === '快速模式');
  if (quick && quick.onclick) {
    quick.onclick({});
    await new Promise((r) => setTimeout(r, 100));
    const advText2 = walk(globalThis.document.body).map((n) => textOf(n)).join('|');
    if (!advText2.includes('计分')) problems.push('the scoring does not appear in the quick mode');
  }
}
// the home page: the version stands under the name, and there is no foot any more
globalThis.location.hash = '#/';
if (globalThis.__onHash) globalThis.__onHash();
await new Promise((r) => setTimeout(r, 300));
const homeAll = walk(globalThis.__app);
const homeText = homeAll.map((n) => textOf(n)).join('|');
if (!homeText.includes('v1.16.5')) problems.push('the home page does not show the version');
if (homeText.includes('纯自对弈')) problems.push('the old line of text is still there');
if (homeText.includes('免安装版') || homeText.includes('局域网地址')) problems.push('the foot of the home page is still there');
console.log(JSON.stringify({ problems, n: problems.length }));
// the home page keeps polling the tables: the test must not wait for it
process.exit(0);
"""


def test_the_setup_page_draws_and_opens_a_table(tmp_path):
    src = open(os.path.join(JS_DIR, "main.js"), encoding="utf-8").read()
    src = src.replace("import { T, tr, lang, setLang } from './i18n.js';",
                      "import { T, tr, lang, setLang } from './i18n.js';")
    mod = tmp_path / "main.mjs"
    mod.write_text(src)
    # the imports of the other modules have to point at the copies in the same folder
    for name in os.listdir(JS_DIR):
        if not name.endswith(".js"):
            continue
        text = open(os.path.join(JS_DIR, name), encoding="utf-8").read()
        if name == "i18n.js":
            # the dictionaries are not needed here (the text stays as it is)
            text = text.replace("import MAIN from './lang_main.js';", "const MAIN = {};")
            text = text.replace("import TABLE from './lang_table.js';", "const TABLE = {};")
            text = text.replace("import TRAIN from './lang_train.js';", "const TRAIN = {};")
        (tmp_path / name).write_text(text)
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)

    out = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=180, cwd=tmp_path)
    assert out.returncode == 0, out.stdout + out.stderr
    res = json.loads(out.stdout.strip().splitlines()[-1])

    assert res["n"] == 0, res["problems"]


def test_the_program_is_called_guandan_mate():
    """名字是「掼蛋搭子 / Guandan Mate」，首页有一句副标题，旧的名字不再出现。"""
    def source(name):
        with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
            return f.read()

    src = source("main.js")
    assert "T('掼蛋搭子')" in src, "the name of the program is not 掼蛋搭子"
    assert "掼蛋搭子 —— 在线掼蛋，人机同乐" in src, "the home page has no subtitle"
    assert "掼蛋 AI" not in src, "the old name is still on the page"
    lang = source("lang_main.js")
    assert "'掼蛋搭子': 'Guandan Mate'" in lang, "the English name is not Guandan Mate"
    assert "Guandan AI" not in lang, "the old English name is still there"
    html = open(os.path.join(JS_DIR, "../index.html"), encoding="utf-8").read()
    assert "<title>掼蛋搭子</title>" in html, "the tab title is not the new name"
    # the subtitle has a style of its own
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    assert ".subtitle {" in css, "the subtitle has no style"
