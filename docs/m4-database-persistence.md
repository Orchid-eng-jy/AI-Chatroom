# 模块技术说明书

## 1. 模块基本信息

- 模块名称：M4 数据库与持久化模块
- 负责人：成员 B
- 对应任务编号：M4；4.1 数据库结构设计、4.2 数据持久化、4.3 聊天历史查询；信息收集项 M4-01 至 M4-05
- 模块功能：为聊天室提供 SQLite 数据库存储，管理用户、群组、群成员和聊天消息数据，支持用户信息持久化、私聊/群聊消息写入、历史消息检索及会话权限控制
- 开发语言与依赖：Python 3.10+；Python 标准库 `sqlite3`、`threading`、`uuid`、`datetime`、`pathlib`、`contextlib`；测试使用项目依赖 `pytest`；不依赖 SQLAlchemy 等第三方 ORM
- 数据库类型：SQLite；具体 SQLite 引擎版本由当前 Python 运行环境自带的 `sqlite3` 模块决定，项目没有单独锁定 SQLite 引擎版本
- 数据库存储路径：默认 `data/chatroom.db`；可通过环境变量 `CHATROOM_DB_PATH` 指定其他路径；测试使用临时目录或 `:memory:` 数据库
- 开发完成状态：已实现 `users`、`groups`、`group_members`、`messages` 四张业务表及 Agent 任务、工具调用、摘要相关表；支持匿名群消息标记、用户注册、私聊和群聊持久化、历史查询与会话权限；备份恢复和数据库透明加密尚未实现
- 对外提供的接口：
  - `Database.initialize()`、`Database.close()`
  - `Database.create_user()`、`get_user_by_username()`、`get_user_by_id()`、`list_users()`
  - `Database.create_group()`、`get_group()`、`add_group_member()`、`is_group_member()`、`list_group_member_ids()`、`list_user_groups()`
  - `Database.insert_private_message()`、`insert_group_message()`
  - `Database.get_private_history()`、`get_group_history()`
- 依赖的其他模块：
  - M2：`UserService`、`MessageService` 调用本模块完成注册数据、群组数据、消息数据的持久化和查询
  - M1：提供服务端会话身份及网络连接；M4 不直接读写 Socket
  - M5/M6：后续 Agent 真实工具需要通过受控接口读取聊天记录；工具调用审计日志的结构和归属需要与负责 M6 的成员协商

## 2. 模块整体设计

### 2.1 设计目标与需求

1. 使用轻量级关系数据库保存聊天室用户、群组、群成员和聊天记录。
2. 通过主键、外键、唯一约束和字段检查保证基础数据一致性。
3. 用户注册后账号信息能够跨服务端重启保留，密码不以明文存储。
4. 私聊和群聊消息均保存发送者、会话归属、消息正文、消息类型和创建时间。
5. 支持按会话、时间区间、关键词和记录数量查询历史消息。
6. 通过参数化 SQL 和会话权限验证降低 SQL 注入和跨会话数据越权风险。
7. 在写入发生异常时回滚当前事务，避免留下不完整的数据操作。

### 2.2 模块内部架构

```mermaid
graph TD
    U[UserService] --> DB[Database 数据访问层]
    M[MessageService] --> DB
    R[MessageRouter] --> M
    DB --> C[sqlite3 Connection]
    C --> T[SQLite 文件 data/chatroom.db]
    DB --> US[users]
    DB --> GS[groups]
    DB --> GM[group_members]
    DB --> MS[messages]
    M --> CM[M1 ConnectionManager：仅负责在线投递]
```

### 2.3 数据库实体关系

```mermaid
erDiagram
    USERS ||--o{ GROUPS : owns
    USERS ||--o{ GROUP_MEMBERS : joins
    GROUPS ||--o{ GROUP_MEMBERS : contains
    USERS ||--o{ MESSAGES : sends
    USERS ||--o{ MESSAGES : receives_private
    GROUPS ||--o{ MESSAGES : contains

    USERS {
        TEXT user_id PK
        TEXT username UK
        TEXT password_salt
        TEXT password_hash
        TEXT created_at
    }
    GROUPS {
        TEXT group_id PK
        TEXT name UK
        TEXT owner_id FK
        INTEGER is_public
        TEXT created_at
    }
    GROUP_MEMBERS {
        TEXT group_id PK,FK
        TEXT user_id PK,FK
        TEXT role
        TEXT joined_at
    }
    MESSAGES {
        TEXT message_id PK
        TEXT conversation_type
        TEXT sender_id FK
        TEXT target_user_id FK
        TEXT group_id FK
        TEXT content
        TEXT message_type
        TEXT created_at
    }
```

