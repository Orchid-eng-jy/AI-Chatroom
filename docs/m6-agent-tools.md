# M6. Agent 真实工具调用模块

> 对应清单：M6-01 ~ M6-05。
> 实现位置：`server/agent/tools.py`（工具层）、`server/agent/logstore.py`（日志）、`server/agent/service.py`（调用编排）。
> 验收证据：`docs/evidence/deepseek-run.json`（真实 DeepSeek API，17/17 通过）、`docs/evidence/local-run.json`（离线基线）。

---

## 0. 工具总览

| 工具 | 作用 | 副作用 | 必填参数 | 返回关键字段 |
|---|---|---|---|---|
| `get_chat_history` | 读取当前会话最近消息 | 无 | 无 | `messages[]`、`count`、`has_more` |
| `search_messages` | 按关键词/时间检索当前会话 | 无 | `keyword` | `messages[]`、`count`、`keyword` |
| `get_group_members` | 列出会话成员，用于校验责任人 | 无 | 无 | `members[]`、`count` |
| `save_summary` | 把摘要/待办写入数据库 | **写**（仅本会话） | `content` | `summary_id`、`todo_count`、`dropped_owners` |

**注册方式**：`ToolRunner._register_defaults()` 用 `ToolDefinition` 工厂把 4 个工具注册进 `self._definitions`；`schemas()` 输出 OpenAI function calling 形状，供模型与 Anthropic 适配器共同使用。

```python
# server/agent/tools.py
ToolDefinition(
    name="get_chat_history",
    description="读取当前会话最近的消息。只能读取本次任务已授权的会话。",
    parameters={"type": "object",
                "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 100, ...}},
                "required": [], "additionalProperties": False},
    handler=_tool_get_chat_history,
)
```

**统一返回外壳**：成功为 `{"status": "ok", ...业务字段}`，失败为 `{"status": "error"|"denied", "code": ..., "message": ...}`。模型据此决定重试或改口，而不是让整个任务失败。

---

## M6-01 工具定义与接口规范

### 1. 信息内容

**工具函数签名**（真实实现，均为同步函数，由执行器放进线程池）

```python
def _tool_get_chat_history(runner: ToolRunner, ctx: ToolContext, arguments: dict) -> dict
def _tool_search_messages(runner: ToolRunner, ctx: ToolContext, arguments: dict) -> dict
def _tool_get_group_members(runner: ToolRunner, ctx: ToolContext, arguments: dict) -> dict
def _tool_save_summary(runner: ToolRunner, ctx: ToolContext, arguments: dict) -> dict
```

`ToolContext` 由服务端生成，**模型无法构造**：`task_id / requester_id / requester_name / scope_type / scope_id / group_members`。

**JSON Schema（对模型公开的全部参数）**

| 工具 | 参数 | 类型 | 取值范围 | 必填 | 说明 |
|---|---|---|---|---|---|
| `get_chat_history` | `limit` | integer | 1~100（默认 30） | 否 | 返回条数 |
| | `group_id` | string | ≤64 | 否 | 仅用于确认范围，必须等于授权群 |
| | `peer_id` | string | ≤64 | 否 | 私聊对象，必须等于授权对象 |
| `search_messages` | `keyword` | string | 1~80 | **是** | 关键词（LIKE 匹配，`%\ _` 已转义） |
| | `limit` | integer | 1~50（默认 20） | 否 | 返回条数 |
| | `start_time` / `end_time` | string | ≤40 | 否 | ISO 8601 时间范围 |
| | `group_id` / `peer_id` | string | ≤64 | 否 | 同上 |
| `get_group_members` | `group_id` | string | ≤64 | 否 | 同上 |
| `save_summary` | `content` | string | 1~4000 | **是** | 摘要正文 |
| | `title` | string | ≤120 | 否 | 标题 |
| | `todos` | array | ≤20 项 | 否 | 每项 `{task(必填), owner?, deadline?}` |

**返回结构**

