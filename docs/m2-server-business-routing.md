# 模块技术说明书

## 1. 模块基本信息

- 模块名称：M2 服务端业务与消息路由模块
- 负责人：成员 B
- 对应任务编号：M2；2.1 用户注册与登录、2.2 在线用户管理、2.3 一对一私聊、2.4 多人群聊、2.5 消息路由；信息收集项 M2-01 至 M2-06
- 模块功能：在 M1 提供的 TCP 连接、消息分帧和连接管理基础上，完成已登录用户的业务请求处理、用户和群组业务、私聊定向转发、群聊广播以及业务错误响应
- 开发语言与依赖：Python 3.10+；业务代码主要使用 Python 标准库 `asyncio`、`datetime`、`typing`；调用项目内部的 `server.connection_manager.ConnectionManager`；测试使用项目依赖 `pytest`
- 开发完成状态：用户注册/登录、在线用户、私聊、群聊、匿名群聊、群组、历史请求及 Agent 请求路由已实现
- 对外提供的接口：
  - `MessageRouter.dispatch(session, message)`
  - `MessageService.handle_message(session, message)`
  - `UserService.register(username, password)`
  - `UserService.authenticate(username, password)`
- 依赖的其他模块：
  - M1：`server.main`、`ClientSession`、`ConnectionManager` 和统一 JSON/TCP 协议；M2 不直接创建 Socket，也不负责拆包和底层发送
  - M4：通过 `Database` 完成用户、群组、群成员和消息数据的读写
  - M3：客户端按 `docs/protocol.md` 发送业务请求并展示响应
  - M5/M6：后续接入 Agent 请求处理和真实工具调用

## 2. 模块整体设计

### 2.1 设计目标与需求

1. 在不重写 M1 TCP 通信层的前提下，处理已认证用户的业务消息。
2. 使用服务端会话中的 `user_id` 和 `username` 识别消息发送者，不信任客户端自行填写的发送者身份。
3. 支持在线用户列表查询、私聊定向转发、群聊广播、群组创建和加入。
4. 对私聊目标和群聊成员身份进行检查，阻止无效目标和越权群聊操作。
5. 将网络收发、业务处理和数据访问分层，降低模块之间的耦合。
6. 对无效参数、未登录请求、目标不存在、权限不足和内部异常返回统一格式的错误消息。

### 2.2 模块内部架构

```mermaid
graph TD
    C[客户端] --> N[M1: server.main / TCP 接入]
    N --> P[M1: framing.py 读取 JSON]
    P --> A{是否为认证消息?}
    A -- 是 --> U[成员 B: UserService]
    U --> CM[M1: ConnectionManager 绑定在线会话]
    A -- 否 --> R[成员 B: MessageRouter]
    R --> S[成员 B: MessageService]
    S --> DB[M4: Database / SQLite]
    S --> CM
    CM --> O[目标客户端或群成员]
    S --> E[统一业务响应 / 错误响应]
    E --> N
```

### 2.3 关键对象与数据结构

#### 1）客户端会话对象

在线会话由成员 A 的 `ClientSession` 表示。成员 B 读取会话中的以下属性：

| 属性 | 含义 | 使用位置 |
|---|---|---|
| `session_id` | 当前 TCP 连接的唯一标识 | 由 M1 的 `ConnectionManager` 管理 |
| `user_id` | 登录后绑定的用户唯一标识 | 作为业务操作的可信发送者身份 |
| `username` | 当前登录用户名 | 构造私聊、群聊消息的 sender 字段 |

#### 2）应用层消息结构

M2 沿用 M1 的统一 JSON 格式，不重新定义 TCP 帧格式：

```json
{
  "version": 1,
  "type": "chat.private",
  "request_id": "req-private-001",
  "timestamp": "2026-11-16T10:00:00Z",
  "target": {
    "type": "user",
    "id": "u_123"
  },
  "payload": {
    "content": "你好"
  }
}
```

