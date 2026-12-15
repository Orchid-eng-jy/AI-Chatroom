# M7. 拓展功能：VIP 彩色字体与独特样式

> 对应清单 M7-01（需求与设计依据）、M7-02（实现机制）、M7-03（效果验证）。
> 正式交付文档见 [M7 拓展模块技术说明书](m7-extension-technical-spec.md)，本文件侧重设计与问题记录。
> 代码：`server/styles.py`、`member_b/database.py`、`member_b/message_service.py`、`client/app.py`、`client/outbox.py`
> 测试：`tests/test_vip_style.py`（20 项）、`tools/e2e_vip_check.py`（9 项）、`tools/grant_vip.py`

## M7-01 需求与设计依据

### 要解决的问题

聊天室里所有人发言长得一模一样：长消息、重要结论、Agent 通知混在一起，读者很难快速分辨"谁说的话更值得看"。VIP 样式给付费/重点用户一个**可识别但不破坏阅读**的表达手段。

### 目标用户与场景

| 用户 | 场景 |
|---|---|
| 群主 / 助教 | 用金色加粗发布"本周作业要求"，一眼可辨 |
| 演示者 | 答辩时用渐变色标注关键结论，投影上更醒目 |
| 普通成员 | 保持黑白正文，不被样式干扰；看不到样式面板 |

### 与基本聊天功能的区别

| 维度 | 基本功能 | 本拓展 |
|---|---|---|
| 消息外观 | 统一字体与颜色 | 10 色调色板 × 4 种**可叠加**效果（加粗/斜体/发光底/渐变），如「加粗+发光底」 |
| 权限 | 登录即可发言 | 只有 VIP 可带样式；普通用户界面不显示样式栏，服务端强校验 |
| 数据 | 正文落库 | 样式随消息落库，历史回放与离线补投保持一致 |
| 可识别性 | 无 | 消息头部显示金色 `VIP` 徽章 |

### 依赖的已有模块

- **M1** 分帧与连接：样式随 `payload` 传输，不改帧格式；
- **M2** 路由/权限：在 `MessageService` 里做 VIP 判定与样式归一化；
- **M4** 持久化：`users.is_vip`、`messages.style` 两列 + 迁移；
- **M3** GUI：样式栏、着色渲染、VIP 徽章。

### 操作流程

```text
管理员：python tools/grant_vip.py alice     （或设置 CHATROOM_VIP_NAMES=alice 后登录自动开通）
   │
用户：登录 ──► 响应 user.vip=true ──► 输入框上方出现「VIP 样式」栏
   │
   ├─ 点色块（9 色，选中显示 ✓ 与深色描边，再点取消）→ 勾选效果（多选，可叠加）
   ├─ 输入正文 → 发送
   │
服务端：校验 VIP ──► 归一化颜色/效果 ──► 落库(JSON) ──► 广播/私聊/离线补投都带 style
   │
其他客户端：读 payload.style ──► 文字着色 + VIP 徽章；历史记录同样着色
```

---

## M7-02 实现机制

### 1. 数据与协议

**数据库**（`member_b/database.py`，启动时自动迁移，老库可直接升级）

```sql
ALTER TABLE users    ADD COLUMN is_vip INTEGER NOT NULL DEFAULT 0;
ALTER TABLE messages ADD COLUMN style  TEXT;          -- JSON: {"color":"#7C3AED","effect":"gradient"}
```

**协议**：`chat.send` / `chat.private` 的 `payload.style`，结构见 [protocol.md 5.8](protocol.md)：

```json
{"content":"这是 VIP 的渐变消息","style":{"color":"violet","effects":["gradient","bold"]}}
```

服务端归一化后广播为 `{"color":"#7C3AED","effects":["bold","gradient"]}`；`chat.history`、`chat.private`、
离线补投 `replay_private` 返回同一结构（数据库里存 JSON 字符串，出口统一转对象）。

**登录响应**新增 `payload.user.vip`，客户端据此决定是否渲染样式栏。

### 2. 样式白名单（`server/styles.py`）

```python
PALETTE = {"rose":"#E11D48", ..., "gold":"#A16207"}          # 10 色，白底可读
EFFECT_FLAGS = ("bold","italic","glow","gradient")   # 可多选，顺序固定

def normalize_style(raw):
    # 1) 必须是对象；2) 只允许 color/effect 两个键；3) 颜色必须命中调色板或 #RRGGBB
    # 4) effects 必须是枚举子集（兼容旧的单值 effect）；返回 {"color":"#RRGGBB","effects":[...]}
```

**为什么不用自由字符串**：样式最终进入 Tk 文本标签的 `foreground`/`background`。
如果允许任意字符串，客户端拼 CSS/颜色名会带来两类风险：注入布局（`font-size`）和
伪造视觉效果（例如用系统灰冒充"系统消息"）。白名单把可用空间锁死在"颜色 + 5 种效果"。

