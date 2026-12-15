# M7 拓展功能（VIP 彩色样式）模块技术说明书

## 1. 模块基本信息

| 项 | 内容 |
|---|---|
| 模块编号 / 名称 | M7 · 自定义拓展功能：VIP 彩色字体与消息样式 |
| 对应清单信息点 | M7-01 需求与设计依据、M7-02 实现机制、M7-03 效果验证 |
| 实现文件 | `server/styles.py`（样式白名单与归一化）、`member_b/database.py`（`is_vip` / `style` 列与迁移）、`member_b/message_service.py`（权限与报文）、`member_b/user_service.py`（VIP 名单）、`server/main.py`（登录下发 `vip`）、`client/app.py`（样式栏与渲染）、`client/outbox.py`（离线携带样式）、`client/wire.py`（历史解析） |
| 工具 | `tools/grant_vip.py`（开通/取消/查看）、`tools/reset_password.py`（无关样式，配套运维） |
| 测试 | `tests/test_vip_style.py`（20 项）、`tools/e2e_vip_check.py`（协议 9 项） |
| 依赖模块 | M1 分帧与连接、M2 路由与权限、M4 SQLite 持久化、M3 Tkinter GUI |
| 文档 | 本文件（技术说明书）、`docs/m7-vip-style.md`（设计与问题记录）、`docs/protocol.md` 5.8（报文规范） |

---

## 2. 模块整体设计

### 2.1 设计目标与需求

**要解决的问题**：聊天室中所有消息外观一致，长会话里的"关键结论、作业要求、会议时间"很难被快速识别；群主/助教需要一个不破坏阅读的强调手段。

**目标用户与场景**

| 用户 | 场景 |
|---|---|
| 群主 / 助教 | 用金色加粗发布作业要求，一眼可辨 |
| 演示者 | 用渐变标注答辩结论，投影上更醒目 |
| 普通成员 | 保持黑白正文，界面无样式栏，不被干扰 |

**功能范围**

1. 9 色调色板 + 4 种可叠加效果（加粗、斜体、发光底、渐变）；
2. 只有服务端标记的 VIP 可使用，普通用户界面不显示样式栏；
3. 样式随消息持久化，历史回放、离线私聊补投保持一致；
4. 颜色选中显示 ✓ 与描边，效果可多选组合。

**非目标（明确不做）**：付费/计费、管理员 Web 后台、任意 CSS 颜色、字号变更（防止刷屏与布局破坏）。

### 2.2 模块内部架构

```text
┌──────────────────────── 客户端 client/ ────────────────────────┐
│  app.py                                                         │
│   ├─ VIP 样式栏（色块 + 多选效果 + 清除 + 当前组合文案）          │
│   ├─ current_style()  → {"color": ..., "effects": [...]}        │
│   └─ render_messages / insert_styled / _vip_tag（Tk 文本标签）   │
│  outbox.py：待发消息携带 style（老库自动补列）                    │
│  wire.py  ：历史记录把 style JSON 解析成对象                     │
└────────────────────────────┬────────────────────────────────────┘
                             │ payload.style（JSON）
┌────────────────────────────▼────────────────────────────────────┐
│ 服务端                                                    │
│  message_service._resolve_style()                               │
│    ├─ 读库判定 VIP（is_vip），不看客户端声明                    │
│    └─ styles.normalize_style() 白名单 + 归一化                  │
│  database._insert_message(style=json) → messages.style          │
│  广播/私聊/离线补投/历史查询统一回传 style 对象                  │
└─────────────────────────────────────────────────────────────────┘
```

### 2.3 关键对象与数据结构

**（1）数据库改动（启动时自动迁移）**

```sql
ALTER TABLE users    ADD COLUMN is_vip INTEGER NOT NULL DEFAULT 0;
ALTER TABLE messages ADD COLUMN style  TEXT;   -- JSON 字符串，NULL 表示普通消息
```

迁移方式：`PRAGMA table_info(...)` 判断列是否存在，缺失才 `ALTER TABLE`，老库可直接升级。

**（2）样式对象（协议与库内一致）**

```json
{"color": "#7C3AED", "effects": ["bold", "gradient"]}
```

| 字段 | 取值 |
|---|---|
| `color` | 10 色调色板名称或严格 `#RRGGBB`，落库统一为大写十六进制 |
| `effects` | `bold` / `italic` / `glow` / `gradient` 的子集，**顺序固定**，空数组表示纯彩色 |

