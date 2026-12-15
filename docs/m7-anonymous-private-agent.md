# 模块技术说明书

## 1. 模块基本信息

- 模块名称：M7 匿名群聊与 Agent 私聊拓展模块
- 负责人：待填写
- 对应任务编号：M7；信息收集项 M7-01 至 M7-03
- 模块功能：允许已登录用户在群聊中选择匿名发送，并为用户提供不带 `@Agent` 前缀的专用 Agent 私聊会话。
- 开发语言与依赖：Python 3.10+、Tkinter、asyncio、sqlite3；复用 M1 TCP 协议、M2 业务路由、M3 客户端、M4 SQLite、M5/M6 Agent。
- 开发完成状态：已实现匿名群聊、Agent 私聊入口、匿名内容脱敏及基础联调测试。
- 对外提供的接口：
  - `chat.send.payload.anonymous`
  - `chat.broadcast.payload.kind`
  - `agent.request target={"type":"user","id":"u_agent"}`
  - 客户端会话键 `dm:u_agent`
- 依赖的其他模块：M1、M2、M3、M4、M5、M6。

## 2. 模块整体设计

- 设计目标与需求：
  1. 群聊匿名时向其他用户隐藏真实用户名，每个账号获得当天、每群固定的可读匿名昵称。
  2. 匿名不能绕过登录、群成员资格、消息持久化和服务端审计。
  3. 私聊场景不展示匿名发送控件，避免匿名语义混入一对一会话。
  4. 用户可通过左侧「Agent（私聊助手）」会话直接提问。
  5. Agent 总结匿名群聊时不得在上下文、工具结果或最终回复中还原真实身份。

```mermaid
flowchart LR
    A["客户端群聊输入框"] --> B{"勾选匿名发送？"}
    B -- 是 --> C["chat.send + anonymous=true"]
    B -- 否 --> D["chat.send + anonymous=false"]
    C --> E["MessageService 校验登录与群成员"]
    D --> E
    E --> F["Database 保存真实 sender_id 与 message_type"]
    F --> G["匿名：按自然日分配香菇等昵称；普通：广播真实用户名"]
    G --> H["历史加载按 message_type 再次脱敏"]
    H --> I["Agent 上下文与工具仅返回匿名昵称"]

    J["客户端选择 Agent 私聊会话"] --> K["直接发送文本"]
    K --> L["构造 user + u_agent 的 agent.request"]
    L --> M["AgentService 鉴权并执行问答"]
    M --> N["仅投递 agent.response 给请求者"]
```

| 数据 | 含义 |
|---|---|
| `anonymous_mode` | 客户端布尔状态；只允许在群聊中启用 |
| `anonymous_check` | Tkinter 匿名复选框；私聊和 Agent 私聊中隐藏并清除 |
| `message_type='anonymous'` | 数据库中的匿名标记；服务端保留真实 `sender_id` |
| `dm:u_agent` | Agent 私聊会话键；不代表真实普通用户或数据库私聊用户 |
| `sender_id` | 匿名工具返回中必须置为 `null`；数据库审计保留真实值 |
| `anonymous_assignments` | 按群组、账号和自然日保存当天匿名昵称，重连和重启后可复用 |
| 名称池 | 当前包含 104 个可读名称（香菇、南瓜、草莓等）；同一群同一自然日优先为不同账号分配不重复昵称；超出 104 人时允许循环复用 |

## 3. 详细功能说明

### M7-01 · 匿名发送与 Agent 私聊需求及设计依据

1. **信息内容**：
   - 匿名发送解决群聊中希望隐藏公开身份、但仍需要登录权限和可审计数据的场景。
   - 匿名不等于绕过账户认证：发送者仍使用真实登录连接，数据库仍保存真实 `sender_id`。
   - 私聊 Agent解决在不同群聊和普通私聊之外快速提问的需求；用户在左侧选择固定的 Agent 会话后直接输入，不需要记忆 `@Agent` 语法。
   - 匿名控件只出现在群聊输入区，私聊及 Agent 私聊不会提供匿名选择。