### 3. 权限边界

```python
# member_b/message_service.py
def _resolve_style(self, session, payload):
    raw = payload.get("style")
    if raw is None:
        return None, None
    if not is_vip(self.db.get_user_by_id(session.user_id)):   # 只看库，不看客户端声明
        raise VipRequired("彩色字体与消息样式是 VIP 专属功能")
    style = normalize_style(raw)
    return style, json.dumps(style, ensure_ascii=False, sort_keys=True)
```

- 非 VIP 带样式 → `system.error` / `VIP_REQUIRED`，**消息不落库、不广播**；
- VIP 带非法颜色 → `INVALID_MESSAGE`，同样不落库；
- 正常消息不受影响，非 VIP 照常收发。

### 4. 客户端渲染（`client/app.py`）

| 效果 | 实现 |
|---|---|
| 普通 / 加粗 / 斜体 | 文本标签设置 `foreground`，加粗/斜体再设置 `font` |
| 发光底 | 用 `_tint(color)` 与白色混合出浅色 `background`，正文加粗 |
| 渐变 | 按字符插入，颜色在 `color → GRADIENT_PARTNER[color]` 之间线性插值，量化到 16 级（最多 17 个标签）；超过 400 字自动退化为单色，避免生成海量标签 |
| VIP 徽章 | 消息头部在名字后插入金色 `VIP` 标签，与正文样式解耦，避免"整行都是彩色" |
| 多选叠加 | 标签按"效果组合 + 颜色"生成（如 `vip_bold+glow_A16207`），加粗/斜体合成一个字体元组，发光叠底色，渐变再逐字着色 |

样式标签按 `(effect, color)` 缓存复用，`show_chat()` 重建文本框时清空缓存。

### 5. 离线与重连

- `client/outbox.py` 增加 `style` 列（老库用 `PRAGMA table_info` 检测后 `ALTER TABLE`）；
- 断网时待发消息连同样式一起持久化，重连补发后服务端照常校验 VIP 与合法性；
- 若用户在离线期间被取消 VIP，补发时服务端会返回 `VIP_REQUIRED`，消息不会静默丢样式。

### 6. 关键函数一览

| 位置 | 函数 | 作用 |
|---|---|---|
| `server/styles.py` | `normalize_style` / `resolve_color` / `partner_color` | 校验与归一化 |
| `member_b/message_service.py` | `_resolve_style` / `_private_packet` / `_style_of` | 权限、落库、报文组装 |
| `member_b/database.py` | `set_vip` / `_insert_message(style=…)` | VIP 标记与样式持久化 |
| `member_b/user_service.py` | `_vip_for_login` | `CHATROOM_VIP_NAMES` 自动开通 |
| `client/app.py` | `current_style` / `_vip_tag` / `insert_styled` | 选择、标签、渐变渲染 |
| `client/outbox.py` | `style_of` / `add(style=…)` | 离线补发携带样式 |

---

## M7-03 效果验证

### 1. 自动化测试（`tests/test_vip_style.py`，20 项全通过）

```text
python -m unittest tests.test_vip_style -v
Ran 20 tests in 0.22s  OK
```

覆盖：调色板名称/十六进制归一化、未知字段拒绝、CSS 注入串拒绝、非法 effect 拒绝、
非字典拒绝、VIP 群聊样式落库与广播、非 VIP 拒绝且不落库、普通消息不受影响、
非法颜色对 VIP 也拒绝、私聊样式投递与离线补投、历史回放样式、环境变量开通/取消 VIP。

### 2. 端到端（真实服务端 + 两个 Tk 客户端）

一键复跑：`python tools/e2e_vip_check.py`（协议层 9 项，含离线补投与数据库交叉验证）。

```text
[PASS] vip 标记由服务端下发: {"vip": true, "plain": false}
[PASS] 对端收到归一化样式: {"color": "#7C3AED", "effects": ["bold", "gradient"]}
[PASS] 非 VIP 带样式被拒绝: {"code": "VIP_REQUIRED", ...}
[PASS] 普通消息不受影响: 普通消息照常
[PASS] 历史回放携带样式（对象）: {"color": "#7C3AED", "effects": ["bold", "gradient"]}
[PASS] 非法颜色被拒绝: {"code": "INVALID_MESSAGE", ...}
[PASS] 离线私聊入队: {"delivery": "queued", "style": {"color": "#A16207", "effects": ["italic", "glow"]}}
[PASS] 上线后补投并保留样式: {"color": "#A16207", "effects": ["italic", "glow"]}
[PASS] 数据库 style 列已落库: {"color": "#7C3AED", "effects": ["bold", "gradient"]}
```

界面层（真实服务端 + Tk 客户端，8 项）：

