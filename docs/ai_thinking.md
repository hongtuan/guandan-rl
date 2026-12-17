# 方案：AI 思考记录（决策依据）+ 逐步点评

> **状态**：**已实施**（2026-12-17）。设计见下面，实施的出入见 §12。
> **已拍板**：§7 的三件事照此执行。
> **适用范围**：`python/guandan/explain.py`（新）+ `agents.py` + `server/{room,history,app}.py` +
> 前端 `web/js/{why.js（新）,table,history,comment}.js` + `lang_table.js` + `css/app.css`。
> **相关**：牌局记录的按桌隔离方案见 [`room_history.md`](room_history.md)（未实施，
> 两份方案都动 `server/history.py` 与 `playHistory/` 目录，**实施顺序上要注意别打架**）。

---

## 1. 为什么要做（现状诊断，已核实，非推测）

### 1.1 链路

```
Rust 策略层 strategy.rs        Reason{code, seat, count, kind, percent}   11 个枚举码
      ↓ PyO3 apply_strategy
agents.py::choose_with_info    {"source", "reason", "alts"}                agents.py:459
      ↓
room.py::record_decision       room.ai_log[seat]（每座只留最后 40 条）    room.py:835
      ↓ WebSocket "ai_log" 动作（前端按需拉取，不是每步都发）
table.js::showAiLog            reasonText(reason)                          table.js:1286
```

### 1.2 为什么几乎总是「网络首选出牌」

`agents.py:655` 里 `reason = {"code": source}` 是**默认值**，只有当**策略层否决了某个走法**
（`verdicts[chosen].code != "ok"`）时才被替换成 `avoid_feed` / `safe_type` / `partner` 之类。

策略层是**否决制**（`src/strategy.rs:187` 的 `judge`：partner_rule、avoid_feed，
只在触发时才说话），正常局面下它一句话都不说 ⇒ `reason.code == "net"` ⇒ 前端
`table.js:1317` 落到兜底文案「按网络首选出牌」。

**这不是文案问题，是「决策依据在写进记录之前被扔掉了」。**

### 1.3 三个缺口

| 缺口 | 证据 |
|---|---|
| **网络对这手牌自己的评分从来没被记录** | `room.py:843-850` 只留了 `alts`（次选 5 手的 q），**所选那手牌的 q 直接丢了** |
| **局势数据全丢** | 打完这手之后「还剩几手 / 几张孤牌 / 留几个炸弹」在 `src/rules.rs:313`（`let after = decompose(...)`）**已经算出来了，算完就扔** —— `score_move` 只返回一个 float |
| **AI 记录根本进不了牌局文件** | `server/history.py:90-166` 的 `build_record` 没有 `ai_log` 字段 ⇒ **复盘里一条都看不到**；牌桌上那个按钮只保留最近 40 条 |

### 1.4 顺手要修的两个小毛病

1. **`ai_log` 跨局不清**：`self.ai_log = {}` 只出现在初始化（`room.py:152`）、重新发牌
   （`room.py:281`）、重玩（`room.py:341`）三处；**新一局开始时不清** ⇒ 「AI 出牌记录」
   弹窗里混着上一局的走法。
2. **没有逐步点评**：现在只有「本局点评」（整局一条，写进记录文件的 `note` 字段，
   `server/app.py:839`）。玩家复盘时想对**具体某手 AI 的走法**说点什么，做不到。

---

## 2. 目标 / 非目标

**目标**

1. 每一步 AI 的出牌都带**可读的决策依据**：为什么这么出、局势怎么判断、核心数据是多少；
2. 决策依据**落进牌局文件**，复盘 / 下载 / 导入都能看到；
3. 玩家能在复盘窗口里**对每一步 AI 的出牌写点评**，点评跟着记录走。

**非目标（本次明确不做）**

