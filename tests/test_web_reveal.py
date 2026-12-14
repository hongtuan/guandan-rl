"""明牌的隐藏入口（PC 热键 Alt+R、手机双指长按）——用 node 真的驱动一遍。

工具栏里的「明牌/盖牌」按钮是隐藏的，这两条路是唯一的入口，所以它们坏了
（热键被改掉、手势不再触发）只有在这里才看得出来。

node 不在 CI 里，所以找不到 node 时这些用例跳过（CI 仍然跑 test_web_modules.py
那套静态检查）。
"""
import json
import os
import shutil
import subprocess
import textwrap

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def table_js() -> str:
    with open(os.path.join(JS_DIR, "table.js"), encoding="utf-8") as f:
        return f.read()


def test_the_reveal_button_stays_hidden():
    """工具栏里不该再出现「明牌/盖牌」按钮 —— 只留热键和手势两条隐藏入口。"""
    src = table_js()
    assert "const SHOW_REVEAL_BTN = false;" in src, "the reveal button was put back"
    # the button is still in the code, but only behind the flag
    assert "if (SHOW_REVEAL_BTN &&" in src, "the reveal button is not behind SHOW_REVEAL_BTN"
    # and the two hidden entries are wired to the same function
    assert "isRevealHotkey(e" in src and "toggleReveal()" in src
    assert "twoFingerHold(board" in src


def run_js(body: str) -> dict:
    """跑一段 node 脚本（它 import 真实的 reveal.js），返回最后一行 JSON。"""
    script = textwrap.dedent(f"""
        import {{ isRevealHotkey, twoFingerHold }} from {os.path.join(JS_DIR, 'reveal.js')!r};
        {textwrap.indent(textwrap.dedent(body), ' ' * 8)}
    """)
    out = subprocess.run([NODE, "--input-type=module", "-e", script],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_the_hotkey_is_alt_r():
    """Alt+R 触发；光秃秃的 R、别的组合键都不触发。"""
    def key(**kw):
        base = {"code": "KeyR", "altKey": True, "target": {"tagName": "DIV"}}
        base.update(kw)
        return base

    assert run_js("""
        const base = { code: 'KeyR', altKey: true, target: { tagName: 'DIV' } };
        const cases = {
          alt_r: isRevealHotkey(base),
          plain_r: isRevealHotkey({ ...base, altKey: false }),
          shift_r: isRevealHotkey({ ...base, shiftKey: true }),
          ctrl_r: isRevealHotkey({ ...base, ctrlKey: true }),
          meta_r: isRevealHotkey({ ...base, metaKey: true }),
          other_key: isRevealHotkey({ ...base, code: 'KeyH' }),
          repeated: isRevealHotkey({ ...base, repeat: true }),
          in_input: isRevealHotkey({ ...base, target: { tagName: 'INPUT' } }),
          in_textarea: isRevealHotkey({ ...base, target: { tagName: 'TEXTAREA' } }),
          editable: isRevealHotkey({ ...base, target: { tagName: 'DIV', isContentEditable: true } }),
          modal_open: isRevealHotkey(base, { modalOpen: true }),
        };
        console.log(JSON.stringify(cases));
    """) == {
        "alt_r": True, "plain_r": False, "shift_r": False, "ctrl_r": False,
        "meta_r": False, "other_key": False, "repeated": False,
        "in_input": False, "in_textarea": False, "editable": False, "modal_open": False,
    }


def test_the_hotkey_is_not_bound_to_a_letter_key():
    """热键不能退化成单键 —— 单键太容易误触。"""
    assert run_js("""
        const e = { code: 'KeyR', altKey: false, target: { tagName: 'DIV' } };
        console.log(JSON.stringify({ bare: isRevealHotkey(e) }));
    """) == {"bare": False}


# --- the two-finger hold ---------------------------------------------------

ELEMENT_STUB = """
class El {
  constructor() { this.h = {}; }
  addEventListener(k, f) { (this.h[k] = this.h[k] || []).push(f); }
  removeEventListener(k, f) { this.h[k] = (this.h[k] || []).filter((x) => x !== f); }
  fire(k, e) { (this.h[k] || []).forEach((f) => f(e)); }
}
"""


def test_two_fingers_hold_fires_after_the_delay():
    """两指按住到点才触发；单指按多久都不触发。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, onFire: () => { fired++; } });
        const touch = (id) => ({ pointerId: id, pointerType: 'touch', clientX: 10, clientY: 10,
                                 target: {}, preventDefault() {} });
        el.fire('pointerdown', touch(1));
        await new Promise((r) => setTimeout(r, 120));
        const after_one_finger = fired;
        el.fire('pointerdown', touch(2));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ after_one_finger, after_two: fired }));
        stop();
    """) == {"after_one_finger": 0, "after_two": 1}


def test_a_finger_that_slides_away_cancels_the_hold():
    """手指滑走了就不是长按。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, slop: 24, onFire: () => { fired++; } });
        const touch = (id, x, y) => ({ pointerId: id, pointerType: 'touch', clientX: x, clientY: y,
                                      target: {}, preventDefault() {} });
        el.fire('pointerdown', touch(1, 10, 10));
        el.fire('pointerdown', touch(2, 10, 10));
        el.fire('pointermove', touch(1, 200, 10));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ fired }));
        stop();
    """) == {"fired": 0}


def test_lifting_one_finger_cancels_the_hold():
    """抬起一指就取消。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, onFire: () => { fired++; } });
        const touch = (id) => ({ pointerId: id, pointerType: 'touch', clientX: 10, clientY: 10,
                                 target: {}, preventDefault() {} });
        el.fire('pointerdown', touch(1));
        el.fire('pointerdown', touch(2));
        el.fire('pointerup', touch(2));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ fired }));
        stop();
    """) == {"fired": 0}


def test_the_mouse_does_not_start_the_gesture():
    """鼠标不参与手势 —— 鼠标走热键。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, onFire: () => { fired++; } });
        const mouse = (id) => ({ pointerId: id, pointerType: 'mouse', clientX: 10, clientY: 10,
                                 target: {}, preventDefault() {} });
        el.fire('pointerdown', mouse(1));
        el.fire('pointerdown', mouse(2));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ fired }));
        stop();
    """) == {"fired": 0}


def test_the_gesture_only_starts_on_an_allowed_target():
    """落在按钮上的两指按住不算数（targetOk 由 table.js 限定牌桌空白处）。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, targetOk: (t) => t && t.ok === true,
                                          onFire: () => { fired++; } });
        const touch = (id, target) => ({ pointerId: id, pointerType: 'touch', clientX: 10, clientY: 10,
                                        target, preventDefault() {} });
        el.fire('pointerdown', touch(1, { ok: false }));
        el.fire('pointerdown', touch(2, { ok: false }));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ fired }));
        stop();
    """) == {"fired": 0}


def test_the_gesture_fires_only_once_per_hold():
    """一次按住只切一次，不会连着切。"""
    assert run_js(ELEMENT_STUB + """
        const el = new El();
        let fired = 0;
        const stop = twoFingerHold(el, { ms: 60, onFire: () => { fired++; } });
        const touch = (id) => ({ pointerId: id, pointerType: 'touch', clientX: 10, clientY: 10,
                                 target: {}, preventDefault() {} });
        el.fire('pointerdown', touch(1));
        el.fire('pointerdown', touch(2));
        await new Promise((r) => setTimeout(r, 120));
        await new Promise((r) => setTimeout(r, 120));
        console.log(JSON.stringify({ fired }));
        stop();
    """) == {"fired": 1}