```json
// get_chat_history
{"status":"ok","scope":{"type":"group","id":"public"},"count":8,"has_more":false,
 "messages":[{"message_id":"msg_...","sender":"alice","sender_id":"u_...",
              "content":"……","created_at":"2026-11-17T04:34:26Z"}]}

// search_messages
{"status":"ok","scope":{"type":"group","id":"public"},"keyword":"M6-VERIFY-43434671",
 "count":2,"messages":[...]}

// get_group_members
{"status":"ok","scope":{"type":"group","id":"public"},"count":3,
 "members":[{"user_id":"u_...","username":"alice","role":"member"}]}

// save_summary
{"status":"ok","summary_id":"sum_1a2b3c4d5e6f","scope":{"type":"group","id":"public"},
 "todo_count":2,"dropped_owners":["dave"]}

// 失败
{"status":"denied","code":"TOOL_SCOPE_DENIED","message":"只能读取当前任务授权的群聊（group_id=\"public\"）"}
```

匿名消息脱敏返回：

```json
{"message_id":"msg_anonymous","sender":"香菇","sender_id":null,
 "content":"这是一条匿名发言","created_at":"2026-11-24T07:00:00Z"}
```

该脱敏发生在 `_serialize_message()`，工具返回给模型时不携带真实 `sender_id`；服务端数据库仍保留真实发送者，用于登录、成员和审计，不由模型或工具参数暴露。

**调用前置条件**

1. 任务已创建（`agent_tasks` 有 `task_id`），`ToolContext` 已按会话鉴权生成；
2. 工具名必须在注册表中，否则 `TOOL_UNKNOWN`；
3. 参数必须通过 Schema 校验；
4. 会话范围参数必须等于授权范围；
5. `save_summary` 额外要求成员表可读（用于过滤编造的责任人）。

### 2. 具体要求

**（1）参数校验器**（`validate_arguments`，不引入 `jsonschema` 依赖）

支持关键字：`type`（string/integer/number/boolean/array/object）、`required`、`properties`、`enum`、`minimum`/`maximum`、`minLength`/`maxLength`、`maxItems`、`items`、`additionalProperties: false`。

```python
if spec is None:                       # 声明里没有的参数
    raise ToolArgumentError(f"参数 {name} 未在工具声明中定义")
if expected in ("integer", "number") and isinstance(value, bool):
    raise ToolArgumentError(f"参数 {name} 应为 {expected}，收到 boolean")   # bool 是 int 的子类
```

**（2）模型看到的工具声明**（`ToolRunner.schemas()`，OpenAI 形状）

```json
[{"type":"function","function":{
  "name":"search_messages",
  "description":"在当前会话中按关键词和时间范围检索历史消息。",
  "parameters":{"type":"object",
    "properties":{"keyword":{"type":"string","minLength":1,"maxLength":80},
                  "limit":{"type":"integer","minimum":1,"maximum":50},
                  "start_time":{"type":"string","maxLength":40},
                  "end_time":{"type":"string","maxLength":40},
                  "group_id":{"type":"string","maxLength":64},
                  "peer_id":{"type":"string","maxLength":64}},
    "required":["keyword"],"additionalProperties":false}}}]
```

**（3）注册与声明一致性**

`ToolRunner.describe()` 输出实际注册的工具清单，e2e 脚本启动时会打印，可与 `schemas()` 对照，避免"声明了但没实现"。

### 3. 设计时遇到的问题与解决方案

**问题 1：参数类型错误（尤其是 `true` 被当成整数）**
- 现象：模型给出 `{"limit": true}`，Python 里 `isinstance(True, int)` 为真，`limit=1` 静默生效。
- 解决：对 `integer/number` 显式排除 `bool`。
- 验证：`test_boolean_is_not_integer`。

**问题 2：函数与工具声明不一致**
- 现象：早期 `save_summary` 的 handler 只读 `content`，声明里却写了 `todos`，导致待办从未落库。
- 解决：声明与 handler 由同一个 `ToolDefinition` 承载；`describe()` 与 e2e 打印清单；每个工具都有端到端用例（见 `tests/test_agent_tools.py`）。
- 验证：`save_summary` 用例断言数据库里能查到 `todos_json`。