- **不做「胜率」**。理由见 §4.5 —— 网络训的是级数变化不是胜负，伪造胜率是编数字。
- **不做「按需胜率推演」按钮**（信念采样 + 推演到底）。它是另一个特性，见 §10。
- 不做「AI 逐步点评的 AI 自动生成」（让模型点评自己的走法）—— 那是另一回事，且更贵。
- 不改安卓端（`android/server/`）。安卓端的 `ai_log` 结构与服务端同源，本次先不动，
  实施时确认一下会不会因为记录格式变了而读不懂旧文件（见 §5.4）。

---

## 3. 数据设计

### 3.1 `why` 块（跟着决策走的信息）

在 `agents.py::choose_with_info` / `RuleAgent.choose_with_info` 返回的 info dict 里加一个
`why` 块：

```python
"why": {
    "value_kind": "levels",     # "levels" = 期望升级数；"rule" = 规则分（不是级数！）
    "q": 0.42,                  # 所选走法的评分（levels 口径 = 内部 q * 3，与 alts[].q 同口径）
    "alt_q": 0.38,              # 次优走法的评分
    "gap": 0.04,                # q - alt_q
    "alt_count": 12,            # 候选走法总数（合法出法的个数）
    "leading": False,           # 这一手是领出还是跟牌
    "mine": 8,                  # 我方剩牌
    "opps": [12, 5],            # 对手剩牌（按座位顺序，跳过队友）
    "hands_after": 3,           # 打完这手，手牌还要几手出得完
    "dead_after": 1,            # 打完这手还剩几张孤牌
    "bombs_after": 1,           # 打完这手还留几个炸弹
    "sfs_after": 0,             # 打完这手还留几条同花顺
    "rule_q": None,             # 规则分（fused / rule 档才有）
    "rule_gap": None,           # 规则首选与次选的差距
}
```

**口径统一**：`q` 一律是**内部 `q` 乘 3** 之后的值（期望升级数，单位「级」），
和现有 `alts[].q`（`agents.py:672`）、提示面板的 `q`（`room.py:884`）**完全同口径**，
前端不用再做换算。

### 3.2 数据从哪来（关键：全是已经算好的，不新增搜索）

| 数据 | 来源 | 现状 | 补上的成本 |
|---|---|---|---|
| 所选走法的 q | `agents.py:520` 的 `_forward` | 算了，**没存** | 0 |
| 次优 q / gap | `agents.py:664-674` | 只留了 top5 的 q | 0 |
| **打完后的手牌结构** | `src/rules.rs:313` `decompose(hand - move)` | 算了就扔 | fused/rule 档 **0**；fast/deep 档补一次 `_core.rule_decompose()`（微秒级 —— `decompose` 只数牌，不生成合法出牌） |
| 我方 / 对手剩牌 | `game.hand_counts()` | 没记 | 0 |
| 领出 / 跟牌 | `game.is_leading()` | 没记 | 0 |
| 规则分 / 规则首选 / 置信度 | `rule_evaluate` 的 `scores/chosen/confidence` | 只有 fused/rule 档有 | 0 |
| 候选走法总数 | `len(game.legal_moves())` | 没记 | 0 |

⚠️ **CPU 约束**：本项目的 CPU 已经被搜索占满（见 `CLAUDE.md`「规则层」章节的实测）。
**本方案不新增任何搜索**，只用决策时已经算过、但被丢弃的数。这是选「免费数据版」的
根本原因。

### 3.3 三档 `think` 的口径差异（**最容易出错的地方**）

| 档 | `why.q` 是什么 | `value_kind` | 文案 |
|---|---|---|---|
| `fast` / `deep` | 网络评分 × 3 = **期望升级数** | `levels` | 「期望升级 +0.42」 |
| `fused` | 网络 × 规则融合后的值 × 3 | `levels` | 「期望升级 +0.42」 |
| `rule` | **规则分**（不是级数！） | `rule` | 「规则分 +1.8」，**不能写「期望升级」** |

`RuleAgent`（`agents.py:698`）里 `scores` 是 `rules::score_move` 的原始分，
范围和含义都跟网络值不同 ⇒ `value_kind` 必须带上，前端文案按它分叉。

---

## 4. 文案设计

### 4.1 分三层