说明：数据库实际包含四张核心业务表（`users`、`groups`、`group_members`、`messages`）、离线私信表 `private_inbox`，以及 Agent 的 `agent_tasks`、`agent_tool_calls`、`agent_summaries` 三张日志与结果表。匿名标记存放在现有 `messages.message_type` 中，不新增用户真实身份表。

### 2.4 主要数据结构与关系

#### 1）users 用户表

| 字段 | SQLite 类型 | 约束 | 含义 |
|---|---|---|---|
| `user_id` | TEXT | PRIMARY KEY | 服务端生成的用户唯一 ID，格式为 `u_` 加 UUID 十六进制字符串 |
| `username` | TEXT | NOT NULL、UNIQUE、COLLATE NOCASE | 用户名，忽略大小写唯一 |
| `password_salt` | TEXT | NOT NULL | 16 字节随机盐的十六进制字符串 |
| `password_hash` | TEXT | NOT NULL | PBKDF2-HMAC-SHA256 计算结果的十六进制字符串 |
| `created_at` | TEXT | NOT NULL | 用户注册时间，UTC ISO 8601 格式 |

#### 2）groups 群组表

| 字段 | SQLite 类型 | 约束 | 含义 |
|---|---|---|---|
| `group_id` | TEXT | PRIMARY KEY | 群组唯一 ID |
| `name` | TEXT | NOT NULL、UNIQUE、COLLATE NOCASE | 群组名称，忽略大小写唯一 |
| `owner_id` | TEXT | 外键 references users(user_id)，ON DELETE SET NULL | 群主用户 ID；公共群可为空 |
| `is_public` | INTEGER | NOT NULL、DEFAULT 0 | 是否为公共群，1 表示公共群 |
| `created_at` | TEXT | NOT NULL | 群组创建时间 |

#### 3）group_members 群成员关系表

| 字段 | SQLite 类型 | 约束 | 含义 |
|---|---|---|---|
| `group_id` | TEXT | 联合主键之一；外键 references groups(group_id)，ON DELETE CASCADE | 群组 ID |
| `user_id` | TEXT | 联合主键之一；外键 references users(user_id)，ON DELETE CASCADE | 用户 ID |
| `role` | TEXT | NOT NULL、DEFAULT 'member' | 成员角色，创建群组时创建者为 `owner` |
| `joined_at` | TEXT | NOT NULL | 加入群组时间 |

`(group_id, user_id)` 组成联合主键，保证同一用户不会在同一群组中重复建立成员关系。

#### 4）messages 聊天消息表

| 字段 | SQLite 类型 | 约束 | 含义 |
|---|---|---|---|
| `message_id` | TEXT | PRIMARY KEY | 服务端生成的消息唯一 ID |
| `conversation_type` | TEXT | NOT NULL，CHECK 限定 private/group | 会话类型 |
| `sender_id` | TEXT | NOT NULL，外键 references users(user_id) | 发送者用户 ID |
| `target_user_id` | TEXT | 外键 references users(user_id) | 私聊接收者 ID；群聊时为空 |
| `group_id` | TEXT | 外键 references groups(group_id) | 群聊所属群组 ID；私聊时为空 |
| `content` | TEXT | NOT NULL | 消息正文 |
| `message_type` | TEXT | NOT NULL、DEFAULT 'text' | 消息类型：`text` 普通消息、`anonymous` 匿名群消息、`agent` Agent 回复 |
| `created_at` | TEXT | NOT NULL | 消息创建时间 |

私聊记录使用 `conversation_type='private'`、`target_user_id` 非空、`group_id` 为空；群聊记录使用 `conversation_type='group'`、`group_id` 非空、`target_user_id` 为空。表级 CHECK 约束用于确保这两种归属字段组合不混淆。
匿名群消息仍使用 `conversation_type='group'`，只把 `message_type` 设为 `anonymous`；真实 `sender_id` 不变，避免匿名功能绕过登录、群成员关系和审计。系统按群组、账号和自然日维护 `anonymous_assignments`，保存当天匿名昵称，并把昵称同时写入 `messages.anonymous_name`；展示和 Agent 上下文入口使用该昵称，不新建真实用户身份。

