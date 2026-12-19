"""The 点评 box in the result dialog: what the player types goes to the server when the
dialog is closed, and an empty box is not saved at all.

The box is a module of its own (web/js/comment.js), so it can be driven here with a
small DOM stub — the same one the counter table uses.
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

# a DOM stub with just enough for util.js's h() and toast()
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {};
                      this.classList = { add() {}, remove() {} };
                      this.listeners = {}; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  dispatch(k, ev) { (this.listeners[k] || []).forEach((fn) => fn(ev || {})); }
  remove() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
  focus() { globalThis.__focused = this; }
  setSelectionRange() {}
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.__focused = null;
globalThis.__toasts = [];
globalThis.__posts = [];
globalThis.document = {
  createElement: (t) => new N(t),
  createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
  getElementById: () => ({ children: [], appendChild() {}, firstChild: { remove() {} } }),
  addEventListener: () => {},
};
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }) };
globalThis.fetch = async (url, opts) => {
  globalThis.__posts.push({ url, body: JSON.parse(opts.body) });
  return { ok: true, json: async () => ({ updated: true, file: 'gdh_test.json' }) };
};
"""

CHECK = """
const { createCommentBox } = await import(process.argv[2]);

// the box the result dialog puts into the page
const box = createCommentBox({ room: 'room1', token: 'tok1' });
const ta = box.ta;

// the label, and the fact that there is no button any more
const label = String(box.el.children[0].children[0] ?? '');
const buttons = box.el.children.filter((c) => c.className === 'actions').length;

// what the player types
ta.value = '这局接风那手打得好';
ta.dispatch('input');
console.log(JSON.stringify({ text: box.text, taValue: ta.value, label, buttons,
                             maxlength: ta.attrs.maxlength }));

// closing the dialog sends it to the server
await box.save();
console.log(JSON.stringify({ posts: globalThis.__posts }));

// an empty comment is not sent
const empty = createCommentBox({ room: 'room1', token: 'tok1' });
await empty.save();
console.log(JSON.stringify({ postsAfterEmpty: globalThis.__posts.length }));

// the text can be set from the outside (a new round starts)
box.text = '下一局的点评';
console.log(JSON.stringify({ text: box.text, taValue: ta.value }));

// the dialog asks twice (the 「下一局」 button and the closing of the dialog):
// one save, one toast — not two of each
const twice = createCommentBox({ room: 'room1', token: 'tok1' });
twice.ta.value = '只该存一次';
twice.ta.dispatch('input');
const postsBefore = globalThis.__posts.length;
const toastsBefore = globalThis.__toasts.length;
await Promise.all([twice.save(), twice.save()]);
console.log(JSON.stringify({
  postsTwice: globalThis.__posts.length - postsBefore,
  toastsTwice: globalThis.__toasts.length - toastsBefore,
}));
"""


def run(tmp_path):
    util = tmp_path / "util.mjs"
    src = open(os.path.join(JS_DIR, "util.js"), encoding="utf-8").read()
    util.write_text(src.replace("import { T, tr } from './i18n.js';",
                                "const T = (s) => s; const tr = (s) => s;"))
    comment = tmp_path / "comment.mjs"
    csrc = open(os.path.join(JS_DIR, "comment.js"), encoding="utf-8").read()
    comment.write_text(csrc.replace("import { T, tr } from './i18n.js';",
                                    "const T = (s) => s; const tr = (s) => s;")
                           .replace("import { api, h, toast } from './util.js';",
                                    "const api = { post: (u, b) => fetch(u, { body: JSON.stringify(b) }) };\n"
                                    "const h = (t, a, ...k) => { const e = document.createElement(t);\n"
                                    "  for (const [k2, v] of Object.entries(a || {})) { if (k2 === 'class') e.className = v;\n"
                                    "    else e.setAttribute(k2, v); }\n"
                                    "  for (const kid of k.flat()) { if (kid != null) e.appendChild(kid); }\n"
                                    "  return e; };\n"
                                    "const toast = (m) => { globalThis.__toasts.push(m); };"))
    script = tmp_path / "check.mjs"
    script.write_text(STUB + CHECK)
    res = subprocess.run([node, str(script), str(comment)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    return [json.loads(line) for line in res.stdout.strip().splitlines()]


def test_what_is_typed_is_what_is_sent(tmp_path):
    """Closing the dialog puts the comment into the record file, as it was written."""
    out = run(tmp_path)
    typed, sent = out[0], out[1]
    assert typed["text"] == "这局接风那手打得好"
    assert typed["taValue"] == "这局接风那手打得好"
    assert len(sent["posts"]) == 1
    post = sent["posts"][0]
    assert post["url"] == "/api/room/comment"
    assert post["body"] == {"room": "room1", "token": "tok1", "note": "这局接风那手打得好"}


def test_an_empty_comment_is_not_sent(tmp_path):
    """Nothing to save when nothing was written."""
    out = run(tmp_path)
    assert out[2]["postsAfterEmpty"] == 1     # still only the one from before


def test_the_box_can_be_filled_from_the_outside(tmp_path):
    """A new round starts: the comment of the round before is cleared."""
    out = run(tmp_path)
    assert out[3]["text"] == "下一局的点评"
    assert out[3]["taValue"] == "下一局的点评"


def test_the_box_says_what_it_is_and_has_no_button(tmp_path):
    """「记录本局打牌体验(64字以内)」，没有点评按钮（关掉弹窗就存）。"""
    out = run(tmp_path)
    typed = out[0]
    assert typed["label"] == "记录本局打牌体验(64字以内)", typed
    assert typed["buttons"] == 0, "the comment box still has a button"
    assert str(typed["maxlength"]) == "64", "the box takes more than 64 characters"


def test_the_comment_is_saved_once_although_the_dialog_asks_twice(tmp_path):
    """结算弹窗关的时候，点评**只存一次、只提示一次**：
    「下一局」那个按钮存一次，弹窗关闭又存一次 —— 以前是两个请求、两条提示。"""
    out = run(tmp_path)
    twice = out[-1]
    assert twice["postsTwice"] == 1, twice      # one request, not two
    assert twice["toastsTwice"] == 1, twice     # one toast, not two


def test_the_result_dialog_saves_the_comment_when_it_is_closed():
    """关掉结算弹窗（或者点下一局）就把点评存进这一局的对局文件。"""
    src = open(os.path.join(JS_DIR, "table.js"), encoding="utf-8").read()
    dialog = src[src.index("function showResult()"):src.index("// ------------------------------------------------------------ animations")]
    assert "onClose: () => saveComment()" in dialog, "closing the dialog does not save the comment"
    assert "saveComment(); send({ action: 'ready' })" in dialog, "the next round does not save it"
    assert "function saveComment()" in src, "there is no saveComment"
    # the 点评 button is gone from the box
    assert "T('点评')" not in open(os.path.join(JS_DIR, "comment.js"), encoding="utf-8").read()
