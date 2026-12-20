# 复盘 / 桌面回放：手牌的「理法」与「展示」

> **状态**：**已实施**（2026-12-20）。
> **范围**：`python/guandan/web/js/`（新增 `replay.js`，改 `history.js` / `table.js`）
> + `python/guandan/web/css/app.css` + `python/guandan/server/room.py`。
> 配套：`python/guandan/CLAUDE.md` →「剩下的牌：**理法从出牌历史逆推**」。

---

## 1. 改之前是什么样（2026-12-20 实测代码）

两个界面都展示「各玩家手里剩下的牌」，但**理法是两套不同的算法**，展示也是两套。

### 1.1 复盘弹窗（`history.js`）

| 环节 | 位置 | 改之前 |
|---|---|---|
| 剩余手牌 | `reviewSteps()` | 从 `rec.hands`（开局那手）逐手减掉打出去的牌 |
| **理法** | `arrangedCards()` | `arrangeHand(cards, level)` —— **拿剩下的牌重新理一遍**（只有「多牌型」一种理法） |
| 何时重算 | `drawSeat()` | 手上牌一变就重算 ⇒ **每一步的理法都不一样** |
| 画法 | `.rv-hand` | 一行（南北）/ 一列（东西），不换行 |

### 1.2 桌面回放（`table.js`，录像回放 = `Room.tape`）

| 环节 | 位置 | 改之前 |
|---|---|---|
| 开局手牌 | `room.py` `tape_hands` | 摆回牌桌时的那四手（**还贡之前**） |
| 出牌历史 | `room.py` `tape_steps()` | `tape_info` 消息发给客户端 |
| **理法** | `startLayout()` | `arrangeCandidates(base, level)` —— 八种理法里**牌力最强**的那种 |
| 打出去的牌 | `cards.js::shrinkGroups()` | 按**牌面**从原来那一列里去掉 |
| 东西北的画法 | `handRow()` | `.mini-hand`（`flex-wrap: wrap`，`max-width: 300px`，左右两家 `190px`） |
| **南家的画法** | `playbackLayout()` → `renderHand()` | **玩牌界面那套**：竖着叠的牌列（`position:absolute` + `--cw/--ch/--sy`） |

### 1.3 改之前的问题

| # | 问题 |
|---|---|
| **P1** | 复盘弹窗**每一步重新理牌** ⇒ 列会重新拆/重新并 ⇒ 看不出这人当时是怎么打算的 |
| **P2** | 桌面回放的理法是**猜的**：`arrangeCandidates` 挑「牌力最强」的那种 —— 那是**引擎的意见**，不是这个人当时用的理法 |
| **P3** | 两个界面的理法**不一致**（`arrangeHand` vs `arrangeCandidates`）⇒ 同一份记录两处画得不一样 |
| **P4** | 桌面回放里**南家用的是玩牌界面的理法展示**（竖叠的牌列 + 牌型标签 + 拖拽/换理法） |
| **P5** | 桌面回放的「两行」是**碰运气**（`flex-wrap` + `max-width`），没有保证，也没有测试 |
| **P6** | 两处的「开局手牌」口径不同：弹窗用 `rec.hands`（还贡之后），桌面用 `tape_hands`（还贡之前） |
| **P7** | 桌面回放里**别家的手牌常常根本不显示**（坐在桌上的人只能看自己的，除非开「明牌」） |

---

## 2. 现在的做法

### 2.1 核心：**理法从出牌历史逆推**

> **每一手出牌就是「这几张捏在一起、当一个整体打出去的」** ——
> 这是关于这个人当时怎么摆牌最硬的证据，比事后拿剩下的牌重新理准得多。

**逆推的规则**（`web/js/replay.js::inferLayout(pool, plays, level)`）：

1. **打出去过的 ⇒ 一手一列**（按出牌先后）。
   - 列的牌型取**记录里的 `kind`**（引擎知道这一手到底是什么），
     **不是**拿牌面反推（`kindOf`）—— **逢人配能替别的点数**：
     引擎记的是「对子 7」（♦7 + ♥J(配)），按牌面看是「7 和 J」⇒ 判不出来。
   - 列里的牌按**出牌时摆的顺序**排（`playCards()`：点数从小到大，
     和桌上摆出来的那一手一样）。
