"""首页和开一桌的界面：版本号、去掉页脚、玩法长度和昵称在开桌按钮旁边，
其余设置收进高级设置。

The home page and the setup page are drawn by `viewHome` / `viewSetup` (main.js), which
need a whole page around them, so these checks look at the source.
"""
import os
import re

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")


def source(name: str) -> str:
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def between(src: str, start: str, end: str) -> str:
    i = src.index(start)
    j = src.index(end, i)
    return src[i:j]


def test_the_home_page_shows_the_version_and_no_foot():
    src = source("main.js")
    home = between(src, "async function viewHome()", "// ---------------------------------------------------------------- permissions")
    assert "home-foot" not in home, "the foot of the home page is back"
    # the version stands under the name
    assert "tagline.textContent = `v${info.version}`" in home
    # the old line of text is gone
    assert "纯自对弈强化学习训练的掼蛋 AI" not in src
    # and the style of the foot is gone with it
    assert "home-foot" not in source("../css/app.css")


def test_the_length_of_the_game_and_the_name_are_by_the_start_button():
    src = source("main.js")
    setup = between(src, "async function viewSetup()", "async function start()")
    # the game is a match (竞技模式) unless it is changed
    assert "length: 'full'" in setup, "the match mode is not the default any more"
    # the length of the game and the name are on the page, in front of the start button
    page = between(src, "  function render() {\n    const teach = cfg.mode === 'teach';", "  async function start() {")
    start_at = page.index("onclick: start")
    assert page.index("T('玩法长度')") < start_at, "the length of the game is not on the page"
    assert page.index("T('你的昵称')") < start_at, "the name is not next to the start button"
    # one panel only: the seats, and under the table the length and the name
    assert page.count("class: 'panel'") == 1, "the setup page should be one panel"
    mini_at = page.index("mini,")
    assert mini_at < page.index("T('玩法长度')") < page.index("T('你的昵称')"), \
        "the length and the name stand under the table"


def test_the_other_settings_are_in_the_advanced_window():
    src = source("main.js")
    setup = between(src, "async function viewSetup()", "async function start()")
    advanced = between(setup, "function advancedPanels()", "function openAdvanced()")
    page = between(src, "  function render() {\n    const teach = cfg.mode === 'teach';", "  async function start() {")
    for title in ("模式", "出牌时限", "计分", "服务设置", "AI 设置"):
        assert f"T('{title}')" in advanced, f"{title} is not in the advanced settings"
        assert f"T('{title}')" not in page, f"{title} is still on the page"
    # the model and the speed of the AI go with the way the AI thinks
    assert "T('AI 模型')" in advanced
    assert "T('AI 出牌速度')" in advanced
    assert "T('AI 模型')" not in page
    assert "T('AI 出牌速度')" not in page
    # 只做主机 is a switch in the advanced settings, not a choice on the page
    assert "只做主机" in advanced
    assert "只做主机" not in page
    assert "T('入座打牌')" not in setup, "the host always plays unless the switch says not"
    # the window opens from a button next to the start button
    assert "T('高级设置')" in page
    assert "openAdvanced" in page
