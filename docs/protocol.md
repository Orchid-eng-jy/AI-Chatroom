# 聊天室通信协议

## 1. 协议概述

本项目采用：

- 传输层：TCP Socket
- 应用层：JSON
- 字符编码：UTF-8
- 消息边界：4 字节长度前缀
- 字节序：大端序（Big Endian）

协议用于客户端与服务端之间传输登录、聊天、用户列表、Agent 请求等消息。

---

## 2. TCP 消息帧格式

TCP 本身没有消息边界，因此本项目使用如下格式：

```text
+----------------------+----------------------+
| 4 字节消息长度       | JSON 消息体          |
| unsigned big-endian | UTF-8 编码           |
+----------------------+----------------------+
```

例如：

```text
[00 00 00 85][JSON 字符串字节]
```

前 4 字节表示 JSON 消息体的字节长度，不包括长度字段自身。

### 2.1 长度限制

```text
最小消息长度：1 字节
最大消息长度：1 MiB
```

如果消息长度超过 1 MiB，服务端应返回错误并关闭连接。

### 2.2 粘包与拆包处理

接收方必须：

1. 先读取 4 字节长度字段；
2. 根据长度读取完整 JSON 消息体；
3. 如果当前数据不足，则继续读取；
4. 如果一次读取到多个消息，则依次解析。

不得假设一次 `recv()` 恰好对应一条完整消息。

---

## 3. JSON 消息通用结构

除特殊情况外，所有应用层消息使用以下结构：

```json
{
  "version": 1,
  "type": "chat.send",
  "request_id": "8e7c2d9e-6a1a-4a2d-9f2d-001",
  "timestamp": "2026-11-16T10:00:00Z",
  "sender": {
    "user_id": "u001",
    "username": "alice"
  },
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "content": "大家好",
    "anonymous": false
  }
}
```

### 3.1 字段说明

| 字段 | 类型 | 必填 | 说明 |
|---|---|---:|---|
| `version` | integer | 是 | 协议版本，当前为 `1` |
| `type` | string | 是 | 消息类型 |
| `request_id` | string | 是 | 请求唯一 ID，用于匹配请求和响应 |
| `timestamp` | string | 是 | ISO 8601 格式时间 |
| `sender` | object | 否 | 发送者信息，由服务端确认 |
| `target` | object | 否 | 消息目标 |
| `payload` | object | 是 | 具体业务内容 |

### 3.2 时间格式

统一使用 UTC 时间：

```text
2026-11-16T10:00:00Z
```

### 3.3 请求 ID

客户端发送请求时生成 `request_id`，服务端响应时必须携带相同的 `request_id`。普通群聊和私聊在本机入队时生成编号，补发同一条消息时沿用原编号。服务器按发送账号和编号识别重试，返回原消息编号，避免重复保存或推送。编号相同但目标或内容不同会返回错误。

客户端的关键词、日期搜索复用 `chat.history`，输入为 `keyword`、`start_time`、`end_time` 与 `limit`。日期由客户端按本地日历转换成 UTC 起止时刻，查询仍受会话权限限制。响应的 `payload.has_more` 表示本次候选记录因 1 MiB 报文上限而被缩减，客户端可提示缩小搜索范围。单次最多返回最近 500 条匹配记录，普通历史同步默认取最近 100 条。

---

## 4. 消息目标格式

### 4.1 群聊目标

```json
{
  "type": "group",
  "id": "public"
}
```

### 4.2 私聊目标

```json
{
  "type": "user",
  "id": "u002"
}
```

### 4.3 无目标消息

登录、登出、错误等消息可以不包含 `target` 字段。

---

## 5. 客户端到服务端消息

## 5.1 用户注册

消息类型：

```text
auth.register
```

示例：

```json
{
  "version": 1,
  "type": "auth.register",
  "request_id": "req-000",
  "timestamp": "2026-11-16T10:00:00Z",
  "payload": {
    "username": "alice",
    "password": "example-password"
  }
}
```

注册成功后，服务端生成 `user_id` 并返回：

