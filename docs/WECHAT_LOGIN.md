# 微信登录（牌桌和玩家身份绑定）

玩家用微信登录：服务器拿他的微信身份（openid + 昵称），记住他开的牌桌；
下次再登录（换手机、清了浏览器缓存都行）直接回到原来那张桌的原来那个座位。

## 怎么用

1. 申请一个**微信接口测试号**（免费、免认证、免审核）：
   <https://mp.weixin.qq.com/debug/cgi-bin/sandbox?t=sandbox/login>
   —— 个人微信扫码登录，页面上直接给出 **appid** 和 **appsecret**。
2. 在测试号后台把「**网页授权回调页面域名**」填成部署的域名（例如 `gd.timdev.cn`，
   只填域名，**全小写**，不带 `https://`、不带路径、不带端口、不带结尾斜杠）。
   测试号这一栏在沙箱页面的「**网页账号权限**」区域（不是「接口权限」里），
   点「修改」填。测试号**不校验备案**、**不用关注**就能拿到用户信息。
   ⚠️ 如果它要**校验文件**：把后台给的 `MP_verify_xxxx.txt` 放进
   `guandan_data/`，服务器会在根路径提供它（`https://gd.timdev.cn/MP_verify_xxxx.txt`）。
3. 把 appid / appsecret 写进服务器上的 `guandan_data/wechat.json`：

   ```json
   {"appid": "wx...", "secret": "...",
    "redirect_uri": "https://gd.timdev.cn/api/wechat/callback",
    "token": "（消息接口的 Token，可空）"}
   ```

   `redirect_uri` **必须写死**（代码不按请求里的 Host 头拼回调地址 —— 那可以被
   指向任意地方）。环境变量 `GUANDAN_WX_APPID` / `GUANDAN_WX_SECRET` /
   `GUANDAN_WX_TOKEN` 优先于这个文件。

服务器读到配置之前，界面上**看不到微信登录入口**，玩法一点不变（游客照玩）。

### 备用登录：发消息（不需要「网页授权域名」）

网页授权要求在后台配「**网页授权域名**」；那一步没配好、或者玩家不想点授权弹窗时，
还有一条路：**给测试号发一个 6 位码**。

```
网页 → POST /api/wxlogin/code  →  6 位码
玩家 → 在微信里给测试号（微信号 gh_2601949a3c5b）发一条消息，内容就是这串码
微信 → 把消息推给 POST /api/wechat/hook（消息接口，只要 Token，不要域名）
服务器 → 对上号，把这个微信身份放进来（网页轮询 GET /api/wxlogin/check/<码>）
```

这条路用的就是「接口配置信息」那一栏（URL + Token），**完全绕开「网页授权域名」**。
码 15 分钟有效、只能用一次。

### 一个限制：微信登录只在公网 https 域名下能用

微信只认**授权回调域名**里的地址 —— 回调地址固定是 `https://gd.timdev.cn/...`，
所以：

| 从哪打开 | 微信登录 |
| --- | --- |
| `https://gd.timdev.cn/`（公网入口） | ✅ 正常，昵称和牌桌都记住 |
| `http://192.168.x.x:8000/`（局域网 IP） | ❌ 登录回调回不到这个地址 ⇒ 只能游客玩 |

这是微信的规矩（回调域名之外的地址一律不放行），不是代码的问题。
局域网联机照旧能玩，只是不会记住身份。

### 消息接口（可选，第二条认人途径）

测试号后台的「**接口配置信息**」（URL + Token）是**服务器消息回调**，和网页授权
是两套完全不同的机制。它给的是**第二条认人途径**：玩家给公众号发一条消息，
微信就把他的 openid 推过来，服务器直接建号 —— **不依赖授权弹窗**，所以拒绝了
弹窗的人，关注一下、发条消息照样能被认出来。

在测试号后台填：

| 栏 | 填什么 |
| --- | --- |
| URL | `https://gd.timdev.cn/api/wechat/hook` |
| Token | `wechat.json` 里 `token` 字段的那个字符串（3-32 位字母数字，两边一致） |

⚠️ **微信提交这一栏时会先 GET 一次你的 URL 验证通不通** ⇒ 必须等新版本部署上
去、`/api/wechat/hook` 能访问了再填。签名对不上返回 403，微信会报「Token 校验失败」。

不填这一栏也不影响网页授权 —— 它只是多一条认人的路。

## 它是怎么工作的