2. **一直没打出去的 ⇒ 排在最后的几列**（按牌型分列，游戏自己的惯例）。
3. 每一列记着它是**第几手**打空的（`until`）；回放到第 k 手时，
   `until < k` 的列就**空掉**，其余的照旧 ⇒ **列只空掉，不挪位**。

⇒ 得到 `[{kind, cards, until}]`，**一次算好，全程不动**。

> ⚠️ **不能按牌面去减**（`cards.js::shrinkGroups` 那种做法）：
> 掼蛋两副牌，同一张牌有两份 —— 打出去了**一份**，手里那份**还在**。
> 按牌面减会把没打的那份也算成打掉了（这个坑在实现时踩到过）。
> ⇒ 用 `handAt(layout, cards, k)`：**按手数算**，不按牌面。

#### 边界（认下来的取舍）

| 取舍 | 说明 |
|---|---|
| 一次出牌 = 一列 | 出 6 张「三带二」只能证明这 6 张**捏在一起打**，证明不了当时是**一列**还是**三张+对子两列**。选「一手一列」是因为**出牌是唯一确凿的证据** |
| 没打出去的牌只能按牌型分 | 没有任何出牌证据，只能用游戏自己的分列惯例 |
| 列的**先后**只能靠出牌顺序还原 | 玩家摆牌的物理顺序没有记录；出牌顺序是最好的代理 |
| 进贡/还贡动过 1~2 张 | 弹窗从「还贡之后」起算、桌面回放从「还贡之前」起算 ⇒ 两处起始手牌差一张（桌面回放里还贡那张牌会作为「不在列里的散牌」出现，是对的：他确实手里有） |

### 2.2 两个界面共用一套理法 + 一套画法

新增 `python/guandan/web/js/replay.js`：

| 导出 | 干什么 |
|---|---|
| `inferLayout(pool, plays, level)` | §2.1 的逆推 |
| `playsOfSeat(moves, seat)` | 从一份 moves 里挑出某家的出牌（带它在整局里的第几手） |
| `handAt(layout, cards, k)` | 第 k 手之后这个人手里的牌（还立着的列 + 没进任何列的散牌） |
| `columnCards(groups, level, {end})` | 列 → 一串牌元素，列界用 `.gap` / `.end` 标出来 |
| `mergeSingles(groups)` | 相邻的两列单张并成一列 |
| `splitRows(groups, width, mcw)` | 列 → **最多两行** + 每行的牌距（纯函数，可单测） |
| `rowWidth(seatEl, slotEl)` / `cardWidth(el)` | 一行有多宽 / 一张牌多宽（从 CSS 上读） |

### 2.3 复盘弹窗（`history.js`）

- `openReview()` 打开时算一次：`layouts[p] = inferLayout(rec.hands[p], playsOfSeat(moves, p), level)`；
- `drawSeat()` 里用 `handAt(layouts[p], cards, k)`（k = 第几手）+ `columnCards(...)`；
- 展示方式**不动**（`.rv-hand` 单行/列，本来就满足要求）。

### 2.4 桌面回放（`table.js`）

1. **理法**：`tapeLayout(seat, level)` —— 逆推出来的列，缓存（`S.tapeLayout`）。
   数据：`s.tape_hands[seat]`（开局手牌）+ `S.tapeSteps`（`tape_info` 给的出牌历史）。
2. **东西北**：还是 `.mini-hand`，但行数**由 `splitRows()` 算出来**（不是碰运气）。
3. **南家**：桌面回放时**不再用玩牌界面的理法展示** ——
   另起一个盒子 `.replay-hand`（`renderReplayHand()`），画成和东西北**一模一样**的
   摊法（最多两行）。
4. **回放时把理法的开关藏掉**：`renderActions()` 里 `s.tape` 时不给
   「一键理牌 / 换理法 / 理牌 / 重选」⇒ 回放里的理法是**确定的**，不给换。
5. **出牌历史是异步的**（`tape_info`）：在它到之前先按**开局那手**摆
   （老的做法，`startLayout()`），到了再换成逆推出来的理法。
6. **换了一段录像**（开局那四手变了）⇒ 缓存作废，重新要一份出牌历史（`S.tapeSig`）。

### 2.5 服务端

| 改了什么 | 为什么 |
|---|---|
| `room.py::view()`：**回放时四家的手牌都发下去**（连**受限的游客**也给） | 回放是拿来复盘的，把牌藏起来没道理；回放不是「打牌」，桌上的人不参与思考，不涉及公平性（**P7**） |
| `room.py::tape_steps()`：多发一个 `key` | 逆推出来的列要按**出牌时摆的顺序**排 ⇒ 得知道这一手的大小（`playCards()` 要 key） |