```json
{
  "version": 1,
  "type": "system.success",
  "request_id": "req-000",
  "timestamp": "2026-11-16T10:00:01Z",
  "payload": {
    "action": "auth.register",
    "user": {
      "user_id": "u_generated_by_server",
      "username": "alice"
    }
  }
}
```

服务端不得保存明文密码。当前临时实现使用内存存储和 PBKDF2 哈希，后续由用户管理模块替换为数据库存储。

---

## 5.2 用户登录

消息类型：

```text
auth.login
```

示例：

```json
{
  "version": 1,
  "type": "auth.login",
  "request_id": "req-001",
  "timestamp": "2026-11-16T10:00:00Z",
  "payload": {
    "account_number": "10000001",
    "password": "example-password"
  }
}
```

服务端成功响应：

```json
{
  "version": 1,
  "type": "system.success",
  "request_id": "req-001",
  "timestamp": "2026-11-16T10:00:01Z",
  "payload": {
    "action": "auth.login",
    "user": {
      "user_id": "u001",
      "username": "alice"
    }
  }
}
```

登录失败响应：

```json
{
  "version": 1,
  "type": "system.error",
  "request_id": "req-001",
  "timestamp": "2026-11-16T10:00:01Z",
  "payload": {
    "code": "AUTH_FAILED",
    "message": "用户名或密码错误"
  }
}
```

> 当前实验环境使用 TCP 明文传输，仅用于本地或受控网络。若后续启用 TLS，不修改应用层消息结构。

---

## 5.3 用户登出

消息类型：

```text
auth.logout
```

示例：

```json
{
  "version": 1,
  "type": "auth.logout",
  "request_id": "req-002",
  "timestamp": "2026-11-16T10:05:00Z",
  "payload": {}
}
```

---

## 5.4 发送群聊消息

消息类型：

```text
chat.send
```

示例：

```json
{
  "version": 1,
  "type": "chat.send",
  "request_id": "req-003",
  "timestamp": "2026-11-16T10:06:00Z",
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "content": "大家好"
  }
}
```

服务端广播时补充发送者信息：

```json
{
  "version": 1,
  "type": "chat.broadcast",
  "request_id": "req-003",
  "timestamp": "2026-11-16T10:06:01Z",
  "sender": {
    "user_id": "u001",
    "username": "alice"
  },
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "content": "大家好",
    "message_id": "msg-001"
  }
}
```

匿名群聊扩展字段：

```json
{
  "payload": {
    "content": "这是一条匿名群消息",
    "message_id": "msg-anon-001",
    "kind": "anonymous",
    "created_at": "2026-11-24T07:00:00Z"
  },
  "sender": {
    "user_id": "u001",
    "username": "香菇"
  }
}
```

客户端发送匿名群消息时，在 `chat.send.payload` 增加可选布尔字段 `anonymous=true`。服务端要求它仍必须是登录群成员；数据库保存真实 `sender_id` 和 `message_type='anonymous'`，但实时广播及历史返回对普通用户隐藏真实用户名。此限制只适用于普通群聊；`anonymous` 字段不能用于私聊，私聊界面也不提供匿名发送按钮。

---

## 5.5 发送私聊消息

消息类型：

```text
chat.private
```

示例：

```json
{
  "version": 1,
  "type": "chat.private",
  "request_id": "req-004",
  "timestamp": "2026-11-16T10:07:00Z",
  "target": {
    "type": "user",
    "id": "u002"
  },
  "payload": {
    "content": "你好，这是私聊消息"
  }
}
```

私信写入历史表和待投递表后，服务端向发送方确认。在线推送成功时 `delivery` 为 `sent`，对方离线或连接刚中断时为 `queued`。

```json
{
  "version": 1,
  "type": "system.success",
  "request_id": "req-004",
  "timestamp": "2026-11-16T10:07:01Z",
  "payload": {
    "action": "chat.private",
    "message_id": "msg_example",
    "delivery": "queued"
  }
}
```

