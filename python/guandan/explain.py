"""AI 的「思考依据」：把一次决策变成能读的话。

这里有两样东西：

* :func:`build_why` —— 决策用的**数据**：AI 对各个走法的评分、当前的局势、
  出完这手之后手牌的样子（还要几手出得完、几张孤牌、留几个炸弹）。
* :func:`explain` —— 这些数据的**中文说法**：写进牌局记录里，下载下来也读得懂。

⚠️ 这里面**不做任何计算**：每个数都是决策时已经算过的（网络的评分、规则的评分、
引擎里已经拆过的手牌）—— 补上这些字不花 CPU（这个项目的 CPU 已经被搜索占满了）。

界面上显示的是**本地化**的说法（前端拿 ``why`` 自己渲染，见 ``web/js/table.js``），
这里的中文是给记录文件看的。两边的措辞要一样（``tests/test_ai_thinking.py`` 守着）。

口径：`q` 一律是**内部 q 乘 3** 之后的值（期望升级数，单位「级」），
和 ``alts[].q``、提示面板的 ``q``（``server/room.py`` 的 ``Room.hints``）完全一致。
纯规则档（``think="rule"``）没有网络，``value_kind`` 是 ``"rule"``，那个分是**规则分**，
不是级数 —— 文案要分开说。
"""
from __future__ import annotations

from . import _core

# 「差距」的门槛（期望升级数，单位「级」）：差得明显 / 差不多。
# 提示面板的量程是 ±3 级，所以 0.10 大约是量程的 3%。这两个数是起始值，
# 实施后按真实对局里 gap 的分布调（见 docs/ai_thinking.md §10.3）。
GAP_BIG = 0.30
GAP_SMALL = 0.10

# 各 reason 码的中文说法（码来自 src/strategy.rs，和前端的 reasonText 对应）
REASON_TEXT = {
    "forced": "只有这一手可出",
    "timeout": "思考超时，按 AI 快招出牌",
    "tribute_rule": "还贡（按规则还最小牌）",
    "tribute": "还贡（按规则还最小牌）",
    "search": "搜索推演后选定",
    "rule": "规则选定（理牌后按规则出牌）",
    "fused": "规则与 AI 融合后选定",
    "partner": "队友出的牌，不抢（谁打谁收）",
    "partner_go": "接了就能走完，拿最好的名次",
    "partner_clean": "接了正好把难出的牌走掉",
    "net": "按 AI 首选出牌",
}


def fmt_val(v) -> str:
    """A score with its sign: +0.42 / -0.15."""
    return "-" if v is None else f"{float(v):+.2f}"


def fmt_gap(v) -> str:
    """A difference without a sign: 0.04."""
    return "-" if v is None else f"{abs(float(v)):.2f}"


def reason_text(reason: dict | None) -> str:
    """The reason of a decision, in words. Empty when the reason is the plain network pick
    (that one is written by :func:`conclusion_text`, it has more to say)."""
    r = reason or {}
    code = r.get("code")
    if not code or code == "ok":
        return ""
    if code == "avoid_feed":
        n = r.get("count")
        return f"对手还剩 {n} 张，这个牌型正好 {n} 张，不送牌"
    if code == "safe_type":
        return f"对手大概率要不起这个牌型（把握 {r.get('percent') or 0}%）"
    if code == "alt":
        inner = reason_text(r.get("veto"))
        return f"策略改选：{inner}" if inner else "策略改选（首选被否决）"
    # an unknown code says nothing: the plain network pick (the same as the interface)
    return REASON_TEXT.get(code, REASON_TEXT["net"])


def build_why(game, moves, display, chosen, value_kind: str = "levels", rule=None) -> dict:
    """The data behind one decision.

    `display` are the values the decision was made on, **in the units they are shown in**
    (the network's expected level gain, or the rule score); `chosen` is the move that was
    played. `rule` is the rule layer's own verdict (``rule_evaluate``'s result), when the
    rules are on.

    Nothing here costs anything: every number was already computed for the decision.
    """
    vals = [float(v) for v in display]
    n = len(vals)
    chosen = int(chosen)
    if not n:
        return {"value_kind": value_kind, "q": None, "alt_q": None, "top_q": None,
                "gap": None, "count": 0}
    q = vals[chosen] if 0 <= chosen < n else 0.0
    alt = None
    for i, v in enumerate(vals):
        if i != chosen and (alt is None or v > alt):
            alt = v
    top = max(vals) if vals else 0.0
    why = {
        "value_kind": value_kind,
        "q": round(q, 3),
        "alt_q": round(alt, 3) if alt is not None else None,
        "top_q": round(top, 3),
        "gap": round(q - alt, 3) if alt is not None else None,
        "count": n,
    }
    # the position: how many cards everybody has, and whether this hand leads
    me = int(game.current)
    counts = [int(c) for c in game.hand_counts()]
    partner = me ^ 2          # the seats of one team are 0/2 and 1/3
    why["leading"] = bool(game.is_leading)
    why["mine"] = counts[me]
    why["opps"] = [counts[i] for i in range(4) if i != me and i != partner]
    # the hand as it looks after the move: how many hands it takes, how many lonely cards
    why.update(_hand_after(game, moves, chosen, me))
    # the rule layer's own view of the same move
    rq = rg = None
    if rule:
        try:
            scores = rule.get("scores") or []
            if 0 <= chosen < len(scores):
                rq = round(float(scores[chosen]), 3)
            conf = rule.get("confidence")
            rg = round(float(conf), 3) if conf is not None else None
        except Exception:
            rq = rg = None
    why["rule_q"] = rq
    why["rule_gap"] = rg
    return why