2. **具体要求**：
   - 操作流程：登录 → 进入群聊 → 勾选「匿名发送」→发送 → 其他客户端显示当天分配的昵称（如「香菇」）。
   - 私聊流程：登录 → 选择「Agent（私聊助手）」→直接输入问题→收到仅属于自己的 Agent 回复。
   - 界面截图区应标注群聊匿名复选框、私聊中隐藏该控件、Agent 私聊会话。
   - 验证应至少覆盖普通群聊、匿名群聊、群内 Agent 摘要、Agent 私聊、断线重连和切换会话。

3. **设计时遇到的问题与解决方案**：
   - **问题**：匿名和私聊共用发送逻辑，容易使控件状态从群聊带入私聊。
   - **解决**：`update_enabled()` 按当前会话前缀判断；仅 `group:*` 显示控件，切换私聊时调用 `pack_forget()` 并清除布尔值。
   - **问题**：用户担心匿名消息仍会被 Agent 标出真实名字。
   - **解决**：上下文和工具出口分别读取 `message_type='anonymous'` 和 `anonymous_name`，统一改成当天匿名昵称，工具同时不返回真实 `sender_id`。
   - **问题**：多轮执行后任务状态可能先于数据库状态完成。
   - **解决**：联调等待响应及任务状态双重完成条件，避免测试把响应先到误判为任务未落库。
   - **问题**：匿名昵称池不能只保存在内存，重启或重连后会让同一账号昵称发生变化。
   - **解决**：新增 `anonymous_assignments` 表，以 `(group_id, user_id, period_key)` 为主键保存自然日昵称；同一自然日重复发送直接读取已有分配。

### M7-02 · 匿名发送与 Agent 私聊实现机制

1. **信息内容**：
   - 匿名发送使用现有 `chat.send` 协议，不新增底层认证协议。
   - 客户端把用户选择转换为 `payload.anonymous` 和本机待发队列的 `anonymous` 字段。
   - 服务端校验布尔类型、登录身份和群成员资格，然后按匿名标记写入数据库并广播。
   - 历史加载通过 `row["message_type"]` 再次脱敏，实时广播和历史展示保持一致。
   - Agent 私聊复用 `agent.request`，无需插入普通私聊消息。

2. **具体要求**：

**聊天报文示例**

```json
{
  "version": 1,
  "type": "chat.send",
  "request_id": "req-anon-001",
  "target": {"type":"group","id":"public"},
  "payload": {"content":"这是一条匿名群消息","anonymous":true}
}
```

**匿名广播示例**

```json
{
  "type": "chat.broadcast",
  "sender": {"user_id":"u001","username":"香菇"},
  "target": {"type":"group","id":"public"},
  "payload": {
    "content":"这是一条匿名群消息",
    "kind":"anonymous",
    "message_id":"msg-anon-001"
  }
}
```

**Agent 私聊请求示例**

```json
{
  "version": 1,
  "type": "agent.request",
  "request_id": "req-agent-private-001",
  "target": {"type":"user","id":"u_agent"},
  "payload": {"command":"ask","content":"请介绍 Agent 私聊"}
}
```

关键代码：

| 文件 | 函数 | 功能 |
|---|---|---|
| `client/app.py` | `update_enabled()` | 群聊显示、私聊隐藏匿名控件 |
| `client/app.py` | `ensure_agent_conversation()` | 添加 Agent 私聊会话 |
| `client/app.py` | `send_message()` | 匿名标记和私聊 Agent 请求分流 |
| `client/outbox.py` | `Outbox.add()` | 保存待发匿名标记并支持断线重发 |
| `member_b/message_service.py` | `_send_group_message()` | 校验匿名参数、持久化并脱敏广播 |
| `client/wire.py` | `history_message()` | 历史记录按匿名类型恢复为当天匿名昵称 |
| `server/agent/context.py` | `ContextBuilder.build()` | 构造脱敏聊天上下文 |
| `server/agent/tools.py` | `_serialize_message()` | 工具输出脱敏并隐藏匿名者 `sender_id` |