### 2.5 主要执行流程

```text
服务端启动
    ↓
Database(db_path)
    ↓
创建数据库目录 / 建立 SQLite 连接
    ↓
设置外键、忙等待和 WAL（文件数据库）
    ↓
initialize() 创建核心表、离线私信表、索引和公共群；Agent 日志表由 `AgentLogStore` 初始化
    ↓
M2 用户注册、群组操作和消息处理
    ↓
Database 执行参数化 SQL
    ↓
操作成功：commit
操作异常：rollback
    ↓
按会话权限查询历史记录
    ↓
返回记录给 M2 / 客户端
```

### 2.6 使用的数据库原理

- **关系模型**：用户、群组、成员关系和消息分别建表，通过主外键表达关联。
- **完整性约束**：主键保证记录唯一；用户名和群名唯一约束避免重复；外键保证引用对象存在；CHECK 约束区分私聊和群聊的目标字段。
- **事务处理**：每次 `Database.connection()` 上下文成功退出后提交；发生异常时回滚。
- **并发写入控制**：单个 `Database` 实例复用一个 SQLite 连接，使用 `threading.RLock` 序列化访问；SQLite 连接设置 `check_same_thread=False` 和 `busy_timeout`。
- **WAL 模式**：文件数据库启用 `journal_mode=WAL`，改善读写并发场景；`:memory:` 测试数据库不启用 WAL。
- **查询安全**：用户输入通过 SQL 占位符传入，不拼接为 SQL 语句；关键词中的 `%`、`_` 和反斜杠进行转义。

## 3. 详细功能说明

### 信息点：M4-01 数据库技术选型

1. **信息内容**：
   - 项目使用 SQLite 作为本地关系数据库，通过 Python 标准库 `sqlite3` 访问。
   - 选择原因：课程项目以单机服务端和中小规模聊天室为主，SQLite 无需额外部署数据库服务器，数据库文件随项目运行自动创建，便于在本地开发和复现实验。
   - 默认存储路径为 `data/chatroom.db`；通过 `CHATROOM_DB_PATH` 环境变量可修改路径。
   - 文件数据库开启 WAL；连接超时设置为 10 秒，`PRAGMA busy_timeout` 设置为 10000 毫秒；外键约束通过 `PRAGMA foreign_keys = ON` 启用。
2. **具体要求**：
   - 核心代码：`member_b/database.py` 中的 `Database.__init__()`、`initialize()`、`connection()` 和 `close()`。
   - 连接初始化要点：

     ```python
     self._conn = sqlite3.connect(
         self.db_path,
         timeout=10,
         check_same_thread=False,
     )
     self._conn.row_factory = sqlite3.Row
     self._conn.execute("PRAGMA foreign_keys = ON")
     self._conn.execute("PRAGMA busy_timeout = 10000")
     if self.db_path != ":memory:":
         self._conn.execute("PRAGMA journal_mode = WAL")
     ```

   - 数据库目录在连接前自动创建；如果使用 `:memory:`，数据仅在当前连接生命周期内存在，适合隔离测试，不用于正式持久化演示。
   - SQLite 版本没有在项目配置中固定，具体版本可通过 `sqlite3.sqlite_version` 查看。
   - 当前并发访问方案是“单实例共享连接 + `threading.RLock`”；这与 M1 在线会话表使用的 `asyncio.Lock` 保护对象不同，不能混为一谈。
3. **设计时遇到的问题与解决方案**：
   - **数据库目录不存在**：初始化前使用 `Path(...).parent.mkdir(parents=True, exist_ok=True)` 创建父目录。
   - **多个访问路径争用连接**：使用 `RLock` 对同一个连接的操作加锁，并设置 `busy_timeout`。
   - **外键约束未生效**：每次创建连接后执行 `PRAGMA foreign_keys = ON`。
   - **读取写入并发**：文件数据库启用 WAL；当前课程项目采用单数据库实例，尚未进行多进程高并发压力测试。
   - **连接无法释放**：提供 `Database.close()`；服务关闭时应由集成层统一调用。当前主程序尚未添加显式应用关闭钩子。