新的文案**由服务端生成**（新建 `python/guandan/explain.py`），不放在前端：
它要进牌局文件、要能被下载、任何客户端都要看到同一份。

```
第 7 手 · 东家 AI —— 出了一对 K
  ① 一句话结论
  ② 核心数据（固定 3~4 行）
  ③ 为什么没选别的（已有的 alts + veto）
```

### 4.2 ① 一句话结论的模板

| 情形 | 文案 |
|---|---|
| 策略层否决/改选 | 沿用现有 11 个码的文案（`avoid_feed` / `safe_type` / `partner` / `partner_go` / `partner_clean` / `alt` / `forced` / `timeout` / `tribute_rule` / `search`）—— **这部分已经有了，不改** |
| 网络首选，差距明显 | 「网络评分最高的一手（期望 +0.42，比次优高 0.31）」 |
| 网络首选，差距很小 | 「网络评分最高的一手，但和次优只差 0.04 —— 局面接近，没有明显更好的选择」 |
| 只有一手可出 | 「只有这一手可出」 |
| 规则档 | 「规则评分最高的一手（规则分 +1.8）」 |

**「差距」的阈值是待实测校准的起始值**（见 §10.3）。

### 4.3 ② 核心数据的模板

```
评分：期望升级 +0.42（次优 一对A +0.38）
局势：跟牌 · 我方剩 8 张 · 对手剩 12 / 5 张
手牌：打完这手还要 3 手出得完、1 张孤牌、留 1 个炸弹
```

- 「手牌」那行的几种说法：
  - 手数：`还要 N 手出得完`；`N == 0` ⇒ 「这手打完就走完了（头游）」；
  - 孤牌：`N 张孤牌`（0 张就不提）；
  - 炸弹：`留 N 个炸弹`（0 个就不提）；
  - 同花顺：`留 N 条同花顺`（0 条就不提）。
- 「局势」那行的「对手剩牌」按**座位顺序**列（东南西北跳过我方和队友），
  和牌桌座位一致 ⇒ 玩家不用换算方位。

### 4.4 ③ 为什么没选别的

沿用现有的 `alts`（前 5 个次优走法 + 各自的 `q` + `veto` 理由），
文案形如：

```
没选：一对A（+0.38）—— 对手还剩 5 张，这个牌型正好 2 张，不送牌
```

**现在这段只在牌桌的弹窗里有**（`table.js:1304`），进了牌局文件之后复盘窗口也能看。

### 4.5 关于「胜率」—— 说清楚为什么不显示

**网络训的是级数变化，不是胜负。** 奖励是 `Game::round_reward()`
（`src/game.rs:549`）：赢方 +3 / +2 / +1，输方取负。所以：

- ✅ 诚实的核心数据 = **期望升级数**。这个指标界面上早就在用了 ——
  「提示」面板的标题就写着「AI 建议（期望升级数）」（`table.js:949`），
  画法就是 0..3 的条形图。**AI 决策记录复用同一套单位和同一套画法**，玩家不用学新概念。
- ⚠️ 残局精确求解（`src/endgame.rs:1215`）解出来的也是**级数**（+3/+2/+1），不是胜率。
- ❌ **不要从 q 反推胜率**：需要几万局回归一个 q→胜率映射，等于编数字，换个模型就失效。
- 🔶 真要胜率只有两条路：① 信念采样 + 推演到底（= **又一次搜索**，CPU 贵）；
  ② 用现成的搜索结果反推（残局搜索跑过才有）。见 §10。

---

## 5. AI 记录落进牌局文件

### 5.1 对齐键：出手下标

`record_decision` 是在 `_apply` **之前**调用的（`room.py:986` vs `room.py:1079`），
此刻 `len(game.history())` **正好是这手牌在记录 `moves` 数组里的下标** ⇒
对齐是精确的，不用猜。

### 5.2 记录格式