**（3）客户端文本标签命名**

```text
vip_<效果组合>_<颜色>        例：vip_bold+glow_A16207、vip_italic_7C3AED
vip_badge                    消息头部的金色 VIP 标记
```

同一 `(效果组合, 颜色)` 复用同一个 Tk 标签，避免重复 `tag_configure`。

### 2.4 主要执行流程

**（1）VIP 开通**：`grant_vip.py` → `Database.set_vip()` → `users.is_vip = 1`；或启动服务器时设 `CHATROOM_VIP_NAMES`，登录时由 `UserService._vip_for_login()` 写库。

**（2）发送**：客户端组装 `payload.style` → 服务端 `_resolve_style()` 鉴权与归一化 → 落库 → 广播/投递 → 记录 `style`。

**（3）渲染**：`render_messages()` 读取 `msg["style"]` → `insert_styled()` 选择标签 → 渐变按字符插值着色 → 头部插入 `VIP` 徽章。

**（4）离线**：私聊进 `private_inbox`，上线 `replay_private()` 补投时同样带 `style`。

### 2.5 使用的技术原理

| 原理 | 用法 |
|---|---|
| 白名单校验 | 颜色只接受调色板或 `#RRGGBB` 正则；效果必须命中枚举；未知字段直接拒绝，杜绝 CSS/HTML 注入 |
| 结构化枚举替代自由文本 | 客户端无法传入任意样式字符串，渲染层只处理已知取值 |
| SQLite 轻量迁移 | `PRAGMA table_info` + `ALTER TABLE ADD COLUMN`，保持向后兼容，无需重建库 |
| 事务与幂等 | 样式随消息在同一事务写入；`(sender_id, client_request_id)` 唯一索引保证重发不重复 |
| Tk 文本标签（tag） | 颜色/字体/底色的最小渲染单位；标签可叠加，顺序靠后者覆盖同选项 |
| 字体元组组合 | `("Microsoft YaHei UI", 10, "bold italic")` 一次表达粗斜体 |
| 颜色插值与量化 | 渐变在首尾色间线性插值，量化到 16 级，标签数 ≤ 17，避免逐字标签爆炸 |
| 单调/离线队列 | 样式与正文一起进入 outbox，重连补发后仍按服务端规则校验 |

### 2.6 业务时序图

```text
客户端A(VIP)        服务端                          客户端B(普通)
   │  chat.send{style}  │                                │
   ├───────────────────►│ _resolve_style()               │
   │                    │  ├ 查 users.is_vip = 1         │
   │                    │  └ normalize_style() → 归一化   │
   │                    │ insert_group_message(style)    │
   │                    ├── chat.broadcast{style} ──────►│
   │◄───────────────────┤                                │ render: 彩色 + VIP 徽章
   │ render: 同上        │                                │
   │                    │                                │
   │ (B 无样式栏，若伪造 style)                          │
   │                    │◄── chat.send{style} ───────────┤
   │                    ├── system.error VIP_REQUIRED ──►│ 不落库
```

---

## 3. 详细功能说明

### 信息点：M7-01 拓展功能需求与设计依据

1. **信息内容**：
   - 拓展功能定位为"**表达增强**"而非"新通信能力"：不新增消息类型，只在既有 `chat.send` / `chat.private` 的 `payload` 中增加可选 `style` 字段，因此不影响 M1 分帧、M2 路由与 M4 表结构主干。
   - VIP 身份是**服务端属性**（`users.is_vip`），不是客户端字段；客户端只在登录响应里拿到 `user.vip` 用于决定是否展示样式栏。
   - 与基本聊天功能的区别：基本功能人人可用、外观统一；本拓展引入"可选外观 + 权限门槛 + 持久化回放"。