### 信息点：M4-02 数据表结构与实体关系

1. **信息内容**：
   - 当前包含四个实体：用户 `users`、群组 `groups`、群成员关系 `group_members`、聊天消息 `messages`。
   - 用户与群组通过 `group_members` 建立多对多关系；用户可以创建群组，也可以发送或接收私聊消息；群组可以包含多条群聊消息。
   - `messages` 通过 `conversation_type` 区分私聊和群聊，使用 `target_user_id` 或 `group_id` 表示消息所属会话。
   - 当前没有 Agent 工具日志表；该数据结构需要与 M6 工具调用审计模块共同设计，不能将其视为已经实现。
2. **具体要求**：
   - 主要建表 SQL（与 `Database.initialize()` 保持一致）：

     ```sql
     CREATE TABLE IF NOT EXISTS users (
         user_id TEXT PRIMARY KEY,
         username TEXT NOT NULL UNIQUE COLLATE NOCASE,
         password_salt TEXT NOT NULL,
         password_hash TEXT NOT NULL,
         created_at TEXT NOT NULL
     );

     CREATE TABLE IF NOT EXISTS groups (
         group_id TEXT PRIMARY KEY,
         name TEXT NOT NULL UNIQUE COLLATE NOCASE,
         owner_id TEXT,
         is_public INTEGER NOT NULL DEFAULT 0,
         created_at TEXT NOT NULL,
         FOREIGN KEY(owner_id) REFERENCES users(user_id) ON DELETE SET NULL
     );

     CREATE TABLE IF NOT EXISTS group_members (
         group_id TEXT NOT NULL,
         user_id TEXT NOT NULL,
         role TEXT NOT NULL DEFAULT 'member',
         joined_at TEXT NOT NULL,
         PRIMARY KEY(group_id, user_id),
         FOREIGN KEY(group_id) REFERENCES groups(group_id) ON DELETE CASCADE,
         FOREIGN KEY(user_id) REFERENCES users(user_id) ON DELETE CASCADE
     );

     CREATE TABLE IF NOT EXISTS messages (
         message_id TEXT PRIMARY KEY,
         conversation_type TEXT NOT NULL
             CHECK(conversation_type IN ('private', 'group')),
         sender_id TEXT NOT NULL,
         target_user_id TEXT,
         group_id TEXT,
         content TEXT NOT NULL,
         message_type TEXT NOT NULL DEFAULT 'text',
         created_at TEXT NOT NULL,
         FOREIGN KEY(sender_id) REFERENCES users(user_id),
         FOREIGN KEY(target_user_id) REFERENCES users(user_id),
         FOREIGN KEY(group_id) REFERENCES groups(group_id),
         CHECK (
             (conversation_type = 'private'
              AND target_user_id IS NOT NULL AND group_id IS NULL)
             OR
             (conversation_type = 'group'
              AND target_user_id IS NULL AND group_id IS NOT NULL)
         )
     );
     ```

   - 索引：

     ```sql
     CREATE INDEX IF NOT EXISTS idx_messages_private
         ON messages(conversation_type, sender_id, target_user_id, created_at);
     CREATE INDEX IF NOT EXISTS idx_messages_group
         ON messages(conversation_type, group_id, created_at);
     CREATE INDEX IF NOT EXISTS idx_messages_created_at
         ON messages(created_at);
     ```

   - 初始化时插入默认公共群：`group_id='public'`、名称为“公共聊天室”、`is_public=1`；每个新注册用户会自动加入公共群。
   - 关系说明：
     - `users.user_id` → `groups.owner_id`：一个用户可以创建多个群组；
     - `users.user_id` → `group_members.user_id`：一个用户可以加入多个群；
     - `groups.group_id` → `group_members.group_id`：一个群可以包含多个成员；
     - `users.user_id` → `messages.sender_id`：一个用户可以发送多条消息；
     - `users.user_id` → `messages.target_user_id`：一个用户可以接收多条私聊消息；
     - `groups.group_id` → `messages.group_id`：一个群可以拥有多条群聊消息。