def _hand_after(game, moves, chosen, me) -> dict:
    """The hand without the cards that were just played: how many hands it takes to empty
    it, how many lonely cards are stuck in it, how many bombs and straight flushes are
    left. The engine already knows how to break a hand up (``rule_decompose``)."""
    out = {"hands_after": None, "dead_after": None, "bombs_after": None, "sfs_after": None}
    try:
        hand = list(game.hand(me))
        if 0 <= chosen < len(moves):
            for c in list(moves[chosen][2]):
                if c in hand:
                    hand.remove(c)
        d = _core.rule_decompose(hand, int(game.level))
        out["hands_after"] = int(d["hands"])
        out["dead_after"] = int(d["dead"])
        out["bombs_after"] = int(d["bombs"])
        out["sfs_after"] = int(d["sfs"])
    except Exception:
        pass
    return out


def conclusion_text(why: dict | None, reason: dict | None, source: str = "net") -> str:
    """The one line that says why this move was played."""
    code = (reason or {}).get("code")
    if code and code not in ("ok", "net"):
        t = reason_text(reason)
        if t:
            return t
    if code == "forced":
        return REASON_TEXT["forced"]
    if source == "tribute":
        return REASON_TEXT["tribute_rule"]
    if source == "search":
        return REASON_TEXT["search"]
    w = why or {}
    if w.get("value_kind") == "rule":
        return REASON_TEXT["rule"]
    if source == "rule":
        return REASON_TEXT["fused"]
    # the network's own pick
    q = w.get("q")
    if q is None:
        return REASON_TEXT["net"]
    top = w.get("top_q")
    if top is not None and float(top) > float(q) + 1e-6:
        return f"AI 首选是别的（{fmt_val(top)}），这手 {fmt_val(q)}"
    gap = w.get("gap")
    if gap is not None and float(gap) < GAP_SMALL:
        return (f"AI 评分最高的一手，但和次选只差 {fmt_gap(gap)}"
                " —— 局面接近，没有明显更好的选择")
    if gap is not None and float(gap) >= GAP_BIG:
        return f"AI 评分最高的一手（期望 {fmt_val(q)}，比次选高 {fmt_gap(gap)}）"
    return f"AI 评分最高的一手（期望 {fmt_val(q)}）"


def data_lines(why: dict | None) -> list[str]:
    """The numbers behind the decision: the score, the position and the hand afterwards."""
    w = why or {}
    out = []
    q = w.get("q")
    if q is not None:
        if w.get("value_kind") == "rule":
            line = f"规则评分 {fmt_val(q)}"
        else:
            line = f"期望升级 {fmt_val(q)}"
        top = w.get("top_q")
        alt = w.get("alt_q")
        if top is not None and float(top) > float(q) + 1e-6:
            line += f"（AI 首选 {fmt_val(top)}，这手不是 AI 的首选）"
        elif alt is not None:
            line += f"（次选 {fmt_val(alt)}）"
        out.append(line)
    bits = []
    if w.get("leading"):
        bits.append("领出")
    elif w.get("leading") is not None:
        bits.append("跟牌")
    if w.get("mine") is not None:
        bits.append(f"我方剩 {w['mine']} 张")
    opps = w.get("opps") or []
    if opps:
        bits.append("对手剩 " + " / ".join(str(x) for x in opps) + " 张")
    if bits:
        out.append("局势：" + " · ".join(bits))
    hand = hand_line(w)
    if hand:
        out.append(hand)
    return out


def hand_line(why: dict | None) -> str:
    """What the hand looks like after the move."""
    w = why or {}
    bits = []
    hands = w.get("hands_after")
    if hands is not None:
        if int(hands) == 0:
            bits.append("这手打完就走完了（头游）")
        else:
            bits.append(f"打完这手还要 {hands} 手出得完")
    dead = w.get("dead_after")
    if dead:
        bits.append(f"{dead} 张孤牌")
    bombs = w.get("bombs_after")
    if bombs:
        bits.append(f"留 {bombs} 个炸弹")
    sfs = w.get("sfs_after")
    if sfs:
        bits.append(f"留 {sfs} 条同花顺")
    return ("手牌：" + "、".join(bits)) if bits else ""


def alt_lines(alts: list | None, limit: int = 3) -> list[str]:
    """What else was considered, and why it was not played."""
    out = []
    for a in (alts or [])[:limit]:
        desc = a.get("desc") or ""
        bits = []
        q = a.get("q")
        if q is not None:
            bits.append(fmt_val(q))
        veto = a.get("veto")
        if veto:
            t = reason_text(veto)
            if t:
                bits.append(t)
        line = f"没选：{desc}"
        if bits:
            line += "（" + " —— ".join(bits) + "）"
        out.append(line)
    return out


def explain(why: dict | None, reason: dict | None = None, source: str = "net",
            alts: list | None = None) -> list[str]:
    """The whole decision in Chinese: the conclusion, the numbers behind it, and what else
    was considered. The lines are meant to be read one under the other."""
    out = []
    c = conclusion_text(why, reason, source)
    if c:
        out.append(c)
    out.extend(data_lines(why))
    out.extend(alt_lines(alts))
    return out