2. **具体要求**：
   - **操作流程**（用户视角）：

     ```text
     管理员：python tools/grant_vip.py alice
        │
     用户：启动客户端 → 登录 → 响应 user.vip=true
        │
        ├─ 输入框上方出现「VIP 样式」栏
        ├─ 点色块（选中显示 ✓ 与描边，再点取消）
        ├─ 勾选效果：加粗 / 斜体 / 发光底 / 渐变（可多选叠加）
        ├─ 输入正文 → Enter 发送
        │
     服务端：鉴权 → 归一化 → 落库 → 广播
        │
     其他客户端：彩色文字 + 金色 VIP 徽章；刷新/重登后历史仍是彩色
     ```

   - **界面标注**（截图待补，位置：`docs/evidence/m7-vip-style.png`）：

     | 区域 | 控件 | 对应处理 |
     |---|---|---|
     | 输入框上方 | 9 个色块 | `pick_color()` → `_refresh_swatches()` |
     | 同上 | 加粗/斜体/发光底/渐变 四个开关 | `style_effect_vars` → `current_style()` |
     | 同上 | 清除 | `clear_style()` |
     | 同上右侧 | 当前组合文案 | `style_label`（如 `加粗+发光底 · #A16207`） |
     | 消息头部 | 金色 `VIP` | `vip_badge` 标签 |
     | 消息正文 | 彩色/粗体/底色/渐变 | `insert_styled()` |

   - **依赖模块与接口**：

     | 依赖 | 用途 |
     |---|---|
     | M1 `protocol/framing` | 样式随 JSON 传输，无需改帧 |
     | M2 `MessageService.handle_message` | 插入 `_resolve_style` 权限点 |
     | M4 `Database` | `is_vip` 列、`messages.style` 列与迁移 |
     | M3 `ChatApp` | 样式栏与渲染 |
     | M5/M6 `AgentService` | 无直接依赖；Agent 消息不带样式，避免混淆 |

   - **权限边界**：

     | 主体 | 能做什么 | 不能做什么 |
     |---|---|---|
     | 普通用户 | 收发普通消息 | 带 `style`（拒绝且不落库）、看到样式栏 |
     | VIP | 带任意合法样式收发 | 伪造他人身份、改字号布局、使用非白名单值 |
     | 服务端 | 判定 VIP、归一化、落库、回放 | 信任客户端声明 |

3. **设计时遇到的问题与解决方案**：

   - **需求范围容易失控**：最初想支持"任意颜色 + 任意字号"，会破坏排版并带来注入风险。最终收敛为"10 色 + 4 种可叠加效果 + 固定字号"，把可表达空间限定在可审计范围内。
   - **VIP 判定放在客户端还是服务端**：若只靠客户端隐藏样式栏，改客户端即可绕过，答辩演示也缺乏说服力。改为服务端每次发送都重新读库判定，客户端 UI 仅作提示。
   - **不清楚"样式算不算新消息类型"**：若新增 `chat.styled` 类型，会让 M1/M2/M5 的路由和历史查询分支翻倍。选择在 `payload` 内扩展，协议版本仍为 1，旧客户端收到未知字段会忽略。
   - **截图获取不稳定**：自动化抓屏受桌面焦点影响，抓到过其他窗口，因此删除了错误图片，改为在文档中写明手工截图步骤，避免留下错误证据。

### 信息点：M7-02 拓展功能实现机制

1. **信息内容**：
   - 数据流：`payload.style` → `_resolve_style()`（权限 + 归一化）→ `messages.style`（JSON）→ 广播/私聊/补投/历史 → 客户端解析为对象 → Tk 标签渲染。
   - 算法：颜色白名单匹配 → 效果集合归一化并固定顺序 → 渐变逐字符插值（量化 16 级）→ 标签复用。
   - 协议改动：新增可选字段 `payload.style`；历史与私聊响应同样携带；新增错误码 `VIP_REQUIRED`。