3. **设计时遇到的问题与解决方案**：
   - **私聊和群聊字段容易混淆**：通过 `conversation_type` 和 CHECK 约束保证私聊必须有 `target_user_id`、群聊必须有 `group_id`。
   - **群成员重复加入**：使用 `(group_id, user_id)` 联合主键和 `INSERT OR IGNORE`。
   - **用户名或群名大小写重复**：使用 `COLLATE NOCASE` 的唯一约束。
   - **删除父记录时的关联处理**：群主用户删除时 `owner_id` 设置为 NULL；用户或群组删除时，群成员关系按外键级联删除。
   - **Agent 工具日志的范围**：核心表与匿名群消息由 M4 提供；工具调用审计字段（调用者、任务、工具名、参数、执行结果、错误和耗时）由 M5/M6 的 `AgentLogStore` 独立记录。

### 信息点：M4-03 消息持久化与事务处理

1. **信息内容**：
   - 消息通过 `insert_private_message()` 或 `insert_group_message()` 写入 `messages` 表。
   - 消息 ID 使用 UUID 生成；创建时间由服务端生成，格式为 UTC ISO 8601，使用 `Z` 结尾。
   - 每次数据库操作通过 `Database.connection()` 事务上下文执行：正常退出时 `commit()`，发生异常时 `rollback()`。
   - 当前业务顺序为先保存消息，再执行网络投递或广播。因此数据库保存成功不等于所有接收者都已收到消息。
2. **具体要求**：
   - 私聊写入 SQL：

     ```sql
     INSERT INTO messages
       (message_id, conversation_type, sender_id,
        target_user_id, group_id, content, message_type, created_at)
     VALUES (?, 'private', ?, ?, NULL, ?, ?, ?);
     ```

   - 群聊写入 SQL：

     ```sql
     INSERT INTO messages
       (message_id, conversation_type, sender_id,
        target_user_id, group_id, content, message_type, created_at)
     VALUES (?, 'group', ?, NULL, ?, ?, ?, ?);
     ```

   - 写入流程：

     ```text
     M2 校验目标与会话权限
         ↓
     生成 message_id 和 created_at
         ↓
     进入 Database.connection()，获取 RLock
         ↓
     执行参数化 INSERT
         ↓
     正常完成：commit
     发生异常：rollback 并向上抛出
         ↓
     M2 继续执行私聊定向发送或群聊广播
     ```

   - 重复消息：每条新插入记录有独立 UUID `message_id`；当前没有对客户端 `request_id` 建立唯一约束，也没有实现重复请求去重。
   - 数据库写入失败时，事务回滚，M2 捕获异常后返回 `system.error`，错误码为 `INTERNAL_ERROR`。
3. **设计时遇到的问题与解决方案**：
   - **消息写入和网络投递先后关系**：采用先落库再发送的顺序，确保至少保存已提交的聊天内容；投递失败时记录仍可查询。
   - **数据库操作中途异常**：事务上下文捕获异常并执行回滚，避免部分 SQL 操作提交。
   - **多个协程共享 SQLite 连接**：使用 `threading.RLock` 串行保护连接操作；`check_same_thread=False` 允许连接被不同线程访问，但并不代表数据库操作本身是异步的。
   - **网络发送失败后数据库状态**：当前不会自动回滚已提交消息，也没有消息投递状态列；后续可增加 `pending/sent/failed` 等投递状态和补偿机制。
   - **性能限制**：SQLite 同步操作发生在 asyncio 服务端调用路径中，数据库繁忙时可能短暂占用事件循环；当前适用于课程项目规模，尚未针对高并发场景做基准测试。

### 信息点：M4-04 历史消息查询与授权

1. **信息内容**：
   - 客户端使用 `chat.history` 请求历史消息。
   - 目标由 `target.type` 指定：`user` 表示与指定用户的私聊记录；`group` 表示指定群组的聊天记录。
   - 支持 `limit`、`start_time`、`end_time` 和 `keyword` 条件；默认最多返回 100 条，代码将实际查询上限限制为 500 条。
   - 查询结果按创建时间正序返回；数据库内部先按时间倒序取最近 N 条，再反转为时间正序，便于聊天界面展示。
   - 私聊只允许会话双方查询；群聊只允许当前群成员查询。
