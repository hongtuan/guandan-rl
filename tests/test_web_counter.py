"""The card counter's table: the columns and the numbers behind them.

The engine numbers the kinds of combination (src/moves.rs): 1 single, 2 pair, 3 triple,
4 full house, 5 straight, 6 tube, 7 plate, 8 bomb, 9 straight flush, 10 joker bomb. The
front end counts them by those numbers, so the two have to agree — a wrong number would
silently show the wrong column.
"""
import json
import os
import re
import shutil
import subprocess

import pytest

from guandan.server.room import NUM_KINDS

JS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                      "python", "guandan", "web", "js")
CARDS_JS = os.path.join(JS_DIR, "cards.js")

node = shutil.which("node") or shutil.which("nodejs")
needs_node = pytest.mark.skipif(not node, reason="node is not installed")

# the kinds the engine knows, and what they are called (src/moves.rs)
ENGINE_KINDS = {
    1: "Single", 2: "Pair", 3: "Triple", 4: "FullHouse", 5: "Straight",
    6: "Tube", 7: "Plate", 8: "Bomb", 9: "StraightFlush", 10: "JokerBomb",
}


def cards_source() -> str:
    with open(CARDS_JS, encoding="utf-8") as f:
        return f.read()


def play_columns() -> list:
    """The columns of the table, as the frontend defines them."""
    src = cards_source()
    block = re.search(r"export const PLAY_COLUMNS = \[(.*?)\n\];", src, re.S)
    assert block, "cards.js has no PLAY_COLUMNS"
    out = []
    for m in re.finditer(r"label: '([^']+)', kinds: \[([0-9, ]+)\]", block.group(1)):
        kinds = [int(k) for k in m.group(2).split(",") if k.strip()]
        out.append((m.group(1), kinds))
    return out


def test_the_columns_cover_every_kind_the_engine_knows():
    """Every combination the engine can play is counted under its own kind."""
    cols = play_columns()
    assert cols, "no columns"
    used = [k for _, kinds in cols for k in kinds]
    assert sorted(used) == sorted(ENGINE_KINDS), "every kind must be counted exactly once"
    for _, kinds in cols:
        for k in kinds:
            assert 0 < k < NUM_KINDS, f"kind {k} is not one the engine knows"


def test_the_joker_bomb_counts_as_a_bomb():
    cols = dict((label, kinds) for label, kinds in play_columns())
    assert 8 in cols["炸弹"], "the bomb is missing"
    assert 10 in cols["炸弹"], "the joker bomb is a bomb as well"
    assert 9 in cols["同花顺"]
    assert 4 in cols["三带二"]
    assert 6 in cols["三连对"]
    assert 7 in cols["钢板"]
    assert 5 in cols["顺子"]
    assert 3 in cols["三张"]
    assert 2 in cols["对子"]
    assert 1 in cols["单张"]


@needs_node
def test_the_counts_are_put_in_the_right_columns(tmp_path):
    """Every kind lands in its own column, and the joker bomb in the bomb column."""
    src = cards_source().replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text("""
const mod = await import(process.argv[2]);
// one of every kind the engine knows
const counts = new Array(12).fill(0);
counts[1] = 3;   // single
counts[2] = 2;   // pair
counts[3] = 1;   // triple
counts[4] = 4;   // full house
counts[5] = 5;   // straight
counts[6] = 6;   // tube
counts[7] = 7;   // plate
counts[8] = 8;   // bomb
counts[9] = 9;   // straight flush
counts[10] = 10; // joker bomb
const out = mod.playedKinds(counts);
const labels = mod.PLAY_COLUMNS.map((c) => c.label);
console.log(JSON.stringify({ labels, out }));
""")
    res = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    got = json.loads(res.stdout.strip().splitlines()[-1])

    assert got["labels"] == ["炸弹", "同花顺", "三带二", "三连对", "钢板", "顺子", "三张", "对子", "单张"]
    # in the order of the columns: the bomb column holds the bomb and the joker bomb
    assert got["out"] == [8 + 10, 9, 4, 6, 7, 5, 1, 2, 3]


@needs_node
def test_the_wild_card_is_counted_apart_from_the_level_card(tmp_path):
    """逢人配 (the heart of the level card) has a count of its own: there are 2 of them,
    and the level card keeps the other 6 cards of that rank."""
    src = cards_source().replace("import { T, isEn } from './i18n.js';", "const T = (s) => s; const isEn = false;")
    mod = tmp_path / "cards.mjs"
    mod.write_text(src)
    script = tmp_path / "check.mjs"
    script.write_text("""
const mod = await import(process.argv[2]);
const LEVEL = 4;                       // the level card is the 6
const wild = LEVEL * 4 + 1;            // the heart of the level card is the wild card
const plain = LEVEL * 4 + 0;           // a spade 6: a plain level card
const find = (rows, l) => rows.find((c) => c.label === l);
const fresh = mod.cardCounter([], [], LEVEL);
const wildOut = mod.cardCounter([], [[wild]], LEVEL);
const plainOut = mod.cardCounter([], [[plain]], LEVEL);
const inHand = mod.cardCounter([wild, plain], [], LEVEL);
console.log(JSON.stringify({
  labels: fresh.map((c) => c.label),
  wild: find(fresh, '♥').left,
  wildTotal: find(fresh, '♥').total,
  level: find(fresh, '6').left,
  levelTotal: find(fresh, '6').total,
  wildAfter: find(wildOut, '♥').left,
  levelAfterWild: find(wildOut, '6').left,
  levelAfterPlain: find(plainOut, '6').left,
  wildAfterPlain: find(plainOut, '♥').left,
  wildInHand: find(inHand, '♥').left,
  levelInHand: find(inHand, '6').left,
}));
""")
    res = subprocess.run([node, str(script), str(mod)], capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stdout + res.stderr
    got = json.loads(res.stdout.strip().splitlines()[-1])

    # the wild card sits right after the small joker
    assert got["labels"][:4] == ["大", "小", "♥", "6"], got
    # nothing played yet: 2 wild cards, 6 level cards
    assert (got["wild"], got["wildTotal"]) == (2, 2), got
    assert (got["level"], got["levelTotal"]) == (6, 6), got
    # a wild card that was played is not a level card
    assert got["wildAfter"] == 1, got
    assert got["levelAfterWild"] == 6, got
    # a plain level card that was played is not a wild card
    assert got["levelAfterPlain"] == 5, got
    assert got["wildAfterPlain"] == 2, got
    # the cards in my hand are counted the same way
    assert (got["wildInHand"], got["levelInHand"]) == (1, 5), got


def test_the_counter_is_a_table_with_a_header():
    """记牌器是一张表：表头是牌点，下面一行是剩下的张数。"""
    src = open(os.path.join(JS_DIR, "table.js"), encoding="utf-8").read()
    counter = src[src.index("function renderCounter()"):src.index("function renderTop()")]
    assert "h('table'" in counter, "the counter is not a table"
    assert "h('thead'" in counter, "the table has no header"
    assert "h('tbody'" in counter, "the table has no body"
    assert "T('牌点')" in counter, "the header does not say what the columns are"
    assert "T('剩余')" in counter, "the row does not say what the numbers are"
    # the ranks and the numbers are drawn in one size
    css = open(os.path.join(JS_DIR, "../css/app.css"), encoding="utf-8").read()
    rule = re.search(r"\.counter th, \.counter td \{[^}]*\}", css)
    assert rule, "the counter has no rule for its cells"
    assert "font-size" in rule.group(0), "the cells have no size of their own"