- `version`：协议版本；当前为整数 `1`。
- `type`：业务消息类型，例如 `user.list`、`chat.private`、`chat.send`。
- `request_id`：请求标识，业务响应会回传该值。
- `target`：目标对象，私聊使用 `type=user`，群聊使用 `type=group`。
- `payload`：业务参数；聊天消息正文放在 `content` 字段。
- `sender`：服务端向客户端推送消息时，根据当前 `session` 填写，不采用客户端提供的身份字段。

#### 3）消息类型

| 消息类型 | 方向 | 功能 | 当前状态 |
|---|---|---|---|
| `auth.register` | 客户端 → 服务端 | 注册账号 | 已由主程序调用成员 B 的 `UserService` |
| `auth.login` | 客户端 → 服务端 | 登录账号 | 已由主程序调用成员 B 的 `UserService`，并由 M1 绑定会话 |
| `auth.logout` | 客户端 → 服务端 | 退出登录 | 由 M1 主流程处理连接退出 |
| `user.list` | 客户端 → 服务端 | 查询在线用户 | 已实现 |
| `chat.private` | 客户端 → 服务端 | 发送私聊消息 | 已实现 |
| `chat.send` | 客户端 → 服务端 | 发送群聊消息 | 已实现 |
| `chat.broadcast` | 服务端 → 客户端 | 群聊广播 | 已实现 |
| `chat.history` | 客户端 → 服务端 | 查询私聊或群聊历史 | 已实现 |
| `group.create` | 客户端 → 服务端 | 创建群组 | 已实现 |
| `group.join` | 客户端 → 服务端 | 加入群组 | 已实现 |
| `group.list` | 客户端 → 服务端 | 查询当前用户加入的群组 | 已实现 |
| `agent.request` | 客户端 → 服务端 | 请求 Agent 处理 | 已接入；异步返回 `agent.status`、`agent.response` 或业务错误 |

### 2.4 主要执行流程

```text
客户端建立 TCP 连接
    ↓
M1 handle_client() 创建 ClientSession
    ↓
客户端发送 auth.register / auth.login
    ↓
M1 主流程调用成员 B 的 UserService
    ↓
注册数据写入 SQLite / 登录密码校验
    ↓
ConnectionManager.bind_user() 绑定 user_id 与 session
    ↓
客户端发送已登录业务消息
    ↓
MessageRouter.dispatch(session, message)
    ↓
MessageService.handle_message()
    ↓
权限检查、业务处理、必要时调用 Database
    ↓
调用 ConnectionManager 定向发送或广播
    ↓
返回业务响应或向客户端推送消息
```

### 2.5 使用的技术原理

- **分层设计**：M1 负责网络连接和传输；M2 负责业务规则和消息路由；M4 负责数据访问和持久化。
- **会话身份绑定**：登录成功后，服务端将用户 ID 绑定到会话；业务操作使用 `session.user_id` 确认发送者。
- **异步消息分发**：业务层使用 `async`/`await` 调用 M1 的异步连接接口；群聊利用 `asyncio.gather()` 并行发起成员投递。
- **权限验证**：私聊检查目标用户存在及在线状态；群聊发送和群聊历史查询检查当前用户是否为群成员。
- **统一错误响应**：异常和权限问题转换为 `system.error`，并尽可能保留原请求的 `request_id`。

### 2.6 业务时序图

#### 登录与在线状态绑定

```mermaid
sequenceDiagram
    participant C as 客户端
    participant M as M1主流程
    participant U as UserService
    participant DB as Database
    participant CM as ConnectionManager
    C->>M: auth.login(username,password)
    M->>U: authenticate()
    U->>DB: 查询用户和密码哈希
    DB-->>U: 用户记录
    U-->>M: UserRecord
    M->>CM: bind_user(session_id,user_id,username)
    CM-->>M: 绑定成功
    M-->>C: system.success
    M->>CM: broadcast(system.user_joined)
```

#### 私聊消息路由

```mermaid
sequenceDiagram
    participant A as 发送者 A
    participant R as MessageRouter
    participant S as MessageService
    participant DB as Database
    participant CM as ConnectionManager
    participant B as 接收者 B
    A->>R: chat.private(target=B)
    R->>S: handle_message()
    S->>DB: 检查 B 是否存在
    S->>CM: 查询在线用户
    S->>DB: insert_private_message()
    S->>CM: send_to_user(B, chat.private)
    CM-->>B: 推送私聊消息
    S-->>A: system.success
```