2. **具体要求**：
   - 请求示例：

     ```json
     {
       "version": 1,
       "type": "chat.history",
       "request_id": "req-history-001",
       "target": {"type": "group", "id": "public"},
       "payload": {
         "limit": 50,
         "start_time": "2026-11-16T00:00:00Z",
         "end_time": "2026-11-17T23:59:59Z",
         "keyword": "项目进度"
       }
     }
     ```

   - 响应示例（字段示意）：

     ```json
     {
       "version": 1,
       "type": "chat.history",
       "request_id": "req-history-001",
       "payload": {
         "messages": [
           {
             "message_id": "msg_xxx",
             "conversation_type": "group",
             "sender_id": "u_xxx",
             "group_id": "public",
             "content": "今天讨论项目进度",
             "message_type": "text",
             "created_at": "2026-11-17T10:00:00Z",
             "sender_username": "alice"
           }
         ]
       }
     }
     ```

   - 私聊查询逻辑：以服务端 `session.user_id` 和请求中的对方 `user_id` 作为参数，SQL 同时匹配两个方向的消息：A 发给 B、B 发给 A。
   - 群聊查询逻辑：先执行 `is_group_member(group_id, session.user_id)`；非成员返回 `PERMISSION_DENIED`，通过后才查询该群消息。
   - 关键 SQL（私聊条件示意）：

     ```sql
     WHERE conversation_type = 'private'
       AND ((sender_id = ? AND target_user_id = ?)
         OR (sender_id = ? AND target_user_id = ?))
     ```

   - 关键 SQL（群聊条件示意）：

     ```sql
     WHERE conversation_type = 'group' AND group_id = ?
     ```

   - 所有筛选值均通过 `?` 参数传入；关键词使用 `LIKE` 和转义逻辑，避免将用户输入直接拼接到 SQL 语句中。
   - 当前有数量限制与排序，但没有 offset/cursor 页码参数；如需真正的多页翻页，需要后续增加分页游标或页码接口。
3. **设计时遇到的问题与解决方案**：
   - **私聊双向记录遗漏**：查询条件同时匹配两个发送方向，保证 A 与 B 的完整会话记录可被任一方查看。
   - **跨群查询越权**：查询前检查当前登录用户是否为目标群成员；不使用客户端自报的 user_id 作为查询主体。
   - **SQL 注入风险**：筛选条件均使用参数化 SQL；关键词中的通配符转义后再传入。
   - **查询结果过多**：默认 100 条，最大 500 条，避免单次查询返回无限记录。
   - **查询性能**：为私聊、群聊和创建时间建立索引；当前数据规模下完成基础查询测试，尚未进行大数据量性能基准测试。

### 信息点：M4-05 数据可靠性与安全

1. **信息内容**：
   - 用户密码只保存带盐哈希；业务 SQL 使用参数化查询；表结构启用外键约束；文件数据库启用 WAL 和忙等待设置；数据库事务异常时回滚。
   - 数据库文件保存在服务端本地，服务端重启后数据不会因进程退出而自动丢失。
   - 当前消息正文以普通文本存入本地 SQLite 文件；没有实现数据库文件加密、自动备份、定期清理或灾难恢复流程。
2. **具体要求**：
   - 密码安全参数：
     - 盐值：每个用户随机生成 16 字节；
     - 算法：PBKDF2-HMAC-SHA256；
     - 迭代次数：120000；
     - 校验：`hmac.compare_digest()`；
     - 数据库保存盐值和哈希的十六进制字符串，不保存明文密码。
   - 数据完整性措施：
     - 主键、唯一约束、外键和 CHECK 约束；
     - `PRAGMA foreign_keys = ON`；
     - 事务提交与异常回滚；
     - `RLock` 保护单实例共享连接。
   - 重启持久化验证：`member_b/tests/test_database.py` 中的 `test_user_registration_survives_database_reopen` 先注册用户、关闭数据库，再重新打开同一路径并验证原账号密码，确认用户记录可以恢复读取。
   - 数据库文件安全：应限制服务端运行账户对 `data/chatroom.db` 的访问权限；当前代码没有主动设置操作系统文件权限，这属于部署时需要补充的措施。