3. **设计时遇到的问题与解决方案**：
   - **问题**：本机待发队列初始表不含匿名字段，升级已有队列时会兼容失败。
   - **解决**：启动时检查 `PRAGMA table_info(outbox)`；缺少 `anonymous` 时执行 `ALTER TABLE`，默认值为 `0`。
   - **问题**：历史接口直接返回真实用户名，实时广播与历史界面可能不一致。
   - **解决**：`history_message()` 根据 `message_type`统一替换发送者；工具和上下文入口也执行同一脱敏规则。
   - **问题**：Agent 私聊是否落库容易混淆。
   - **解决**：当前实现将普通用户到 Agent 的私聊请求只投递，不把请求和回复伪装为用户私信；`agent.response.payload.message_id` 为 `null`，客户端使用 `agent:<request_id>` 占位。

### M7-03 · 匿名发送与私聊 Agent 效果验证

1. **信息内容**：
   - 正常验证匿名群聊、私聊隐藏控件、Agent 私聊、Agent 匿名摘要脱敏和断线重发。
   - 异常验证未勾选匿名时显示真实用户名、非群成员不能发群消息、私聊内容不产生匿名控件、工具不泄露匿名者 `sender_id`。
   - 限制：匿名机制是前台身份隐藏，不应理解为强匿名或无法追责；服务器管理员和数据库仍可读取真实发送者。

2. **具体要求**：

正常测试：

| 编号 | 前置条件 | 操作 | 预期结果 | 实际证据 |
|---|---|---|---|---|
| M7-N01 | 三个客户端登录同一群 | 勾选匿名发送并发送唯一消息 | 三个窗口收到正文；除发送者外界面均显示当天匿名昵称（如“香菇”） | `test_three_clients` |
| M7-N02 | 匿名消息已入库 | 请求 Agent 总结 | 上下文、工具和结果不出现真实用户名和匿名者用户 ID | 匿名上下文及工具定向测试 |
| M7-N03 | 登录并进入群聊 | 切换到普通私聊或 Agent 私聊 | 匿名复选框隐藏并清除状态 | 联调测试断言控件 manager 为空 |
| M7-N04 | 登录并选择 Agent 私聊 | 直接发送问题 | 收到只属于请求者的 Agent 回复 | 私聊联调测试 |
| M7-N05 | 匿名群消息在断线前发送 | 断线重连后补发 | 待发队列保留匿名标记，重发后仍隐藏真实用户名 | Outbox 定向联调 |
| M7-N06 | 同一账号在同一群连续发送，并关闭或重启数据库 | 核对昵称和新日期分配 | 当天昵称保持不变；跨自然日后重新分配，分配记录仍可持久查询 | 匿名分配数据库定向测试 |

异常测试：

| 编号 | 操作 | 预期结果 |
|---|---|---|
| M7-E01 | 匿名参数传入非布尔值 | 服务端返回 `INVALID_MESSAGE` |
| M7-E02 | 非群成员伪造匿名群消息 | 返回 `PERMISSION_DENIED`，不落库 |
| M7-E03 | 私聊目标伪造 `anonymous=true` | 当前私聊接口不读取匿名字段；不应使普通私聊变为匿名 |
| M7-E04 | 匿名消息进入 Agent 工具 | 返回 `sender="香菇"`、`sender_id=null` |

复现命令：

```powershell
python -m unittest tests.test_agent_unit tests.test_agent_tools tests.test_agent_service tests.test_client_group_server -v
```

当前定向测试已覆盖匿名上下文和工具脱敏；三客户端联调已覆盖匿名消息、私聊 Agent、控件隐藏及普通群聊。