收件人登录或重新连接后，服务器按写入顺序通过 `chat.private` 补发待投递消息，沿用原来的消息 ID 和发送时间。对包含 `receipt_requested: true` 的私信，客户端合并到会话后发送 `chat.private.received`，其中 `payload.message_id` 为原消息 ID。此回执无需响应，重复确认安全。服务端只清除当前认证收件人的待投递项，保留聊天历史。回执表示客户端收到，与用户是否读过无关。

### 5.5.1 消息撤回（M7 扩展）

客户端只能对本人发送的普通文本或匿名聊天消息发起撤回。服务器以当前已认证连接中的 `session.user_id` 作为操作者身份，不信任客户端提供的发送者 ID。消息发送时间距服务器当前时间不超过 120 秒（2 分钟）时允许撤回；Agent 回复和系统消息不支持撤回。

客户端请求：

```json
{
  "version": 1,
  "type": "chat.recall",
  "request_id": "recall-001",
  "timestamp": "2026-11-24T09:01:00Z",
  "payload": {
    "message_id": "msg_example"
  }
}
```

成功后，服务端向原会话参与者推送撤回事件：

```json
{
  "version": 1,
  "type": "chat.recalled",
  "request_id": "recall-001",
  "timestamp": "2026-11-24T09:01:01Z",
  "sender": {
    "user_id": "u001",
    "username": "alice"
  },
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "message_id": "msg_example",
    "content": "该消息已撤回",
    "created_at": "2026-11-24T09:00:00Z",
    "recalled_at": "2026-11-24T09:01:01Z"
  }
}
```

发起方另收到 `system.success`，其中 `payload.action` 为 `chat.recall`。历史查询仍返回该条记录，但正文替换为“该消息已撤回”，并附带 `is_recalled=1` 与 `recalled_at`；原正文不再通过聊天历史接口返回。若私聊消息尚在离线待投递队列中，撤回时会同时删除该投递项；若收件人在线，则实时收到撤回事件。收件人离线时，重新上线后通过历史同步看到撤回状态。

失败响应使用 `system.error`，错误码包括 `MESSAGE_NOT_FOUND`、`PERMISSION_DENIED`、`RECALL_EXPIRED` 和 `MESSAGE_NOT_RECALLABLE`。重复撤回按幂等请求处理，服务端返回成功并再次同步撤回状态。

首次给离线用户留言时可发送 `user.lookup`，请求参数为数字 `account_number`，成功响应包含 `user_id`、账号和公开资料。

---

## 5.6 查询在线用户

登录后查询 `user.list` 时，服务端在响应的 `payload` 中同时返回 `users`（在线用户）和 `private_contacts`（当前账号有过私聊的联系人）。每个私聊联系人含 `user_id` 与 `username`，对方离线时仍会出现。服务端根据已认证会话确定查询者。打开会话时客户端再通过 `chat.history` 读取双方记录。

消息类型：

```text
user.list
```

请求示例：

```json
{
  "version": 1,
  "type": "user.list",
  "request_id": "req-005",
  "timestamp": "2026-11-16T10:08:00Z",
  "payload": {}
}
```

响应示例：

```json
{
  "version": 1,
  "type": "user.list",
  "request_id": "req-005",
  "timestamp": "2026-11-16T10:08:01Z",
  "payload": {
    "users": [
      {
        "user_id": "u001",
        "username": "alice",
        "online": true
      },
      {
        "user_id": "u002",
        "username": "bob",
        "online": true
      }
    ]
  }
}
```

---

## 5.7 个人资料

客户端使用 `user.profile.get` 获取当前资料，使用 `user.profile.update` 修改资料：

```json
{
  "version": 1,
  "type": "user.profile.update",
  "request_id": "req-profile-001",
  "payload": {
    "display_name": "阿丽斯",
    "bio": "喜欢聊天和测试",
    "avatar_type": "preset",
    "avatar_key": "avatar_4",
    "avatar_data": ""
  }
}
```

头像分为预设头像和上传头像：

- `avatar_type=preset`：`avatar_key` 为 `avatar_1` 至 `avatar_12`。
- `avatar_type=upload`：`avatar_key` 为空，`avatar_data` 为压缩后的 PNG Base64。
- 昵称长度为 1～24 个字符，简介最多 200 个字符。
- 上传头像限制为约 300 KB 的 Base64 内容；客户端可将 PNG/JPG 缩放到 256×256 后转为 PNG。