## 3. 详细功能说明

### 信息点：M2-01 服务端软件架构

1. **信息内容**：
   - 服务端采用分层结构：网络接入与协议解析层由 M1 提供；认证业务层使用成员 B 的 `UserService`；已登录业务请求由 `MessageRouter` 分发到 `MessageService`；数据访问层由 M4 的 `Database` 提供；在线连接和网络投递继续由 M1 的 `ConnectionManager` 负责。
   - M2 不直接操作 `StreamReader`、`StreamWriter` 或 Socket，业务代码只使用会话对象和连接管理接口。
2. **具体要求**：
   - 主要目录结构：

     ```text
     AI-Chatroom-main/
     ├── server/
     │   ├── main.py                  # M1 入口；接入 M2 认证和业务路由
     │   ├── client_session.py        # M1 客户端会话
     │   ├── connection_manager.py    # M1 在线连接映射及发送接口
     │   └── protocol/
     │       └── framing.py           # M1 JSON 分帧
     ├── member_b/
     │   ├── user_service.py          # M2 用户注册与登录业务
     │   ├── router.py                # M2 已登录业务消息分发
     │   ├── message_service.py       # M2 私聊、群聊、群组和历史查询业务
     │   ├── database.py              # M4 数据访问层
     │   └── tests/
     └── docs/
         └── m2-technical-spec.md
     ```

   - 完整调用链：
     1. `server.main.handle_client()` 从 M1 分帧模块读取完整 JSON 消息；
     2. `auth.register`、`auth.login`、`auth.logout` 由主流程中的认证分支处理，其中注册和密码校验调用成员 B 的 `UserService`；
     3. 登录成功后调用 `ConnectionManager.bind_user()`；
     4. 其他消息交给 `MessageRouter.dispatch(session, message)`；
     5. 路由器确认会话已登录后调用 `MessageService.handle_message()`；
     6. 业务服务按需调用 `Database` 和 `ConnectionManager`；
     7. 主流程负责将返回的响应通过当前 `ClientSession` 发回客户端。

   - 核心类及函数见第 5 节。
3. **设计时遇到的问题与解决方案**：
   - **业务层与 Socket 耦合**：业务服务不直接调用 Socket API，统一使用 `ConnectionManager.send_to_user()` 和 `ClientSession.send()` 等既有接口，避免重复实现 M1。
   - **认证逻辑与普通消息路由混杂**：认证请求保留在主流程的认证分支；已登录业务请求交给 `MessageRouter`，使职责更清晰。
   - **循环依赖风险**：`router.py` 依赖 `MessageService`，`MessageService` 依赖 `Database` 和 M1 的 `ConnectionManager`；数据层不反向导入业务层。
   - **接入边界**：独立提交 `member_b/` 文件夹时，完整项目还需要按 `INTEGRATION.md` 对 `server/main.py` 做必要接线，否则 TCP 主流程不会自动调用业务路由。

### 信息点：M2-02 注册、登录与身份管理

1. **信息内容**：
   - 用户注册时创建服务端生成的 `user_id`，格式为 `u_` 加 UUID 十六进制字符串。
   - 用户名长度为 2～24 个字符；用户名不允许空白字符，允许字母、数字、汉字以及点、下划线、短横线。
   - 密码长度为 6～128 个字符。
   - 用户名在数据库中设置 `UNIQUE COLLATE NOCASE`，避免仅大小写不同的重复账号。
   - 密码不以明文保存。每个用户生成 16 字节随机盐，使用 PBKDF2-HMAC-SHA256、120000 次迭代得到密码哈希。
   - 登录时重新计算哈希，并使用 `hmac.compare_digest()` 比较。
   - 用户 ID 与 TCP 连接的绑定由 M1 的 `ConnectionManager.bind_user()` 完成；数据库保存长期用户信息，连接管理器保存当前在线状态。
