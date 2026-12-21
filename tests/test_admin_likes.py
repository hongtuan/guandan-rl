"""系统管理员（微信登录的那一套）+ 牌局记录的点赞。

- 微信登录给的是**唯一标识**（openid/unionid 算出来的 uid），所以认的是 uid：
  换手机、清缓存、换浏览器都还是同一个人。昵称只用来「第一次登录时认一下」。
- 系统管理员能**删牌局记录**（清理数据）。
- 牌局记录可以**点赞**：赞数写在记录文件里，列表里能按时间或按点赞排序。

不需要 PyTorch：直接用规则引擎。
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from guandan.server import history
from guandan.server.room import Room

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
node = shutil.which("node") or shutil.which("nodejs")


@pytest.fixture(autouse=True)
def rec_dir(tmp_path, monkeypatch):
    """The records go into a temporary folder (not the real playHistory)."""
    d = tmp_path / "playHistory"
    monkeypatch.setenv("GUANDAN_PLAY_HISTORY_DIR", str(d))
    return d


@pytest.fixture(autouse=True)
def settings_dir(tmp_path, monkeypatch):
    """The settings (who is an administrator) in a temporary folder."""
    monkeypatch.setenv("GUANDAN_HOME", str(tmp_path / "home"))
    return tmp_path / "home"


def make_room():
    seats = [{"kind": "ai"} for _ in range(4)]
    return Room("real", seats, hint_model=None, length="full", seed=7)


def write_record(note="这局打得不错"):
    """A record file on the server (as the table writes it)."""
    rec = history.build_record(make_room(), note=note, include_history=True)
    name, _ = history.write_record(rec, source="auto")
    return name, rec


# ------------------------------------------------------------------ 微信的唯一标识
def test_the_wechat_login_gives_a_unique_id():
    """微信登录给的是唯一标识：同一个 openid 永远是同一个 uid。"""
    from guandan.server import accounts

    uid = accounts.uid_for("openid-abc", "")
    assert uid and uid == accounts.uid_for("openid-abc", ""), "the same person got two ids"
    assert uid != accounts.uid_for("openid-xyz", ""), "two people got the same id"
    # unionid（同一个微信在公众号和开放平台下）优先
    assert accounts.uid_for("openid-abc", "union-1") != uid
    assert accounts.uid_for("openid-abc", "union-1") == accounts.uid_for("openid-other", "union-1")


# ------------------------------------------------------------------ 谁是系统管理员
def test_the_named_person_is_the_administrator_by_default():
    """默认：微信昵称「阿团哥」的人是系统管理员（登录一次就把 uid 记下来）。"""
    from guandan.server import perm

    assert "阿团哥" in perm.load()["admin_names"], perm.load()["admin_names"]
    me = {"uid": "o:abc", "nickname": "阿团哥", "wx_nickname": "阿团哥"}
    assert perm.is_wx_admin(me) is True
    # 不是他 ⇒ 不是管理员
    assert perm.is_wx_admin({"uid": "o:xyz", "nickname": "别人", "wx_nickname": "别人"}) is False
    assert perm.is_wx_admin(None) is False
    # 记下 uid 之后，昵称改了也还是管理员
    assert perm.remember_admin(me) is True
    assert "o:abc" in perm.load()["admins"], perm.load()["admins"]
    assert perm.is_wx_admin({"uid": "o:abc", "nickname": "改了名", "wx_nickname": "改了名"}) is True


def test_only_the_wechat_nickname_counts():
    """玩家自己改的名字不能算数 —— 否则谁都能改成「阿团哥」来当管理员。"""
    from guandan.server import perm

    fake = {"uid": "o:zzz", "nickname": "阿团哥", "wx_nickname": "路人甲"}
    assert perm.is_wx_admin(fake) is False, "a nickname the player chose made them an administrator"


def test_the_administrator_list_can_be_changed():
    from guandan.server import perm

    perm.update(admins=["o:one"], admin_names=["阿团哥"])
    d = perm.load()
    assert d["admins"] == ["o:one"]
    assert perm.is_wx_admin({"uid": "o:one", "nickname": " anybody "}) is True
    assert perm.is_wx_admin({"uid": "o:two", "nickname": " anybody "}) is False


# ------------------------------------------------------------------ 删记录
class FakeRequest:
    """Just enough of a request for the endpoints (who is asking)."""

    def __init__(self, host="203.0.113.7", device="", user=None, admin=False, public=True):
        self.client = type("C", (), {"host": host})()
        self.headers = {"x-guandan-device": device} if device else {}
        self.query_params = {}
        self.cookies = {}
        self._user = user
        self._admin = admin
        self._public = public

    def __class_getitem__(cls, item):  # pragma: no cover
        return cls


def patch_ident(monkeypatch, user=None, admin=False, public=True):
    """Make the endpoints see this person."""
    from guandan.server import app as app_mod

    monkeypatch.setattr(app_mod, "ident", lambda request: {
        "user": user, "admin": admin, "device": "dev-1", "host": "1.2.3.4",
        "token": None, "local": False, "public": public, "wx_admin": False})


def test_only_an_administrator_can_delete_a_record(monkeypatch):
    """删牌局记录是系统管理员的特权。"""
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    name, _ = write_record()
    assert history.read_record(name)["note"] == "这局打得不错"

    # 一个普通游客：不行
    patch_ident(monkeypatch, user=None, admin=False)
    with pytest.raises(HTTPException) as e:
        app_mod.api_history_delete({"name": name}, FakeRequest())
    assert e.value.status_code == 403
    assert history.read_record(name), "the record was deleted anyway"

    # 房主：可以
    patch_ident(monkeypatch, admin=True)
    out = app_mod.api_history_delete({"name": name}, FakeRequest())
    assert out["ok"] is True
    assert not os.path.exists(os.path.join(history.history_dir(), name))
    assert [f["name"] for f in history.list_records()] == []


def test_deleting_a_record_that_is_not_there(monkeypatch):
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    patch_ident(monkeypatch, admin=True)
    with pytest.raises(HTTPException) as e:
        app_mod.api_history_delete({"name": "gdh_2020_01_01_00_00_00.json"}, FakeRequest())
    assert e.value.status_code == 404
    # a name that is not a record file at all
    with pytest.raises(HTTPException) as e:
        app_mod.api_history_delete({"name": "../../etc/passwd"}, FakeRequest())
    assert e.value.status_code == 400


# ------------------------------------------------------------------ 点赞
def test_a_round_can_be_liked_and_unliked(monkeypatch):
    """点赞：赞数写在记录文件里，列表里能看见，也知道自己点过没有。"""
    from guandan.server import app as app_mod

    name, _ = write_record()
    patch_ident(monkeypatch, user={"uid": "o:one", "nickname": "小明"})

    out = app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    assert out["likes"] == 1 and out["liked"] is True
    rec = history.read_record(name)
    assert len(rec["likes"]) == 1, rec.get("likes")
    assert "u:o:one" in rec["likes"], rec.get("likes")   # 键是 "u:" + uid（登录的人）

    # the list says how many likes and whether this person liked it
    data = app_mod.api_history(FakeRequest())
    item = data["files"][0]
    assert item["likes"] == 1
    assert item["liked"] is True

    # unliking
    out = app_mod.api_history_like({"name": name, "on": False}, FakeRequest())
    assert out["likes"] == 0 and out["liked"] is False
    assert not history.read_record(name)["likes"]


def test_everyone_has_their_own_like(monkeypatch):
    """两个人点同一局 ⇒ 两个赞。"""
    from guandan.server import app as app_mod

    name, _ = write_record()
    patch_ident(monkeypatch, user={"uid": "o:one", "nickname": "小明"})
    app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    patch_ident(monkeypatch, user={"uid": "o:two", "nickname": "小红"})
    app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    assert set(history.read_record(name)["likes"].keys()) == {"u:o:one", "u:o:two"}

    # the same person liking it twice does not count twice
    patch_ident(monkeypatch, user={"uid": "o:one", "nickname": "小明"})
    app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    assert len(history.read_record(name)["likes"]) == 2


def test_a_guest_may_not_like(monkeypatch):
    """从公网进来的游客不能点赞（登录之后才行）。"""
    from fastapi import HTTPException

    from guandan.server import app as app_mod

    name, _ = write_record()
    patch_ident(monkeypatch, user=None, admin=False, public=True)
    with pytest.raises(HTTPException) as e:
        app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    assert e.value.status_code == 403
    assert not history.read_record(name).get("likes")


# ------------------------------------------------------------------ 排序
def test_the_list_is_sorted_by_likes_and_time_together(monkeypatch):
    """综合排序：赞多的在前；赞一样多时新的在前（这才是默认的顺序）。"""
    from guandan.server import app as app_mod

    names = []
    for i in range(3):
        name, _ = write_record(f"第 {i} 局")
        names.append(name)
    # the last one gets the most likes (three people)
    for who in ("o:one", "o:two", "o:three"):
        patch_ident(monkeypatch, user={"uid": who, "nickname": "谁"})
        app_mod.api_history_like({"name": names[-1], "on": True}, FakeRequest())
    patch_ident(monkeypatch, user={"uid": "o:one", "nickname": "小明"})
    app_mod.api_history_like({"name": names[0], "on": True}, FakeRequest())

    # 默认：综合排序（赞多在前，一样多新的在前）
    hot = app_mod.api_history(FakeRequest())["files"]
    assert hot[0]["name"] == names[-1], hot
    assert hot[0]["likes"] == 3
    assert hot[-1]["likes"] == 0
    # 赞一样多的中间那一个（1 个赞）排在 0 个赞的前面
    assert [f["likes"] for f in hot] == [3, 1, 0], hot

    # 纯按时间：新的在前（不看赞）
    by_time = app_mod.api_history(FakeRequest(), sort="time")["files"]
    assert [f["name"] for f in by_time][0] == names[-1], "by time the newest comes first"
    assert [f["likes"] for f in by_time] == [3, 0, 1], by_time


def test_a_like_does_not_change_the_time_order(monkeypatch):
    """点赞会改文件（文件时间变了），但这一局是什么时候打的不能变。"""
    from guandan.server import app as app_mod

    name, _ = write_record()
    before = app_mod.api_history(FakeRequest())["files"][0]["created_ts"]
    patch_ident(monkeypatch, user={"uid": "o:one", "nickname": "小明"})
    app_mod.api_history_like({"name": name, "on": True}, FakeRequest())
    after = app_mod.api_history(FakeRequest())["files"][0]["created_ts"]
    assert after == before, "the time of the round changed when somebody liked it"


# ------------------------------------------------------------------ 界面
STUB = """
class N {
  constructor(tag) { this.tagName = String(tag).toUpperCase(); this.children = []; this.attrs = {};
                      this.className = ''; this.text = ''; this.style = {}; this.dataset = {};
                      this.classList = { add: (c) => { if (!this.className.split(' ').includes(c)) this.className = (this.className + ' ' + c).trim(); },
                                         remove: (c) => { this.className = this.className.split(' ').filter((x) => x !== c).join(' '); },
                                         contains: (c) => this.className.split(' ').includes(c),
                                         toggle: (c, on) => { if (on) this.classList.add(c); else this.classList.remove(c); } };
                      this.listeners = {}; this.value = 0; }
  get childNodes() { return this.children; }
  get title() { return this.attrs.title || ''; }
  set title(v) { this.attrs.title = v; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
  appendChild(c) { this.children.push(c); return c; }
  append(...nodes) { for (const n of nodes) if (n) this.children.push(n); }
  replaceChildren(...nodes) { this.children = nodes.filter(Boolean); }
  remove() {}
  focus() {}
  getBoundingClientRect() { return { left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 }; }
  querySelectorAll(sel) { const want = String(sel).replace(/^[.]/, ''); const out = [];
    const walk = (n) => { if (String(n.className || '').split(' ').includes(want)) out.push(n);
      for (const c of n.children || []) walk(c); };
    walk(this); return out; }
  addEventListener(k, fn) { (this.listeners[k] = this.listeners[k] || []).push(fn); }
  removeEventListener() {}
  set innerHTML(v) { this.html = v; }
  get textContent() { return this.text; }
  set textContent(v) { this.text = String(v); }
}
globalThis.Element = class Element { };
globalThis.Node = N;
globalThis.document = { createElement: (t) => new N(t), createTextNode: (t) => { const n = new N('#text'); n.text = String(t); return n; },
                        getElementById: () => null, addEventListener: () => {}, removeEventListener: () => {},
                        body: new N('body'), documentElement: new N('html') };
globalThis.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
globalThis.window = { matchMedia: () => ({ matches: false, addEventListener: () => {} }) };
globalThis.location = { hash: '', origin: 'http://localhost', protocol: 'http:', host: 'localhost' };
Object.defineProperty(globalThis, 'navigator', { value: { userAgent: 'node' },
                                                configurable: true, writable: true });
globalThis.confirm = () => true;
globalThis.__urls = [];
globalThis.fetch = async (url) => {
  globalThis.__urls.push(url);
  return {
    ok: true, status: 200,
    json: async () => ({
      dir: '/tmp', sort: 'time',
      files: [{ name: 'gdh_2026_12_17_10_00_00.json', size: 100, mtime: 1, likes: 7, liked: false,
                created_at: '2026-12-17T10:00:00', round_no: 1, level_name: '2', seats: ['甲', '乙'] }],
    }),
  };
};
"""

CHECK_PANEL = """
const { historyPanel } = await import(process.argv[2]);
const box = await historyPanel({ isAdmin: true });
function byClass(cls) {
  let found = null;
  const walk = (n) => {
    if (found) return;
    if (String(n.className || '').split(' ').includes(cls)) { found = n; return; }
    for (const c of n.children || []) walk(c);
  };
  walk(box);
  return found;
}
function textOf(el) {
  let out = '';
  const walk = (n) => { if (n.text) out += n.text + '|'; for (const c of n.children || []) walk(c); };
  walk(el);
  return out;
}
const like = byClass('like');
const bar = byClass('hist-bar');
const buttons = bar ? bar.children.filter((c) => c.tagName === 'BUTTON') : [];
const before = buttons.map((b) => b.className);
// click the second one (最新): it must light up and the list must be read again
if (buttons[1] && buttons[1].listeners.click) buttons[1].listeners.click[0]({});
await new Promise((r) => setTimeout(r, 80));
const after = (byClass('hist-bar') ? byClass('hist-bar').children : [])
  .filter((c) => c.tagName === 'BUTTON').map((b) => b.className);
console.log(JSON.stringify({
  hasLike: !!like,
  likeText: like ? textOf(like) : null,
  hasBar: !!bar,
  barText: bar ? textOf(bar) : null,
  hasDelete: !!byClass('danger'),
  before, after,
  urls: globalThis.__urls,
}));
process.exit(0);
"""


def _modules(tmp_path):
    """The javascript modules the panel needs, as .mjs."""
    # history.js imports replay.js (the columns of a hand come from the play history)
    names = ("util", "cards", "why", "comment", "i18n", "lang_main", "lang_table", "lang_train",
             "replay", "history", "viewport")
    for name in names:
        src = open(os.path.join(JS_DIR, name + ".js"), encoding="utf-8").read()
        for other in names:
            src = src.replace("from './%s.js'" % other, "from './%s.mjs'" % other)
        (tmp_path / (name + ".mjs")).write_text(src)
    return tmp_path / "history.mjs"


@pytest.mark.skipif(not node, reason="node is not installed")
def test_the_record_list_shows_the_likes_and_the_sort(tmp_path):
    """列表里每一条都有赞和赞数，管理员还有删除，上头有排序。"""
    hist = _modules(tmp_path)
    script = tmp_path / "check_panel.mjs"
    script.write_text(STUB + CHECK_PANEL)
    res = subprocess.run([node, str(script), str(hist)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    got = json.loads(res.stdout.strip().splitlines()[-1])
    assert got["hasLike"] is True, got
    assert "7" in got["likeText"], got       # the number of likes
    assert got["hasBar"] is True, got         # the sort bar
    assert got["hasDelete"] is True, got      # the administrator can delete a record
    # 点一下排序：按钮要变亮，列表要重新读（原来点了没反应，看着像坏了）
    assert got["before"] != got["after"], got
    assert any("primary" in c for c in got["after"]), got
    assert len(got["urls"]) >= 2, got
    assert "sort=time" in got["urls"][-1], got


def test_the_record_row_has_a_like_button_and_the_admin_a_delete_button():
    """列表里每一条都有赞；系统管理员还有删除。"""
    src = open(os.path.join(JS_DIR, "history.js"), encoding="utf-8").read()
    row = src[src.index("function historyRow"):src.index("// The saved rounds, five on a page")]
    assert "api.post('/api/history/like'" in row, "the like button does nothing"
    assert "opts.isAdmin" in row, "the administrator has no delete button"
    assert "T('删除')" in row
    # the sort bar
    assert "'/api/history?sort=' + encodeURIComponent(sort)" in src, "the list cannot be sorted"
    assert "T('最热')" in src and "T('最新')" in src, "the sort bar has no buttons"
    # 点一下之后按钮要变亮（原来点了没反应，看起来像坏了）
    assert "sort = key; drawBar(); reload();" in src, "the sort button does not light up"
    # the home page tells the panel who the administrator is
    main = open(os.path.join(JS_DIR, "main.js"), encoding="utf-8").read()
    assert "isAdmin: !!(me.admin || me.wx_admin)" in main, "the administrator cannot delete records"
    # and the settings dialog can pick the administrators
    assert "'/api/accounts'" in main, "the list of people cannot be read"
    assert "st.admins" in main


def _media_bodies(css: str, needle: str) -> list:
    """The bodies of the @media blocks whose condition contains `needle`."""
    out = []
    for m in re.finditer(r"@media([^{]*)\{", css):
        if needle not in m.group(1):
            continue
        depth, i = 1, m.end()          # find the matching closing brace
        while i < len(css) and depth:
            if css[i] == "{":
                depth += 1
            elif css[i] == "}":
                depth -= 1
            i += 1
        out.append(css[m.end():i - 1])
    return out


def test_the_record_list_stacks_its_info_on_a_portrait_screen():
    """竖屏（窄屏）：记录的每一条**一行一行地摆**（三行：标题 / 时间备注 / 按钮）。

    两列（标题 | 按钮）在窄屏上挤成一团 —— 读不了，按钮也点不着（用户 2026-12-20）。
    宽屏还是两列（一屏看全）。"""
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    plain = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    bodies = _media_bodies(plain, "orientation: portrait")
    assert bodies, "the portrait screens have no rules of their own"
    body = "\n".join(bodies)
    # 一列：这条记录竖着摆（不是「标题 | 按钮」两列并排）
    assert re.search(r"\.hist-row\s*\{[^}]*flex-direction:\s*column", body), body
    # 三行：标题第一行、时间备注第二行、按钮第三行
    for sel, order in ((".t", 1), (".n", 2), (".acts", 3)):
        m = re.search(re.escape(sel) + r"\s*\{[^}]*order:\s*" + str(order) + r"\b", body)
        assert m, f"{sel} is not on row {order}: {body}"
    # 宽屏那套还是两列（别把桌面也改了）
    row = re.search(r"\.hist-row\s*\{([^}]*)\}", plain)
    assert "grid-template-columns: 1fr auto" in row.group(1), row.group(1)