登录、在线用户、私聊、群聊和历史消息返回中可携带 `display_name`、`bio`、`avatar_type`、`avatar_key` 和 `avatar_data`。匿名群消息的聊天气泡仍只展示匿名昵称，不展示真实头像或简介。

## 5.8 Agent 请求（M5/M6 已接入）

### 5.7.1 触发约定

只有 `agent.request` 会触发 Agent；`chat.send` 中以 `@Agent` 开头的文本仍按普通消息广播
（不会触发 Agent）。群聊 `agent.request` 被接受后，服务端把请求文本作为普通群消息保存并向群成员广播一次，再处理任务；私聊请求只发给请求者。服务端对 `payload.content` 中的 `@Agent` 前缀做归一化剥离。

### 5.7.2 请求报文

```json
{
  "version": 1,
  "type": "agent.request",
  "request_id": "req-006",
  "timestamp": "2026-11-16T10:09:00Z",
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "command": "summarize",
    "content": "@Agent 总结最近的聊天内容"
  }
}
```

| 字段 | 类型 | 必填 | 说明 |
|---|---|---:|---|
| `target.type` | string | 是 | `group` 或 `user` |
| `target.id` | string | 是 | 群组 ID，或私聊对方的 `user_id` |
| `payload.command` | string | 否 | `summarize` / `todo` / `ask`，缺省按文本推断 |
| `payload.content` | string | 是 | 最长 2000 字符，可带 `@Agent` 前缀 |

### 5.7.3 进度事件（服务端 → 请求者）

任务排队后服务端立即回一条进度事件，客户端据此显示"Agent 正在处理…"：

```json
{
  "version": 1,
  "type": "agent.status",
  "request_id": "req-006",
  "timestamp": "2026-11-16T10:09:00Z",
  "target": { "type": "group", "id": "public" },
  "payload": { "task_id": "task_791cd11330", "status": "running", "command": "summarize" }
}
```

### 5.7.4 成功响应

```json
{
  "version": 1,
  "type": "agent.response",
  "request_id": "req-006",
  "timestamp": "2026-11-16T10:09:05Z",
  "sender": { "user_id": "u_agent", "username": "Agent" },
  "target": { "type": "group", "id": "public" },
  "payload": {
    "content": "最近的聊天主要讨论了项目分工和测试安排。",
    "message_id": "msg_8f1c...",
    "created_at": "2026-11-16T10:09:05Z",
    "command": "summarize",
    "task_id": "task_791cd11330",
    "model": "deepseek-flash",
    "tool_calls": [
      {
        "tool": "get_chat_history",
        "status": "ok",
        "arguments": { "group_id": "public", "limit": 30 },
        "duration_ms": 0,
        "row_count": 8,
        "error_code": null
      }
    ],
    "todos": [],
    "usage": { "prompt_tokens": 2165, "completion_tokens": 190, "total_tokens": 2355 }
  }
}
```

字段说明：

| 字段 | 说明 |
|---|---|
| `payload.content` | 面向用户的最终文本（≤4000 字符） |
| `payload.message_id` | 群聊时是持久化后的消息 ID；私聊时不落库，客户端用 `agent:<request_id>` 占位 |
| `payload.tool_calls[]` | 本次任务真实执行过的工具摘要，`status` 为 `ok`/`denied`/`error` |
| `payload.todos[]` | `command=todo` 时的结构化待办 `{task, owner, deadline, source_message_id}` |
| `payload.task_id` | 与服务端 `agent_tasks` 表关联，可反查全部工具日志 |

私聊场景（`target.type=user`）的响应 `target.id` 固定为**请求者本人**，客户端据此定位会话。

私聊 Agent 扩展入口：客户端会话键为 `dm:u_agent`。选择该会话后直接发送问题，客户端把 `target={"type":"user","id":"u_agent"}` 和正文放入 `agent.request`；不要求正文以 `@Agent` 开头。首轮可无聊天历史，Agent 以问答方式回答，响应只投递给请求者，不会广播到群聊。私聊界面隐藏匿名发送按钮。