2. **具体要求**：
   - 注册流程：

     ```text
     auth.register
         ↓
     校验用户名和密码格式
         ↓
     生成 16 字节随机盐
         ↓
     PBKDF2-HMAC-SHA256 计算密码哈希
         ↓
     Database.create_user()
         ↓
     写入 users 表（用户名唯一）
         ↓
     system.success / USERNAME_EXISTS / INVALID_CREDENTIALS
     ```

   - 登录流程：

     ```text
     auth.login
         ↓
     检查当前连接是否已经登录
         ↓
     UserService.authenticate()
         ↓
     查询用户记录并验证密码哈希
         ↓
     ConnectionManager.bind_user()
         ↓
     检查该 user_id 是否已经绑定其他在线会话
         ↓
     system.success + system.user_joined
     ```

   - 主要函数：`UserService.register()`、`UserService.authenticate()`、`UserService._validate_credentials()`、`UserService._hash_password()`。
   - 防止伪造发送者：`MessageService` 从 `session.user_id` 和 `session.username` 取发送者身份，不使用客户端报文中自行声明的 sender 作为授权依据。
   - 认证错误：用户名已存在返回 `USERNAME_EXISTS`；用户名或密码验证失败返回 `AUTH_FAILED`；同一连接重复登录返回 `ALREADY_AUTHENTICATED`；同一用户已在其他会话在线时，`bind_user()` 拒绝新绑定，主流程返回 `LOGIN_FAILED`。
3. **设计时遇到的问题与解决方案**：
   - **明文密码风险**：数据库只保存盐值和哈希，不保存明文密码；注册响应只返回 `user_id` 和 `username`。
   - **重复注册**：数据库唯一约束作为最终保障，业务层将唯一性冲突转换为 `UserAlreadyExistsError`。
   - **重复登录**：同一 TCP 会话和不同 TCP 会话分别检查；在线唯一性由 `ConnectionManager` 在锁保护下维护。
   - **账号持久化**：用户记录写入 SQLite，服务端重启后仍可通过相同账号和密码登录；该行为由 `test_user_registration_survives_database_reopen` 验证。
   - **当前限制**：没有实现密码找回、账号封禁、登录失败次数限制或多设备同时登录策略。

### 信息点：M2-03 在线用户与会话管理

1. **信息内容**：
   - 在线用户状态不单独存入 SQLite，而是由 M1 的 `ConnectionManager` 根据当前 TCP 会话维护。
   - `ConnectionManager` 使用 `_sessions: dict[str, ClientSession]` 保存会话，以 `_user_sessions: dict[str, str]` 建立 `user_id` 到 `session_id` 的映射。
   - `_lock` 为 `asyncio.Lock`，保护会话表和用户会话映射的一致性；单个连接的并发写入由 `ClientSession.send_lock` 保护。
   - 用户登录绑定成功后，主流程广播 `system.user_joined`；连接清理时广播 `system.user_left`。
2. **具体要求**：
   - 会话表示例：

     | session_id | user_id | username | 状态 |
     |---|---|---|---|
     | UUID 示例 | u_xxx | alice | 已登录在线 |
     | UUID 示例 | null | null | TCP 已连接但未登录 |

   - 用户与连接映射：

     ```text
     _sessions[session_id] = ClientSession
     _user_sessions[user_id] = session_id
     ```

   - 上线流程：TCP 连接建立 → 创建 `ClientSession` → 用户认证 → `bind_user()` 绑定用户 → 广播 `system.user_joined`。
   - 下线流程：客户端退出或连接异常 → `ConnectionManager.remove()` → 删除会话和用户映射 → 关闭会话 → 主流程广播 `system.user_left`。
   - 在线列表：`MessageService` 调用 `get_online_users()`，返回当前已绑定用户的 `user_id` 和 `username`，并通过 `user.list` 响应。
   - 并发一致性：会话表读写使用 M1 的 `asyncio.Lock`；成员 B 不自行维护第二份在线用户字典。