**问题 3：模型夹带未声明参数（注入 SQL）**
- 现象：模型尝试 `{"sql": "DROP TABLE users"}`。
- 解决：`additionalProperties: false` 语义——只要出现声明外参数就 `TOOL_ARGUMENTS_INVALID`，不进入 handler；handler 内部全部使用参数化 SQL（`?` 占位），没有字符串拼接。
- 验证：`test_unknown_property_rejected`。

**问题 4：工具无法被正确识别**
- 现象：模型给出未注册的工具名（如 `drop_all_tables`）。
- 处理：返回 `TOOL_UNKNOWN` 并附带 `available` 列表，让模型下一轮自我纠正；不抛异常。

---

## M6-02 真实工具调用执行链路

### 1. 信息内容

**两个阶段必须分清**

| 阶段 | 产生者 | 产物 | 是否可信 |
|---|---|---|---|
| 工具调用意图 | 模型 | `tool_calls[{id, name, arguments}]` | **不可信**，只是建议 |
| 工具真实执行 | 服务端 `ToolRunner` | `ToolOutcome` + 数据库读写 + 日志 | 可信，有鉴权与校验 |

**链路**：

```text
客户端 agent.request
   │  type=agent.request, target={group,public}, payload={command:todo,...}
   ▼
MessageService ──► AgentService.handle_request ──► parse + authorize ──► 建任务(task_xxx)
   │
   ▼  _execute：构造 system/user 消息
ChatModel.complete(tools=[...]) ──► 第 1 轮：tool_calls=[get_chat_history]
   │
   ▼  ToolRunner.execute
resolve_scope（授权）→ validate_arguments（Schema）→ asyncio.to_thread(handler)
   │        └─ Database.get_group_history(...) → SQLite 真实行
   ▼
回填 {"role":"tool","content":<JSON 结果>} → 第 2 轮：tool_calls=[get_group_members]
   │
   ▼  同上，执行、回填
第 3 轮：无 tool_calls，返回最终文本
   │
   ▼
_finalize（待办 JSON→结构化）→ 持久化 Agent 消息 → 广播 agent.response
   │
   ▼
logstore：agent_tasks + agent_tool_calls（task_id 关联）
```

### 2. 具体要求

**（1）完整调用记录（真实运行，`task_f0a750058c`，待办任务）**

| 环节 | 实际内容 |
|---|---|
| 请求触发 | `{"type":"agent.request","request_id":"agent-todo-…","target":{"type":"group","id":"public"},"payload":{"command":"todo","content":"@Agent 提取待办事项"}}` |
| 模型第 1 轮 | `tool_calls=[{"id":"call_…","name":"get_chat_history","arguments":{"limit":60}}]` |
| 权限检查 | `ToolContext(scope=group:public, requester=u_…alice)`，`resolve_scope` 通过 |
| 函数执行 | `asyncio.to_thread(_tool_get_chat_history)` → `db.get_group_history("public", limit=60)` |
| 数据库结果 | 5 行真实消息，`digest=a49f438ca0f7e46d`，耗时 0 ms |
| 模型第 2 轮 | `tool_calls=[{"name":"get_group_members","arguments":{}}]` |
| 第二次执行 | 3 名成员（alice/bob/carol），`digest=07c70ddbb74df34b` |
| 模型第 3 轮 | 返回 JSON（title/summary/todos） |
| 服务端后处理 | 校验 4 条待办 → 转为可读文本 + `payload.todos` |
| 模型最终回复 | 见 M5-04 的待办样例 |
| 任务指标 | 3581 ms，2 轮工具交互（3 次模型调用），2 次工具执行 |

**（2）调用时序图**

```text
客户端        MessageService      AgentService        ChatModel        ToolRunner        SQLite
  │                │                   │                 │                │               │
  │ agent.request  │                   │                 │                │               │
  ├───────────────►│  handle_message   │                 │                │               │
  │                ├──────────────────►│ parse/authorize │                │               │
  │                │                   ├────────────────►│ complete(轮1)  │               │
  │                │                   │◄──tool_calls────┤                │               │
  │                │                   ├────────────────────────────────►│ execute       │
  │                │                   │                 │                ├──────────────►│
  │                │                   │                 │                │◄──rows───────┤
  │                │                   │◄─────result+log─────────────────┤               │
  │                │                   ├────────────────►│ complete(轮2)  │               │
  │                │                   │◄──tool_calls────┤                │               │
  │  agent.status  │                   ├────────────────────────────────►│ execute       │
  │◄───────────────┼───────────────────┤                 │                │               │
  │                │                   ├────────────────►│ complete(轮3)  │               │
  │                │                   │◄────final text──┤                │               │
  │                │                   ├──insert_group_message(Agent)─────┼──────────────►│
  │  agent.response│◄──────────────────┤ send_to_user(群成员)              │               │
```

