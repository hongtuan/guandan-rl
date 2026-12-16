# 方案：牌局记录按牌桌彻底隔离

> **状态**：设计已定，**暂不实施**（2026-12-16 决定：当前做收益不大，先存方案备查）。
> **已拍板**：下面「§5 已拍板的两点」按推荐方案定了，实施时照此执行。
> **适用范围**：`python/guandan/server/history.py` + `room.py` + `app.py` + 前端 `web/js/`。

---

## 1. 为什么要做

现在「牌局记录」是**服务器上一个扁平的 JSON 文件堆**：所有牌桌的记录都躺在同一个
`playHistory/` 目录里，文件名只有时间戳，列表接口也不带牌桌信息。后果：

- 不同桌的记录在**界面**上混排，看不出哪几行属于同一张桌，只能靠玩家名字猜；
- 同一个文件名**可能在不同桌重复**（两桌同一秒结束一局），而所有接口都只按文件名定位记录
  —— 一旦要按桌隔离，接口不改就一定串；
- 回放 / 复盘不校验记录归属，任何人在任何一张桌上都能取到**别桌**的记录。

实测佐证（仓库现有 9 个记录文件）：

| 文件 | room | source |
|---|---|---|
| `gdh_2026_12_13_20_21_15.json` | `1da83b` | auto |
| `gdh_2026_12_13_20_26_15.json` | `1da83b` | auto |
| `gdh_2026_12_13_20_30_26.json` | `1da83b` | auto |
| `gdh_2026_12_13_20_33_58.json` | `1da83b` | manual |
| `gdh_2026_12_13_20_34_07.json` | `1da83b` | auto |
| `gdh_2026_12_13_20_51_31.json` | `49e1fa` | auto |
| `gdh_2026_12_13_20_51_52.json` | `49e1fa` | manual |
| `gdh_2026_12_13_20_55_02.json` | `49e1fa` | auto |
| `gdh_2026_12_13_20_55_18.json` | `49e1fa` | manual |

**9 个文件分属 2 张桌**（`1da83b` 5 个、`49e1fa` 4 个），同目录平铺、时间交错。

---

## 2. 现状（已核实，非推测）

| 事实 | 位置 |
|---|---|
| 记录目录全局唯一，所有桌共用 | `python/guandan/paths.py:27-38` |
| 文件名只有时间戳，无桌标识 | `python/guandan/server/history.py:35-37` |
| 记录里有 `table.room`（桌号），但目录不隔离 | `python/guandan/server/history.py:96-99` |
| `summary()` 不带 `table` ⇒ 列表看不出是哪张桌 | `python/guandan/server/history.py:217-235` |
| `list_records()` 无过滤、全局 200 条上限 | `python/guandan/server/history.py:238-265` |
| 回放按文件名取记录，不校验归属 | `python/guandan/server/app.py:902-917` |
| 导入的外来文件也写进全局目录 | `python/guandan/server/app.py:889-897` |

---

## 3. 目标 / 非目标

**目标**

1. 每张牌桌的记录**存在自己的目录**里，互不覆盖、互不混淆；
2. 记录本身**带着这张桌的身份**，界面能按桌分组 / 筛选；
3. 所有按名字定位记录的接口，改成**按「表 + 文件」定位**，杜绝串桌；
4. 旧的平铺记录**一次性清掉**（旧文件可丢弃，已确认）。

**非目标（本次明确不做）**

- **不加访问控制（ACL）**。详见 §4.4 —— 这是独立特性，见 §9。
- 不做记录保留策略（每个桌最多留 N 份），现状也没有。
- 不改「重玩 / 回放 / 复盘」的产品交互语义。

---

## 4. 核心设计决策

### 4.1 隔离键：`table key = {room_id}-{开桌时间戳}`

**为什么不直接用 `room.id`**：`room.id = secrets.token_hex(3)` 只有 24 bit
（`python/guandan/server/room.py:84`）。长期累计开桌（几万张）时生日碰撞不可忽略 ——
一旦碰撞，**新桌会直接继承老桌的目录**，恰好破坏隔离的初衷。加上开桌时间戳后 key 实际唯一，
而且**目录名字典序 = 开桌时间序**，列表排序天然正确。

**跨服务重启保持稳定**：`python/guandan/server/tables.py` 已经把 `created` 落盘，
`restore_tables()`（`python/guandan/server/app.py:625`）会还原 ⇒ 同一张桌重启后 key 不变，
牌的记录连续。

key 形如 `1da83b-1765635600`；校验正则 `^[0-9a-zA-Z]{1,32}-\d{10}$`
（顺带挡掉 `/` `..` 目录穿越）。

### 4.2 目录布局