3. **设计时遇到的问题与解决方案**：
   - **在线状态与数据库用户数据混淆**：数据库记录表示注册用户，`ConnectionManager` 表示当前在线连接，两者用途不同。
   - **异常离线仍显示在线**：统一通过 M1 的 `remove()` 清理连接和用户映射；不要在成员 B 中另建在线表。
   - **重复绑定**：`bind_user()` 检查同一 `user_id` 是否已被其他 `session_id` 占用。
   - **当前限制**：在线状态只存在于服务端内存中；服务进程退出后会话自然失效，没有跨进程分布式在线状态同步。

### 信息点：M2-04 私聊消息路由

1. **信息内容**：
   - 私聊请求类型为 `chat.private`，目标字段为 `target: {"type":"user", "id":"目标 user_id"}`。
   - 服务端从当前会话获取发送者身份，检查接收用户是否存在、是否为当前在线用户，并禁止用户给自己发送私聊。
   - 消息保存后调用 `ConnectionManager.send_to_user()` 按目标用户 ID 定向投递。
2. **具体要求**：
   - 请求示例：

     ```json
     {
       "version": 1,
       "type": "chat.private",
       "request_id": "req-private-001",
       "target": {"type": "user", "id": "u_bob"},
       "payload": {"content": "你好 Bob"}
     }
     ```

   - 核心路由函数：`MessageService._send_private_message()`。
   - 主要处理步骤：
     1. 校验 `target.type` 必须为 `user`，并读取目标 `user_id`；
     2. 查询目标用户是否存在；
     3. 检查目标用户是否在线；
     4. 校验消息正文非空且不超过 5000 个字符；
     5. 调用 `Database.insert_private_message()` 保存消息；
     6. 构造 `chat.private` 推送报文并调用 `send_to_user()`；
     7. 成功时向发送者返回 `system.success` 和 `message_id`。

   - 结果处理：

     | 情况 | 处理结果 |
     |---|---|
     | 目标用户不存在 | `TARGET_NOT_FOUND` |
     | 目标用户不在线 | `USER_OFFLINE`，在在线预检查阶段不会写入消息 |
     | 发送者给自己发消息 | `INVALID_MESSAGE` |
     | 目标在检查后、实际发送前断线 | 发送失败返回 `USER_OFFLINE`；由于消息已先写入数据库，记录仍会保留 |
     | 发送成功 | 接收方收到 `chat.private`，发送方收到 `system.success` |

   - 消息到达服务器与对方实际接收/阅读并非同一概念。当前成功响应表示服务端的发送接口成功完成，不代表客户端已阅读；系统没有阅读回执。
3. **设计时遇到的问题与解决方案**：
   - **目标标识不统一**：私聊目标统一使用服务端生成的 `user_id`，不使用 username 作为在线路由键。
   - **伪造发送者**：发送者 ID 从 `session.user_id` 取得，不读取客户端自报的身份作为业务主体。
   - **目标离线**：在线预检查后返回 `USER_OFFLINE`；真实发送时再次由 `send_to_user()` 判断会话是否仍存在。
   - **发送过程断线竞态**：消息在网络发送前提交数据库；如果此时目标掉线，历史记录仍保留，但当前实现没有离线投递队列或重试机制。

### 信息点：M2-05 群聊广播机制

1. **信息内容**：
   - 群组由 `groups` 表保存，群成员通过 `group_members` 表关联。
   - `chat.send` 用于发送群聊消息，目标字段为 `target: {"type":"group", "id":"group_id"}`。
   - 服务端检查群组存在且发送者是群成员后，先持久化消息，再向该群所有成员调用 `send_to_user()`。
   - 当前广播列表包含发送者本人；在线成员接收 `chat.broadcast`。