**（3）关键代码**：`AgentService._execute`（轮次循环 + 回填）、`ToolRunner.execute`（校验 → 授权 → 执行 → 日志）。

### 3. 设计时遇到的问题与解决方案

**问题 1：模型"给出意图"但服务端没有真执行**
- 现象：第一版把模型的 `tool_calls` 直接当结果拼进回复，等于模型自说自话。
- 根因：混淆了"意图"与"执行"。
- 解决：`tool_calls` 只作为输入，必须经过 `ToolRunner.execute`；`tool` 消息的内容永远来自执行结果（含 `digest`、`row_count`）。
- 验证：`payload.tool_calls[].row_count` 与数据库行数一致（8/2/5/3 等）。

**问题 2：工具参数不是合法 JSON**
- 现象：模型偶尔返回 `arguments: "{limit: 5}"`（缺引号）。
- 解决：`ToolCallRequest.parse_error` 记录解析失败原因；`execute(precheck_error=...)` 直接生成 `TOOL_ARGUMENTS_INVALID` 结果并写日志，模型下一轮可纠正，任务不中断。
- 验证：`tests/test_agent_tools.py` 的 `precheck` 路径与 `TOOL_ARGUMENTS_INVALID` 断言。

**问题 3：返回值格式错误导致模型误读**
- 现象：早期直接把 `list[dict]` 作为工具内容返回，OpenAI 协议要求 `content` 是字符串，部分实现会报错。
- 解决：统一 `json.dumps(outcome.payload, ensure_ascii=False)`，并固定 `status/code/message` 外壳。
- 验证：远端模型能正确引用 `message_id` 与 `created_at`。

**问题 4：模型没有正确使用工具结果**
- 现象：工具已返回 4 条消息，模型仍写"没有找到相关记录"。
- 解决：提示词要求"先直接回答，再列出所依据的消息（发送者 + 时间）"，并要求引用 `message_id`；工具结果里同时给 `sender` 与 `created_at`，降低误读。
- 验证：问答任务输出包含 `（消息 ID：msg_…）`，可直接核对。

---

## M6-03 工具调用权限控制

### 1. 信息内容

**调用者身份如何确定**：`session.user_id`（TCP 连接登录态）→ `AgentService` 鉴权 → 写入 `ToolContext.requester_id`。模型提供的任何身份字段都不参与判定。

**限制维度**

| 维度 | 限制方式 |
|---|---|
| 会话 | 群任务只能读该群；私聊任务只能读"自己与对方"的双向消息 |
| 数据量 | `limit ≤ 100`（历史）/`≤ 50`（检索），服务端还会二次 `min()` |
| 操作类型 | 4 个工具白名单；唯一的写操作 `save_summary` 只写本会话 |
| 参数 | `additionalProperties: false`，禁止未声明参数；`owner` 必须在成员表 |

**哪些参数由可信服务端生成**：`scope_type`、`scope_id`、`task_id`、`requester_id`、`group_members`、时间戳、`message_id`。

**不能只依赖提示词**：提示词只是第一道约束；真正的边界在 `resolve_scope()` 与 `_authorize()`。即使模型被注入文本说服去读别的群，工具层也会拒绝并记日志。

### 2. 具体要求

**（1）授权策略表**

| 请求者 | 目标 | 结果 |
|---|---|---|
| 群成员 | 本群 | 允许 |
| 群成员 | 其他群 | `TOOL_SCOPE_DENIED`（工具层）/`PERMISSION_DENIED`（请求层） |
| 非群成员 | 该群 | `PERMISSION_DENIED`，任务不创建 |
| 私聊参与者 | 与对方的会话 | 允许 |
| 任意用户 | 第三方私聊 | `PERMISSION_DENIED`（`_authorize` 判 `peer != self` 且目标必须存在；查询历史时 `get_private_history` 只按 `(self, peer)` 过滤） |
| 任意用户 | `user:<自己>` | `PERMISSION_DENIED` |