```
playHistory/
  1da83b-1765635600/              ← 一张牌桌
    gdh_2026_12_13_20_21_15.json
    gdh_2026_12_13_20_26_15.json
  49e1fa-1765635900/              ← 另一张牌桌
    gdh_2026_12_13_20_51_31.json
  _imported/                      ← 外来文件（不属于任何桌）
    gdh_2026_12_16_09_00_00.json
```

**不另建 `_table.json` 元信息文件** —— 牌的元信息本来就在每份记录的 `table` 块里，
列表时按目录聚合即可，少一套要同步的文件格式。

### 4.3 记录定位 = `ref = "{table_key}/{file_name}"` ★核心

隔离后**同一个文件名会在不同目录里同时存在**（两张桌同一秒结束一局 ⇒ 都是
`gdh_2026_12_13_20_55_18.json`）。所以：

- 现在的 `{"name": "gdh_xxx.json"}` 语义变了 —— 不再全局唯一，**必须带表键**；
- 所有接口（列表项 / 下载 / 复盘 / 回放 / 点评改写）统一用 ref 字符串；
- ref 解析时**两段都严格校验**（表键正则 + 文件名 `NAME_RE`），任一段非法直接 400。

### 4.4 回放 / 复盘的归属策略 —— **不**加访问控制

必须区分两件事：

- **存储隔离**（本次要的）：不同桌的记录不在一个目录、不会互相覆盖、列表能按桌分组。
- **访问控制**（另一件事）：能不能让 A 桌的人看不见 B 桌的记录。

**决定：这一轮不加 ACL**，理由：

1. 现在首页列表本来就是全服务器共享的（`/api/history` 无鉴权、返回所有人的记录），
   加 ACL 是**行为变更**，不是隔离的延续；
2. 加 ACL 会直接打断两个既有流程：
   - 首页「**重玩**」（`python/guandan/web/js/main.js:278`）会**新开一张桌**再载入旧记录
     —— 新桌 ≠ 原桌，按 ACL 就被拒；
   - 首页「**复盘**」对任意记录都要能读；
3. 产品上没有「记录属于谁」的概念（服务器是局域网 / 公网共享的）。

⇒ 记录文件对服务器上的所有玩家**只读可见，但按桌分组展示**。

### 4.5 导入的记录 → `_imported`（或当前桌）

- `POST /api/history/import` 带 `content`（玩家从本机选的文件）⇒ 记录不属于任何桌
  ⇒ 落 `_imported/`；
- 若请求带了当前桌（前端有 roomId）⇒ **落进那张桌的目录**，并把原始来源记进
  `rec["imported_from"]`；
- 导入一份**已有记录**（带 ref）⇒ 不重复存。

> 现状补充核实：前端 `openImportDialog` 目前**全仓没有任何调用点**（只有定义），
> 这条路径风险很低。

---

## 5. 已拍板的两点

### ① 首页「牌局记录」列表怎么呈现？→ **方案 A**

保持现有的**平铺列表**（一页 5 条、最新在前），另外：

- 每行加**桌标签**（如「桌 `1da83b` · 全场制」），数据来自 `f.table`；
- 列表顶部加一个**牌桌筛选下拉**（`全部牌桌` / 各桌 / `导入的记录`），切换时重新请求
  `/api/history?table=<key>`（服务端过滤，翻页逻辑不变）。

> 备选方案 B（按桌分节 + 每桌「查看全部」下钻）**未采用**：更好看，但翻页逻辑要重做，
> 约 +0.5 天，当前收益不抵成本。

### ② 顺带把「座位上的微信账号」存进记录吗？→ **方案 A（存）**

存 `seats[].user`（微信 uid，游客为 `null`）。好处：

- 能区分两个**同名**的玩家；
- 能看出某个座位是不是登录用户。

`tables.py` 本来就存了同等量级的信息（`"user": s.user`），不存在新增隐私面。

> 注：`table.key` / `table.created` 是隔离**必需**的；`seats[].user` 是顺带的可选项 ——
> 真要拆开做，可以先做前者。

---

## 6. 改动清单

### 6.1 `python/guandan/server/history.py`（核心）

**新增**

| 符号 | 作用 |
|---|---|
| `TABLE_KEY_RE` | 表键校验正则 |
| `IMPORTED_KEY = "_imported"` | 外来记录的伪表键 |
| `table_dir(key)` | 表目录绝对路径（顺带 makedirs） |
| `table_key(room)` | `f"{room.id}-{int(room.created)}"` |
| `split_ref(ref)` | `"key/name"` → `(key, name)`，非法抛 `ValueError` |
| `list_tables()` | 每张桌的元信息 + 记录数 |
| `cleanup_legacy()` | 删掉根目录下的旧平铺记录 |

