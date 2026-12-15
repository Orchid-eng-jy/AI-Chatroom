# 接口清单

分为三类：网络报文接口、服务端函数接口、工具接口。报文规范详见 [protocol.md](protocol.md)。

## 1. 网络报文接口

| 方向 | type | 关键字段 | 说明 |
|---|---|---|---|
| C→S | `auth.register` | `username`、`password` | 注册，用户名 2–24，密码 6–128 |
| C→S | `auth.login` | `username`、`password` | 登录，成功后绑定会话 |
| C→S | `auth.logout` | — | 登出并关闭连接 |
| C→S | `user.list` | — | 在线用户 + 私聊联系人 |
| C→S | `chat.send` | `target{group,id}`、`content` | 群聊，广播给群成员 |
| C→S | `chat.private` | `target{user,id}`、`content` | 私信保存后返回确认。对方离线时标记为 `queued`，上线后补投 |
| C→S | `chat.recall` | `message_id` | 撤回本人 2 分钟内发送的普通聊天消息 |
| C→S | `chat.history` | `target`、`limit`、`keyword`、`start_time`、`end_time` | 历史查询，需会话权限 |
| C→S | `group.create` / `group.join` / `group.list` | `name` / `target` | 群组管理 |
| C→S | `agent.request` | `target`、`command`、`content` | 触发 Agent（M5） |
| S→C | `system.success` | `action`、`user`/`message_id` | 成功应答 |
| S→C | `system.error` | `code`、`message`、`task_id?` | 统一错误 |
| S→C | `system.user_joined` / `system.user_left` | `user` | 上下线事件 |
| S→C | `chat.broadcast` | `sender`、`target`、`payload` | 群聊广播 |
| S→C | `chat.private` | 同上 | 私聊投递 |
| S→C | `chat.recalled` | `message_id`、`recalled_at`、`target` | 通知会话参与者更新原消息为撤回状态 |
| S→C | `chat.history` | `messages[]` | 历史结果 |
| S→C | `agent.status` | `task_id`、`status` | Agent 开始执行 |
| S→C | `agent.response` | `content`、`message_id`、`tool_calls[]`、`todos[]` | Agent 最终结果 |

### 0.3.0 兼容扩展

匿名群消息（`chat.send` 的 `anonymous=true`）统一不使用特殊字体样式，无论发送者是否为 VIP。服务端忽略其 `style` 字段，持久化和实时响应均为普通样式；历史接口及全局搜索同样去除旧匿名记录的样式。普通具名 VIP 消息仍保留既有的样式校验与展示行为。

`reply.suggest` 使用已有会话 `target`，`payload` 接受 `style`（`serious/playful/teasing/sarcastic/humorous/literary/custom`）和 `prompt`（最多 1000 字；custom 时必填）。必须登录，群聊要求成员权限，私聊范围只包含当前用户与目标用户。服务器后台调用已配置模型，禁止工具调用；结果通过 `reply.suggestion` 私下返回当前请求会话，包含 `content`、`style`、`model`、`fallback`，不会落入 messages 或广播。`fallback=true` 表示本地固定示例，没有调用 LLM。每个账号同时最多一个生成任务；失败返回 `REPLY_FAILED`，不回传模型异常的敏感细节。60 秒定时回复是客户端明确启用的规则，经原有私聊发送及确认流程发出。

`group.members` 为登录后的只读请求，`target` 使用 `{ "type": "group", "id": "群ID" }`，`payload.offset` 默认为 0。只有该群成员可读取。响应为 `group.members`，包含 `group_id`、`members`、`total`、`next_offset` 和独立的 `agent`（包含在线标记）。每页最多 200 位真人成员，按入群顺序返回，客户端继续读取直到 `next_offset` 为 null；`total` 统计真人，Agent 另列，不影响群头像拼图和数据库成员关系。成员字段提供账号、昵称、预设头像及在线标记，不随页传输上传头像的图片数据，图片沿用资料接口读取。

新客户端注册发送 `auth.register`，在原有字段之外传入 `account_mode: true` 与 `display_name`（1～24 字昵称）。服务器分配不可变的 `account_number`，昵称可重复；`username` 保留为兼容字段和旧账户登录标识。未传 `account_mode` 时沿用旧用户名注册规则。登录的 `username` 字段现在也接受数字账号。登录、注册、资料查询、联系人和上下线推送均携带数字账号；密码哈希及内部 `user_id` 不变。