**（2）权限检查代码**

```python
# 请求层
if not self.db.is_group_member(request.scope_id, session.user_id):
    raise AgentPermissionError("你不是该群组成员，无法对该群聊使用 Agent")

# 工具层
def resolve_scope(ctx, arguments):
    if ctx.scope_type == "group":
        if arguments.get("peer_id"):
            raise ToolScopeDenied("当前任务范围是群聊，不能读取私聊记录")
        requested = arguments.get("group_id")
        if requested and _normalize_scope_value(requested) != ctx.scope_id:
            raise ToolScopeDenied(f'只能读取当前任务授权的群聊（group_id="{ctx.scope_id}"）')
        return "group", ctx.scope_id
```

**（3）合法/非法访问测试**

| 类型 | 用例 | 结果 |
|---|---|---|
| 合法 | alice 总结 `public` | ✅ 2 次工具：历史 `rows=4` + 成员 `rows=3` |
| 合法 | alice 检索 `M6-VERIFY-…` | ✅ `rows=2` |
| 合法 | alice 待办（读历史 + 成员） | ✅ 2 次工具：历史 `rows=5` + 成员 `rows=3` |
| 非法 | bob 总结 carol 的私密群 | ✅ `PERMISSION_DENIED` |
| 非法 | 群任务里传 `peer_id` | ✅ `TOOL_SCOPE_DENIED` |
| 非法 | 私聊任务里传 `group_id` | ✅ `TOOL_SCOPE_DENIED` |
| 非法 | 伪造其他群 `group_id` | ✅ `TOOL_SCOPE_DENIED` |
| 非法 | `limit=5000` | ✅ `TOOL_ARGUMENTS_INVALID: 参数 limit 不能大于 100` |
| 非法 | 未注册工具 | ✅ `TOOL_UNKNOWN: 未注册的工具: drop_all_tables` |

### 3. 设计时遇到的问题与解决方案

**问题 1：用户伪造会话 ID**
- 现象：客户端把 `target.id` 改成别的群，服务端第一版直接用它去查库。
- 解决：`target.id` 只用于**定位**，随即用 `session.user_id` 做成员校验；工具层再校验一次。两道关卡独立，任一处漏掉都不会越权。
- 验证：`test_non_member_is_denied`（任务表为空，说明请求层就挡住了）。

**问题 2：非群成员访问群聊记录**
- 现象：通过 `chat.history` 或 Agent 都能尝试读群历史。
- 解决：`MessageService._get_history` 与 `AgentService._authorize` 都判 `is_group_member`；工具层第三次校验。
- 验证：e2e 第 8 项 PASS。

**问题 3：模型越权请求（把 `group:public` 写进 `group_id`）**
- 现象与修复见 M5-06 问题 1：归一化前缀但**不放宽**，并在错误信息里回显正确 ID，让模型自我纠正。
- 验证：`test_client_style_prefix_is_normalized_not_bypassed`。

**问题 4：责任人越权写入**
- 现象：`save_summary` 接受任意 `owner`，等于让模型往数据库写不存在的用户。
- 解决：用 `ToolContext.group_members` 过滤，未知 owner 置 `null` 并回传 `dropped_owners`。
- 验证：`test_save_summary_persists_and_rejects_fabricated_owner`。

---

## M6-04 工具执行日志与可观察性

### 1. 信息内容

**记录哪些字段**

`agent_tasks`（一次任务一行）：`task_id`、`request_id`、`requester_id/name`、`scope_type/id`、`command`、`instruction`、`model`、`status`、`started_at`、`finished_at`、`duration_ms`、`rounds`、`tool_call_count`、`output_chars`、`error_code`、`error_message`。

`agent_tool_calls`（一次工具执行一行）：`call_id`、`task_id`、`seq`、`round`、`tool_name`、`arguments_json`、`effective_arguments_json`、`execution_context_json`、`status(ok/denied/error)`、`error_code`、`error_message`、`duration_ms`、`row_count`、`result_digest`、`result_preview`、`result_json`、`created_at`。