3. **设计时遇到的问题与解决方案**：
   - **明文密码存储风险**：使用随机盐和 PBKDF2 哈希；认证时重新计算并安全比较。
   - **异常退出造成数据丢失**：使用 SQLite 文件数据库和事务提交；已提交的数据在服务端进程重启后仍可查询。
   - **关系数据不一致**：启用外键约束，并使用联合主键防止重复成员关系。
   - **数据文件被未授权访问**：当前依赖操作系统文件访问权限，项目尚未实现数据库透明加密，部署时应避免将数据库文件公开提交到 GitHub。
   - **备份和恢复**：当前没有自动备份功能；正式演示前可在服务停止后复制数据库文件作为手动备份，但该步骤尚未集成到程序中。

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 | 错误处理 |
|---|---|---|---|---|---|
| `Database.create_user()` | M2 `UserService.register()` | M4 `Database` | username、password_salt、password_hash | 用户字典 | 唯一约束冲突由 M2 转换为重复用户名异常 |
| `Database.get_user_by_username()` | M2 `UserService.authenticate()` | M4 `Database` | username | 用户字典或 `None` | 数据库异常向上抛出 |
| `Database.create_group()` | M2 `MessageService` | M4 `Database` | 群名称、owner_id | 群组记录 | 重名等数据库异常向业务层传递 |
| `Database.add_group_member()` | M2 `MessageService` | M4 `Database` | group_id、user_id | 是否新增成员的布尔值 | 外键或数据库异常向上抛出 |
| `Database.insert_private_message()` | M2 私聊服务 | M4 `Database` | 发送者、接收者、内容、消息类型 | 消息记录 | 事务失败回滚 |
| `Database.insert_group_message()` | M2 群聊服务 | M4 `Database` | 发送者、群组、内容、消息类型 | 消息记录 | 事务失败回滚 |
| `Database.get_private_history()` | M2 历史查询服务 | M4 `Database` | 双方 user_id、时间、关键词、limit | 消息列表 | 数据库异常向上抛出 |
| `Database.get_group_history()` | M2 历史查询服务 | M4 `Database` | group_id、时间、关键词、limit | 消息列表 | 查询前由 M2 检查成员权限 |
| `Database.is_group_member()` | M2 群聊及历史查询 | M4 `Database` | group_id、user_id | 布尔值 | 不存在成员关系返回 `False` |

## 5. 关键代码说明

| 文件路径 | 类/函数名称 | 功能 | 对应信息点 |
|---|---|---|---|
| `member_b/database.py` | `Database.__init__()` | 选择数据库路径、创建父目录并建立 SQLite 连接 | M4-01 |
| `member_b/database.py` | `Database.initialize()` | 创建表、索引和默认公共群 | M4-01、M4-02 |
| `member_b/database.py` | `Database.connection()` | 提供锁保护、提交和回滚的事务上下文 | M4-01、M4-03 |
| `member_b/database.py` | `create_user()`、`get_user_by_username()` | 用户数据写入与认证查询 | M4-02、M4-05 |
| `member_b/database.py` | `create_group()`、`add_group_member()` | 群组和群成员数据管理 | M4-02 |
| `member_b/database.py` | `insert_private_message()`、`insert_group_message()` | 私聊和群聊消息持久化 | M4-03 |
| `member_b/database.py` | `get_private_history()`、`get_group_history()` | 按会话、时间、关键词和数量检索 | M4-04 |
| `member_b/user_service.py` | `_hash_password()`、`authenticate()` | 密码哈希生成和验证 | M4-05 |
| `member_b/message_service.py` | `_get_history()` | 调用数据库查询并进行群成员授权校验 | M4-04 |
| `member_b/tests/test_database.py` | `test_user_registration_survives_database_reopen()` | 验证数据库重启后账号仍可读取 | M4-03、M4-05 |
| `member_b/tests/test_database.py` | `test_group_message_history_keyword_and_membership()` | 验证群成员关系、群消息写入和关键词查询 | M4-02、M4-03、M4-04 |

## 6. 模块集成与运行说明

- **运行环境**：Python 3.10+；数据库访问使用 Python 标准库 `sqlite3`，无需另外安装 MySQL、PostgreSQL 或 ORM。
- **数据库路径**：默认 `data/chatroom.db`。如需更改路径，可在启动服务端前设置环境变量：

  ```bash
  # Linux / macOS
  export CHATROOM_DB_PATH="./data/test_chatroom.db"

  # Windows PowerShell
  $env:CHATROOM_DB_PATH = ".\data\test_chatroom.db"
  ```