2. **具体要求**：
   - 群聊处理函数：`MessageService._send_group_message()`。
   - 数据流：

     ```text
     chat.send
         ↓
     校验 target.type / target.id
         ↓
     检查 groups 表中群组存在
         ↓
     检查 group_members 中存在发送者关系
         ↓
     Database.insert_group_message()
         ↓
     查询群成员 ID 列表
         ↓
     asyncio.gather(send_to_user(...))
         ↓
     各在线群成员收到 chat.broadcast
     ```

   - 默认公共群：数据库初始化时创建 `group_id='public'` 的公共聊天室；每个新注册用户在注册事务中自动加入该群。
   - 自定义群组：`group.create` 创建群组，创建者自动成为 `owner`；`group.join` 将当前用户加入已存在群组；`group.list` 查询当前用户加入的群组。
   - 广播复杂度：需要读取群成员列表并对成员逐一发起投递，时间和发送任务数量随群成员数线性增长，可记为 O(n)。
   - 匿名扩展：`chat.send.payload.anonymous=true` 时，服务端仍先校验登录身份和群成员资格，在数据库保留真实 `sender_id`，按群组、账号和自然日分配名称池中的昵称（如“香菇”“南瓜”），广播和历史中的 `sender.username` 使用该昵称，`message_type` 为 `anonymous`。
   - 当前处理顺序为“先写数据库，再进行网络广播”；离线成员不会收到实时推送，但消息可通过历史查询获取。
3. **设计时遇到的问题与解决方案**：
   - **非成员发送群消息**：先查询成员关系，非成员返回 `PERMISSION_DENIED`，不写入消息。
   - **广播包含发送者**：发送者也在群成员列表中，因此可收到自己发送消息的 `chat.broadcast`。
   - **单个成员发送失败**：底层 `ConnectionManager.send_to_user()` 捕获连接异常并清理对应会话；群聊使用 `asyncio.gather()` 并行发送，不会因一个离线成员而直接中止其他成员的发送。
   - **群成员加入策略**：目前 `group.join` 只检查群组是否存在，已登录用户可加入，不包含邀请审核或群主审批流程。
   - **当前限制**：没有群消息撤回、群成员踢出、群主权限细分、离线队列或群成员广播成功数的业务回执。

### 信息点：M2-06 消息状态及服务端异常处理

1. **信息内容**：
   - 每条新消息由数据库生成唯一 `message_id`（UUID 风格字符串）；客户端请求的 `request_id` 会被业务响应回传。
   - 当前实现区分业务接收、数据库持久化和网络发送结果，但没有完整的送达、已读状态机。
   - 私聊在目标在线预检查后写入数据库，再执行定向发送；群聊在成员资格检查后写入数据库，再执行广播。
2. **具体要求**：
   - 当前处理状态可以概括为：

     ```text
     收到请求
       ↓
     参数与权限校验
       ↓
     数据库写入并提交
       ↓
     网络发送/群聊广播
       ├── 发送接口成功：按现有响应规则返回或推送
       └── 发送接口失败：返回错误或由 M1 清理故障会话
     ```

   - 当前主要错误码：

     | 错误码 | 触发条件 | 处理动作 |
     |---|---|---|
     | `AUTH_REQUIRED` | 会话尚未登录 | 拒绝业务请求 |
     | `INVALID_MESSAGE` | 参数格式或消息正文无效 | 返回参数错误 |
     | `TARGET_NOT_FOUND` | 目标用户或群组不存在 | 拒绝发送 |
     | `USER_OFFLINE` | 私聊目标离线或投递失败 | 返回离线错误 |
     | `PERMISSION_DENIED` | 非群成员发送或查询群历史 | 拒绝操作 |
     | `UNSUPPORTED_TYPE` | 未实现的消息类型，包括当前 `agent.request` | 返回不支持提示 |
     | `INTERNAL_ERROR` | 未预期的业务异常 | 返回通用内部错误 |

   - 私聊成功时，接收方收到 `chat.private`，发送方收到 `system.success`；群聊处理函数直接向成员广播 `chat.broadcast`，没有再向发送方单独返回一个普通 ACK。
   - 数据库异常由 M4 的事务上下文回滚，业务层捕获异常后返回 `INTERNAL_ERROR`。