- `arguments_json`：模型传入的原始参数，保留空对象、未归一化的范围及输入值。
- `effective_arguments_json`：通过校验和授权后，真正传给工具 handler 的参数快照，包含默认值和归一化结果。例如历史查询的 `limit=30`、授权 `scope_type/scope_id`、`requester_id`，搜索词去空白、可选时间条件，以及摘要写入前清洗后的标题、正文和待办。校验、授权、准备参数阶段被拒绝的调用没有进入 handler，该列为 `NULL`。
- `execution_context_json`：该次执行使用的完整 `ToolContext`，包括任务、请求者、授权会话及成员上下文。
- `result_json`：完整的 `ToolOutcome.payload`，与随后回填给模型的对象一致，成功、拒绝、参数错误和内部错误均记录；不在日志层截断。历史查询本身对单条消息正文的 800 字符序列化规则保持不变。

现有数据库在 `AgentLogStore.ensure_schema()` 中自动补列；历史行新列保持 `NULL`，不会从当前消息表猜测或回填过去的执行结果。需要更新并重启服务端后，新调用才会有完整记录。

`agent_summaries`：`summary_id`、`scope_type/id`、`task_id`、`created_by`、`title`、`content`、`todos_json`、`created_at`。

**如何关联同一次任务**：所有工具行都带 `task_id`，`agent.response.payload.task_id` 也回给客户端；`seq` 保证同任务内顺序；`round` 标明属于第几轮模型交互。

**预览与完整结果**：`result_preview` 只存前 200 字符供快速查看，`result_json` 保存完整实际返回，指纹由同一个返回对象计算。匿名消息沿用工具返回中的匿名昵称和空 `sender_id`。`AGENT_API_KEY` 不属于执行参数或 `ToolContext`，不写入工具日志（`config.describe()` 只输出 `api_key_configured: true/false`）。

### 2. 具体要求

**（1）建表语句**（`AgentLogStore.ensure_schema()`，与业务同库，随 `AgentLogStore` 初始化执行）

```sql
CREATE TABLE IF NOT EXISTS agent_tasks (
    task_id TEXT PRIMARY KEY, request_id TEXT,
    requester_id TEXT NOT NULL, requester_name TEXT NOT NULL,
    scope_type TEXT NOT NULL CHECK(scope_type IN ('group','user')),
    scope_id TEXT NOT NULL, command TEXT NOT NULL, instruction TEXT NOT NULL,
    model TEXT, status TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT,
    duration_ms INTEGER, rounds INTEGER NOT NULL DEFAULT 0,
    tool_call_count INTEGER NOT NULL DEFAULT 0, output_chars INTEGER NOT NULL DEFAULT 0,
    error_code TEXT, error_message TEXT);

CREATE TABLE IF NOT EXISTS agent_tool_calls (
    call_id TEXT PRIMARY KEY, task_id TEXT NOT NULL, seq INTEGER NOT NULL, round INTEGER NOT NULL,
    tool_name TEXT NOT NULL, arguments_json TEXT NOT NULL,
    effective_arguments_json TEXT, execution_context_json TEXT,
    status TEXT NOT NULL CHECK(status IN ('ok','denied','error')),
    error_code TEXT, error_message TEXT, duration_ms INTEGER NOT NULL DEFAULT 0,
    row_count INTEGER, result_digest TEXT, result_preview TEXT, result_json TEXT, created_at TEXT NOT NULL,
    FOREIGN KEY(task_id) REFERENCES agent_tasks(task_id) ON DELETE CASCADE);

CREATE INDEX IF NOT EXISTS idx_agent_tool_calls_task ON agent_tool_calls(task_id, seq);
```

**（2）写入代码**

```python
# ToolRunner._execute_and_log 末尾（执行和落库在同一工作线程完成）
self.logstore.log_tool_call(
    task_id=ctx.task_id, seq=seq, round_index=round_index, tool_name=tool_name,
    arguments=raw_arguments, effective_arguments=effective_arguments,
    execution_context=execution_context, status=status, duration_ms=outcome.duration_ms,
    result=outcome.payload, row_count=outcome.row_count,
    error_code=outcome.error_code, error_message=outcome.error_message)
```