### 5.7.5 失败响应

```json
{
  "version": 1,
  "type": "system.error",
  "request_id": "req-006",
  "timestamp": "2026-11-16T10:09:40Z",
  "payload": {
    "code": "AGENT_UNAVAILABLE",
    "message": "Agent 任务失败。普通聊天不受影响，可继续发送消息。",
    "task_id": "task_397404537a"
  }
}
```

Agent 相关错误码：

| 错误代码 | 含义 |
|---|---|
| `AGENT_BUSY` | 同一会话已有未完成的 Agent 任务 |
| `AGENT_UNAVAILABLE` | 模型不可用，或连续失败触发熔断 |
| `AGENT_TIMEOUT` | 任务超过 40 秒未完成 |
| `AGENT_FAILED` | 轮次/工具预算耗尽、输出不可用等 |
| `TOOL_SCOPE_DENIED` | 工具请求越过了授权会话范围 |
| `TOOL_ARGUMENTS_INVALID` | 工具参数不符合声明 |
| `TOOL_UNKNOWN` | 模型请求了未注册的工具 |
| `VIP_REQUIRED` | 非 VIP 用户使用了消息样式 |

> 详细设计与实测记录见 [M5 文档](m5-agent-core.md) 与 [M6 文档](m6-agent-tools.md)。

---

## 5.8 VIP 消息样式（M7）

只有服务端标记为 VIP 的用户才能在 `chat.send` / `chat.private` 的 `payload` 中带 `style`。
样式是**结构化枚举**，不接受自由字符串（防注入），服务端归一化后落库并在广播、历史中回放。

### 5.8.1 请求

```json
{
  "version": 1,
  "type": "chat.send",
  "request_id": "req-201",
  "target": { "type": "group", "id": "public" },
  "payload": {
    "content": "这是 VIP 的渐变消息",
    "style": { "color": "violet", "effects": ["gradient", "bold"] }
  }
}
```

| 字段 | 类型 | 必填 | 取值 |
|---|---|---:|---|
| `style.color` | string | 是 | 调色板名称（`rose`/`orange`/`amber`/`green`/`teal`/`blue`/`violet`/`pink`/`slate`/`gold`）或严格的 `#RRGGBB` |
| `style.effects` | array | 否 | 可多选：`bold`/`italic`/`glow`/`gradient`，空数组表示仅彩色 |
| `style.effect` | string | 否 | 旧版单值字段，仍兼容；`normal` 等价于 `effects: []` |

其它字段一律拒绝（`payload.style 含未知字段`），颜色不是白名单格式也拒绝。

### 5.8.2 广播与私聊

```json
{
  "version": 1,
  "type": "chat.broadcast",
  "request_id": "req-201",
  "timestamp": "2026-11-24T09:30:00Z",
  "sender": { "user_id": "u_...", "username": "vipdemo" },
  "target": { "type": "group", "id": "public" },
  "payload": {
    "content": "这是 VIP 的渐变消息",
    "message_id": "msg_...",
    "created_at": "2026-11-24T09:30:00Z",
    "style": { "color": "#7C3AED", "effects": ["bold", "gradient"] }
  }
}
```

`chat.private` 的 `payload.style` 结构相同；离线补投（`replay_private`）与 `chat.history` 也会带回同样结构。

### 5.8.3 错误

| 错误代码 | 触发条件 |
|---|---|
| `VIP_REQUIRED` | 非 VIP 用户提交了 `style`（消息不会被写入或广播） |
| `INVALID_MESSAGE` | 颜色不合法、效果不在枚举内、含未知字段 |

登录响应中的 `payload.user.vip` 告知客户端是否展示样式面板：

```json
{"version":1,"type":"system.success","request_id":"req-001","timestamp":"…",
 "payload":{"action":"auth.login","user":{"user_id":"u_…","username":"vipdemo","vip":true}}}
```

> 设计与验证记录见 [M7 文档](m7-vip-style.md)。

---

## 6. 服务端系统消息