```json
"ai_log": [
  {
    "i": 7,                    // 出手下标（= moves[7]）
    "seat": 1,
    "round": 3,
    "move": {"kind": 2, "key": 11, "cards": [41, 41], "desc": "一对K"},
    "source": "net",
    "reason": {"code": "net"},
    "why": { ...见 §3.1... },
    "text": ["网络评分最高的一手（期望 +0.42，比次优高 0.31）",
             "评分：期望升级 +0.42（次优 一对A +0.38）",
             "局势：跟牌 · 我方剩 8 张 · 对手剩 12 / 5 张",
             "手牌：打完这手还要 3 手出得完、1 张孤牌、留 1 个炸弹"],
    "alts": [{"kind": 2, "key": 14, "cards": [...], "desc": "一对A", "q": 0.38, "veto": null}]
  }
]
```

- `text` 是服务端生成好的成品文案（§4）⇒ 前端不翻译、不重算，直接显示；
- `why` 保留结构化数据 ⇒ 前端要做图（条形图）或换说法时有原料；
- `alts` 里的 `veto` 是现有字段（`agents.py:673`），原样带过来。

### 5.3 每局开始时清 `ai_log`

在 `room.py` 的换局处（`g.next_round()` 之后、`reset_play_counts()` 旁边，
`room.py:1030-1037`）加 `self.ai_log = {}` ⇒ 修掉 §1.4-1 的跨局混淆，
同时保证 `build_record` 拿到的就是**本局**的记录。

### 5.4 兼容性

- **旧记录没有 `ai_log` / `why` / `text`** ⇒ 前端一律按「没有依据」处理
  （`rec.ai_log || []`），不报错、不显示空框。
- 记录格式版本号 `VERSION = 1`（`history.py:18`）**不用升**：新字段全是可选的，
  旧记录照样能读。
- 安卓端（`android/server/src/room.rs:375`）也有 `ai_log`：它**不读牌局文件**，
  所以不受影响；但如果以后安卓端也要出这份文案，得同步改
  `android/server/src/agent.rs` 的 `AgentInfo`。

---

## 6. 逐步点评

### 6.1 数据模型

写在**牌局文件**里，和「本局点评」同一个文件、同一套 `rewrite_record` 套路：

```json
"notes": {
  "7":  {"text": "这手接早了", "by": "小明", "at": "2026-12-17T14:22:01"},
  "12": {"text": "留炸弹是对的", "by": "小红", "at": "2026-12-17T14:23:40"}
}
```

- key = **出手下标**（`moves` 数组的下标，和 `ai_log[].i` 同一个坐标系）；
- `by` = 写点评的人（座位名，或微信昵称）；
- 存进记录文件的好处：**下载记录自带点评、导入记录也带着**，
  和现有「本局点评」的行为一致（`server/app.py:839`）。

**备选（未选）**：单独存 `<name>.notes.json` 边车文件 —— 不和牌局文件的写打架，
但下载就不带点评了。本次按「存进记录文件」做。

### 6.2 接口

```
POST /api/history/note
  body: {"name": "gdh_2026_12_17_14_22_01.json", "i": 7, "text": "这手接早了"}
  → 读记录 → 写 notes["7"] → 存回 → 返回更新后的记录
```

- `name` 走 `history.NAME_RE` 校验（`history.py:24`），挡路径穿越；
- `i` 必须在 `[0, move_count)` 范围内，否则 400；
- `text` 长度上限 **200 字**（比本局点评的 64 字宽 —— 逐步点评要能写一句完整的话）；
- 写空字符串 = **删除**这条点评。

### 6.3 权限

**已拍板：登录用户可写，游客只读。**

| 身份 | 公网入口 | 局域网 |
|---|---|---|
| 房主（admin） | 可写 | 可写 |
| 微信已登录 | 可写 | 可写 |
| 未登录（游客） | **只读**（房主把「限制游客用辅助功能」关掉后可写） | **可写** ← 见下 |