### 2.6 展示的具体要求怎么落地

| 界面 | 位置 | 要求 | 做法 |
|---|---|---|---|
| 复盘弹窗 | 南北家 | 单行 | `.rv-hand`（`flex-wrap: nowrap`）—— **本来就满足** |
| 复盘弹窗 | 东西家 | 单列 | `.rv-seat.left/.right .rv-hand { flex-direction: column }` —— **本来就满足** |
| 桌面回放 | 四家 | **≤2 行** | `splitRows()`：把列切成两行，并按行宽算牌的间距（`--adv`） |
| 桌面回放 | 南家 | 和东西北**同一种**画法 | `renderReplayHand()` + `.hand-wrap.replay` |

### 2.7 `splitRows()` 怎么算

一行有多宽：

```
行宽 = 张数 × 步长 + 列尾的额外量(e × 0.2 × 牌宽) + 列首的额外量(g × 2px)
```

- 「列尾」= 每一列最后一张（`.end`：多露一点，看得出这一列到头了）
- 「列首」= 除本行第一列外，每列第一张（`.gap`：离前一张远一点）

切法：在所有「切点」里挑一个，让**两行都放得下的步长最大**（步长越大牌越清楚）；
实在放不下就把步长压到最小（牌宽的 22%，还看得见牌点）—— 宁可两行挤一点，
也不要摆成三行。

行距用 CSS 变量 `--adv` 交给 CSS：

```css
.mini-hand.rows .card     { margin-right: calc(var(--adv, calc(var(--mcw) * 0.5)) - var(--mcw)); }
.mini-hand.rows .card.end { margin-right: calc(var(--adv, calc(var(--mcw) * 0.5)) - var(--mcw) * 0.8); }
```

座位能有多宽：CSS 上的 `--mh-w`（南北 300px、东西 190px，窄屏更窄）——
这是**唯一的出处**，JS 按它算行数。

---

## 3. 改动清单

### 新增

- `python/guandan/web/js/replay.js`（理法 + 画法，两个界面共用）
- `tests/test_web_replay_layout.py`（11 例）

### 改

| 文件 | 改了什么 |
|---|---|
| `python/guandan/web/js/history.js` | 打开窗口时算一次理法；`drawSeat()` 用逆推的列；删掉 `arrangedCards()` |
| `python/guandan/web/js/table.js` | `tapeLayout()` 逆推的列；`handRow()` 两行；`renderReplayHand()` 南家改成摊开的两行；`renderActions()` 回放时藏掉理法开关；`S.tapeSig` 换录像时作废缓存 |
| `python/guandan/web/css/app.css` | `--mh-w`（座位宽度）；`.mini-hand.rows` / `.mini-row` / `--adv`；`.hand-wrap.replay` |
| `python/guandan/server/room.py` | 回放时四家的手牌都发下去（含受限的游客）；`tape_steps()` 多发 `key` |
| `python/guandan/CLAUDE.md` | 「剩下的牌：**理法从出牌历史逆推**」 |

---

## 4. 测试

| 用例 | 放哪 | 查什么 |
|---|---|---|
| 逆推的列 | `tests/test_web_replay_layout.py` | 一手出牌 = 一列；没打出去的排在最后；**从头到尾列不挪位** |
| 两副牌 | 同上 | 打出去了**一份**，手里那份**还在**（不能按牌面减） |
| 还贡 | 同上 | kind 11 不是出牌：牌离开手里，但不摆牌型 |
| 两行 | 同上 | `splitRows()` 永远 ≤2 行；每行的宽度 ≤ 给定的宽度；27 张牌（八列）在 190px 里两行摆得下 |
| 单张连成一片 | 同上 | 相邻的两列单张并成一列 |
| 真记录 | 同上 | `playHistory/` 的记录跑一遍：每一手之后列只空掉，不挪位 |
| 复盘弹窗 | `tests/test_web_review.py` | 原来的用例照过；理法的标准答案从 `arrangeHand` 改成逆推的列 |
| 桌面回放 | `tests/test_tape_playback.py` | 回放时四家的手牌都发下去（含受限的游客）；南家和东西北**同一种画法**；理法来自出牌历史 |