## 6.1 用户上线

```json
{
  "version": 1,
  "type": "system.user_joined",
  "request_id": "event-001",
  "timestamp": "2026-11-16T10:10:00Z",
  "payload": {
    "user": {
      "user_id": "u003",
      "username": "charlie"
    }
  }
}
```

## 6.2 用户离线

```json
{
  "version": 1,
  "type": "system.user_left",
  "request_id": "event-002",
  "timestamp": "2026-11-16T10:11:00Z",
  "payload": {
    "user": {
      "user_id": "u003",
      "username": "charlie"
    },
    "reason": "connection_closed"
  }
}
```

---

## 7. 错误响应

统一使用：

```text
system.error
```

格式：

```json
{
  "version": 1,
  "type": "system.error",
  "request_id": "原请求 ID",
  "timestamp": "2026-11-16T10:12:00Z",
  "payload": {
    "code": "错误代码",
    "message": "面向用户的错误描述",
    "details": {}
  }
}
```

错误代码建议：

| 错误代码 | 含义 |
|---|---|
| `INVALID_MESSAGE` | 消息格式错误 |
| `INVALID_JSON` | JSON 解析失败 |
| `MESSAGE_TOO_LARGE` | 消息超过大小限制 |
| `AUTH_REQUIRED` | 尚未登录 |
| `AUTH_FAILED` | 登录失败 |
| `USERNAME_EXISTS` | 用户名已经存在 |
| `INVALID_CREDENTIALS` | 用户名或密码格式不符合要求 |
| `ALREADY_AUTHENTICATED` | 当前连接已经登录 |
| `USER_OFFLINE` | 目标用户不在线 |
| `TARGET_NOT_FOUND` | 目标不存在 |
| `PERMISSION_DENIED` | 没有权限 |
| `UNSUPPORTED_TYPE` | 不支持的消息类型 |
| `INTERNAL_ERROR` | 服务端内部错误 |
| `AGENT_BUSY` | 同会话已有 Agent 任务在执行 |
| `AGENT_UNAVAILABLE` | Agent 模型不可用或已熔断 |
| `AGENT_TIMEOUT` | Agent 任务超时 |
| `AGENT_FAILED` | Agent 任务执行失败 |
| `TOOL_SCOPE_DENIED` | 工具请求越过授权范围 |
| `TOOL_ARGUMENTS_INVALID` | 工具参数不合法 |
| `TOOL_UNKNOWN` | 未注册的工具 |

---

## 8. 连接生命周期

客户端连接流程：

```text
1. 客户端建立 TCP 连接
2. 客户端发送 auth.login
3. 服务端验证用户身份
4. 登录成功后允许聊天
5. 客户端发送 chat.send 或其他请求
6. 客户端发送 auth.logout 或直接断开
7. 服务端清理连接资源
8. 服务端广播 system.user_left
```

未登录客户端只允许发送：

```text
auth.login
```

其他消息应返回：

```text
AUTH_REQUIRED
```

---

## 9. 断线处理要求

服务端必须处理：

- 客户端正常退出
- 客户端异常关闭
- TCP 连接被重置
- 客户端发送非法消息
- 客户端长时间无响应
- 服务端向已断开客户端发送消息失败

断线后必须：

1. 从在线用户表移除；
2. 释放 `reader` 和 `writer`；
3. 记录断线日志；
4. 通知其他在线用户；
5. 不影响其他客户端正常通信。

---

## 10. 安全与校验要求

客户端发送的以下字段不能直接信任：

```text
sender
user_id
username
timestamp
```

服务端应根据当前连接会话重新设置发送者信息。

服务端必须校验：

- `version`
- `type`
- `request_id`
- `payload`
- 消息长度
- 用户登录状态
- 私聊目标是否存在
- Agent 请求权限

---

## 11. 协议扩展规则

新增消息类型时：

1. 不修改已有消息字段含义；
2. 新增类型使用新的 `type`；
3. 业务数据放入 `payload`；
4. 在本文件补充请求和响应示例；
5. 需要破坏兼容时升级 `version`；
6. 客户端遇到未知消息类型时应记录日志，而不是直接崩溃。

