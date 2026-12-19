"""The web UI is plain ES modules: a wrong import breaks the whole page (the browser
cannot load the module, so nothing is drawn).

These checks look at the sources: every name that is imported from another module of the
folder has to be exported by it, and the interface text has to be translated.
"""
import os
import re

import pytest

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")


def js_files():
    return sorted(f for f in os.listdir(JS_DIR) if f.endswith(".js"))


def source(name):
    with open(os.path.join(JS_DIR, name), encoding="utf-8") as f:
        return f.read()


def exported(src: str) -> set:
    """The names a module exports."""
    names = set()
    for m in re.finditer(r"^export\s+(?:const|let|var|function|async function|class)\s+([A-Za-z_$][\w$]*)",
                         src, re.M):
        names.add(m.group(1))
    for m in re.finditer(r"^export\s*\{([^}]*)\}", src, re.M):
        for part in m.group(1).split(","):
            part = part.strip()
            if not part:
                continue
            names.add(part.split(" as ")[-1].strip())
    if re.search(r"^export\s+default", src, re.M):
        names.add("default")
    return names


def imported(src: str) -> list:
    """(name, module) of every named import of a module of this folder."""
    out = []
    for m in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*'\./([^']+)'", src):
        for part in m.group(1).split(","):
            part = part.strip()
            if part:
                out.append((part.split(" as ")[0].strip(), m.group(2)))
    return out


@pytest.mark.parametrize("name", js_files())
def test_every_imported_name_is_exported(name):
    """A name that is not exported makes the browser refuse to load the module."""
    src = source(name)
    for want, mod in imported(src):
        if not os.path.exists(os.path.join(JS_DIR, mod)):
            pytest.fail(f"{name} imports from {mod}, which does not exist")
        have = exported(source(mod))
        assert want in have, f"{name} imports {{ {want} }} from {mod}, which does not export it"


@pytest.mark.parametrize("name", js_files())
def test_no_module_imports_itself(name):
    src = source(name)
    for want, mod in imported(src):
        assert mod != name, f"{name} imports from itself"


def test_the_interface_text_is_translated():
    """Every Chinese string shown with T() has an English translation."""

    def dict_keys(src: str) -> set:
        # a dictionary may put several keys on one line, so look at the whole file
        return set(re.findall(r"'([^']+)'\s*:", src))

    known = dict_keys(source("i18n.js")) | dict_keys(source("lang_main.js")) \
        | dict_keys(source("lang_table.js")) | dict_keys(source("lang_train.js"))
    for name in ("history.js", "table.js", "main.js", "cards.js", "train.js", "swap.js"):
        for text in re.findall(r"T\('([^']+)'", source(name)):
            assert text in known, f"{name} shows {text!r}, which has no translation"


def test_there_is_no_english_interface_any_more():
    """这个系统只做中文界面了：首页上的中英切换按钮去掉了，语言写死中文。

    英文的词典（lang_*.js）还留着 —— 不占多少东西，以后想要的话把 i18n.js 里的
    isEn 改回按 localStorage 读就能回来。"""
    main = source("main.js")
    assert "langSwitch" not in main, "the language switch is still on the home page"
    assert "setLang" not in main, "the home page can still switch the language"
    assert "English" not in main, "the English button is still there"
    i18n = source("i18n.js")
    assert "export const isEn = false;" in i18n, "the interface can still be English"
    assert "export const lang = 'zh';" in i18n, "the language is not fixed to Chinese"
    assert "export function setLang" not in i18n, "there is still a way to switch the language"
    # the dictionaries are still there (they can come back any time)
    for name in ("lang_main.js", "lang_table.js", "lang_train.js"):
        assert source(name), f"{name} is gone"


def test_the_record_module_is_served():
    """The new module has to be in the folder the server serves."""
    assert "history.js" in js_files()


def test_the_ways_of_arranging_are_translated():
    """The labels of the ways of arranging and the kinds of a column are looked up by their
    value, not by a literal in the code, so the check above cannot see them."""

    def dict_keys(src: str) -> set:
        return set(re.findall(r"'([^']+)'\s*:", src))

    known = dict_keys(source("i18n.js")) | dict_keys(source("lang_main.js")) \
        | dict_keys(source("lang_table.js")) | dict_keys(source("lang_train.js"))
    for label in ("多牌型", "少单张", "多炸弹", "多同花", "排大小", "排花色",
                  "花色", "大牌", "中牌", "小牌"):
        assert label in known, f"the label {label!r} has no English translation"