3. **设计时遇到的问题与解决方案**：
   - 匿名消息被写入历史后，查询 SQL 加入真实用户名并不能直接展示；需在展示层和 Agent 层分别脱敏。
   - 私聊 Agent 首轮上下文为空，不应沿用“会话没有聊天记录就拒绝”的判断；已对 `scope_type="user"` 且 `scope_id="u_agent"` 特判允许问答。
   - 匿名展示层如果只替换实时消息，历史加载仍可能泄露旧用户名；当前同时修复实时和历史出口。
   - 已实现每天自然日重分配的匿名昵称池；稳定编号、匿名举报和管理员反匿名能力尚未实现。

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 | 错误处理 |
|---|---|---|---|---|---|
| `chat.send` 匿名扩展 | M3 | M2/M4 | `anonymous`、正文、群 ID、request_id | 匿名或普通 `chat.broadcast` | 参数错误、非成员拒绝、数据库异常 |
| `chat.history` 匿名扩展 | M3 | M2/M4 | 群或私聊目标、limit | 按 `message_type`脱敏的历史行 | 会话权限拒绝 |
| 匿名昵称分配 | M2 | M4 | 群 ID、真实用户 ID、自然日 | 当天唯一或池内可循环复用的匿名昵称 | 已有分配复用；名称池耗尽时允许复用 |
| Agent 私聊入口 | M3 | M5/M6 | `target=user:u_agent`、问题正文 | `agent.status`、`agent.response` | `AGENT_BUSY`、超时、不可用 |
| Agent 匿名上下文 | M5 | M4/M6 | 已授权群 ID、历史查询参数 | 不含真实用户用户名和 ID 的上下文/工具 JSON | 权限拒绝、工具参数错误 |
| 本机待发队列 | M3 | M3/Outbox | 匿名标记、会话、正文、时间 | 重连后原顺序补发 | 队列升级、确认超时 |

## 5. 关键代码说明

| 文件路径 | 类/函数名称 | 功能 | 对应信息点 |
|---|---|---|---|
| `client/app.py` | `update_enabled()`、`send_message()` | 匿名控件显示控制、私聊 Agent 分流 | M7-01/02 |
| `client/app.py` | `ensure_agent_conversation()` | 固定创建 Agent 私聊会话 | M7-01/02 |
| `client/outbox.py` | `Outbox.add/remove`、建表升级逻辑 | 持久化匿名标记并兼容旧表 | M7-02/03 |
| `client/wire.py` | `history_message()` | 历史匿名昵称恢复和脱敏 | M7-02/03 |
| `member_b/message_service.py` | `_send_group_message()` | 匿名参数校验、数据库落库、广播脱敏 | M7-02/03 |
| `member_b/database.py` | `assign_anonymous_name()` | 按群组、账号、自然日从名称池分配并持久化匿名昵称 | M7-02/03 |
| `server/agent/context.py` | `ContextBuilder.build()` | 匿名聊天上下文脱敏 | M7-02/03 |
| `server/agent/tools.py` | `_serialize_message()` | 工具返回脱敏并隐藏匿名者 ID | M7-02/03 |
| `server/agent/prompts.py` | `SYSTEM_PROMPT` | 禁止模型推测或还原匿名身份 | M7-02/03 |

## 6. 模块集成与运行说明

- 安装依赖：项目标准库可运行；无需新增 Python 包。
- 启动步骤：先运行 `python -m server.main`，再运行 `python -m client`；可启动多个客户端。
- 验证匿名：进入群聊，勾选「匿名发送」，发送唯一标识消息，在其他窗口核对显示名。
- 验证私聊 Agent：登录后选择左侧「Agent（私聊助手）」，直接输入问题。
- 验证脱敏：发送匿名消息后请求 `@Agent总结当前讨论`，检查返回中无真实用户名和用户 ID。
- 联调注意：代理私聊请求只投递给发起者，不会出现在普通私聊联系人中；测试数据库应使用独立临时路径。

## 7. 汇报要点

- 最值得讲的技术设计：匿名信息和真实身份分离；展示端脱敏之外，Agent 上下文和工具出口也统一脱敏。
- 最值得展示的功能：三客户端群聊匿名对比、私聊中隐藏匿名按钮、Agent 私聊。
- 最典型问题：本机待发队列升级与历史记录脱敏；用迁移默认值和统一出口修复。
- 建议展示的架构图：匿名发送链路和 Agent 私聊投递时序图。
- 一句话总结：本拓展在保留服务端身份鉴权与审计能力的同时，实现了群聊匿名展示和专用 Agent 私聊入口。

## 8. 尚存不足

- 匿名昵称按群组、账号和自然日分配；跨群或跨日可以不同，超出名称池容量时允许同昵称复用。
- 数据库管理员或审计人员仍能看到真实发送者，不是密码学强匿名。
- 匿名举报、匿名会话封禁、管理员反匿名和持久化匿名临时代号尚未实现。
- 私聊 Agent 当前结果不落入私聊数据库，重连后不通过私聊历史恢复；需重新请求。
