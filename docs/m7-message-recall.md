# 消息撤回扩展技术说明

## 1. 模块基本信息

| 项目 | 内容 |
| --- | --- |
| 模块名称 | 聊天消息撤回 |
| 负责范围 | 服务端撤回权限与状态更新、SQLite 消息状态持久化、客户端撤回操作与实时界面更新 |
| 对应任务 | M7 自定义拓展；配套 M2 消息路由和 M4 消息持久化 |
| 主要功能 | 用户可撤回自己发送的普通私聊或群聊消息；撤回状态同步给会话参与者并保留在历史记录中 |
| 撤回规则 | 消息发出后 120 秒（2 分钟）内；只能由原发送者撤回；Agent/系统消息不可撤回 |
| 技术与依赖 | Python 3.10+、asyncio、sqlite3、Tkinter；测试使用 pytest，其余逻辑使用 Python 标准库 |
| 对外接口 | `chat.recall`、`chat.recalled`、`system.success` / `system.error` |
| 数据存储 | 复用 `messages` 表，增加 `is_recalled`、`recalled_at` 字段 |
| 交互方式 | 在自己发送的普通聊天消息上点击鼠标右键，选择“撤回这条消息” |

## 2. 模块整体设计

撤回操作由服务端作最终判断。客户端只负责提供入口和展示；服务端使用当前连接的认证用户 ID 查询消息原始发送者，并检查撤回时间窗口。撤回成功后，服务端替换数据库中的消息正文，更新撤回标记，同时通知当前会话的参与者。

```mermaid
flowchart TD
    A[客户端右键本人消息] --> B[发送 chat.recall]
    B --> C[服务端 MessageRouter]
    C --> D[MessageService]
    D --> E[Database.recall_message]
    E --> F{消息存在、本人发送且未超时?}
    F -- 否 --> G[返回 system.error]
    F -- 是 --> H[事务更新撤回状态]
    H --> I[删除私聊待投递项]
    I --> J[生成 chat.recalled 事件]
    J --> K[推送给私聊双方或群成员]
    K --> L[客户端更新内存与本机缓存]
    L --> M[界面显示“该消息已撤回”]
```

撤回成功后保留消息记录的 ID、会话归属、发送者和发送时间，以保证历史消息的时间线不被破坏。数据库将 `content` 替换为“该消息已撤回”，同时设置 `is_recalled=1` 和 `recalled_at`。原始正文不再通过正常历史查询接口返回。

## 3. 详细功能说明

### 信息点 M7-01 · 撤回功能需求与规则

**1. 信息内容**

| 场景 | 处理规则 |
| --- | --- |
| 撤回本人刚发送的私聊消息 | 2 分钟内允许撤回，并通知私聊双方 |
| 撤回本人刚发送的群聊消息 | 2 分钟内允许撤回，并通知当前群成员 |
| 撤回他人发送的消息 | 拒绝，返回 `PERMISSION_DENIED` |
| 撤回超过 2 分钟的消息 | 拒绝，返回 `RECALL_EXPIRED` |
| 撤回 Agent 回复或系统消息 | 拒绝，返回 `MESSAGE_NOT_RECALLABLE` |
| 重复撤回同一消息 | 幂等处理，返回成功并同步撤回状态 |
| 私聊消息仍在离线待投递队列 | 撤回时同时删除对应的 `private_inbox` 记录，避免之后收到原消息 |
| 收件人离线或暂时不在线 | 不直接推送；重新上线后从历史记录同步撤回状态 |

**2. 具体要求**

撤回时间窗口为服务端常量 `MESSAGE_RECALL_WINDOW_SECONDS = 120`。客户端的右键菜单仅对本人已确认的 `text` 或 `anonymous` 消息开放；客户端按钮不是安全边界，服务端仍需进行权限和时间检查。

### 信息点 M7-02 · 服务端撤回机制

**1. 信息内容**

`MessageService.handle_message()` 增加 `chat.recall` 路由。具体业务由 `_recall_message()` 执行；数据库层由 `Database.recall_message()` 负责查询、授权检查、超时检查和事务更新。

```mermaid
sequenceDiagram
    participant A as 发起撤回的客户端
    participant S as 服务端 MessageService
    participant DB as SQLite
    participant B as 其他会话成员
    A->>S: chat.recall(message_id)
    S->>DB: recall_message(message_id, session.user_id)
    DB->>DB: 校验发送者与 120 秒期限
    DB->>DB: 更新 is_recalled/content/recalled_at
    DB->>DB: 删除对应私聊待投递项
    DB-->>S: 返回撤回后的记录
    S-->>A: chat.recalled
    S-->>B: chat.recalled
    S-->>A: system.success(action=chat.recall)
```

**2. 数据库字段**

| 字段 | 类型 | 含义 |
| --- | --- | --- |
| `is_recalled` | INTEGER NOT NULL DEFAULT 0 | 0 表示正常，1 表示已撤回 |
| `recalled_at` | TEXT | 撤回时间，使用 UTC ISO 8601 格式；未撤回时为 NULL |

初始化时通过 `PRAGMA table_info(messages)` 检查字段；旧数据库缺少字段时使用 `ALTER TABLE` 增量迁移，已有记录默认 `is_recalled=0`，不需要删除或重建数据库。

**3. 事务与异常处理**

`Database.recall_message()` 在数据库锁和事务上下文中完成读取、检查、消息更新和私聊待投递项删除。异常发生时事务回滚。服务器根据异常返回明确错误码：

| 错误码 | 触发条件 |
| --- | --- |
| `MESSAGE_NOT_FOUND` | 消息 ID 不存在 |
| `PERMISSION_DENIED` | 当前登录用户不是原发送者 |
| `RECALL_EXPIRED` | 消息已超过 120 秒 |
| `MESSAGE_NOT_RECALLABLE` | 非普通聊天消息或参数不合法 |