2. **具体要求**：

   - **服务端归一化（`server/styles.py`）**：

     ```python
     PALETTE = {"rose": "#E11D48", ..., "gold": "#A16207"}       # 10 色
     EFFECT_FLAGS = ("bold", "italic", "glow", "gradient")       # 可多选，顺序固定

     def normalize_style(raw):
         # 1) 必须是对象，且只能含 color/effects（兼容旧 effect）
         # 2) color 命中调色板名或严格 #RRGGBB
         # 3) effects 为枚举子集，去重并按 EFFECT_FLAGS 排序
         # 4) 返回 {"color": "#RRGGBB", "effects": [...]}
     ```

   - **权限检查（`member_b/message_service.py`）**：

     ```python
     def _resolve_style(self, session, payload):
         raw = payload.get("style")
         if raw is None:
             return None, None
         if not is_vip(self.db.get_user_by_id(session.user_id)):
             raise VipRequired("彩色字体与消息样式是 VIP 专属功能")
         style = normalize_style(raw)
         return style, json.dumps(style, ensure_ascii=False, sort_keys=True)
     ```

   - **落库（`member_b/database.py`）**：`_insert_message(..., style=None)` 把 JSON 写入 `messages.style`；重发去重比较也会包含 `style`。

   - **报文实例**：

     ```json
     // 请求
     {"version":1,"type":"chat.send","request_id":"req-201",
      "target":{"type":"group","id":"public"},
      "payload":{"content":"数据库索引优化方案已通过","style":{"color":"violet","effects":["bold","glow"]}}}

     // 广播（归一化后）
     {"version":1,"type":"chat.broadcast","request_id":"req-201","timestamp":"…",
      "sender":{"user_id":"u_…","username":"vipdemo"},
      "target":{"type":"group","id":"public"},
      "payload":{"content":"数据库索引优化方案已通过","message_id":"msg_…","created_at":"…",
                 "style":{"color":"#7C3AED","effects":["bold","glow"]}}}
     ```

   - **客户端渲染**：

     ```python
     def _vip_tag(self, style):
         color = style["color"]; effects = tuple(style_effects(style))
         tag = "vip_" + ("+".join(effects) or "plain") + "_" + color.lstrip("#")
         options = {"foreground": color}
         if "bold" in effects and "italic" in effects: options["font"] = (..., "bold italic")
         elif "bold" in effects:  options["font"] = (..., "bold")
         elif "italic" in effects: options["font"] = (..., "italic")
         if "glow" in effects: options["background"] = _tint(color)
         self.transcript.tag_configure(tag, **options)
         return tag
     ```

   - **渐变**：`insert_styled()` 在 `color → GRADIENT_PARTNER[color]` 间按字符插值，量化到 16 级；超过 400 字自动退化为单色。

   - **离线**：`client/outbox.py` 增加 `style` 列（`PRAGMA table_info` 检测后 `ALTER`），补发时随正文一起发送。

3. **设计时遇到的问题与解决方案**：

   - **样式字段成为注入面**：自由颜色名可携带 `red;background:url(...)`。改为白名单 + 正则，未知键直接报错；单测 `test_css_injection_rejected`、`test_unknown_field_rejected`。
   - **非 VIP 静默降级还是明确拒绝**：第一版丢弃样式但客户端仍显示彩色预览，用户以为生效。改为返回 `VIP_REQUIRED` 且不落库，界面在发送前就不给入口。
   - **历史与实时格式不一致**：`chat.history` 曾直接回传库里的 JSON 字符串，而广播是对象，客户端要写两套解析。服务端出口统一转对象（`_style_of`），客户端仍保留兼容分支。
   - **渐变导致标签爆炸**：不量化时 400 字会生成 400 个标签，滚动掉帧。改为 16 级量化 + 400 字上限 + `(效果, 颜色)` 复用。
   - **单值升级为多选的兼容**：旧消息只有 `effect` 单值。服务端同时接受 `effects` 与 `effect`，输出统一为 `effects`；客户端 `style_effects()` 兼容两种结构，历史消息不会整体变色。
   - **outbox 老库无 `style` 列**：升级后补发报 `no such column`。用 `PRAGMA table_info` 检测后补列，旧记录 `style` 为空即普通消息。

### 信息点：M7-03 拓展功能效果验证

1. **信息内容**：
   - 正常路径：VIP 发送单效果/多效果消息，自己与对端都能看到正确样式；历史、私聊补投一致。
   - 异常路径：非 VIP 带样式被拒；非法颜色/未知字段被拒；非 VIP 普通消息不受影响。
   - 性能与限制：渐变标签数量、样式对布局的影响、未实现项。