```text
[PASS] 选中色块显示 ✓ 与描边: gold='✓' bd=2 purple=''
[PASS] 再次点击取消选中: color='' text=''
[PASS] 多选生效（加粗+发光底）: {'color': '#A16207', 'effects': ['bold', 'glow']}
[PASS] 标签文案同步: 加粗+发光底 · #A16207
[PASS] 发送后带组合标签: ['vip_bold+glow_A16207']
[PASS] 服务端回显保持组合: [{'color': '#A16207', 'effects': ['bold', 'glow']}]
[PASS] 斜体+渐变（按字符着色）: ['vip_italic_7C3AED', 'vip_italic_8E36D7', ...]
[PASS] 清除后无样式: 无样式
```

### 3. 协议层验证（原始 TCP 客户端）

```text
vipx login vip = True
plain 收到: chat.broadcast {'color': '#7C3AED', 'effects': ['bold', 'gradient']}
非 VIP 带样式: system.error VIP_REQUIRED
历史回放 style: {"color": "#7C3AED", "effects": ["bold", "gradient"]}
```

### 4. 手工演示步骤

```powershell
# 1) 开通 VIP（或设 CHATROOM_VIP_NAMES=vipdemo 后重启服务器）
python tools/grant_vip.py vipdemo

# 2) 启动服务器与两个客户端
python -m server.main
python -m client      # vipdemo
python -m client      # plaindemo

# 3) vipdemo 窗口：色块选「紫」+ 效果选「渐变」，发送一条消息
#    预期：自己与对方窗口都显示渐变色文字 + 金色 VIP 徽章
# 4) plaindemo 窗口：没有样式栏；用第三方客户端强行带 style 发送
#    预期：提示「彩色字体与消息样式是 VIP 专属功能」，消息不出现
```

界面截图：按上面第 3、4 步操作后截图保存为 `docs/evidence/m7-vip-style.png`（本机自动化截图受桌面焦点限制，需人工补一张）。

### 5. 性能与限制

- 渐变按字符着色：400 字上限，标签数 ≤ 17（颜色量化），实测 400 字消息渲染无可感延迟；
- 超过 400 字的渐变消息自动退化为单色，避免上万次 `insert` 卡住主线程；
- 样式不影响字号与行高（防"巨型字体"刷屏），只改颜色/字重/底色；
- 未实现：自定义任意颜色（仅白名单 + 十六进制）、多色渐变自定义端点、按角色自动配色。

---

## 设计时遇到的问题与解决方案

**问题 1：样式字段是注入面**
- 现象：最初设想 `style` 直接传 CSS 颜色名，第三方客户端传 `red;background:url(...)` 也能过。
- 解决：改为白名单枚举 + 严格 `#RRGGBB` 正则 + 只允许 `color/effect` 两个键，未知键直接报错。
- 验证：`test_css_injection_rejected`、`test_unknown_field_rejected`。

**问题 2：非 VIP 被"静默降级"还是"明确拒绝"**
- 现象：第一版把非 VIP 的样式静默丢弃，客户端仍显示彩色预览，用户以为生效。
- 解决：改为返回 `VIP_REQUIRED` 且不落库；客户端在发送前就把样式栏隐藏，异常路径只剩第三方客户端。
- 验证：e2e「非 VIP 被拒绝 / 未入库」两项。

**问题 3：历史消息与实时消息样式格式不一致**
- 现象：`chat.history` 直接回传数据库里的 JSON 字符串，而广播回传对象，客户端要写两套解析。
- 解决：服务端出口统一转对象（`_style_of`），客户端 `style_of` 仍保留兼容分支。
- 验证：单元测试 `test_history_exposes_style` 断言拿到的是对象。

**问题 4：渐变导致标签爆炸**
- 现象：按字符插值不做量化时，400 字会创建 400 个标签，滚动明显掉帧。
- 解决：颜色量化到 16 级 + 400 字上限 + 标签按 `(effect,color)` 复用。
- 验证：e2e 中渐变消息的标签数量（`vip_normal_7C3AED`、`vip_normal_8239E6` …）与预期一致。

**问题 5：单个效果升级为多选后的兼容**
- 现象：早期消息与旧客户端只带 `effect` 单值，如果直接改成 `effects` 数组，历史消息会整体变色或报错。
- 解决：服务端同时接受 `effects`（数组）与 `effect`（单值，`normal` 视为空）；归一化输出统一为 `effects` 且顺序固定；客户端 `style_effects()` 对两种结构都做兼容。
- 验证：`test_legacy_single_effect_accepted`、`test_multi_effects_ordered_and_deduped`，以及 GUI 中"斜体+渐变"组合的渲染断言。

**问题 5：outbox 老库没有 style 列**
- 现象：升级后老用户的未发送消息补发时报 `no such column: style`。
- 解决：`PRAGMA table_info(outbox)` 检测后 `ALTER TABLE ADD COLUMN`，旧记录 style 为空即普通消息。
- 验证：`client/outbox.py` 迁移路径 + 断网补发手工测试。