扩展消息示例：

```text
chat.recall
chat.image
chat.history
agent.todo
system.ping
system.pong
```

---

## 12. 当前版本

```text
协议版本：1
最大消息体：1 MiB
默认服务端地址：127.0.0.1
默认服务端端口：8888
```

---

### 好友与通知

这些请求均须登录，身份从 TCP 会话取得；客户端不能指定操作者。沿用版本 1 的报文信封、4 字节长度前缀和 `request_id` 应答关联。

`auth.login` 使用 `payload.account_number` 和 `password`，服务端只精确匹配数字账号。兼容旧信封的 `username` 字段时，其值也必须为数字账号，不允许按昵称或旧用户名查找。注册响应始终携带 `account_number`，新客户端自动使用该账号登录。

- `group.invite`：`payload={"group_id":"g_...","account_number":"10000002"}`，也可用 `user_id` 精确指定受邀者。仅当前群成员可以邀请；重复待处理邀请幂等。返回 `system.success`、`action=group.invite` 和 `invitation_id`。创建邀请不会立即加入群聊。
- `group.invite.respond`：`payload={"invitation_id":"i_...","accept":true}`。仅受邀者能同意或拒绝；同意时原子地建立群成员关系，返回 `group` 资料，重复同一决定不重复发送入群通知。
- 群邀请使用 `kind=group_invitation` 通知，`data` 包含 `invitation_id`、`group_id`、`group_name`、`peer`、`direction` 和 `status`。邀请与处理结果均存储在服务端，离线期间也可接收。
- 在线好友申请和群邀请通过 `notification.push` 直接推送完整通知和 `unread_count`，其信封 `request_id` 为空字符串。好友关系／群名单变化继续通过 `social.changed` 同步。客户端在打开通知页、重连及在线每 20 秒查询持久化记录；较早的列表响应不得覆盖更新的推送通知。

- `friend.list`：`payload={"offset":0}`，返回 `friends`（每页最多 200 位）及 `next_offset`。只返回申请通过的双向好友，不从在线名单或私聊记录推导。
- `friend.request`：`payload={"user_id":"u_...","message":"你好"}`，或使用 `account_number` 传数字账号。说明最多 200 字。自己、Agent、不存在的用户不能申请；重复的同向待处理申请幂等，反向待处理申请要求到通知中处理。
- `friend.respond`：`payload={"friend_request_id":"f_...","accept":true}`，`false` 表示拒绝。仅接收方可以处理。申请编号放在 `payload.friend_request_id`，与信封的 `request_id` 分开；同意后在一个事务内建立双向好友关系。
- `notification.list`：`payload={"offset":0}`，返回 `notifications`（每页最多 100 条）、`unread_count`、`next_offset`。仅查询当前账号的通知。`kind=friend_request` 的 `data` 包含 `request_id`、`direction=incoming/outgoing`、`status=pending/accepted/rejected`、`peer` 和申请说明；`kind=group` 包含 `group_id`、`group_name`、`action=welcome/created/joined`、操作者信息。
- `notification.read`：`payload={"notification_id":"n_..."}`，只标记当前账号拥有的这条通知，返回新的 `unread_count`。
- 写操作返回 `system.success`，其 `payload.action` 为对应请求类型。好友申请创建／决定后，通知对双方持久化；决定会重新标记双方通知为未读。在线相关用户收到完整的 `notification.push`；好友关系变化时另发 `social.changed`，客户端重新查询好友列表。离线用户下次登录查询即可获取通知。
- 创建群聊通知创建者，成员入群通知当前全部群成员；重复入群不重复通知。操作者在 `group.create/group.join` 成功响应后重新查询通知，其他在线群成员通过 `social.changed` 触发同步。新账号加入公共聊天室时收到欢迎通知。群通知不进入普通聊天记录。

先确认并冻结以下 5 项：

1. 使用 `4 字节大端长度 + JSON`
2. 默认端口为 `8888`
3. 用户 ID 是由服务端生成
4. 私聊目标使用 `user_id` 
5. 登录第一版就需要密码