### 信息点 M7-03 · 客户端交互与撤回同步

**1. 信息内容**

客户端在消息渲染时为每条消息建立 Text 控件标签，将标签与消息对象关联。右键点击标签区域时，只有本人发送、已获得服务端消息 ID、未撤回、类型为普通文本或匿名文本并且连接在线的消息才显示撤回菜单。

收到 `chat.recalled` 后，客户端依据 `target` 确定原会话，根据 `message_id` 更新 `ChatStore` 中已有记录；如果当前消息不在内存中，则插入撤回占位记录。更新后的消息同时写入本机 `HistoryCache`，避免窗口刷新或重启后恢复出撤回前的正文。

**2. 对外报文**

请求：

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

通知：

```json
{
  "version": 1,
  "type": "chat.recalled",
  "request_id": "recall-001",
  "timestamp": "2026-11-24T09:01:01Z",
  "sender": {"user_id": "u001", "username": "alice"},
  "target": {"type": "user", "id": "u002"},
  "payload": {
    "message_id": "msg_example",
    "content": "该消息已撤回",
    "created_at": "2026-11-24T09:00:00Z",
    "recalled_at": "2026-11-24T09:01:01Z"
  }
}
```

**3. 设计问题与解决方案**

| 问题 | 解决方案 |
| --- | --- |
| 多个客户端同时操作撤回 | 数据库事务内校验 `is_recalled` 并更新；重复操作按幂等方式处理 |
| 客户端伪造消息发送者 | 忽略客户端传入身份，使用已认证连接的 `session.user_id` |
| 私聊消息尚未送达收件人 | 删除对应 `private_inbox` 项；同时历史记录保留撤回占位信息 |
| 收件人离线 | 服务器保留撤回后的历史状态，收件人下次同步历史即可看到 |
| 本机缓存仍然保存原消息 | 收到撤回事件后按消息 ID 更新本机 HistoryCache；重连历史同步也会更新缓存 |
| 匿名群消息撤回时泄露真实用户名 | 撤回事件继续使用数据库中保存的 `anonymous_name`，不改用真实用户名显示 |

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 |
| --- | --- | --- | --- |
| `chat.recall` | Client GUI | MessageRouter / MessageService | `payload.message_id` | 撤回事件或 `system.error` |
| `Database.recall_message` | MessageService | SQLite | 消息 ID、当前认证用户 ID、时间窗口 | 更新后的消息记录 |
| `chat.recalled` | MessageService | ConnectionManager | 原会话目标、消息 ID、撤回时间 | 向会话参与者推送 |
| `system.success` | MessageService | 发起方客户端 | `action=chat.recall` | 撤回操作确认 |
| `chat.history` | Client GUI | Database | 会话目标及查询条件 | 包含 `is_recalled`、`recalled_at` 的历史记录 |

## 5. 关键代码说明

| 文件路径 | 关键函数/位置 | 作用 |
| --- | --- | --- |
| `member_b/database.py` | `Database.initialize()` | 对旧 messages 表增加撤回字段 |
| `member_b/database.py` | `Database.recall_message()` | 原子检查权限、时间并更新消息状态 |
| `member_b/database.py` | `get_private_history()` / `get_group_history()` | 历史查询返回撤回字段和占位正文 |
| `member_b/message_service.py` | `handle_message()` | 分发 `chat.recall` 请求 |
| `member_b/message_service.py` | `_recall_message()` | 生成撤回事件并向参与者推送 |
| `client/wire.py` | `packet_for()` / `history_message()` | 编码撤回请求、解析撤回历史 |
| `client/app.py` | `show_message_context_menu()` / `request_recall()` | 右键菜单与撤回请求 |
| `client/app.py` | `handle_server()` / `handle()` | 处理实时撤回通知并更新本机缓存 |
| `client/transport.py` | `DemoTransport` 的 `recall` 分支 | 本地演示模式下模拟撤回 |

## 6. 模块集成与运行说明

1. 在项目根目录安装项目依赖：`python -m pip install -r requirements.txt`。
2. 启动服务器：`python -m server.main`。
3. 启动客户端：`python -m client`，至少用两个账号连接同一服务器进行验证。
4. 发送一条群聊或私聊消息后，在发送方窗口中对该消息右键，选择“撤回这条消息”。
5. 对方在线时，双方应实时看到“该消息已撤回”；刷新历史或重新登录后，消息仍显示为撤回状态。
6. 超过 2 分钟、撤回他人消息或撤回 Agent 回复时，服务端应返回错误提示。

测试命令：

```bash
python -m pytest -q member_b/tests/test_message_recall.py
python -m pytest -q member_b/tests/test_recall_server_integration.py
python -m pytest -q tests/test_client_recall.py
```

## 7. 汇报要点

演示时先用两个客户端登录同一群聊或互相私聊。发送方发送一条消息，在 2 分钟内右键选择撤回；接收方无需刷新即可看到“该消息已撤回”。再刷新历史或重新登录，证明撤回状态已经写入服务端数据库。最后可以尝试撤回他人消息或过期消息，展示服务端的权限与时间限制。

## 8. 尚存不足

- 当前撤回时间窗口固定为 120 秒，后续可以改为配置项。
- 撤回是应用层历史显示更新，不代表已送达设备的截图、通知预览或用户已经看到的内容能够被物理删除。
- SQLite 中原正文被更新为占位文本，但数据库备份、文件系统快照或 WAL 历史页可能仍保留旧数据；项目没有实现安全擦除或加密销毁。
- 当前桌面 GUI 使用鼠标右键菜单；触屏或移动端界面需要另行设计交互。
- Agent 回复和系统通知不在本次撤回范围内。