3. **设计时遇到的问题与解决方案**：
   - **网络投递成功与用户阅读混淆**：当前不提供已读状态，文档只将 `send_to_user()` 成功视为发送接口成功，不表述为用户已阅读。
   - **数据库提交后连接异常**：消息记录不会因之后的网络发送失败而自动回滚；可通过历史记录查询确认消息是否已经保存。
   - **重复请求**：普通消息按 `(sender_id, client_request_id)` 在数据库中去重；匿名标记是原请求的一部分，重试时不能修改为普通消息。
   - **Agent 模块故障隔离**：Agent 独立异步执行并通过熔断、超时和错误响应降级；普通聊天路由不依赖模型调用是否成功。

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 | 错误处理 |
|---|---|---|---|---|---|
| `UserService.register()` | M1 主流程认证分支 | M2 `UserService` / M4 `Database` | username、password | `UserRecord` | `UserAlreadyExistsError`、`ValueError` |
| `UserService.authenticate()` | M1 主流程认证分支 | M2 `UserService` / M4 `Database` | username、password | `UserRecord` | `InvalidCredentialsError`、`ValueError` |
| `ConnectionManager.bind_user()` | M1 主流程 | M1 连接管理器 | session_id、user_id、username | 无 | 会话不存在或重复在线时抛出异常 |
| `MessageRouter.dispatch()` | M1 `handle_client()` | M2 路由器 | session、JSON message | 响应 dict 或 `None` | 未登录返回 `AUTH_REQUIRED` |
| `MessageService.handle_message()` | `MessageRouter` | M2 业务服务 | session、JSON message | 响应 dict 或 `None` | 转换为 `system.error` |
| `ConnectionManager.get_online_users()` | M2 `user.list` | M1 连接管理器 | 无 | 在线用户列表 | 空列表表示当前无人在线 |
| `ConnectionManager.send_to_user()` | M2 私聊/群聊 | M1 连接管理器 | user_id、消息 dict | `bool` | 离线或发送失败返回 `False` |
| `Database.insert_private_message()` | M2 私聊服务 | M4 数据层 | sender_id、target_user_id、content | 消息记录 | 数据库异常触发回滚 |
| `Database.insert_group_message()` | M2 群聊服务 | M4 数据层 | sender_id、group_id、content | 消息记录 | 数据库异常触发回滚 |

## 5. 关键代码说明

| 文件路径 | 类/函数名称 | 功能 | 对应信息点 |
|---|---|---|---|
| `member_b/user_service.py` | `UserService.register()` | 用户名密码校验、生成盐和哈希、注册用户 | M2-02 |
| `member_b/user_service.py` | `UserService.authenticate()` | 查询账号并校验密码 | M2-02 |
| `member_b/router.py` | `MessageRouter.dispatch()` | 检查会话登录状态并分发业务请求 | M2-01、M2-05、M2-06 |
| `member_b/message_service.py` | `MessageService.handle_message()` | 按消息类型分发业务逻辑 | M2-01、M2-06 |
| `member_b/message_service.py` | `_send_private_message()` | 私聊目标检查、保存和定向投递 | M2-04 |
| `member_b/message_service.py` | `_send_group_message()` | 群成员校验、持久化和群广播 | M2-05 |
| `member_b/message_service.py` | `_get_history()` | 发起历史查询并执行会话授权检查 | M2-06；查询实现见 M4-04 |
| `server/connection_manager.py` | `bind_user()`、`remove()` | 在线用户与连接绑定、清理 | M2-02、M2-03 |
| `server/connection_manager.py` | `get_online_users()`、`send_to_user()` | 在线列表、私聊和群聊投递 | M2-03、M2-04、M2-05 |
| `server/main.py` | `handle_client()` | 将认证请求和已登录业务请求接入相应处理器 | M2-01 |
| `member_b/tests/test_integration.py` | `test_private_group_online_and_history_routes()` | 验证在线列表、私聊、群聊、群权限和历史查询 | M2-03 至 M2-06 |

## 6. 模块集成与运行说明

- **目录要求**：将 `member_b/` 放在项目根目录，与 `server/` 同级。
- **依赖安装**：

  ```bash
  python -m pip install -r requirements.txt
  ```

- **启动服务端**：在已经完成 `server/main.py` 最小接入修改的完整项目根目录运行：

  ```bash
  python -m server.main
  ```