新增只读 `chat.search`：`payload` 包含 `keyword`（1～200 字）、可选 `limit`（上限 120）。关键词按空白分词、Unicode NFKC 与大小写归一化后按字面值匹配，`%`、`_` 不作为通配符。服务端仅搜索当前账号参与的私聊，以及当前账号已加入的群聊；响应 `messages[]` 在原消息字段之外包含 `conversation_id`、`conversation_name`。匿名消息不返回真实发送者身份，响应整体受 1 MiB 帧上限约束。客户端对请求标识和当前关键词同时校验，丢弃过期结果。

本机设置、置顶／隐藏状态、语言及会话背景不发送给其他用户。离线待发与聊天缓存的保存开关仅影响当前服务器、当前用户 ID 下的本机行，不删除服务器消息。GitHub 版本比对接口暂未接入。

## 2. 服务端函数接口

| 模块 | 接口 | 输入 | 输出 | 错误 |
|---|---|---|---|---|
| `ConnectionManager` | `add(reader, writer)` | 流对象 | `ClientSession` | — |
| | `bind_user(session_id, user_id, username)` | — | — | `ValueError`（重复登录） |
| | `send_to_user(user_id, message)` | 报文 | `bool` 是否投递 | — |
| | `broadcast(message, exclude_session_id, authenticated_only)` | 报文 | 成功数 | — |
| | `remove(session_id)` | — | — | — |
| `MessageRouter` | `dispatch(session, message)` | 会话、报文 | 响应报文/None | — |
| `MessageService` | `handle_message(session, message)` | 会话、报文 | 响应报文/None | 内部转 `system.error` |
| `UserService` | `register` / `authenticate` | 用户名、密码 | 用户行 | `UserAlreadyExistsError`、`InvalidCredentialsError` |
| `Database` | `insert_group_message` / `insert_private_message` | 发送者、目标、内容 | 消息行 | `sqlite3` 异常 |
| | `get_group_history` / `get_private_history` | 会话、过滤条件 | 消息列表 | — |
| `AgentService` | `handle_request(session, message)` | 会话、报文 | `None`（异步投递）或错误报文 | 内部降级 |
| | `drain()` | — | — | 等待进行中任务 |
| | `describe()` | — | 配置/模型/工具快照 | — |
| `AgentLogStore` | `create_task` / `finish_task` / `get_task` / `list_tasks` | 任务字段 | — / 行 | — |
| | `log_tool_call` / `list_tool_calls` | 工具字段 | `call_id` / 行列表 | — |
| | `save_summary` / `list_summaries` | 摘要字段 | `summary_id` / 行列表 | — |
| `ContextBuilder` | `build(scope_type, scope_id, requester_id)` | 会话范围 | `ContextBundle` | — |
| `ChatModel` | `complete(messages, tools, command, timeout)` | 消息、工具声明 | `LLMResult` | `ModelError` |

## 3. 工具接口

| 工具 | 参数（必填加粗） | 返回 | 副作用 |
|---|---|---|---|
| `get_chat_history` | `limit?`、`group_id?`、`peer_id?` | `messages[]`、`count`、`has_more` | 无 |
| `search_messages` | **`keyword`**、`limit?`、`start_time?`、`end_time?`、`group_id?`、`peer_id?` | `messages[]`、`count` | 无 |
| `get_group_members` | `group_id?` | `members[]`、`count` | 无 |
| `save_summary` | **`content`**、`title?`、`todos[]?` | `summary_id`、`todo_count`、`dropped_owners` | 写 `agent_summaries` |

失败统一返回 `{"status":"error"|"denied","code":...,"message":...}`，错误码见 [protocol.md](protocol.md) 5.7.5。

## 4. 配置接口

| 环境变量 | 作用 | 默认 |
|---|---|---|
| `CHATROOM_DB_PATH` | SQLite 路径 | `data/chatroom.db` |
| `AGENT_PROVIDER` | `local` / `openai` / `anthropic` | 有 Key 时 `openai` |
| `AGENT_API_BASE` | 模型接口基址 | `https://api.openai.com/v1` |
| `AGENT_API_KEY` | 模型密钥 | 空 |
| `AGENT_MODEL` | 模型名 | `gpt-4o-mini` |
| `AGENT_MAX_TOKENS` | 单次模型输出 token 上限 | 4096 |
| `AGENT_MAX_ROUNDS` / `AGENT_MAX_TOOL_CALLS` | 轮次与工具上限 | 6 / 12 |
| `AGENT_TASK_TIMEOUT` / `AGENT_REQUEST_TIMEOUT` | 超时（秒） | 120 / 45 |
| `AGENT_CONTEXT_CHARS` | 上下文字符预算 | 6000 |