⚠️ **局域网为什么放行**：`guest_restricted` 只在公网入口生效
（`room.py:235-244`：「微信登录在局域网根本用不了 —— 回调只能落在配置的公网域名上」），
`need_login`（`server/app.py:134`）也是同样口径。**本项目的主战场是局域网对战**
（服务端监听 `0.0.0.0`，手机扫码加入）⇒ 若局域网也只读，这功能在主场景里等于没有。
⇒ 规则定为「**公网入口的未登录游客只读，其余一律可写**」。

**待确认**（实施前一句话确认即可）：如果希望局域网也严格只读，把 §6.3 表格里那一格
改成「只读」即可，其余不动。

**实施时又细了一格**：公网入口的游客能不能写，**跟着房主的「限制游客用辅助功能」
那个开关走**（默认开 ⇒ 游客只读，和上表一致；关掉 ⇒ 游客也能写）——
这样和项目里已有的游客策略是同一套口径，不用再多一个开关。

### 6.4 界面

复盘窗口（`web/js/history.js:374` 的 `openReview`）：

- 每一步是 **AI 的走法**时，棋盘下方显示这一手的**决策依据**（§4 的三层）；
- 依据下面一个点评输入框 + 「保存」按钮（复用 `comment.js` 的样式与交互）；
- 点评按出手下标存 ⇒ 拖进度条来回看时能看到自己写过什么；
- **每一步都能点评**（不限于 AI 的走法）—— 玩家自己的走法也可以记一句，
  键还是同一个出手下标。

---

## 7. 已拍板的三件事（2026-12-17）

1. **「决策依据」做免费数据版**：期望升级数 + 次优差距 + 打完后的手牌结构 +
   对手剩牌 + 领出/跟牌。**不新增任何搜索**，CPU 开销为零。
   （信念解读、按需胜率推演都推到以后，见 §10。）
2. **逐步点评：登录用户可写，游客只读**（局域网按 §6.3 的说明放行）。
3. **先出方案文档再实现**（就是本文件）。

---

## 8. 改动清单

| 文件 | 改什么 | 量 |
|---|---|---|
| `python/guandan/agents.py` | `choose_with_info` / `apply_strategy` / `RuleAgent.choose_with_info` 组装 `why` 块 | 小 |
| `python/guandan/explain.py`（新） | `why` + `reason` ⇒ 成品文案（§4） | 中 |
| `python/guandan/server/room.py` | `record_decision` 存 `why` / `text` / 出手下标 `i`；换局时清 `ai_log` | 小 |
| `python/guandan/server/history.py` | `build_record` 带 `ai_log`；`notes` 的读写函数 | 小 |
| `python/guandan/server/app.py` | `POST /api/history/note` | 小 |
| `python/guandan/web/js/table.js` | `showAiLog` 改成三层结构 + 数据行 | 中 |
| `python/guandan/web/js/history.js` | 复盘窗口显示依据 + 点评框 | 中 |
| `python/guandan/web/js/comment.js` | 点评框的复用（抽一个可复用的输入框） | 小 |
| `python/guandan/web/js/lang_*.js` | 新文案的中英（`T()` 的 key 是中文原文） | 小 |
| `android/server/src/*.rs` | 本次**不动**（见 §2 非目标 / §5.4） | — |

⚠️ **改 `src/*.rs` 必须重编 `.so`**（`maturin develop --release`），否则 Python 侧行为不变。
**本方案按设计不需要改 Rust**（`rules::decompose` 已经通过 `rule_decompose` 暴露给 Python 了），
所以**不用重编**；如果实施时为了省一次 `rule_decompose` 调用而改 `src/rules.rs`
把 `after` 的结构一并返回，就必须重编 —— 那属于可选优化。

---

## 9. 测试计划（定向子集，不跑全量）