2. **具体要求**：

   - **正常测试**（`tools/e2e_vip_check.py`，真实 TCP + 真实 SQLite，9/9）：

     ```text
     [PASS] VIP 标记由服务端下发            {"vip": true, "plain": false}
     [PASS] 对端收到归一化样式              {"color": "#7C3AED", "effects": ["bold", "gradient"]}
     [PASS] 普通消息不受影响                普通消息照常
     [PASS] 历史回放携带样式（对象）        {"color": "#7C3AED", "effects": ["bold", "gradient"]}
     [PASS] 离线私聊入队                    {"delivery": "queued", "style": {...}}
     [PASS] 上线后补投并保留样式            {"color": "#A16207", "effects": ["italic", "glow"]}
     [PASS] 数据库 style 列已落库           {"color": "#7C3AED", "effects": ["bold", "gradient"]}
     ```

   - **异常测试**：

     ```text
     [PASS] 非 VIP 带样式被拒绝   {"code": "VIP_REQUIRED", "message": "彩色字体与消息样式是 VIP 专属功能"}
     [PASS] 非法颜色被拒绝        {"code": "INVALID_MESSAGE", "message": "style.color 必须是调色板名称或 #RRGGBB"}
     ```

   - **单元测试**（`tests/test_vip_style.py`，20 项通过）：

     ```text
     python -m unittest tests.test_vip_style -v
     Ran 20 tests in 0.226s
     OK
     ```

     覆盖：调色板/十六进制归一化、多效果顺序与去重、旧 `effect` 兼容、`effects` 字符串容错、
     未知字段、CSS 注入、非法效果、非字典、`style_brief` 兼容、VIP 群聊落库与广播、
     非 VIP 拒绝且不落库、普通消息不受影响、非法颜色、私聊投递与离线补投、历史回放、环境变量开通/取消。

   - **界面测试**（真实服务端 + Tk 客户端，8 项）：

     ```text
     [PASS] 选中色块显示 ✓ 与描边        gold='✓' bd=2 purple=''
     [PASS] 再次点击取消选中             color='' text=''
     [PASS] 多选生效（加粗+发光底）      {'color': '#A16207', 'effects': ['bold', 'glow']}
     [PASS] 标签文案同步                 加粗+发光底 · #A16207
     [PASS] 发送后带组合标签             ['vip_bold+glow_A16207']
     [PASS] 服务端回显保持组合           [{'color': '#A16207', 'effects': ['bold', 'glow']}]
     [PASS] 斜体+渐变（按字符着色）      ['vip_italic_7C3AED', 'vip_italic_8E36D7', ...]
     [PASS] 清除后无样式                 无样式
     ```

   - **性能数据**：

     | 指标 | 实测/设计值 | 说明 |
     |---|---|---|
     | 渐变标签数 | ≤ 17 | 颜色量化 16 级 + 单色标签 |
     | 渐变生效上限 | 400 字 | 超出退化为单色，防主线程阻塞 |
     | 单条消息样式字段 | < 60 字节 | 两个短字段的 JSON |
     | 样式查询开销 | 0 额外查询 | 随 `messages` 行一起返回 |
     | 迁移耗时 | < 20 ms | 仅两次 `ALTER TABLE`（首次启动） |

   - **限制（如实记录）**：不支持任意颜色（白名单 + 十六进制）、不支持字号/字体族、不支持按用户自动配色、无 VIP 申请/付费入口；渐变第二色固定由第一色映射而来，不能自定义。

3. **设计时遇到的问题与解决方案**：

   - **截图与代码版本不一致**：曾用自动抓屏得到错误窗口内容，导致文档配图与实际界面不符。处理：删除错误图片，改为文档内写明手工截图步骤与预期现象，保证"图-码一致"。
   - **测试只覆盖服务端**：初版只有单元测试，无法证明客户端真的着色。补充了进程内起服务端 + Tk 客户端的界面测试，断言文本标签名（`vip_bold+glow_A16207`）与样式回显。
   - **自动化 UI 测试端口冲突**：绑 8888 时遇到系统端口占用（WSAEACCES）。改为进程内 `asyncio.start_server(..., 0)` 随机端口，测试更稳定。
   - **未覆盖的异常**：多端同时改同一条消息的样式（当前没有"修改消息"能力）、VIP 被取消后历史彩色消息的处理（保留原样，符合"历史不可变"预期）。

---

## 4. 跨模块接口说明