**（3）一次完整执行记录**（`docs/evidence/deepseek-run.json`）

```json
{
  "call_id": "call_f22a2046dc1b",
  "task_id": "task_791cd11330",
  "seq": 1, "round": 1,
  "tool_name": "get_chat_history",
  "arguments_json": "{\"group_id\": \"public\", \"limit\": 30}",
  "status": "ok", "error_code": null, "error_message": null,
  "duration_ms": 0, "row_count": 4,
  "result_digest": "ee70aa6a8348f769",
  "result_preview": "{\"status\":\"ok\",\"scope\":{\"type\":\"group\",\"id\":\"public\"},\"count\":4,\"messages\":[{\"message_id\":\"msg_a89b349a…\",\"sender\":\"alice_838ae9\",…",
  "created_at": "2026-11-17T04:41:44Z"
}
```

**（4）按任务查调用链**

```python
agent.logstore.list_tool_calls(task_id)      # 按 seq 升序
agent.logstore.list_tasks(limit=20)          # 最近任务
```

**（5）Ubuntu 只读查看最近三次真实调用**

在服务端项目根目录执行，数据库路径沿用 `CHATROOM_DB_PATH`。命令中的 Conda SQLite 路径可按安装位置调整：

```bash
"$CONDA_PREFIX/bin/sqlite3" -readonly -line "${CHATROOM_DB_PATH:-data/chatroom.db}" "
SELECT call_id, task_id, seq, tool_name, arguments_json,
       effective_arguments_json, execution_context_json,
       status, duration_ms, row_count, result_json,
       result_digest, error_code, error_message, created_at
FROM agent_tool_calls
ORDER BY created_at DESC, rowid DESC
LIMIT 3;"
```

按 `created_at` 倒序，同秒内按 SQLite 行插入顺序倒序，取三次工具调用（不是三个任务）。时间为 UTC。

### 3. 设计时遇到的问题与解决方案

**问题 1：日志缺失，无法证明"真的查了库"**
- 现象：第一版只打 `logger.info`，进程重启就没了，答辩时无法回溯。
- 解决：改为**落库**（与业务同库同事务上下文），并把 `result_digest`（结果规范化 JSON 的 SHA-256 前 16 位）写进去，可用来比对"同一查询是否返回同一批数据"。
- 验证：`test_log_contains_digest_and_row_count`。

**问题 2：难以追踪调用链**
- 现象：多个客户端并发触发，日志混在一起。
- 解决：`task_id` + `seq` + `round` 三元组；`agent.response` 也带 `task_id`，客户端/答辩可从回复反查每一次工具。
- 验证：e2e 输出了 6 个任务的 10 条工具记录（7 条成功 + 3 条越权/非法探针），按 `task_id` 可完全分组。

**问题 3：重复记录**
- 现象：早期 `execute` 被重试逻辑调用两次，写了两行日志。
- 解决：日志只在 `_execute_and_log` 的真实执行路径末尾写一次；模型层面的重试是新的 `seq`，天然区分。等待协程被超时取消后，已启动的工作线程仍会在工具执行结束时保存完整结果。

**问题 4：敏感内容写入日志**
- 当前日志按审计需求保存完整实际工具返回；`preview` 仍截断 200 字符，仅用于快速检索。匿名化规则沿用实际工具输出；密钥类配置不进入执行上下文或日志；`describe()` 只输出布尔标记。
- 未做：日志文件轮转与保留期（SQLite 单库，容量随消息量线性增长），属于已知限制。

---

## M6-05 工具调用的正确性验证

### 1. 信息内容

**核心命题**：证明 Agent 输出的聊天事实来自数据库，而不是预设文本或模型编造。

**验证设计（四步交叉）**