| 文件 | 覆盖 |
|---|---|
| `tests/test_ai_thinking.py`（新） | `why` 块的结构与口径（`q == 内部 q * 3`）、`value_kind` 在三档 `think` 下正确、手牌结构（手数/孤牌/炸弹）与 `rule_decompose` 一致、文案里不含「胜率」字样 |
| `tests/test_history.py`（扩） | `ai_log` 进记录；出手下标与 `moves` 对齐；旧记录（没有 `ai_log`）照样能读 |
| `tests/test_room_comment.py`（扩） | 逐步点评的存取：写进去读得出来、下标越界报 400、空文本＝删除、非法文件名被挡 |
| `tests/test_web_review.py`（扩） | 复盘窗口：AI 那一步显示依据、有点评框、旧记录不显示空框（用现成的 Node DOM stub） |
| `tests/test_web_stats_button.py`（扩） | 「AI 决策记录」按钮的弹窗结构改成三层后仍然可点、仍然显示手牌 |

**不跑全量**（工作区钩子会拦 `pytest tests/`）。

---

## 10. 取舍与边界

### 10.1 为什么不显示「胜率」

见 §4.5。一句话：**网络训的是级数变化，显示「期望升级数」是诚实的；
从级数反推胜率是编数字。**

### 10.2 「免费数据版」给不了什么

- 给不了「对手大概还剩什么」—— 那需要把 belief logits 统计成人话（另一个特性，
  信念头本来就在算，成本接近零，但统计口径要调）；
- 给不了「这手为什么是 12% 的胜率」—— 见上；
- 给不了「换个走法会怎样」—— 那是搜索的事。

### 10.3 待实测校准的数值

- **「差距」的阈值**（§4.2）：起始值取 0.10 / 0.30 级，实施时按真实对局里的
  gap 分布调（提示面板的量程是 ±3 级，0.10 约等于量程的 3%）；
- **「局面接近」的分界线**要能区分「随便挑哪个都行」和「选错了要输」两种局面 ——
  这个只能看数据。

### 10.4 已知的小风险

- **文件体积**：一局的 `ai_log` 大约几十 KB（一局 90 手，每手几百字节）——
  可接受，但要注意 `playHistory/` 目录是平铺的（见 [`room_history.md`](room_history.md)）。
- **并发写**：多个玩家同时点评同一个文件 ⇒ 读-改-写有极小的丢失窗口。
  现有「本局点评」也是同一个套路（`room.py:403-408`），风险等级相同。
- **`ai_log` 只在服务端内存里**：服务端重启 ⇒ 本局未保存的记录丢失（现状如此，
  不因本方案变差）。

---

## 11. 实施顺序（建议）

1. `agents.py` 组装 `why` + `explain.py` 出文案 ⇒ 单测（不用碰前端就能验证）；
2. `room.py` 存 `why` / `text` / 下标 + 换局清 `ai_log`；
3. `history.py` 把 `ai_log` 写进记录 + `app.py` 加 `POST /api/history/note`；
4. 前端：`table.js` 的弹窗改成三层 → `history.js` 复盘窗口显示依据；
5. 前端：`history.js` 复盘窗口的点评框；
6. i18n 中英文案补齐；
7. 跑定向测试（§9）。

⚠️ 第 3 步会让**牌局文件变大**、第 4/5 步才会看到效果 ⇒ 调试时可以先在
`/api/room/review` 的返回里看 `ai_log` 有没有内容，再做界面。

---

## 12. 实施记录（2026-12-17）

### 12.1 做了什么