- **初始化方式**：完整项目首次启动时，`Database()` 自动创建数据库目录、核心表、离线私信表、索引和默认公共群；`AgentLogStore` 同时初始化 Agent 三张表，不需要手动执行 SQL 初始化脚本。
- **启动完整项目**：在项目根目录且 `server/main.py` 已接入成员 B 模块的情况下运行：

  ```bash
  python -m server.main
  ```

- **运行 M4 数据库测试**：

  ```bash
  python -m pytest -q member_b/tests/test_database.py
  ```

- **运行成员 B 全部测试**：

  ```bash
  python -m pytest -q member_b/tests
  ```

- **运行完整项目测试**：

  ```bash
  python -m pytest -q
  ```

  当前整理的整合版本实测结果为 `18 passed`。其中数据库重启持久化和群消息关键词查询测试位于 `member_b/tests/test_database.py`。

- **数据库文件管理**：`data/chatroom.db` 是运行时数据文件，不应作为源代码或个人凭据提交到公开 GitHub 仓库；仓库应通过 `.gitignore` 排除运行数据库文件。

## 7. 汇报要点

- **最值得讲的技术设计（1–2 项）**：
  1. 使用四张关系表表达用户、群组、群成员和聊天消息，并通过主键、外键、唯一约束和 CHECK 约束维护数据一致性。
  2. 使用事务上下文、参数化 SQL 和基于会话身份的历史查询授权，保证消息写入和查询具备基本的数据可靠性与安全边界。

- **最值得展示的功能**：
  1. 注册一个账号后关闭并重新打开数据库，仍能使用原账号登录；
  2. 发送私聊和群聊消息后在 SQLite 中查看对应记录；
  3. 使用 `chat.history` 按群组、用户、时间区间和关键词查询记录；
  4. 非群成员查询群聊历史时收到 `PERMISSION_DENIED`。

- **最典型的技术问题及解决方案**：
  - SQLite 并发访问：同一数据库实例通过 `threading.RLock` 串行访问共享连接，并设置 busy timeout；
  - 数据写入失败：使用事务上下文异常回滚；
  - 私聊和群聊混合存储时归属不清：使用 `conversation_type` 与对应目标字段约束区分。

- **建议展示的图或时序图**：第 2.2 节数据库架构图、第 2.3 节 ER 图、第 2.5 节数据写入流程，以及第 3.4 节历史消息授权和检索流程。

- **相关截图与演示视频位置**：当前说明书未附实际数据库管理工具截图；建议补充四张表结构、用户记录（隐藏密码哈希）、私聊/群聊记录、重启后查询成功和越权查询失败截图，放在 `docs/assets/`。

- **可以用一句话总结的模块贡献**：

  > M4 为聊天室提供了基于 SQLite 的关系数据存储、用户和群组数据管理、私聊与群聊消息持久化，以及带会话权限检查的历史消息查询能力。

## 8. 尚存不足

- **未完成的功能**：
  - 当前没有 `agent_tool_logs` 工具调用审计表；需要与 M6 的工具名称、参数、调用者、时间、状态、耗时和错误字段统一后再扩展；
  - 当前历史查询有数量上限和排序，但没有 offset/cursor 分页；
  - 当前没有自动备份、恢复、数据归档和过期清理功能。

- **已知功能限制**：
  - SQLite 采用单文件本地存储，适合当前课程项目；尚未验证多进程、高并发写入或大型聊天记录规模；
  - 数据库操作是同步 `sqlite3` 调用，可能短暂占用 asyncio 事件循环；
  - 消息写入与网络投递不是分布式事务，投递失败时已提交记录仍会保留；
  - 当前消息正文以普通文本存储，没有数据库文件加密或字段级加密。

- **安全与维护限制**：
  - 数据库文件系统权限需要在部署环境配置，程序没有主动修改文件权限；
  - 用户删除、群组删除和消息清理没有提供完整管理 API；
  - 当前数据库初始化使用 `CREATE TABLE IF NOT EXISTS`，没有独立 schema migration 版本管理。

- **后续改进方向**：
  1. 与 M6 一起设计并实现 Agent 工具调用审计表；
  2. 增加基于游标的历史消息分页；
  3. 为消息增加投递状态、失败重试和幂等键；
  4. 增加数据库自动备份和恢复验证；
  5. 根据并发规模评估是否需要改用异步数据库访问或独立数据库服务。