```
浏览器                     服务器                        微信
  │  点「微信登录」           │                            │
  │  GET /api/wechat/auth_url │                            │
  │ ────────────────────────> │  签一个 state（防伪造/重放）  │
  │ <──────────────────────── │  {url: 授权页地址}           │
  │  location.href = url       │                            │
  │ ────────────────────────────────────────────────────────> │
  │                            │  <── code + state ──────── │
  │  GET /api/wechat/callback  │                            │
  │ ────────────────────────> │  code 换 token             │
  │                            │  取 userinfo（昵称/头像）  │
  │                            │  建账号 → 发 Cookie        │
  │  <── 302 回 /#/ + Cookie ──│                            │
```

### 服务器这边

| 文件 | 干什么 |
| --- | --- |
| `server/accounts.py` | 账号、会话、牌桌绑定、座位 token 的计算（不碰微信，可单独测） |
| `server/wechat.py` | 微信这一半：授权链接、state、换用户信息、错误码 |
| `server/tables.py` | 牌桌登记表（`tables.json`） |
| `server/room.py` | `Seat.user`（座位归谁）、`Room.owner_user`（桌主是谁） |
| `server/app.py` | `/api/wechat/*` 路由、`/api/me` 的 `wx` 和 `tables` 字段 |

数据都放在 `GUANDAN_HOME`（部署目录里的 `guandan_data/`）：

| 文件 | 内容 |
| --- | --- |
| `wechat.json` | appid / appsecret / 回调地址（**不进 git**） |
| `users.json` | 账号、会话、牌桌绑定 |
| `secret.key` | 本机密钥：座位 token 和 state 靠它签名 |
| `tables.json` | 牌桌登记表 |

### 几个关键设计

**座位 token 是算出来的，不是随机串。**
登录玩家的座位 token = `HMAC(secret_key, "seat|uid|牌桌号|座位号")`。
随机串只存在浏览器里，换个浏览器或者服务重启就没了；算出来的只要有 uid、
牌桌号、座位号就能重算 ⇒ 玩家再登录一次还能回到原座位。

**名字由服务器说了算。**
登录玩家加入时，服务端用账号里的昵称，**忽略浏览器传来的名字** ⇒ 别人看到的
名字不能乱填。

**昵称有两级来源。**
微信 2021 年 9 月起关闭了新用户自设昵称，新注册号拿到的就是「微信用户」三个字。
所以：玩家自己设过的昵称优先，没有才用微信昵称，再没有就首次登录时让玩家填一次
（`POST /api/nickname` 改）。这样"用微信昵称当玩家名"这个诉求不受微信那边的限制。

**授权必须由玩家点一下才开始。**
微信 2022 年 7 月起把「不是玩家主动发起的」`snsapi_userinfo` 降级成**网页快照页
模式**，拿到的昵称头像不是真人（返回值里 `is_snapshotuser: 1`）。所以：
点按钮 → 前端弹一句告知 → 玩家点了才 `location.href` 跳授权页（**不走服务端 302
转发**）；服务端认出 `is_snapshotuser` 就报错，不把假昵称写进账号。

**会话用 HttpOnly Cookie**（`gd_wx`），不是 localStorage ⇒ XSS 拿不走；
同源请求和 WebSocket 都会自动带上。

## 服务重启之后

牌桌和座位**还在**，牌局从头开始。
登记�� `tables.json` 里存的是「有哪些桌、每桌谁坐着、桌主是谁、打了多少分」，
重启时按这些把牌桌重新搭起来。

牌局本身（手里还剩几张牌、轮到谁）**不保存** —— 规则引擎的 `Game` 对象没有整局
序列化的接口（`set_view` 只能把一副牌摆回起点，会把已出的牌清掉），硬存要改
Rust 引擎。要连牌局一起恢复，得给引擎加 `snapshot`/`restore`。

## 以后有企业资质了怎么办

换配置就行，代码不用动：

| 现在 | 以后 |
| --- | --- |
| 测试号（`oauth2/authorize` + `snsapi_userinfo`） | 认证服务号：同一个端点，换 appid/secret |
| — | 开放平台「网站应用」扫码登录：在 `wechat.py` 的 `auth_url` 里换 `qrconnect` 端点 |

⚠️ 测试号和正式服务号的 **openid 不一样**（同一个微信用户）。账号表里存了
`unionid`，两边绑定同一个开放平台账号后 `unionid` 相同 ⇒ `accounts.upsert()`
会按 unionid 找到老账号，不会变成两个人。

## 测试

```bash
python -m pytest tests/test_accounts.py tests/test_wechat.py tests/test_login_binding.py -q
```

不联网、不需要 torch：微信那一半把 `_get` 换成了假的。