| 文件 | 做了什么 |
| --- | --- |
| `python/guandan/explain.py`（新） | `build_why()`（决策的数据）+ `explain()` / `conclusion_text()` / `data_lines()` / `hand_line()` / `alt_lines()` / `reason_text()`（中文说法） |
| `python/guandan/agents.py` | `GameAgent.apply_strategy()` 与 `RuleAgent.choose_with_info()` 组装 `why` 块；`alts[].q` 改成用**显示口径**的值（规则档不再乘 3） |
| `python/guandan/server/room.py` | `record_decision()` 记 `i`（出手下标）/ `why` / `text`；新增 `ai_log_entries()`；`ended_ai_log`（刚打完那一局的记录快照）；`note_round()`（逐步点评写进记录文件）；`snapshot_round()` 里清 `ai_log`（每局开始时清） |
| `python/guandan/server/history.py` | `build_record()` 多一个 `ai_log` 字段；`notes_of()` / `set_note()`（逐步点评的存取）、`NOTE_MAX = 200` |
| `python/guandan/server/app.py` | `POST /api/history/note`（写进记录文件）、`POST /api/room/note`（写进刚打完那一局的文件）、`can_write_note()`（谁能写） |
| `python/guandan/web/js/why.js`（新） | 前端按 `why` 渲染**本地化**的说法（牌桌的「AI 决策记录」弹窗和复盘窗口共用） |
| `python/guandan/web/js/table.js` | 「AI 决策记录」弹窗改成三层（结论 / 数据 / 没选什么）；`reasonText` 挪到 `why.js` |
| `python/guandan/web/js/history.js` | 复盘窗口多一块：这一步是什么、AI 怎么想的、给这一步写点评的框 |
| `python/guandan/web/js/comment.js` | 多一个 `createNoteBox()`（逐步点评的输入框，和「本局点评」那个是同一种东西） |
| `python/guandan/web/js/lang_table.js` | 新文案的中英 |
| `python/guandan/web/css/app.css` | `.ai-decision` / `.ai-why` / `.ai-box` 三组样式 |
| `tests/test_ai_thinking.py`（新） | 12 个用例：数据、口径、文案 |
| `tests/test_history.py` | +5 个用例：`ai_log` 进记录、出手下标对齐、跨局不串、旧记录照样读 |
| `tests/test_room_comment.py` | +11 个用例：逐步点评的存取、下标越界、权限、两个接口 |
| `tests/test_web_review.py` | +2 个用例：复盘窗口显示依据和点评框 |

### 12.2 和方案的出入

1. **多了一个前端模块 `web/js/why.js`**：方案里说「前端拿 `why` 自己渲染」，但渲染的逻辑
   牌桌和复盘都要用 ⇒ 抽成共用的一份（原来的 `reasonText` 在 `table.js` 里，
   两个地方各写一份会漂）。
2. **服务端也出中文文案（`entry["text"]`）**：给记录文件用（下载下来读得懂）；
   界面用前端那套本地化的说法。两边的措辞一样（`tests/test_ai_thinking.py` 看着）。
3. **多了一个接口 `POST /api/room/note`**：方案里只写了 `POST /api/history/note`，
   但**刚打完的那一局**在复盘窗口里还不是一个文件 ⇒ 走房间那个接口，
   服务端会当场把这一局写下来（和「本局点评」一个套路）。
4. **`alts[].q` 的口径改了**：规则档原来把规则分乘 3 当成级数 ⇒ 现在按显示口径给
   （规则档是规则分，网络档是期望升级数）。
5. **清 `ai_log` 的地方**：放在 `Room.snapshot_round()`（每局开始时都会调它），
   而不是回合循环里 —— 顺带把「重新发牌」那条路上重复的一行删了。
6. **局域网的权限**：照 §6.3 放行（公网入口的未登录游客只读，而且跟着房主的
   「限制游客用辅助功能」开关走）。**这一条是按 §6.3 的说明定的，不是拍板里的原话** ——
   想改成局域网也只读，把 `app.py` 的 `can_write_note()` 里那句
   `if not idt.get("public"): return True` 去掉即可。
7. **安卓端没动**：安卓 App 是原生 Kotlin（不用这套网页），它的 Rust 服务端有自己的
   `ai_log` ⇒ 这次没碰（§2 的非目标）。

### 12.3 没做的（按 §10 的理由）

- **胜率**：不做。网络的奖励是级数变化（`Game::round_reward`），不是胜负；
  「期望升级数」才是诚实的那个数（界面上「提示」面板早就这么叫了）。
- **按需的胜率推演**：不做（CPU 贵，且是另一个特性）。
- **信念解读**（对手大概还剩什么）：不做（belief logits 本来就在算，
  但统计口径要单独调）。
- **`docs/room_history.md`**（按桌隔离）：还是没实施 —— 两份方案都动
  `server/history.py` 和 `playHistory/`，**先做哪一份都行，但别同时改**。