- **测试成员 B 相关功能**：

  ```bash
  python -m pytest -q member_b/tests
  ```

- **测试完整项目**：

  ```bash
  python -m pytest -q
  ```

  当前整理的整合版本实测结果：

  ```text
  18 passed
  ```

  其中 `member_b/tests/` 包含 2 项数据库测试和 1 项通过真实本地 TCP 服务入口执行的业务集成测试；完整项目其余测试包含 M1 原有测试。

- **接口接入**：
  - 导入 `member_b.database.Database`、`member_b.user_service.UserService`、`member_b.message_service.MessageService` 和 `member_b.router.MessageRouter`；
  - 初始化数据库、用户服务、消息服务和路由器；
  - 在 `server.main.handle_client()` 中保留 M1 原有 TCP 读取、分帧、会话创建和清理流程，将已认证的非认证消息交给 `message_router.dispatch()`；
  - 具体改动以 `member_b/INTEGRATION.md` 为准。

## 7. 汇报要点

- **最值得讲的技术设计（1–2 项）**：
  1. 将 TCP 传输和业务处理分层，M2 不直接操作 Socket，通过 M1 的 `ConnectionManager` 复用会话和发送能力。
  2. 服务端使用当前 TCP 会话确定发送者身份，并在私聊、群聊操作前进行目标与成员权限检查。

- **最值得展示的功能**：
  1. 两个或三个客户端注册、登录并显示在线用户；
  2. A 向 B 发送私聊，只有目标用户收到私聊报文；
  3. 群成员发送消息，群内在线成员收到广播；
  4. 非群成员尝试发言时收到 `PERMISSION_DENIED`；
  5. 用户退出或异常断开后在线列表和状态通知发生变化。

- **最典型的技术问题及解决方案**：
  - 如何避免业务模块重复实现网络发送：将投递统一交给 M1 的 `ConnectionManager`；
  - 如何避免用户伪造发送者身份：使用服务端绑定的 `session.user_id`；
  - 如何阻止非群成员访问群聊：通过 `group_members` 关系进行检查。

- **建议展示的图或时序图**：第 2.2 节架构图、第 2.6 节登录绑定时序图和私聊消息路由时序图，以及第 3 节群聊流程。

- **相关截图和演示视频位置**：当前仓库未在本说明书中附加实际截图或录屏；建议在完成客户端联调后，将截图放入 `docs/assets/`，并在此处补充真实相对路径。

- **可以用一句话总结的模块贡献**：

  > M2 在 M1 的 TCP 通信基础上实现了聊天室的用户认证、在线用户查询、私聊定向路由、群聊广播和业务权限检查，使底层连接具备可用的聊天室业务能力。

## 8. 尚存不足

- **未完成或待联调功能**：
  - 匿名群聊的稳定匿名编号、举报与管理员反匿名能力尚未实现；
  - GUI 客户端消息交互需要与 M3 联调；
  - 三客户端、异常网络条件和完整展示流程需要在最终集成阶段复测。

- **已知功能限制**：
  - 当前没有消息发送去重、可靠重试、离线投递队列、送达回执和已读回执；
  - 群聊广播会遍历成员 ID，尚未针对大型群组做分批推送或限流；
  - `group.join` 当前是直接加入模式，没有邀请审核和群主审批；
  - 在线状态由 M1 的内存会话表维护，不持久化，也不支持多服务端实例共享。

- **安全与健壮性限制**：
  - 当前业务响应仅提供通用错误，不记录完整的业务审计链；
  - TCP/TLS、身份认证安全传输和连接限流属于整体系统进一步完善事项；
  - `agent.request` 的会话授权和工具调用安全边界需要由 M5/M6 与 M2/M4 联合定义。

- **后续改进方向**：
  1. 与 M5/M6 约定 Agent 请求、工具调用者身份和授权参数；
  2. 增加基于 `request_id` 的幂等/去重策略；
  3. 设计离线消息队列和投递状态记录；
  4. 为群聊广播增加发送结果统计和限流策略；
  5. 完成 M3 客户端和三客户端端到端验收。