**改**

| 函数 | 改动 |
|---|---|
| `build_record()` | `table` 块加 `key` / `created` / `created_at`；`seats[]` 加 `user` |
| `write_record()` | 目标目录 = `rec["table"]["key"]` 的目录，缺失则 `_imported`；`unique_name` 改为**按目录**判重；返回 `(ref, path)` |
| `unique_name()` | 增加目录参数，在该目录内判重 |
| `read_record(ref)` / `rewrite_record(ref, rec)` | 入参从裸文件名改成 ref |
| `list_records(limit=200, table=None)` | 遍历表目录；`table` 非空只看那张桌；每项带 `ref` + `table`；按时间倒序 |
| `summary(rec)` | **增加 `table` 字段**（列表要靠它分组 / 显示） |

**记录格式 v1 → v2**

```jsonc
{
  "format": "guandan-round-record",
  "version": 2,
  "table": {
    "key": "1da83b-1765635600",       // 新增：这张桌的目录名
    "room": "1da83b",
    "created": 1765635600,             // 新增：开桌时间
    "created_at": "2026-12-13 20:20:00", // 新增
    "mode": "real", "length": "full", "think": "fast", "scoring": "none", "timeout": 0
  },
  "seats": [
    {"seat": 0, "name": "房主", "kind": "human", "team": 0, "model": null,
     "user": "wxid_xxx"},              // 新增：座位上的微信账号（游客为 null）
    ...
  ],
  "file": "gdh_2026_12_13_20_21_15.json"   // 仍是文件名（表内唯一）
}
```

`version` 提到 2 仅作标记；**读取端不因此拒绝 v1** —— 玩家本机存的旧文件仍能导入
（没有 `table.key` ⇒ 落 `_imported`），不丢东西。

### 6.2 `python/guandan/server/room.py`

| 位置 | 改动 |
|---|---|
| `Room` | 新增 **property** `history_key` ⇒ `f"{self.id}-{int(self.created)}"`。⚠️ **必须是 property，不能在 `__init__` 里算死** —— `restore_tables()` 是在构造**之后**才还原 `r.created` 的，算死会 key 漂移。 |
| `Room.ended_record_file` → `Room.ended_record_ref` | 存 ref 而非裸文件名。涉及 `room.py:151`、`263-264`、`368-369`、`388-408` |
| `save_round_history()` | 落进本桌目录（靠 `rec["table"]["key"]` 自动完成）；返回 ref |
| `comment_round()` | 读 / 改写都用 ref；返回 `(ref, path, updated)` |
| `save_round()` | 返回 `(ref, path)` |

### 6.3 `python/guandan/server/app.py`

| 路由 | 改动 |
|---|---|
| `POST /api/room/save` | 返回 `{file: ref, name: 裸名, table: key, url: "/api/history/<key>/<name>"}` |
| `POST /api/room/comment` | 同上 |
| `GET /api/history` | 支持 `?table=<key>` 过滤、`?limit=`；返回 `{dir, tables:[...], files:[...]}`；每项带 `ref` + `table` |
| `GET /api/history/{table_key}/{file_name}` | **新增**（替换旧的单段 `/api/history/{name}`）；下载文件名仍是裸名 |
| `POST /api/history/import` | 入参 `{ref?, content?, table?}`；存储目标 = `table` 指定的桌，没有则 `_imported`；带 `ref` 时不重复存 |
| `POST /api/room/load` | `_record_of()` 改读 ref |
| 模块导入处（`app.py:977` `restore_tables()` 旁边） | 加一次 `history.cleanup_legacy()` |

`cleanup_legacy()` **只删** `playHistory/` 根目录下匹配 `gdh_*.json` 的文件
（＝老版本的平铺记录），其它文件一律不动，删完打一行日志。幂等。

### 6.4 前端 `python/guandan/web/js/`

- **`history.js`**
  - `historyRow(f)`：每行加桌标签（如「桌 `1da83b` · 全场制」），数据来自 `f.table`；
  - `pagedList()`：顶部加牌桌筛选下拉（`全部牌桌` / 各桌 / `导入的记录`），切换时重新请求
    `/api/history?table=...`；
  - `importRecord({ref})` / `playBack(ref, opts)`：改传 ref；
  - `openImportDialog`：可选带当前桌。
- **`main.js`**：`replayRecord(ref)` → `GET /api/history/{key}/{name}`；`historyPanel` 传递筛选状态。
- **`lang_table.js` / `lang_main.js`**：新增中文串 + 英文（中文是查找键，英文缺失会退回中文，
  不影响功能）。

### 6.5 测试