| 调用方 | 被调方 | 接口 | 输入 | 输出 |
|---|---|---|---|---|
| 客户端 | 服务端 | `chat.send` / `chat.private` | `payload.style?` | 广播/私聊带归一化 `style` |
| 客户端 | 服务端 | `chat.history` | `target`、`limit` | `messages[].style`（对象） |
| 服务端 | M4 | `Database.insert_group_message(style=…)` | JSON 字符串 | 消息行 |
| 服务端 | M4 | `Database.get_user_by_id()` | user_id | 含 `is_vip` |
| 服务端 | 样式模块 | `normalize_style()` | 客户端原始 style | 归一化对象 / `ValueError` |
| 客户端 | 样式模块（纯函数） | `style_effects()` | 库内或协议 style | 效果数组（兼容旧结构） |
| 运维脚本 | M4 | `Database.set_vip()` | user_id、布尔 | 是否命中 |
| Agent（M5/M6） | — | 不使用 style | — | Agent 消息保持统一外观，避免与用户样式混淆 |

**错误码约定**：`VIP_REQUIRED`（非 VIP 带样式）、`INVALID_MESSAGE`（颜色/效果/未知字段不合法）。

---

## 5. 关键代码说明

| 文件 | 函数 / 类 | 作用 |
|---|---|---|
| `server/styles.py` | `normalize_style()` | 白名单校验 + 归一化（多效果、顺序固定） |
| | `resolve_color()` | 调色板名 / `#RRGGBB` 解析 |
| | `partner_color()` | 渐变第二色 |
| | `style_brief()` | 日志摘要，兼容新旧结构 |
| `member_b/message_service.py` | `_resolve_style()` | VIP 权限 + 落库 JSON |
| | `_style_of()` | 库内 JSON → 对象（历史出口统一） |
| | `_private_packet()` | 私聊/补投报文携带样式 |
| `member_b/database.py` | `set_vip()` | 开通/取消 |
| | `_insert_message(style=…)` | 样式落库与去重比较 |
| `member_b/user_service.py` | `_vip_for_login()` | `CHATROOM_VIP_NAMES` 自动开通 |
| `client/app.py` | `pick_color()` / `_refresh_swatches()` | 色块选中态（✓、描边、再点取消） |
| | `selected_effects()` / `current_style()` | 多选效果 → 协议结构 |
| | `_vip_tag()` / `insert_styled()` | 组合标签、渐变逐字着色 |
| `client/outbox.py` | `add(style=…)` / `style_of()` | 离线补发携带样式 |
| `client/wire.py` | `style_of()` | 历史记录样式解析 |
| `tools/grant_vip.py` | 命令行 | 开通/取消/查看 |

**关键片段（权限点）**：

```python
# member_b/message_service.py
content = self._validate_content(payload)
style, style_json = self._resolve_style(session, payload)   # 非 VIP 在这里抛 VipRequired
saved = self.db.insert_group_message(session.user_id, group_id, content,
                                     request_id=message.get("request_id"), style=style_json)
body = {"content": content, "message_id": saved["message_id"], "created_at": saved["created_at"]}
if style:
    body["style"] = style
packet = self._response(message, "chat.broadcast", body)
```

---

## 6. 模块集成与运行说明

**（1）数据库迁移**：无需手工操作，服务器首次启动时自动补 `users.is_vip` 与 `messages.style` 两列（老库直接可用）。

**（2）开通 VIP**：

```powershell
python tools/grant_vip.py alice          # 立即生效，无需重启服务器
python tools/grant_vip.py --list         # 查看名单
python tools/grant_vip.py alice --revoke # 取消
```

或启动前设置 `$env:CHATROOM_VIP_NAMES="alice,bob"`，这些账号下次登录自动开通。

**（3）验证**：

```powershell
python -m unittest tests.test_vip_style -v     # 20 项单元测试
python tools/e2e_vip_check.py                  # 9 项协议端到端
python -m unittest tests.test_agent_unit tests.test_agent_tools `
       tests.test_agent_service tests.test_vip_style   # 全量 67 项
```

**（4）常见问题**：

| 现象 | 原因 / 处理 |
|---|---|
| 客户端没有样式栏 | 账号不是 VIP、客户端未重启、或登录后未重新登录（VIP 在登录时读取） |
| 提示 `VIP_REQUIRED` | 用普通账号的第三方客户端强行带样式，属预期拒绝 |
| 颜色不生效 | 服务端仍是旧进程，重启 `python -m server.main` |
| 渐变变单色 | 消息超过 400 字，按设计退化 |
| 老消息显示异常 | 历史消息只有 `effect`，客户端已兼容；若异常请确认客户端版本 |

**（5）已知限制**：不支持任意颜色与字号、无 VIP 申请/付费入口、无管理员界面（用命令行工具）、渐变第二色不可自定义。
