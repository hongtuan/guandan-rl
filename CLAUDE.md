# CLAUDE.md —— 掼蛋 AI（guandan-rl）项目指引

> 工作区层的通用规矩（测试策略、任务总结格式、同步脚本…）见
> [`/home/cdev/workspace/CLAUDE.md`](/home/cdev/workspace/CLAUDE.md)（自动加载）。
> 本文件只讲**这个项目**特有的东西。

## 这是什么

掼蛋 AI：**纯强化学习（DMC 自对弈）** 训练出来的 AI，附带一个能在浏览器里用的
训练中心和局域网对战平台（发牌 / 出牌 / 训练 / 观战 / 安卓 App）。
上游作者仓库是 [`wlx7/guandan-rl`](https://github.com/wlx7/guandan-rl)，本仓是
`github.com/hongtuan/guandan-rl` 的独立副本（**只有 GitHub 一个远程**）。

## 界面语言：**只有中文**（2026-12-17 起）

首页上的「中文 / English」切换按钮**去掉了**，`web/js/i18n.js` 里
`isEn` 写死成 `false` ⇒ 界面永远是中文。

- 英文的词典（`web/js/lang_main.js` / `lang_table.js` / `lang_train.js`）**还留着**
  （不占多少东西）—— 以后要是又想有英文，把 `i18n.js` 里的 `isEn` 改回按
  `localStorage.getItem('gd_lang')` 读就行；
- ⚠️ `T('中文', {...})` 的写法**不变**（中文当钥匙 ✅）—— 以后加新文案**不用**再写英文了。

## ⚠️ 双栈：改代码前先认清自己在哪一侧

| 侧            | 位置                             | 干什么                                             | 怎么测                             |
| ------------- | -------------------------------- | -------------------------------------------------- | ---------------------------------- |
| **Rust 引擎** | `src/*.rs`（crate `guandan_core`，lib 名 `_core`） | 规则引擎、合法出牌生成、牌型识别、特征编码、VecEnv 多局并行 | `cargo test --release --no-default-features` |
| **Python**    | `python/guandan/*.py`           | 网络（PyTorch）、训练循环、FastAPI 对战服务、网页  | `.venv/bin/python -m pytest tests/test_<x>.py -q` |
| **桥**        | PyO3（`src/py.rs`）             | Rust 编成 `guandan._core` 给 Python 调              | 改完 Rust **必须重编**（见下）      |
| **Android**   | `android/`（Kotlin App + `android/server` Rust 服务端） | 手机端打包 / 联机                       | CI 跑（gradle + cargo-ndk）        |

⚠️ **Python 侧 import 的是编译产物**，不是 Rust 源码：
改了 `src/*.rs` 却没重编 ⇒ Python 侧行为**不变**（很容易误判成"改了没用"）。

```bash
export PATH="$HOME/.cargo/bin:$PATH"     # cargo 不在默认 PATH 里！
cd /home/cdev/workspace/guandan2026
.venv/bin/python -m maturin develop --release   # 重编 Rust 扩展并装进 .venv
```

## 环境（本机现状）

- **Rust**：`~/.cargo/bin/cargo`（1.100.x）—— rustup 装的，**不在默认 PATH**，用前先 export。
- **Python**：`/home/cdev/workspace/guandan2026/.venv`（uv 建，Python 3.13），
  已 `uv pip install -e ".[dev]"`（含 pytest / maturin / numpy / fastapi / uvicorn / qrcode）。
- ⚠️ **torch 没装**（几 GB，训练必需）：
  - 跑不了训练（`python -m guandan.train`）；
  - `tests/` 里 `test_server.py` / `test_npnet.py` / `test_widen.py` 依赖 torch ⇒ 装 torch 前跑它们必失败；
  - `test_engine.py` 里也有几段 torch 用例（`import torch` 写在函数内 ⇒ 只影响那几个用例）；
  - 纯规则引擎 / numpy 推理 / 牌桌服务不受影响。

## 常用命令

```bash
export PATH="$HOME/.cargo/bin:$PATH"
cd /home/cdev/workspace/guandan2026
source .venv/bin/activate

# Rust 侧测试（CI 用的就是这条；--no-default-features 关掉 pyo3，省编译时间）
cargo test --release --no-default-features

# Python 侧测试（★ 只点名要跑的文件 —— 工作区钩子会拦全量）
python -m pytest tests/test_engine.py -q

# 起服务（默认端口 8000，监听 0.0.0.0 ⇒ 局域网手机可加入）
# ★ 本地开发用 ./rundev.sh：它会先杀掉上次跑着的实例、再确认用的是 .venv 的
#   python，然后起服务（前台跑，Ctrl+C 退出）
./rundev.sh                  # 前台
./rundev.sh --daemon         # 后台（pid 写 .rundev.pid，日志写 rundev.log）
./rundev.sh --stop           # 停掉
guandan serve --port 8000 --no-browser

# 训练 / 评估 / 环境信息（要 torch）
python -m guandan.train --name main --preset medium
python -m guandan.evaluate --model models/xxx.pt --opponent rule
guandan info

# 构建 wheel（发布用）
python -m maturin build --release --out dist
```

⚠️ **端口 8000** 与工作区其它项目不冲突（前端 8848 / 后端开发 8001 / 后端生产 9080）。
局域网联机时主机要放行防火墙。

## 数据与模型

- 数据目录：默认 `~/guandan_data`（可用环境变量 `GUANDAN_HOME` 改）——
  `runs/<训练名>/`（`model.pt` 最新 + `model_<样本数>k.pt` 每小时快照）、
  `models/`（模型库）、`model_list.json`（显示名 / 隐藏项）。
  ⚠️ **在 `.gitignore` 里，别提交**；训练几个 run 就能到几十 GB。
- 内置模型：`python/guandan/models/guandan-medium.pt`（约 13 MB，**入库**）。
- 引擎转换给安卓端用：`python packaging/export_gdm.py <model.pt> <out.gdm>`。

## 牌局记录（保存 / 导入 / 复盘）

- **一局牌** = 打某一级的那一局（代码 `round_no`）；**一场牌** = 从 2 打到 A（`match_no`）；
  **牌桌** = 一张桌子的整个过程（界面里不要再把整桌叫“牌局”）。
- 记录写在**部署目录**的 `playHistory/` 里（免安装版 = exe 同级；源码 = 项目根目录；
  `GUANDAN_PLAY_HISTORY_DIR` 可改；不可写时回退到 `<GUANDAN_HOME>/playHistory`）。
  文件名 `gdh_YYYY_MM_DD_HH_mm_ss.json`，同一秒不覆盖（后一个加 `_2`）。
  ⚠️ **现在是所有牌桌共用一个平铺目录**（记录里带 `table.room` 桌号，但目录不隔离、
  列表也看不出桌）；按桌隔离的方案见 [`docs/room_history.md`](docs/room_history.md)（**暂未实施**）。
- 手动保存：牌桌 💾「保存对局」→ `POST /api/room/save`；自动记录：开桌时的「记录牌局历史」
  开关（全局默认在房主权限设置里），每局结束时自动存一份，备注写级牌 + 最终排名。
- 导入复盘：`POST /api/history/import`；**录像回放**：`POST /api/room/load` 把记录用
  `PyGame.set_view()` 摆回引擎，再把每一手当“磁带”交给牌桌播放（`Room.tape`）。
  ⚠️ **回放从进贡/还贡开始**（2026-12-18 改）—— 见下面那节。
- **结算弹窗里的「复盘」**：`POST /api/room/review` → `Room.ended_record()`，把刚打完的
  这一局拼成记录（**不写文件**），用导入复盘那套只读窗口放出来。
  ⚠️ 和顶栏的「复盘重玩」（⟲，`Room.do_replay`）**不是一回事**：那是把同一手牌再打一遍。
- **AI 的思考记录**（`rec["ai_log"]`）+ **逐手点评**（`rec["notes"]`）：见下面那节。
- **结算弹窗里的那一局点评**（「记录本局打牌体验」那个框，`web/js/comment.js`）：
  **没有按钮** —— 关掉弹窗就存进这一局的对局文件（`POST /api/room/comment`）。
  ⚠️ **只存一次、只提示一次**（2026-12-19 修）：弹窗会问**两遍** ——
  ①「下一局」那个按钮自己存一次，②弹窗关闭时（`onClose`）又存一次；
  以前两个请求都在路上 ⇒ 存了两遍、提示也弹了两遍。
  现在 `createCommentBox.save()` 有一个 `saving` 闸门（**一次只存一个**），
  `modal()` 的 `close()` 也只跑一次 `onClose`（`util.js`）。
- 核心代码 `python/guandan/server/history.py`，测试 `tests/test_history.py`（不依赖 torch）。

### 回放（录像回放 / 重玩）**从进贡/还贡开始**（2026-12-18）

一局牌是从进贡/还贡开始的：上一局的头游收进贡，再把牌还回去，然后才是出牌。
回放却从还贡**之后**开始 ⇒ 那一段（谁收的什么、谁还的什么）没了，看着像少了一截。

- **记录里本来就有**：进贡/还贡记在 `rec["tribute"]` 里（谁给谁、什么牌、还的是不是还贡），
  手牌记在 `rec["hands"]`（**出牌开始时**的手牌）；
- **摆回还贡之前**（`history.tribute_start` + `history.rebuild_round`）：
  - 手牌把**还贡的牌退回去**（还贡的人手里那张又回来了）⇒ 和当时的还贡阶段一模一样；
  - 还贡的人重新排好（`pending_returns` = 谁还给谁）、下一个该谁还；
  - 进贡的记录留着（桌上看得到「谁贡了什么」）；
- **磁带把还贡排在前面**（`history.return_moves` ⇒ kind 11 的「还贡」那几手）：
  ⇒ 回放从进贡/还贡开始；「重玩这局」也一样（磁带是空的，桌子自己打一遍）；
- **没有进贡的局还是从出牌开始**：一局牌的第一局（没有上一局的名次）、**抗贡**（`anti_tribute`）；
- ⚠️ **引擎的历史里没有还贡**（`Game::history()` 只记出牌）⇒ 还贡的着法是从记录的
  `tribute` 里**还原**出来的（`history.return_moves`）；
- ⚠️ `rebuild_game()`（从出牌开始摆）**没有动** —— `_trick_ids` 和「这一手是第几墩」还用它；
  回放用的是新的 `rebuild_round()`；
- 防回归：`tests/test_tribute_replay.py`（8 例：摆回去的手牌对不对、还贡重放一遍后手牌一不一样、
  磁带是不是从还贡开始、没有进贡的局不受影响、走一遍真的 `POST /api/room/load`）。

## 微信登录（玩家身份 ↔ 牌桌绑定）

- 玩家用微信登录 → 服务器拿 openid + 昵称 → **记住他开的牌桌**；再登录
  （换手机、清了浏览器缓存都行）直接回到原来那张桌的原来那个座位。
- 代码：`server/accounts.py`（账号/会话/绑定）、`server/wechat.py`（微信这一半）、
  `server/tables.py`（牌桌登记表）、`server/room.py` 的 `Seat.user` / `Room.owner_user`。
- 配置在 **`guandan_data/wechat.json`**（appid / secret / 回调地址，**不进 git**）；
  **没配 ⇒ 界面上没有微信登录入口，玩法一点不变**（游客照玩）。
- ⚠️ **开发机上这几个文件是从 lh226 拿的**（2026-12-19 补）：
  数据目录是 `~/guandan_data/`（= `GUANDAN_HOME`）⇒ 里面要有
  `wechat.json` / `secret.key` / `users.json` —— **少了 `wechat.json` 就是界面上
  没有微信登录入口**（`/api/me` 里的 `wx.configured` 是假的）。
  拿法：`scp lh226:~/play/guandan-linux-*-v<版本>/guandan_data/<文件> ~/guandan_data/`
  （**版本要看准**：服务器上最新的一版不一定带着这些文件，见下面「搬数据」那节）。
  ⚠️ `secret.key` 是**本机密钥**：座位 token 靠它算出来 ⇒ 换一份，老玩家就回不去
  原来的座位了；`chmod 600` 放好（**不进 git**：`guandan_data/` 在 .gitignore 里）。
- 走公众号「网页授权」`snsapi_userinfo`（能拿昵称）；**接口测试号**免认证免费、
  回调域名不校验备案 ⇒ 不卡 ICP 备案。以后有企业资质，换配置即可，不用改代码。
- 座位 token 是 `HMAC(secret.key, "seat|uid|桌号|座位号")` **算出来的**
  ⇒ 服务重启后还能重算，玩家回得来；名字以服务端账号为准（不能冒名）。
- ⚠️ **微信授权只能在微信客户端里打开** —— 电脑浏览器点链接会被拦（"请在微信客户端打开链接"）。
  所以**电脑端走「扫码回传」**：电脑出二维码 → 手机微信扫 → 弹一个「确认登录到这台电脑」
  的页面 → 玩家点「微信登录」才开始授权 → 身份绑到码上 → 电脑轮询到身份就登录好了。
  前端自动判断：在微信里点「微信登录」走授权，在电脑里自动变成扫码。
  ⚠️ 两个坑：我们那个 6 位码**必须叫 `sid`**（微信回调会再追加一个自己的 `code=`，
  而 `QueryParams.get()` 取最后一个）；授权**必须玩家点出来**（服务器 302 代跳会被
  降级成网页快照页）。
- **「必须微信登录才能玩」**（房主权限设置里，默认关）：打开后开桌/入座要登录，
  但**局域网地址自动放行**（微信登录在局域网用不了）。
- **游客限制**（房主权限设置里「限制游客用辅助功能」，**默认开**）：没微信登录的人
  不能用**记牌器、出牌统计、重新发牌、重玩这局、明牌**。
  ⚠️ **限制在服务端真的生效**，不只是藏按钮：记牌器/统计的数据（`played`/`leads`/
  `kind_counts`）**根本不下发**，别人的手牌也不给（`view(..., limited=True)`）；
  重新发牌/重玩/明牌是**服务端动作**，服务端直接拒收（`room.handle()`）。
  永远放行的只有两种人：**登录了微信的**、**房主**（admin = 服务器自己或用房主
  密码登录的设备）。⚠️ **开桌的那台设备也是游客** —— 之前把它豁免了，结果
  「自己开一桌的人」全都看不到限制，功能等于没做（2026-12-16 修）。
  **局域网的地址不受限**（`ident["public"]` 为假 —— 微信登录在那儿用不了）。
- 详见 [`docs/WECHAT_LOGIN.md`](docs/WECHAT_LOGIN.md)；
  测试 `tests/test_accounts.py` `tests/test_wechat.py` `tests/test_login_binding.py`
  （不联网、不依赖 torch）。

## AI 的「规则层」与**还贡规则化**（2026-12-17）

### 三档「AI 思考方式」（`think`）

| 档 | 出牌谁定 | 搜索 | 规则层 |
| --- | --- | --- | --- |
| `fast` / `deep` | 网络（+ 残局搜索） | 有 | 权重 0（纯网络） |
| `fused`（**规则辅助**） | 网络 × 规则（权重 0.35） | 有，**规则与网络一致时跳过** | 有 |
| `rule`（**纯规则**） | 只有规则 | 无 | 权重 1.0，不加载模型 |

- 规则层在 Rust 核心里（`src/rules.rs`）：**理牌**（这手牌能拆成几个手 / 几张孤牌 /
  几个炸弹）+ **出牌规则打分**（9 项权重，`RULE_WEIGHTS`）；
- PyO3 桥：`rule_evaluate` / `rule_decompose`；Python 侧：`agents.py::RULE_WEIGHTS`、
  `RULE_FUSED` / `RULE_ONLY`、`fuse_values`；
- ⚠️ **权重不能超过 0.35**（实测，200 局复局制）：

  | 权重 | 牌力（级/局） | 胜率 |
  | --- | --- | --- |
  | 0.00（纯网络） | +2.365 ± 0.064 | 90.6% |
  | 0.35 | +2.322 ± 0.068 | 90.5%（**打平**） |
  | 0.70 | **−0.018** ± 0.113 | 51.3%（**崩**） |
  | 1.00（纯规则） | **−1.044** ± 0.106 | 34.9%（**比尺子 bot 还差**） |

  ⇒ **规则是结构提示，不是更强的评估器**：权重一高就抢走网络的判断力。
  可行的用法只有「≤0.35 的平局改写 + 当搜索闸门」。

### 还贡（`Phase::Return`）由规则决定 —— 为什么

还贡这一步以前交给「网络 + 多世界推演搜索」（108 张牌、每个候选 40～80 个采样世界）：

| | 实测 |
| --- | --- |
| 单步耗时 | **43～147 秒**（6 个局面：44 / 0 / 52 / 43 / 48 / 70 秒） |
| 搜索改动网络的出牌 | **0 / 6**（一次都没改） |
| 服务端的耐心 | `AI_THINK_LIMIT = 30 秒` ⇒ **结果一律被丢弃** |

⇒ 那 CPU **全是白烧**，而且**每局牌那两次还贡，桌子要干等 30 秒**。

现在：`treturn::return_choice(g)`（`src/treturn.rs`，424 行）—— **还一张不拆炸弹 / 顺子 /
三连对 / 钢板的最小牌**（拆了什么用结构集合的差分判断，不按张数硬猜），
**0.017 ms**。Python 侧 `agents.py::choose_with_info` 在 `ph == 0` 时直接用它
（来源标记 `source = "tribute"`）；安卓端同样（`android/server/src/agent.rs`）。

- **只作用于还贡**：出牌阶段的决策一个字没动（`RULE_OFF` 也不开规则层，
  但还贡永远走规则 —— 它是**成本开关**，不是牌力旋钮）。
- 想恢复旧行为：`rule={"tribute_rule": False}`。
- 防回归：`tests/test_tribute_rule.py`（10 例：合法性 / 还小牌 / 不拆炸弹 / 不拆顺子 /
  确定性 / 够快 / agent 走规则 / 能关掉 / 出牌阶段不受影响 / 房间端到端）。

### 搜索的**墙钟预算**（超时返回 `None` ⇒ 沿用网络的走法）

服务端只肯等 `AI_THINK_LIMIT = 30 秒`；等不到就改打网络的快速走法，
**但 Rust 侧的搜索停不下来**（超时后线程还在满负荷烧）⇒ 那笔 CPU 的结果**必然被丢弃**。

现在搜索自己有时间预算：

| 环节 | 预算怎么算 | 检查频率 |
| --- | --- | --- |
| 残局精确解（`src/endgame.rs`） | `EndgameCfg.max_seconds`（0 = 不限） | 每 **4096 个节点**查一次时钟 |
| 中盘多世界推演（`src/fastnet.rs`） | `RolloutCfg.max_seconds`（0 = 不限） | 每 **16 步**查一次时钟 |
| 预算用完 | 整个搜索放弃 → 返回 `None` → **沿用网络的走法** | |

- Python 侧：`GameAgent(..., search_budget=秒)`；服务端传
  `SEARCH_BUDGET = AI_THINK_LIMIT - 5 = 25 秒`（`server/room.py`）——
  **刻意比耐心小**：能按时答完的搜索**会被用上**，答不完的**当场停**，
  于是「白烧的 CPU」变成「AI 真能用的答案」；
- 安卓端同口径（`android/server/src/agent.rs::SEARCH_BUDGET = 25.0`）；
- 离线评测脚本（`evaluate.py` / arena）**不受影响**（默认不限时）。

实测（108 张牌的局面，threads=1）：**无预算 41.5 秒 → 预算 5 秒时 5.05 秒**，
两次的出牌一样（搜索本来就没改进network的走法，差别只在 CPU）。

⚠️ **超时时网格是不完整的**（有的 worker 提前退出）⇒ **必须整份丢掉**，
不能拿去聚合 —— 早期版本在这里 panic 过（切片越界）。
防回归：`tests/test_search_budget.py`（6 例）。

## AI 的「思考记录」与**逐手点评**（2026-12-17）

以前牌局记录里 AI 的思考只有一句「按网络首选出牌」—— **因为决策时算出来的数
在写进记录之前被扔掉了**。现在每手 AI 的出牌都带着**决策依据**。

### 有什么

```
第 1 轮 · 第 7 手
  单张 6：♠6
  网络评分最高的一手，但和次选只差 0.05 —— 局面接近，没有明显更好的选择
  期望升级 +0.88（次选 +0.83）
  局势：领出 · 我方剩 27 张 · 对手剩 27 / 27 张
  手牌：打完这手还要 11 手出得完、4 张孤牌、留 2 个炸弹
  没选：顺子 5-9（+0.83）
```

- **一列**排下来：**第几轮（墩）· 第几手** → **出了什么**（**文字说**：牌型 + 牌点数
  花色，没出就是「过」，**不画牌**）→ **为什么这么出**；
- **三档口径**：`fast/deep/fused` 是**期望升级数**（网络的 q × 3，和「提示」面板
  同一个单位）；`rule` 档是**规则分**（`value_kind` 区分，别混）；
- **逐手点评**：复盘窗口里每一步都能写一句，存进这一局的对局文件
  （`rec["notes"]`，键 = 出手下标），下载/导入都带着；
- 方案与实施记录：[`docs/ai_thinking.md`](docs/ai_thinking.md)。

### 桌面回放（录像回放）也能看决策、能暂停（2026-12-17）

把一局记录放回牌桌（`POST /api/room/load` → `Room.tape`）时：

- **能暂停**：顶栏多一个**专用的** ⏸/▶（`tape_pause` 动作 + `Room.tape_paused`），
  **只在回放时出现**；和「暂停牌桌」不是一回事（那个停的是整张桌，而且要等当前这手
  走完才生效）。暂停时手与手之间的计时**冻住**（`Room.wait_tape()`），
  继续之后接着走完剩下的一半。
- **能看到各家的决策**：回放时桌上的人不参与思考 ⇒ 决策记录取**录像里** AI 当时的
  决策（`Room.load_ai_log()` + 状态里的 `tape_ai`），桌边照旧给「AI 决策记录」按钮，
  给的是**整份历史**（不是只给已经放出来的那几手 —— 否则回放刚起步时窗口是空的，
  看着像功能没做），名字用录像里的名字。
  ⚠️ `do_replay()` 回放时要把录像里的决策**重新装一遍**（新桌子的 AI 在装载前
  已经想过一手，那是这张桌的）。
- **决策记录窗口跟着回放进度走**（2026-12-19 加）：
  - **播放着的时候不让看**：按钮变灰（`.ailog.locked`），点它只弹一句
    「先暂停回放，才能看 AI 决策记录」；
  - **暂停着看**：窗口里标出「当前：第 N 手」，**当前那一手**高亮
    （`.ai-decision.now` + 一个「回放中」的小标签），**还没放到的**淡下去
    （`.ai-decision.future`）；
  - 窗口**右上角有个 ✕**（`.modal-x`，跟复盘窗口一样），不用滚到底下找「关闭」；
  - 看的时候回放**保持暂停**（客户端收到决策记录时补发一个 `tape_pause`）；
  - 进度的数：服务端的 `tape_shown`（已经放到第几手）⇒ 决策的序号 `i` 就是第几手
    （0 起）⇒ 当前那一手是 `i === shown - 1`。
- ⚠️ **「重玩这局」（⟲）不受影响**：`do_replay()` 只在**没有磁带**时清 `ai_log`
  （重玩时 AI 重新想，录像里的决策不作数）。
- **回放不写新文件**：回放时 `Room.playback = True` ⇒ 这一局结束**不触发自动记录**
  （`playHistory/` 里不会多出重复的文件）；点评写回**原来那个记录文件**
  （`Room.playback_file`）。回放时顶栏的**重新发牌 / 重玩这局**不出现。
- **回放的入口到处都有**：复盘窗口的**左上角**有个**返回箭头**（← 回到牌桌；它在窗框上，
  内容滚动了它也还在 —— 原来那个按钮在底部，矮屏上会被滚动条挡住，看着像「没了」）；
  **手上没有牌桌**时它照样在，按它会**开一桌新的**放这一局（`main.js::playBackRecord`：四个座位用录像里的名字，这台设备
  只当旁观者 ⇒ 四家的牌都看得见），再把记录当**磁带**放上去（AI 不用重新想）。
  首页「牌局记录」列表里的「回放」键同样不再要求手上正好有这张桌。
- 防回归：`tests/test_tape_playback.py`（14 例）、`tests/test_web_review.py`（+2）。

### 关键约束

- ⚠️ **不新增任何搜索** —— 这个项目的 CPU 已经被搜索占满了。决策依据用的**全是
  决策时已经算过、但被丢弃**的数（网络的评分、`rules::score_move` 里已经算好的
  「出完这手之后手牌的样子」、引擎的剩牌数）。加这些字**不花 CPU**。
- ⚠️ **不要显示「胜率」**：网络的奖励是**级数变化**（`Game::round_reward`，
  +3/+2/+1），不是胜负。从级数反推胜率是编数字。诚实的那个数是**期望升级数**。
- **出手下标 `i`**：决策在出牌**之前**记下 ⇒ `len(game.history())` 正好是这手牌
  在记录 `moves` 数组里的下标 ⇒ 复盘窗口对着 `moves[i]` 显示。
- **谁能写点评**：房主 / 微信登录的人 / **局域网上的任何人**（局域网上微信登录
  用不了）；从公网入口进来的未登录游客**只读** —— 除非房主把「限制游客用辅助功能」
  关掉（`app.py` 的 `can_write_note`）。
- 代码：`python/guandan/explain.py`（数据 + 中文说法）、`web/js/why.js`（本地化说法）。
- 防回归：`tests/test_ai_thinking.py`（12 例）、`tests/test_history.py`（+5）、
  `tests/test_room_comment.py`（+11）、`tests/test_web_review.py`（+2）。

## 系统管理员（微信登录的那一套）与牌局记录的**点赞**（2026-12-17）

### 微信的唯一标识

微信登录给的是**唯一标识**：`openid`（有 `unionid` 就用它）⇒ 服务器算成
`uid`（`o:<openid>` / `u:<unionid>`，见 `accounts.uid_for()`），记在
`guandan_data/users.json` 里，会话 cookie `gd_wx` 指向它。
⇒ **换手机、清缓存、换浏览器都还是同一个人**；昵称会变，uid 不会。

### 谁是系统管理员

- `perm.py` 的设置里两个名单：**`admins`**（微信 uid）和 **`admin_names`**（微信昵称，
  默认 `["阿团哥"]`）；
- 认的时候**只认微信的昵称**（`wx_nickname`，玩家改不了）——
  ⚠️ 玩家自己在应用里改的名字**不算数**，否则谁都能改成「阿团哥」来当管理员；
- 第一次登录认出来之后，`remember_admin()` 把他的 **uid 记进 `admins`** ⇒
  以后就算改了昵称也还是管理员；
- 房主的「权限设置」里可以勾人（`GET /api/accounts` 列出登录过的人）；
- 特权：**可以删除牌局记录文件**（`POST /api/history/delete`，清理数据），
  改权限设置，以及**关闭任何一张牌桌**（见下）。

### 兜底：关掉「玩家都离开了」的牌桌（2026-12-18）

牌桌在没人时**不会自己消失** —— 玩家回来还要从原处接着打（这是设计好的，
`Room.hold()` 只是把牌停住）。但总有些桌子没人回来了，一直占着位子（最多 8 桌）
⇒ 兜底的办法是**让系统管理员主动关掉它**。

- 权限：`Room.can_close(ident)` = 房主 / 开桌的人 **或系统管理员**（`wx_admin`）——
  和「能不能管理这张桌」（`can_manage`）是**两个口子**，系统管理员不是任何桌的房主；
- 入口：
  - 首页的牌桌列表 —— 卡片上的「关闭」按钮（服务端在 `/api/rooms` 里给 `can_close`）；
  - 牌桌顶栏 —— 一个 ✕「关闭牌桌」按钮（`/api/room` 给 `can_close`；走
    `POST /api/room/close`，**会把桌子从服务器的登记表里也删掉**，重启不会自己回来）；
  - 牌桌上的「结束牌桌」（ws 的 `end` 动作）也认系统管理员；
- ⚠️ 系统管理员**只能关**，不能操纵牌局（重新发牌 / 重玩 / 明牌还是按游客限制那套）；
- 代码：`server/room.py`（`can_admin` / `can_close`）、`server/app.py`（`need_close`）、
  `web/js/main.js`（列表上的按钮）、`web/js/table.js`（顶栏的 ✕）；
- 防回归：`tests/test_admin_close_table.py`（11 例，含一条走真 cookie 的端到端）。

### 点赞

- 赞记在**这一局自己的记录文件**里（`rec["likes"]` = {谁: {at}}）⇒ 下载下来的记录也带着；
- 点赞的人：登录了就是他的 uid，没登录就是这台设备的 id（一个设备算一个）；
- 列表里显示赞数，排序是**综合的**：**赞多的在前，一样多时新的在前**（默认，`sort=hot`），
  另有纯按时间的（`sort=time`）。⚠️ 排序按**这一局打的时间**（`created_ts`），
  不是文件最后被改的时间（点了赞文件就变了）；
- 没登录的公网游客不能点赞（和「点评」同一套规矩：`can_write_note`）。

代码：`server/perm.py`（管理员名单）、`server/history.py`（`set_like` / `like_count` /
`list_records(sort=)` / `delete_record`）、`server/app.py`（`/api/history/like`、
`/api/history/delete`、`/api/accounts`）、`web/js/history.js`（赞的按钮 + 排序条）。
防回归：`tests/test_admin_likes.py`（12 例）。

## 理牌（客户端把牌分列）——**「少单张」不许拆同花顺**（2026-12-18）

牌桌上的「一键理牌」在 `web/js/cards.js`（纯前端，Rust 不参与），
理法有八种（见下面「两张逢人配各用各的」那节）；这一节只讲「少单张」那一种。

### 踩过的坑：贪心把同花顺拆了

「少单张」挑连牌（顺子 / 同花顺 / 三连对 / 钢板）时**原来是一口气贪心**：
每次挑一个「代价最小」的连牌（代价 = 它留下几张单牌），挑完再挑下一个。
看着没问题，其实**短视**：

- 两个连牌代价一样时（代码按 `cost < best.cost` 严格小于 ⇒ **先找到的赢**），
  先挑的那个可能**把同花顺需要的牌拿走** ⇒ 同花顺没了，只剩一个普通顺子；
- 实测（2026-12-18 用户反馈）：手里有 ♦5♦6♦7♦8♦9♦（同花顺），**还贡 ♣6 之后**，
  理牌把它拆成两条顺子 + 两个三带二，**留下 3 张单牌**；同样的牌**不还贡时只留 2 张**。
  ⇒ 还贡（少一张牌）反而让牌型变差，看着很诡异。

### 现在的做法：**搜索**连牌的组合

`takeRunsFew` → `bestRuns()`：把「不重复用同一张牌」的连牌组合**都试一遍**，
挑**留下单牌最少**的那个；一样少时挑**连牌最强**的（同花顺 > 顺子）。

- `runOptions()`：当前牌面下所有可行的连牌（同花顺 / 顺子 / 三连对 / 钢板）+ 代价；
  代价 > 0（留下的单牌比拿走的多）的连牌**直接不选**（跟原来的贪心一个口径）；
- `strandedAfter()`：剩下的牌按「炸弹 / 三带二 / 对子 / 单牌」摆完之后，**还剩几张单牌**；
- `MAX_RUNS = 4`（一手最多四个连牌）、`MAX_RUN_STATES = 2000`（搜索的状态上限：
  一手牌每个点数都只有一张时窗口特别多，不设上限会卡住界面）；
- ⚠️ **代价算的是「这个点数还剩几张」**，不是「这门花色还剩几张」——顺子拆对子、
  同花顺拆炸弹都按这个口径算（对子拆了留 1 张单牌 ⇒ 代价 +1）。

实测（3000 手随机牌）：留单牌**从不比原来多**（96 手更少、0 手更多），
**能成同花顺的手里多留住 5 手**（57 vs 52）。

防回归：`tests/test_arrange.py`（3 例，含用户那手牌的原样复现 + 随机手断言
「少单张留下的单牌 ≤ 牌型」）。

## 理牌（客户端把牌分列）——**两张逢人配各用各的**（2026-12-18）

牌桌上的「一键理牌」在 `web/js/cards.js`（纯前端，Rust 不参与），**八种理法**：
多炸弹 / 多同花 / **多顺子** / 多牌型 / 少单张 / **用配** / 排大小 / 排花色。

### 用户反馈的坑：一手两张逢人配，只用得了一张

2026-12-18 用户报：手里**两张 ♥A（两副牌 ⇒ 两张逢人配）**，**还贡 ♦7 之后**
明明能配出**两套同花顺**（一张配 ♦2-6♦，一张配 ♠A-5♠），
理牌却只给出一套同花顺，甚至一张都不给。

根因：**老代码只会花掉一张逢人配**（`wildUses()` 一次只枚举一张配的去处），
⇒ 「两套同花顺」这种布局**根本不可能被生成**。

### 现在的做法：**枚举「配怎么花」的方案**（`wildPlans()`）

- 一个**方案** = 「每张逢人配花在哪张牌上、用在哪门牌型上」：
  - 炸弹：三张同点 + 配 / 两张同点 + 两张配；
  - 同花顺：同花色四张连 + 配（缺 1 张；缺 2 张要两张配）；
  - 顺子：四张连 + 配（补的那个点数没有牌）；
- **配只代表手里没有的牌**（缺口）——这是它唯一能补成牌型的方式；
- 方案有四类：不花 / 一张配花一处 / **两张配花一处** /
  **两张配各花一处**（最后这类就是「两套同花顺」的来路）；
- 两张配各花一处时，两处**不能碰同一张牌**；
- ⚠️ **一张配只能代表一张牌**：老代码里 `spareWilds` 按「方案个数」算，
  ⇒ 一张方案花掉两张配时，多出来的那张配会**重复出现在牌面上**（已修：
  按**实际花掉的配数**算）。

### 每种理法**挑哪个方案**：各有各的挑法

- **多炸弹 / 多同花 / 多顺子**：配**优先**用在它们点名的那种牌型上
  （炸弹 / 同花顺 / 顺子），别的方案当备选；
- **多牌型 / 排大小 / 排花色**：**分数**说了算（排大小、排花色根本不花配）；
- **少单张**：**先看留几张单牌**，一样少再看分数 —— 名字叫少单张，就得真的少单牌；
- **用配**：配**一定要用上**，而且用在**最强的牌型**上（同花顺 > 炸弹 > 顺子），
  配所在的那几列**排在最前** —— 这一栏就是给玩家看「我这手配能干什么」的。

### 打分也跟着改了：**按牌力算**（`GROUP_VALUE`）

- **同花顺是炸弹**（压得住所有顺子、压得住 5 张以下的炸弹）⇒ 值 8.5 > 炸弹 7 > 顺子 5；
- 炸弹**张数越多越强**（`bombValue()`）；三连对 / 钢板是 6 张的连牌；
- 单张（留不动的牌）照旧最亏：每个 −1（`SINGLE_COST`）；
- 两套布局**一样好**时：**手数少的赢**（出牌次数少 ⇒ 出得快）。

### 搜索预算：`MAX_WILD_PLANS = 16`

每种理法都要**把方案一个一个摆出来打分**，那是最费的部分；手牌每次操作都要重排，
⇒ 只试**最值钱**的 16 个方案（按「配补出来的牌力 − 它拆掉的东西」排）。
实测 2000 手随机牌：**8 个会漏掉最好的方案，16 个一个都不漏**；
代价 = 有配的手牌约 0.8 ms、两张配的约 2 ms（没有配的手牌不变，约 0.2 ms）。

防回归：`tests/test_arrange.py`（4 例；新增 `test_both_wild_cards_are_used`：
用户那手牌 ⇒ 多同花 / 用配 都能出**两套同花顺**，且每种牌的张数都跟手里一样
—— 一张配都不多、一张都不少）。


## 理牌：**牌力分** + **冻结理牌**（2026-12-19）

牌力（这手牌强不强）按 [`docs/card_score.md`](docs/card_score.md) 记，
记分和角色线都在**前端**（纯 JS，Rust 不参与）；**出牌后不重新理牌**。

### 牌力分（`cards.js::handPower()`）

| 项 | 分 | 备注 |
| --- | --- | --- |
| 炸弹（**含同花顺、天王炸**） | +4 | 同花顺在掼蛋里就是炸弹 |
| 登基牌 | +1 | **整手只加一次**：大王 / 小王 / 级牌对子；**单张 A 不算** |
| 钢板 / 木板（三连对） | +1 | |
| 逢人配 | +1 | **已在炸弹里就不重复加**（花在顺子里照记） |
| 赘牌 | −1 | **10 以下单张**（含 10）、**6 以下对子**（含 6）；级牌按牌力算，不算小牌 |
| 三带二 | 0 / −1 | 三同张是级牌/A/K，**或**带的对子 ≤6 ⇒ 0；否则 −1 |
| 顺子 / 单张 / 对子 / 三张 | 0 | 结构不是牌力 |

- 分**在理好的结果上算**（组合先优化完，剩下的才是赘牌）—— 这是硬约束；
- **角色线按手牌张数分档**（`POWER_LINES`，8/11/14/17/20/24/27 张，档间插值）：
  同一套分在 8 张手牌和 27 张手牌上不是一回事（手牌越短越拿不出炸弹）；
  ⚠️ 文档原来的「≥12 强牌」在 27 张手牌上 **90% 判成弱牌**，别再用；
- **归一化（每 10 张平均分）不收敛**（8 张中位 −3.75 vs 27 张 +2.59）⇒ 必须分档。

### 多种理法**按牌力排**

- `arrangeCandidates()` 给每个理法算牌力（`cand.power`）⇒ **候选按牌力降序**
  （牌力一样时按原来的理牌分 `scoreLayout`）；
- 工具条上那一排按钮：**按牌力排序**，每个按钮上带**自己的牌力数字**，
  默认选中的是**牌力最大的那个**；
- 牌力徽章（工具条左侧 `牌力 8 强牌`）= **当前理牌结果的**牌力分 + 角色；
- **提示里带正负分的累计和明细**（`cards.js::powerSummary()`）：
  「多牌型·同花顺：牌力 9（正分 10、负分 -1）：炸弹×2 +8、三连对 +1、登基牌 +1、赘牌 -1」
  —— 玩家一眼能看出**少的那 1 分在哪**（例：孤零零一张 2 是赘牌，-1）。

### 理牌的三个坑（2026-12-19 修）

1. **炸弹不能吞掉同花顺的「替身牌」**：
   两张配各用一处时（炸弹一个、同花顺一个），炸弹原来用
   `takeRank(rank, rankCount(rank))` 取牌 ⇒ **把同花顺那手配的替身牌也拿走了**
   ⇒ 布局里出现**第三张配**（手里只有两张），
   显示时那张多余的配被丢掉 ⇒ 同花顺列少一张、炸弹列多一张。
   现在炸弹只拿自己的 `u.slots` ✓
2. **炸弹和同花顺的先后**：按引擎的牌力（`src/moves.rs`）——
   同花顺 power 2、5 张炸弹 1、4 张炸弹 0、6 张以上炸弹 ≥3 ⇒
   **5 张以下的炸弹排在同花顺后面**，6 张以上的排在前面（`cards.js::bombOrder()`）。
3. **列缩小后牌型要重判**（`cards.js::kindOf()`）：
   列里的牌打出去以后，原来的牌型可能不成立了 ——
   三带二少了三张就是**一对**，炸弹少了张就是**三张**，
   同花顺剩 4 张**不是牌型**（没有标签）⇒ 牌力分也跟着重算。

### 冻结理牌：出牌后**不重排**

- 理牌结果**存在 `S.arranged`**（`table.js`），出牌时**不重算**：
  每列**按原来的顺序少掉打出去的牌**（`cards.js::shrinkGroups()`），
  一列打完了整列消失，其余列的顺序不变；
- **只有这几种情况才重新理**：
  ① 换一种理法（点工具条上的按钮）② 手动拆牌（选中后点「理牌」）
  ③ 一键理牌的开/关 ④ 新的一局 ⑤ **多出一张牌**（进贡/还贡把手牌改了根）
- 判据在 `cards.js::frozenArrange()`：key（理法 + 手动分列）变了、
  **或者多出来的牌不在原理牌里**（`groupsCover()`）⇒ 重排；
- ⚠️ 别把这套逻辑接回 AI 的出牌决策（`agents.py` / `src/rules.rs`）——
  那是打牌策略，另立项（而且规则权重超过 0.35 就会崩）。

### 防回归

`tests/test_arrange.py`（+3 例，node 跑 JS）：
`test_hand_power_counts_the_points_of_the_doc`（记分 + 角色线 + 按牌力排序）、
`test_the_arrangement_stays_while_the_cards_are_played`（冻结 / 递减 / 何时重排）、
`test_two_wild_cards_are_not_used_thrice`（两张配各用一处：布局里的配不能超过手里的；
列缩小后牌型重判）。

## 牌桌显示：出牌顺序 + 回放提示（2026-12-19）

### 出牌按顺序依次展示，最新的在最上面

- 桌面有**四个出牌区**（`.zone`，南/东/北/西各一），横屏时它们**会重叠**
  ⇒ 新的出牌被之前出的牌盖住，看着别扭；
- 现在按**出牌先后**依次画：**最后出的画在最上面**（`table.js::renderZones()`）：
  把出牌区按顺序重新挂到 DOM 上（同 `z-index` 时后挂的盖在上面）；
- 顺序怎么来的：服务端的 `trick` 是个**字典（没有顺序）**，
  所以顺序**按座位号算** —— 引擎的轮转是 `next_active(p) = (p+1)%4`
  （`src/game.rs`），**轮到谁玩**就说明谁最后出的，
  离他越远的就是先出的 ⇒ `((cur - p) % 4)` 越大越早；
- ⚠️ 只在顺序**变了**的时候才动 DOM（`S.zoneOrder`），免得每次渲染都重排。

### 东、西两家的出牌区**往中间挪**（2026-12-19）

- 用户反馈：东、西两家的牌摆得太靠边，四家的牌散在四个角上，不像一桌 ⇒
  **往中间挪**约「三张半牌的距离」（牌桌和复盘窗口都改）；
  （先是 1.2 张牌宽，用户看了说效果不错 ⇒ 改成 **1.6**）；
- 挪多远按**牌的大小**算：牌叠着放（`margin-right: -52%`），一张只露 48%
  ⇒ 挪 `1.6 × --pcw` ≈ **三张半牌的可见宽度**（桌面 54px 的牌 ⇒ 挪 86px）；
- ⚠️ **屏幕不够宽的时候自动少挪** —— 两家的牌不能在中间撞上：
  `left: min(基础 + 1.6 × --pcw, 50% - 一排牌的宽度)`，
  窄屏再加一层 `max(基础, …)`（永远不往外挪）；
  实测：桌面挪 86px、700px 宽的窗口挪 70px、641px 挪 40px、
  手机（500px）挪 64px、414px 挪 23px、360px 的窄手机挪 0（中间刚好放得下）；
- 复盘窗口的 `.rv-zone.left/right` 用同一套算法（基础 122px / 窄屏 74px）；
- ⚠️ **横屏（`max-height: 520px`）不动**：横屏时三个玩家在顶上一排，
  出牌区是**紧挨着自己那个头像**的（位置由 JS 算：`table.js::placeZones()`），
  挪开就认不出是谁的牌了；
- ⚠️ **明牌（`.board.revealed`）也跟着挪**：出牌区要再往外让出别人的手牌，
  挪的量跟上面一样（桌面 210→296px、窄屏 110→174px）。

### 「过」一个一个冒出来

- AI 对一手大牌往往**几乎同时过** ⇒ 三个「过」气泡一起蹦出来，读着别扭；
- 现在**排队**：一个气泡出来了，下一个隔 `PASS_GAP`（**900ms**，2026-12-19 加长，
  气泡弹出的动画占掉 350ms，剩下的才是给人看的时间）再出；
  出牌之后的第一个「过」等 `PASS_AFTER_PLAY`（700ms，飞牌落定）；
- 队列在 `table.js::onState()` 里排、`releasePass()` 放行
  ⇒ **桌面回放走的是同一套代码**，磁带里的连过也是依次出来的；
- ⚠️ **靠「事件」判断谁过了，不要靠比前后两个状态**（2026-12-19 修）：
  服务端那个 `trick` 是**字典**，
  ① 一墩结束（最后一个人过）时它被**清空** ⇒ 最后一个「过」根本不在里面；
  ② 同一个座位**再出一手**时，它那一项被**覆盖**；
  ⇒ 拿前后两个状态比，墩尾那个「过」永远排不上队 ⇒ 墩一结束，
  `S.held` 把整墩摆出来 ⇒ 几个气泡**一起蹦出来**（用户 2026-12-19 反馈：
  「后面的多个过出现时，又是几乎同时出现」）。
  现在用**事件**（`ev.type === 'pass'`、`ev.player`）排队，
  再加一层兜底：状态里有过牌项但还没冒泡的，也排队；
- `S.passDone` 记着这一墩谁已经冒过泡（新墩开始时清空），
  免得兜底那层把同一个座位反复排队；
- ⚠️ **墩结束了要把这一墩留在桌上一阵**（`S.held`），
  留的时间 = 队列里剩下的气泡还要多久（不然气泡还没出来，桌面就空了）。

### 「过」挂在**头像旁边**，不在桌面中央（2026-12-19）

- 用户反馈：「过」不用非得摆在桌面中间 ⇒ 现在**挂在玩家的头像边上**
  （牌桌和复盘窗口都一样）；
- 结构：头像外面套一层 `.av-wrap`（`position: relative`），
  气泡 `.pass-mark > .pass-bubble` 是**绝对定位**在头像框上的
  ⇒ 不管座位怎么排（竖屏 / 横屏 / 复盘窗口），气泡都贴着头像；
- 位置按方向来（CSS）：
  北/南**挂在头像的下/上边**，东/西**挂在头像的右边/左边**（都朝着桌子中间），
  横屏（`max-height: 520px`，三个玩家在顶上一排）改成**挂在头像下面**；
  自己轮到出牌时头像会挪到 `.me-slot`（操作按钮前面）⇒ 另有一条 `.me-slot .pass-mark`；
- ⚠️ **气泡是「塞进去 / 拿出来」的，不是常驻的** ⇒ CSS 动画不能直接挂在气泡上：
  每次状态都会重画座位（`replaceChildren`）⇒ 动画会**每次都重放**。
  现在动画挂在 `.pass-bubble.pop` 上，只有「气泡刚出现」的那一次才加这个类
  （牌桌看 `S.passMark[p]`：上一次画的时候有没有这个气泡）；
- 出牌区（`.zone` / `.rv-zone`）里**不再画气泡**了 ⇒ 那里只剩出的牌。

### **桌上只留一个「过」**（2026-12-19）

- 用户反馈：前一个「过」的气泡还挂在桌上，新的那个又冒出来了 ⇒ 两个气泡并排站
  一段时间，看着别扭 ⇒ **新气泡出来的时候，前一个就让位**；
- 规则：**只有最后一个过牌的人有气泡** ⇒ 牌桌和复盘窗口都一样；
- 牌桌：`S.passLast` = 最后放行（气泡冒出来）的那个座位（`releasePass()` 里写），
  `passShown(p)` 只认他 ⇒ 前一个的气泡在同一个重画里就没了；
- 复盘：`drawPasses(st)` 从 `st.order`（出牌的先后）里找**最后一个过牌的人**
  ⇒ `setPass(p, on)` 只在状态**变了**的时候动 DOM（`s.passed`），
  不然每次重画都会把头像重新插一遍（头像上的光晕动画会跟着重放）；
- ⇒ 效果：气泡一个一个冒出来，**冒新的那个，前一个同时消失** ⇒ 不会重叠；
- ⚠️ 墩尾那个「过」（服务端清空出牌区时跟着 `trick_end` 事件来的）也一样：
  它是最后一个过牌的 ⇒ 气泡在桌上多留一会儿（`S.held` 把这一墩摆着的那段时间）。

### 复盘弹窗也一样

- 复盘窗口（`history.js::reviewBoard()`）是**另一套出牌区**（`.rv-zone`），
  上一轮只改了牌桌的 `.zone` ⇒ 复盘里还是老的毛病；
- 现在复盘**记下了出牌的先后**（`reviewSteps()` 给每一步记 `order`），
  画的时候按这个顺序叠（`board.insertBefore(zones[p], center)`）⇒ **最后出的在最上面**；
- 牌桌那边顺序是**按座位号推**的（服务端的 `trick` 是字典，没有顺序），
  复盘这边有完整的 `moves`，**直接用真实顺序**，不用推；
- ⚠️ **复盘里连着过的时候，两个气泡之间要停一下**（2026-12-19 改）：
  复盘是**一步一步**放的（每步 `STEP_MS` = 1200ms），
  一墩里三个人连着过 ⇒ 三个气泡一个接一个蹦出来，还是太快；
  现在**过牌的那一步等得久一点**（`PASS_STEP_MS` = 2400ms，`stepDelay()`），
  出牌还是 1200ms ⇒ 气泡之间有了真正的停顿。

### 回放提示挪到左上角

- 「录像回放中」原来在**桌子中间**（`centerMsg`），挡住出牌（横屏更明显）
  ⇒ 现在在**顶栏、和「离开」按钮一行**（`.tape-tag`，窄屏显示短一点的「回放」）；
- 桌面上不再出现这句话。
- ⚠️ 2026-12-19 改了两个词：「录像回放中」⇒「**对战回放中**」，
  中间那行提示「观战中，轮到 X」在**回放**时⇒「**回放中**，轮到 X」
  （`you() < 0` 的那一支；`lang_table.js` 里的英文也跟着改了）。

### 防回归

`tests/test_tape_playback.py`（+2 例）：
`test_the_plays_are_drawn_in_the_order_they_came_in`（最新出的出牌区在最后）、
`test_the_playback_notice_stands_in_the_top_bar`（提示在顶栏、桌子中间没有）。

`tests/test_web_review.py`（+1 例）：
`test_the_plays_stand_in_the_order_they_came_in`（复盘窗口里同上）。
（那个 DOM 桩补了 `insertBefore`。）

`tests/test_tape_playback.py`（+3 例）：
`test_the_passes_come_out_one_after_another`（三个「过」不是一起出来、但最后都出来）、
`test_the_passes_come_out_one_after_another_when_the_trick_ends`（墩结束、清空出牌区时也一样）、
`test_several_passes_in_one_state_come_out_one_after_another`（一口气来好几个「过」也一样）。
⚠️ **那个 DOM 桩的 `appendChild` 原来不是 DOM 语义**（节点已经在里面时是复制而不是移动）
⇒ 出牌区重排（`board.appendChild`）在桩里变成了复制。已改成**移动**；
⚠️ 桩里还缺 `animate()`（飞牌动画用）—— 补上了。
⚠️ 用例里的状态要**照服务端的规矩**造：`trick` 是**累积**的（谁动过就留在里面），
  一墩结束时**清空**、最后一个「过」跟着 `trick_end` 事件来 ——
  照这个造，才能测出「气泡一起蹦出来」那个毛病。

`tests/test_tape_playback.py`（+2 例）：
`test_the_pass_bubbles_hang_next_to_the_picture`（气泡在头像旁边，出牌区里没有）、
`test_the_previous_pass_bubble_gives_way_to_the_next_one`
（冒新的那个，前一个就没了 ⇒ 桌上永远只有一个）。
⚠️ 用例里原来那三个「过」的断言从「最后都出来了」（`max == 3`）改成了
「**一个一个出来、桌上同时只有一个**」（`max == 1` + 记录每个气泡是**谁**的：
`seats == ["1","2","3"]`）—— 旧的气泡现在会**让位**给新的那个。

`tests/test_tape_playback.py`（+4 例，2026-12-19）：
`test_the_playback_notice_stands_in_the_top_bar`（提示改成「对战回放中」）、
`test_the_hint_in_the_middle_says_the_round_is_played_back`（中间那行写「回放中」）、
`test_the_ai_decisions_can_only_be_looked_at_while_the_playback_is_paused`
（播放着点按钮 ⇒ 不发请求；暂停着才发）、
`test_the_ai_decision_window_says_where_the_playback_is`
（窗口右上角有 ✕、当前那一手标出来了、还没放到的淡下去、写着「当前：第 5 手」）。
⚠️ 那个 DOM 桩的 `getElementById` 原来返回 `null` ⇒ `toast()` 直接报错，补上了。

`tests/test_web_comment.py`（+1 例）：
`test_the_comment_is_saved_once_although_the_dialog_asks_twice`
（弹窗问两遍 ⇒ **一个请求、一条提示**）。

`tests/test_tape_playback.py` / `tests/test_web_review.py`（各 +1 例）：
`test_the_east_and_west_plays_stand_closer_to_the_middle`
（CSS 里东、西两家的出牌区是**按牌宽往中间挪**的，
而且窄屏那一条**带 `max()`** —— 不会把牌挪出屏幕外，也不会让两家的牌撞上）。
⚠️ 用例里三个阶段（连着过 / 墩结束 / 一口气来几个）之间要**先把出牌区清空**
（喂一个 `trick: {}` 的状态）—— 不然上一阶段留下的 `passDone` 会挡住下一阶段排队。

`tests/test_web_review.py`（+3 例）：
`test_the_pass_bubbles_hang_next_to_the_picture`（复盘窗口里也一样）、
`test_the_previous_pass_bubble_gives_way_to_the_next_one`、
`test_the_passes_in_the_review_come_with_a_pause_in_between`
（连着过的两个气泡之间隔了 2 秒以上 —— 用例真的把复盘播了一遍，数气泡出现的时间）。
⚠️ 那个 DOM 桩补了 `animate()` 和 `getBoundingClientRect()`（飞牌动画用）。

## 桌面回放：进度条 + 空格键 + 剩下的牌按理牌摆（2026-12-19）

### 跳进度（点那行提示就出来）

- 中间那行提示（`actionbar` 里的「回放中，轮到 X」/「回放中…」/「等待 X 出牌…」）
  **能点**：点开一个进度条，拖到想看的那一手 ⇒ 跳过去（`table.js::openSeek()`）；
- 服务端：`tape_seek` 动作 ⇒ `Room.seek_tape(to)` ——
  引擎的状态是**重摆**出来的（`history.rebuild_round(rec)` + 把前 to 手再走一遍），
  顺手把这一墩的出牌、`leads`、`kind_counts` 都算出来
  ⇒ 跳过去之后桌上的样子和一步步放过去的一样；
- ⚠️ **正在放的那一手作废**：`tape_gen`（每跳一次 +1）——
  取到那一手之后记下 `gen`，等完回来对不上就丢掉它
  （不然会把旧的一手打到新的状态上）；
- ⚠️ **跳回去了 ⇒ 这一局还没打完** ⇒ `playback = True`（别写新的记录文件）；
- ⚠️ **这一局放完了就放完了**：磁带放完 `self.tape = None` ⇒ 进度条也没了
  （这是老行为：回放放完，桌子开新的一局）；
- 进度条上要标出每一手（谁出的、出了什么）⇒ 客户端问一次 `tape_info`，
  服务端给 `steps`（**别塞进 state**：state 每 3 秒广播一次，那一大坨太重）。

### 空格键：暂停/继续回放

- 顶栏的 ⏸ 和空格键走同一条路（`toggleTape()`）；
- ⚠️ **回放时空格不是「过」**：这时桌上的人不出牌（`renderActions` 显示的是「回放中…」），
  原来空格会走 `doPass()` ⇒ 手牌打到录像里去；
- ⚠️ **窗口开着的时候别动回放**：进度条窗口、AI 决策记录窗口
  （那两个窗口都写着「关掉窗口才能继续放」）；
- ⚠️ 回放时 **Enter 也不出牌**。

### 剩下的牌：**理法从出牌历史逆推**（2026-12-20 改）

> 方案全文：[`docs/replay_hand_display.md`](docs/replay_hand_display.md)

- **为什么逆推**：出牌历史里已经带着**理牌意图** —— 每一手出牌就是「这几张捏在
  一起、当一个整体打出去的」，这是关于这人当时怎么摆牌最硬的证据。
  事后拿剩下的牌重新理一遍（`arrangeHand` / `arrangeCandidates`）只能算出
  「哪种摆法牌力最强」，那是**引擎的意见**，不是这个人当时摆的样子。
- **逆推的规则**（`web/js/replay.js::inferLayout()`）：
  ① 打出去过的 ⇒ **一手一列**（按出牌先后），列的牌型取**记录里的 `kind`**
  （引擎知道这一手到底是什么；⚠️ 不能拿牌面反推 —— 逢人配能替别的点数，
  ♦7+♥J(配) 是「对子 7」，光看牌面判不出来）；
  ② 一直没打出去的 ⇒ 排在**最后**的几列（按牌型分，游戏自己的惯例）；
  ③ 列里的牌按**出牌时摆的顺序**排（`playCards()`：点数从小到大，
  和桌上摆出来的那一手一样）。
- **只算一次，列不挪位**：每一列记着它是**第几手**打空的（`until`）；
  回放到第 k 手时，那一手之前打空的列就**空掉**，其余的照旧 ⇒
  剩下的牌和出牌历史对得上，也看得出这个人当时是怎么打算的。
  ⚠️ **不能按牌面去减**（`shrinkGroups` 那种）：掼蛋两副牌，同一张牌有两份，
  打出去一份手里那份还在 —— 按牌面减会把没打的那份也算成打掉了。
  ⇒ 用 `handAt(layout, cards, k)`（按手数算，不按牌面）。
- **两个界面共用同一套**（`replay.js`）：复盘弹窗（`history.js`）和桌面回放
  （`table.js`）调的是同一个 `inferLayout` + 同一个 `columnCards`
  ⇒ 同一份记录，两处画出来一样。
- **展示**：
  ① 复盘弹窗：单行（南北）/ 单列（东西）—— `.rv-hand` 不换行，本来就这样；
  ② 桌面回放：**最多两行** —— 行数是**算出来**的（`splitRows()`：把列切成两行，
  按行宽算牌的间距 `--adv`），不是碰运气；
  ③ 桌面回放的**南家**改成和其它三家**一模一样**的摊法（另起一个盒子
  `.replay-hand`）—— 玩牌界面那套（竖着叠的牌列、牌型标签、拖拽选牌、
  换理法）在回放里一个都用不上，**回放的理法是定的** ⇒ 回放时也不给
  「一键理牌 / 换理法」；
  ④ **每一列不写牌型标签**（用户 2026-12-19：标签多余，还占地方）：
  列与列之间靠**空当**分出来（每列最后一张不压下一列，`.card.end`）。
- **座位能有多宽**：CSS 上的 `--mh-w`（南北 300px、东西 190px，窄屏更窄）
  —— 这是**唯一的出处**，JS 按它算行数（`replay.js::rowWidth()`）。
- ⚠️ **回放时四家的手牌都发下去**（`room.py::view()`）—— 连**受限的游客**也给：
  回放是拿来复盘的，把牌藏起来没道理；回放不是「打牌」，桌上的人不参与思考，
  不涉及公平性。
- ⚠️ **出牌历史是异步的**（`tape_info`）⇒ 在它到之前，先按**开局那手**摆
  （老的做法，`startLayout()`），到了再换成逆推出来的理法。
- ⚠️ **换了一段录像**（开局那四手变了）⇒ 缓存作废，重新要一份出牌历史
  （`S.tapeSig`）。

### 出牌区的高度：东、西两家在南北两家的**纵向中间**

- 北家的出牌区在上（`--zone-north`，76px；窄屏 54px），南家的在下
  （`--zone-south`，40px）；
- 东、西两家的出牌区放在两者的**纵向中间**：
  `top: calc(50% + (var(--zone-north) - var(--zone-south)) / 2)`
  ⇒ 四家的牌围成一圈，不像散在四个角上；
- ⚠️ **明牌的时候北家的出牌区往下让**（给北家的手牌腾地方）⇒
  东西两家也跟着让（`.board.revealed { --zone-north: 112px }`，
  窄屏 96px）—— 变量一改，中间位置自己跟着走；
- ⚠️ **横屏（`max-height: 520px`）不动**：横屏时三家在顶上一排，出牌区紧挨着
  自己的头像（位置由 JS 算：`table.js::placeZones()`），挪开就认不出是谁的牌了；
- 复盘窗口（`.rv-zone`）是另一套尺寸，没跟着改（它那边的中间位置本来就在 47%）。

### 防回归

`tests/test_tape_playback.py`（+8 例）：
`test_the_playback_can_be_jumped_to_another_move`（跳过去之后桌上的样子和
一步步放过去的一样：手牌、当前该谁，都对得上）、
`test_jumping_out_of_the_recording_lands_on_its_last_move`、
`test_there_is_no_progress_to_jump_without_a_recording`、
`test_the_moves_of_the_recording_are_given_to_the_viewer`（进度条上每一手的说明）、
`test_the_playback_gives_the_hands_the_round_started_with`（`tape_hands`；
受限的游客拿不到）、
`test_the_space_bar_pauses_the_playback`（空格是暂停/继续，不是「过」；
AI 决策记录的窗口开着的时候回放不动）、
`test_the_line_in_the_middle_opens_the_progress_bar`（那行能点 ⇒ 进度条 ⇒ 跳过去）、
`test_the_cards_a_player_has_left_stand_in_the_columns_of_their_arrangement`
（剩下的牌按牌型分列，牌型之间有间隔，**不写牌型标签**）、
`test_the_cards_of_the_others_fit_in_two_rows`（两行摆得下：按 CSS 里的叠法和
列间距算一遍）、
`test_the_columns_come_from_the_hand_the_round_started_with`
（拆散的一列还在原来的位置）、
`test_the_east_and_west_plays_stand_in_the_middle_between_north_and_south`
（CSS：东、西两家的出牌区在南北两家的纵向中间 —— 算一遍，桌子多高都准）。
⚠️ 那个 DOM 桩的 `window` 记下了事件监听器（按空格键要靠它）。

## 换牌重玩：**重玩之前先分配手牌**（2026-12-19）

「重玩这局」的加强版：**重玩之前**先把这一局的手牌重新分给四个位置，
分完才按分好的牌打一遍。**进贡/还贡按换过的牌重做一遍**。

### 入口：**所有重玩入口**都先开这个面板

| 入口 | 在哪儿 | 面板在哪儿开 |
| --- | --- | --- |
| 顶栏的 🔄「重玩这局」 | 牌桌顶栏 | 牌桌上 |
| 结算弹窗的「重玩这局」 | 一局打完后的弹窗 | 牌桌上 |
| 牌局记录列表的「重玩」 | 首页的牌局记录 | **首页上**（还没开桌） |

⇒ 三个入口走的是**同一套**：`openSwap()` 面板 → 「开始重玩」→ 服务端按分配重打。

⚠️ **手牌没动过 ⇒ 就是原来的「重玩这局」**（还是房主的特权，不用问别人）；
**换了手牌 ⇒ 谁都能发起**，但桌上的**在线真人玩家**要点头（AI 不用点头）。
（换牌是「把别人的牌拿走」，比原样重玩更该问一声。）

### 面板：北 / 南 / 西 / 东 四个入口（`web/js/swap.js`）

- 摆成**牌桌的样子**：北在上、南在下、西在左、东在右（`swap-grid` 是个 3×3 的网格）；
- 每个入口是一个下拉框「用{d}的牌」，**默认各人自己的牌**；
  入口下面摊开那手牌（`miniRow`），分配的人看着牌挑；
- **联动**：南家选了北家的牌 ⇒ **北家自动改用南家的牌**（两家对调，
  `sel.indexOf(v)` 找到原来用着那手牌的位置）⇒ 四个入口永远是一一对应的排列；
- 换的是**整手牌**（不是单张），换的是**发牌时的那四手**
  （进贡动过的那张牌先退回去）。

### 服务端：按换过的手牌重开这一局

- `Room.do_swap_replay(perm, ended)`：`perm[p]` = 位置 p 用**谁**的手牌
  （`perm = [0,1,2,3]` 就是原样）；
- 引擎那边（`src/game.rs`）：
  - `dealt_before_tribute()` —— **把进贡/还贡退回去**，还原成发牌时的那四手
    （还贡先退、再退进贡；`dealt` 是「出牌开始时」的手牌）；
  - `replay_swapped(perm, leader)` —— 摊新手牌、**重做进贡**
    （`do_tribute` 是私有的，在引擎里做才靠谱：谁进贡、贡什么牌、抗不抗贡都跟着手牌变），
    再按进贡的结果定出牌顺序；没有进贡的局（一场的第一局）保留原来的先出牌的人；
- 分数只算一局（`totals/points/score` 回到这一局开始前）；
  AI 重新想（`ai_log` 清空）；`round_start` 重新拍一张（**手牌不一样了**）。

### 记录里的那一局也能换（`prev_order`）

从记录摆回牌桌的那一局（首页的「重玩」）也能换 ⇒ **进贡要能重做一遍**，
而重做进贡要知道**上一局的名次**（谁给谁进贡是按它算的）。

- 记录里没有它，但**进贡记录里有**：收第一张贡牌的就是上一局的头游，
  给贡牌的就是末游 ⇒ `history.prev_order_of(rec)` 把它**还原**出来
  （单贡 ⇒ 二游必在进贡方那一边，否则就是双贡；双贡 ⇒ 两个输家是三游末游）；
- 还原出来的名次写回引擎（`set_view(..., prev_order=...)`），
  于是 `replay_swapped()` 就能按新手牌重做进贡 ✓；
- `history.dealt_hands(rec)` —— 记录里那四手**发牌时**的样子（面板要用），
  换的是它们，不是「出牌开始时」的那四手。

### 防回归

`tests/test_swap_replay.py`（34 例）：引擎（换过的手牌 + 重做的进贡 / 分数只算一次 /
局数级牌不变 / 没有进贡的局保留先出牌的人）、服务端（分配 / 点头 / 拒绝 /
AI 不用点头 / 一个人分配 / 排列必须是排列 / 原样重玩还是房主的特权 / 游客不行 /
记录里的那一局也能换 + 进贡重做）、前端（面板**真的跑一遍**：南家选北家 ⇒ 北家自动用南家；
牌桌**真的画一遍**：顶栏的键先开面板、面板四个入口、别人被问到）。

## ⚠️ 测试执行策略（继承工作区规矩）
只跑**定向子集**（点名具体测试文件），别跑全量套件 —— 工作区的 PreToolUse 钩子
`.claude/hooks/guard-full-tests.sh` 会**直接拦截** `pytest tests/` 这类命令。

```bash
python -m pytest tests/test_engine.py -q        # ✅ 定向子集，放行
ALLOW_FULL_TESTS=1 python -m pytest tests/ -q   # ⚠️ 全量：必须显式加标记（会留在审计记录里）
```

Rust 侧 `cargo test` **不受该钩子约束**，但仍建议按改动范围跑（`cargo test moves` 之类）。

⚠️ **改完前端 JS 别只跑 `node --check`**：它对 `.js` 文件**不查 ESM 语法**
（`import`/`export` 的文件它一律放过），一个多打的括号能蒙混过关。
要查就把文件先转成 `.mjs` 再 `--check`，或者直接跑
`python -m pytest tests/test_tape_playback.py tests/test_web_setup_render.py -q`
（这两个用例会把前端模块拷成 `.mjs` 用 node 真跑一遍）。

## Git 与远程

- **唯一远程 = GitHub**：`origin = git@github.com:hongtuan/guandan-rl.git`。
  ⚠️ **Gitee 上没有对应仓库**（`hongtuan/guandan-rl` / `hongtuan/guandan2026` 都探过，404）
  ⇒ 本仓用的是工作区的 **GitHub-only 单远程版**脚本（模板 `scripts/templates/github/`），
  不推 Gitee、也没有镜像。
- 日常开发分支：**`claudeDev`**（默认分支 `main`）。
- `push_src.sh` / `pull_src.sh` 是**工作区层生成器产出的副本**
  （`/home/cdev/workspace/scripts/sync_git_scripts.sh`），**不要手改副本** ——
  要改行为就改 `scripts/templates/github/*.tmpl` 再跑生成器。
  ```bash
  ./push_src.sh -m "feat: xxx"     # 先 commit 再 push（唯一远程 origin）
  ./pull_src.sh                    # 快进拉取，分叉时拒绝自动 merge
  ```

## 发布到 lh226（测试服务器）

- **公网入口 `https://gd.timdev.cn/`**（nginx 反代到服务器上的 8000 端口；
  外网**不能**直连 `192.144.254.226:8000`）。
- ⚠️ **发完版，老标签页要刷新一下**（2026-12-18 踩到）：网页换桌只是换地址（`#/table/…`），
  **代码不会重新加载**（模块还在浏览器的内存里）⇒ 发完版，**开着的老标签页跑的还是旧代码**，
  会以为「改了没生效」。首页会认出版本变了并提示刷新（`main.js` 里的 `gd_version`）；
  要立刻生效就 **Ctrl+F5** 硬刷新一下。
- 流程：`packaging/build_linux.sh` 打包（脚本自带 selftest + 冒烟）→ `scp` 到
  `~/play/` → 解压成 `~/play/guandan-linux-x86_64-v<版本>/` → **把上一版的
  `playHistory/` 和 `guandan_data/` 用 `cp -a` 搬过来**（牌局记录在版本目录里，
  不搬就丢）→ 旧版 `bin/stop.sh` → 新版 `bin/start.sh`（pid 写在
  `run/guandan.pid`，日志在 `logs/guandan.log`）。
  ⚠️ `guandan_data/` 里现在还有**微信登录的配置和玩家账号**
  （`wechat.json` / `users.json` / `secret.key` / `settings.json` / `tables.json`）⇒
  **`cp -a` 时一样要搬**，不然玩家得重新登录、开的桌也丢了。
  ⚠️ **包里那个 `guandan_data/tables.json` 是打包冒烟留下的**（里面是打包机的
  绝对路径）⇒ **发版时删掉它**，让服务器自己建。
- ⚠️ **搬数据不能只看「旧实例正在跑」**（2026-12-19 修）：
  `deploy.sh` 原来把「搬数据」的条件写成「**旧实例被认出来了**」
  （`remote_running_version`）—— 服务器刚好停着 / 旧 pid 文件没了 ⇒
  **整段不搬** ⇒ 微信配置、玩家账号、本机密钥、权限设置全丢。
  实测：生产服务器上从 **v1.21.0 起**就没这些文件了 ⇒ 公网上的微信登录入口
  直接消失（`/api/me` 里 `wx.configured` 是假的），而 `settings.json` 一起丢 ⇒
  游客限制按默认值开着 ⇒ 公网上的游客不能用明牌/重玩这局，**又没法登录来解锁**。
  ⇒ 现在：数据源 = **跑着的版本，没有就找最新的、带着 `guandan_data/` 的版本**
  （`remote_data_source`，按版本号比大小，不看目录名的字母顺序）；
  微信配置/密钥/玩家账号/权限设置再**单独兜一次底**（`remote_critical_files`：
  从任何一个还带着它们的版本里捞回来），搬完 `chmod 600`。
  防回归：`tests/test_deploy_data.py`（5 例：在假的 ~/play 目录树上真跑那几个函数）。
- **上面这套手工流程已经包成 `./deploy.sh`（仓库根目录），优先用它**：

  ```bash
  ./deploy.sh                  # 全流程：打 tag → 打包 → 上传 → 部署 → 验证
  ./deploy.sh patch            # 版本 +1（1.16.20 → 1.16.21）
  ./deploy.sh minor            # 次版本号 +1（→ 1.17.0）
  ./deploy.sh release 1.17.0   # 指定版本号
  ./deploy.sh build            # 只打包
  ./deploy.sh upload           # 只上传
  ./deploy.sh deploy           # 只部署（用已上传的包）
  ./deploy.sh rollback         # 回滚到上一个版本
  ./deploy.sh status           # 看服务器上跑的是哪个版本
  ./deploy.sh --dry-run <动作>  # 演练，不真做
  ```

  脚本会**打 tag**、打包、上传、解压、搬数据、删那个 tables.json、停旧起新，
  最后**只**验证版本上线。动生产机之前会问一次（`--yes` 可跳过）。

### ⭐ 版本号：真相源是 **git tag**，发版**不改仓库任何文件**

| 环节 | 版本从哪来 |
| --- | --- |
| 算下一版 | `git describe --tags --abbrev=0`（最近的 tag）+1；还没打过 tag 时退回 `pyproject.toml` |
| 记录这一版 | 给当前 commit 打 tag **`vX.Y.Z`**（**一个字都不改仓库文件**） |
| 打包 | `packaging/build_linux.sh --version X.Y.Z` → 这一版的号写进**发布目录里的 `VERSION` 文件**（并打进冻包）⇒ **仓库文件一个字都不动** |
| 服务器报自己的版本 | 程序运行时自己找：`python/guandan/__init__.py` 的 `_version()` —— 环境变量 `GUANDAN_VERSION` → 旁边的 `VERSION` 文件（冻包里那份）→ 装好的发行版的包元数据 → 文件里的默认值 ⇒ `GET /api/info` |
| GitHub Release | CI 从 **tag** 取版本（`.github/workflows/build.yml`），不再 grep `pyproject.toml` |

⇒ **发完版仓库是干净的**，不用再补一次「版本号提交」。
⇒ ⚠️ **打包期间也不改仓库文件**（2026-12-17 改的）：以前是「临时写进 `pyproject.toml`
+ `__init__.py`，打完还原」—— 中途被强杀会留下脏文件。现在**一个文件都不写**
（`tests/test_version.py` 守着）。

⚠️ **仓库里 `pyproject.toml` 的版本号 = 「本地开发版」的默认值**（发布流程不管它；
CI 在**非 tag** 的构建（分支上的 CI）也用它当版本号）。
⇒ 它会落后于已发布的版本，**不用特意去追**。
⚠️ **CI 里 `packaging/set_version.sh` 还会写 `pyproject.toml`** —— 那是必要的：
maturin 从它读版本号（wheel / sdist 的文件名和元数据）。CI 的工作区是一次性的，
写完就是最终状态。**本地打包不需要它**。

⚠️ **发完版要把 tag 推上去**，否则 CI 不会发 GitHub Release：
`./push_src.sh`（项目脚本：推分支 + 推 annotated tag，幂等）。

⚠️ **`--no-build` = 「用当前版本重新部署服务器上已有的包」**（不改版本、不打包、不打 tag）；
想「重新部署刚发的这一版」用 `./deploy.sh deploy` 更直白。
- ⚠️ **发布后只确认「新版本上线」，不要对 lh226 做功能测试或冒烟测试**
  （功能测试由用户做）。收尾只要三件事：`curl /api/info` 看 version 是目标版本、
  进程在听 8000、关键静态文件返回 200。
  **不要**从公网打 `scripts/smoke_room.py` 那种冒烟：那台机器只有 2 核，脚本写死的
  10 秒收包超时在那里必然超时，白等好几分钟，还容易误读成「发布失败」。
  除非用户明确要求对 lh226 做功能测试。
- 包里的 `_core.abi3.so` 必须是**当次从 `src/` 编出来的**
  （`--prebuilt-engine` 用的是仓库里那个旧 `.so`，会漏掉 `src/` 的改动）。

## 目录速查

```
src/               Rust 引擎（cards/moves/game/search/endgame/features/bot/fastnet/py）
python/guandan/    Python 包（train/evaluate/model/npnet/server/web/…）
  server/history.py 牌局记录：存成 JSON、列出来、读回来、摆回牌桌
android/           Kotlin App + android/server（Rust 牌桌服务端）
packaging/         打包脚本（portable.py / export_gdm.py / ci_smoke.py / arena/）
scripts/           安装、训练、画图脚本（install.sh / cloud_train.sh / plot_metrics.py …）
tests/             pytest 用例（Rust 引擎 + numpy 推理 + 服务端）
docs/              架构 / 训练 / 模型 / 规则 / 对战测评 / 安卓说明
```

## 更细的文档在仓库里

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) —— 引擎 / 训练 / 服务端的结构与数据流
- [`docs/TRAINING.md`](docs/TRAINING.md) —— DMC、TD(λ)、搜索、各项实验记录
- [`docs/MODEL.md`](docs/MODEL.md) —— 模型结构、参数量、版本间的成绩对比
- [`docs/RULES.md`](docs/RULES.md) —— 掼蛋规则（含进贡 / 同花顺 / 天王炸等边角）
- [`docs/room_history.md`](docs/room_history.md) —— **方案（暂未实施）**：牌局记录按牌桌彻底隔离
  （每张桌一个目录、记录按「表键/文件名」定位、旧文件清理）
- [`docs/ai_thinking.md`](docs/ai_thinking.md) —— AI 出牌的「决策依据」（期望升级数 / 手牌结构 /
  对手剩牌，**不新增搜索**）+ 逐手点评 —— **已实施**，方案与实施记录都在这份里
- [`README.md`](README.md) —— 安装 / 使用 / 命令行一览（Windows 免安装版、安卓 App）

## 任务总结

> 📌 **任务总结的格式与口径只在一处**：工作区层 [`/home/cdev/workspace/CLAUDE.md`](/home/cdev/workspace/CLAUDE.md)（Claude Code 自动加载 cwd 往上的 `CLAUDE.md`）—— 子项目不复制正文。