**改**：`tests/test_history.py`、`tests/test_room_comment.py` —— `rec_dir` fixture 现在要建成
`playHistory/<key>/`；取文件改成按 ref。

**新增 `tests/test_history_isolation.py`**（不依赖 torch）：

1. 两张桌各打一局 ⇒ 落在**不同目录**，互不覆盖；
2. 两张桌**同一秒**结束 ⇒ 文件名可相同，两个文件都在、内容各归各桌；
3. `list_records(table=key)` 只返回那张桌的；
4. `list_records()` 全部返回，每项带 `ref` 和 `table`；
5. `read_record(ref)` / `rewrite_record(ref, rec)` 正确定位；
6. 点评改写的是**本桌那一份**文件，不影响别桌的同名文件；
7. 导入的记录落 `_imported`，不落任何桌；
8. `cleanup_legacy()` 删根目录旧平铺文件，且不碰表目录里的；
9. 模拟服务重启：同 `room_id` + `created` ⇒ key 不变 ⇒ 记录连续。

### 6.6 文档（**部署脚本不用改**）

| 文件 | 改动 |
|---|---|
| `CLAUDE.md` L84-88 | 「牌局记录」一节：改成按桌分目录 |
| `docs/ARCHITECTURE.md` L96-97 | 同上 |
| `README.md` L30 | 用户可见的路径描述 |
| `packaging/linux/README.txt` L22/62/68 | 目录说明 |
| `web/js/lang_table.js` L253/276/277 | 「存放在服务器的 playHistory 目录里」等文案 |

`deploy.sh` 用 `cp -a '$olddir/playHistory/.'` **递归**拷贝 ⇒ 子目录自动带上 ✓；
`packaging/build_linux.sh` / `run.sh` 的 `mkdir -p playHistory` 不受影响 ✓。

---

## 7. 实施顺序（4 步，每步可测）

1. **后端核心**：`history.py` + `room.py` + 新测试 → 这一步就能验证隔离成立；
2. **API 层**：`app.py` 七个路由 + `cleanup_legacy` 调用；
3. **前端**：`history.js` / `main.js` / i18n；
4. **文档 + 打包文案**。

预计触及 **8 个源文件 + 2 个测试文件**，净增约 400 行。

---

## 8. 边界与风险

| 风险 | 处理 |
|---|---|
| 表键目录穿越 | 表键 / 文件名两段都严格正则校验，拒绝 `..` `/` |
| 跨目录同名文件 | ref 二元组解决（核心） |
| `unique_name` 判重范围 | 从「全局」改成「表目录内」；跨目录同名是合法的 |
| 重启后 key 漂移 | `tables.py` 已持久化 `created`；⚠️ key 必须是 property，不能在 `__init__` 算死 |
| `ended_record_ref` 重启后为空 | 与现状一致（点评会新写一份文件） |
| 旧 v1 记录 | 启动时 `cleanup_legacy()` 清根目录平铺文件；玩家本机存的 v1 仍可导入 |
| 记录无限增长 | 与现状一致，本轮不做保留策略 |
| `list_records` 读文件多 | 只读「每张桌最新的若干份」凑够 limit；每桌记录数用 `os.listdir` 长度拿，不额外读文件 |
| 公开服务器上互看记录 | 本轮**不加 ACL**（见 §4.4），需要则单独立项 |

---

## 9. 以后要做 ACL 的话（不在本次范围）

若将来要「A 桌的人看不见 B 桌的记录」，需要额外引入「这张桌的常驻玩家名单」：

- 现成的身份线索：`Seat.user`（微信 uid，登录玩家）/ `Room.owner_user` / `Room.owner`（设备 id）；
- 局域网地址是自动放行的（`ident["public"]` 为假），这个判定逻辑已在
  `python/guandan/server/room.py` 的游客限制里用过，可以复用；
- 注意别把「重玩」（会新开桌）和「复盘」（只读）一起误伤。

---

## 10. 实施时的检查清单

- [ ] `Room.history_key` 是 **property**，不是 `__init__` 里算死的值
- [ ] `split_ref()` 两段都校验，非法 ref 一律 400（不是 404 / 500）
- [ ] `unique_name()` 在**表目录内**判重，不是全局
- [ ] `list_records(table=...)` 的 `limit` 作用在**过滤之后**的集合上
- [ ] 点评改写（`comment_round`）改的是**本桌那一份**文件
- [ ] `cleanup_legacy()` 只删根目录的 `gdh_*.json`，不碰任何表目录
- [ ] `deploy.sh` 的 `cp -a` 仍能递归带过去子目录（发布后确认 `playHistory/` 下有桌目录）
- [ ] `tests/test_history_isolation.py` 全部通过（不依赖 torch）