1. **写入唯一标识**：客户端发送 `联调验证用消息，唯一标识 M6-VERIFY-xxxxxxxx`（随机 8 位十六进制）；
2. **触发 Agent 读取**：发送 `@Agent M6-VERIFY-xxxxxxxx 这条消息是谁发的？`；
3. **核对工具日志**：`search_messages` 的 `status=ok`、`row_count≥1`、`result_digest` 有值；
4. **核对数据库**：直接 `SELECT … LIKE '%M6-VERIFY-xxxxxxxx%'`，确认原始行存在且 `sender_id` 是 alice；
5. **核对模型输出**：回复必须包含该标识与发送者，并给出 `message_id`。

**关键点：排除"Agent 自己复述"造成的假阳性**——Agent 的回复也会入库，后续检索会命中它。因此交叉验证时按 `sender_username != 'Agent'` 过滤，只认人类发送的原始行。

### 2. 具体要求

**（1）实测结果**（`docs/evidence/deepseek-run.log`，真实 DeepSeek）

```text
[PASS] 问答命中数据库中的唯一标识
       这条消息是 **alice_838ae9** 发的。
       依据：- alice_838ae9，2026-11-17T04:41:43Z：“联调验证用消息，唯一标识 M6-VERIFY-43434671”
       （message_id: msg_a89b349af02b42f697a7e4bb6ecd122d）

[PASS] 数据库中存在该唯一标识消息（排除 Agent 自身的复述）
       {"total_matches": 4, "human_matches": 1, "message_id": "msg_a89b349af02b42f697a7e4bb6ecd122d"}

[PASS] 工具调用日志已落库（可追踪调用链）
       {"count": 10, …}
```

**（2）交叉验证 SQL**

```sql
SELECT m.message_id, u.username, m.content, m.created_at
FROM messages m JOIN users u ON u.user_id = m.sender_id
WHERE m.group_id = 'public' AND m.content LIKE '%M6-VERIFY-43434671%'
ORDER BY m.created_at DESC, m.rowid DESC;
```

**（3）工具结果指纹**：`result_digest` 由 `sha256(规范化 JSON)[:16]` 生成，可比较"两次相同查询是否返回一致数据"。

**（4）测试脚本**：`tools/e2e_agent_check.py`（17 项检查，含唯一标识验证），可重复运行，每次生成新的随机标识。

### 3. 设计时遇到的问题与解决方案

**问题 1：检索结果过期 / 缺少最新消息**
- 现象：`search_messages` 按 `ORDER BY created_at DESC` 取「最新 N 条」，同一秒内多条消息时，`created_at` 相同导致顺序不稳定，最新一条可能不在前 N 条里。
- 解决：与 M5-03 问题 1 同一修复——二级排序键改为 `rowid`，保证"后写入的排后面"。
- 验证：修复前 `test_agent_tools` 的检索用例偶发失败；修复后稳定，e2e 每次都能命中刚写入的标识。

**问题 2：模型未引用真实结果**
- 现象：模型回答正确但没给出依据，无法证明来自数据库。
- 解决：提示词要求"先直接回答，再列出依据（发送者 + 时间 + message_id）"；`search_messages` 的返回里就带这些字段，模型直接引用即可。
- 验证：实测输出带 `（消息 ID：msg_…）`。

**问题 3：调用后结果与数据库不一致**
- 现象：Agent 回复里出现"11月20日"但数据库里是"11 月 20 日"（空格差异），人工比对容易误判。
- 解决：以 `message_id` + `digest` 为准，不做字符串相等比较；文档里的样例同时给出原始消息与 `message_id`。

**问题 4：假阳性（Agent 复述）**
- 现象：首轮修复后 `total_matches` 明显大于 `human_matches`，因为 Agent 的摘要在复述该标识。
- 解决：过滤 `sender_username == 'Agent'`，只统计人类消息；并在文档中显式说明该陷阱。

---

## 附：复现命令

```bash
# 离线自检（无需网络/Key，17 项）
python tools/e2e_agent_check.py

# 真实模型自检
export AGENT_PROVIDER=openai
export AGENT_API_BASE=https://api.deepseek.com/v1
export AGENT_MODEL=deepseek-chat
export AGENT_API_KEY=sk-...
python tools/e2e_agent_check.py --json docs/evidence/deepseek-run.json

# 单元测试
python -m unittest tests.test_agent_unit tests.test_agent_tools tests.test_agent_service -v
```
