# 模块技术说明书

## 1. 模块基本信息

- 模块名称：M1 TCP Socket 通信与协议模块
- 负责人：Exkenshi
- 对应任务编号：M1；1.1 TCP 服务端监听、1.2 多客户端并发、1.3 消息协议设计、1.4 粘包与拆包、1.5 连接清理
- 模块功能：提供聊天室服务端 TCP 监听、客户端连接管理、JSON 消息分帧、认证连接生命周期和基础单播/广播接口
- 开发语言与依赖：Python 3；标准库 `asyncio`、`json`、`struct`、`hashlib`、`uuid`；测试使用 `pytest`
- 开发完成状态：M1 核心功能已完成，当前测试结果为 `15 passed`
- 对外提供的接口：
  - `ConnectionManager.add()`
  - `ConnectionManager.remove()`
  - `ConnectionManager.bind_user()`
  - `ConnectionManager.send_to_user()`
  - `ConnectionManager.broadcast()`
  - `ConnectionManager.get_online_users()`
  - `encode_message()`、`read_message()`、`write_message()`
- 依赖的其他模块：
  - 当前独立依赖协议分帧和认证服务；
  - M2/M4 后续接入消息路由、数据库和在线用户业务；
  - M3 客户端 GUI 通过相同 TCP/JSON 协议接入；
  - M5/M6 Agent 通过 `agent.request` 和 `agent.response` 接入。

## 2. 模块整体设计

### 2.1 设计目标与需求

1. 服务端监听默认地址 `0.0.0.0:8888`；
2. 支持多个客户端同时在线；
3. 使用统一的 JSON 应用层协议；
4. 解决 TCP 粘包和拆包；
5. 区分 TCP 连接建立和应用层用户登录；
6. 正确处理正常退出、异常断线、连接重置和重连；
7. 单个客户端发生故障时不影响其他客户端。

### 2.2 模块内部架构

```mermaid
graph TD
    L[asyncio 事件循环] --> S[asyncio.start_server]
    S --> H1[handle_client 任务 A]
    S --> H2[handle_client 任务 B]
    S --> H3[handle_client 任务 C]
    H1 --> F[framing.py]
    H2 --> F
    H3 --> F
    H1 --> CM[ConnectionManager]
    H2 --> CM
    H3 --> CM
    CM --> CS[ClientSession]
    CM --> U[用户会话映射]
    H1 --> US[UserService]
```

### 2.3 关键数据结构

#### TCP 消息帧

```text
+----------------------+----------------------+
| 4 字节消息长度       | UTF-8 JSON 消息体    |
| unsigned big-endian |                      |
+----------------------+----------------------+
```

#### 通用 JSON 消息

```json
{
  "version": 1,
  "type": "chat.send",
  "request_id": "req-001",
  "timestamp": "2026-11-16T10:00:00Z",
  "sender": {
    "user_id": "u_123",
    "username": "alice"
  },
  "target": {
    "type": "group",
    "id": "public"
  },
  "payload": {
    "content": "大家好"
  }
}
```

#### 会话映射

```python
_sessions: dict[str, ClientSession]
_user_sessions: dict[str, str]
```

- `_sessions`：通过 `session_id` 管理所有 TCP 连接；
- `_user_sessions`：通过服务端生成的 `user_id` 定位在线连接；
- `ClientSession.send_lock`：避免多个协程同时写入同一个连接。

### 2.4 主要执行流程

```text
启动服务端
    ↓
bind + listen
    ↓
accept 客户端连接
    ↓
ConnectionManager.add()
    ↓
read_message() 读取完整消息
    ↓
注册/登录或交给后续业务路由
    ↓
write_message() 返回响应
    ↓
正常退出、异常断开或协议错误
    ↓
ConnectionManager.remove()
    ↓
释放资源并发送下线通知
```

### 2.5 使用的计算机网络或软件工程原理

- TCP 面向连接、可靠、有序传输；
- TCP 字节流没有应用层消息边界，因此使用长度前缀分帧；
- 使用 asyncio 事件循环实现非阻塞并发；
- 使用锁保护共享会话字典；
- 使用会话对象封装连接状态；
- 使用统一错误码和协议版本提高模块间兼容性；
- 使用 `finally` 保证资源释放。

### 2.6 相关架构图、时序图

#### TCP 连接和登录时序

```mermaid
sequenceDiagram
    participant C as 客户端
    participant S as 服务端
    C->>S: SYN
    S->>C: SYN + ACK
    C->>S: ACK
    Note over C,S: TCP 连接建立
    C->>S: auth.login(JSON)
    S->>C: system.success(JSON)
    Note over C,S: 应用层身份认证完成
```

#### 关闭和清理时序

```mermaid
sequenceDiagram
    participant C as 客户端
    participant S as 服务端
    C->>S: auth.logout 或 FIN
    S-->>C: system.success 或 ACK
    S->>S: ConnectionManager.remove()
    S->>S: 关闭 writer，清理 user_id 映射
    S-->>其他客户端: system.user_left
```

## 3. 详细功能说明

### 信息点：M1-01 TCP Socket 通信架构

1. **信息内容**：
   - 服务端使用 TCP Socket，应用层使用 UTF-8 JSON；
   - 服务端监听 `0.0.0.0:8888`，本地测试使用 `127.0.0.1:8888`，局域网演示时使用服务端局域网 IP；
   - 服务端和客户端可以部署在同一设备，也可以部署在同一局域网的不同设备；
   - `asyncio.start_server()` 内部完成 Socket 创建、绑定、监听和接收连接；
   - TCP 相比 UDP 提供可靠、有序、面向连接的字节流传输。
2. **具体要求**：
   - 核心代码路径及函数：
     - `server/main.py:run_server()`
     - `server/main.py:handle_client()`
     - `server/config.py:HOST、PORT`
   - 标准 Socket 操作映射：

     | Socket 操作 | 实际使用位置 |
     |---|---|
     | `socket()`、`bind()`、`listen()` | `asyncio.start_server()` 内部 |
     | `accept()` | asyncio 事件循环内部 |
     | `connect()` | 客户端使用 `asyncio.open_connection()` |
     | `send()` | `StreamWriter.write()` |
     | `recv()` | `StreamReader.readexactly()` |

   - 网络拓扑：

     ```text
     客户端 A ─┐
     客户端 B ─┼─ TCP 127.0.0.1:8888 或 局域网 IP:8888 ─ 服务端
     客户端 C ─┘
     ```

   - 启动命令：

     ```powershell
     python -m server.main
     ```
3. **设计时遇到的问题与解决方案**：
   - 端口占用：使用 `Test-NetConnection 127.0.0.1 -Port 8888` 检查端口，并结束占用进程或修改配置；
   - 连接拒绝：确认服务端已启动，客户端地址和端口与服务端配置一致；
   - 地址绑定错误：本地监听使用 `0.0.0.0`，客户端连接使用实际 IP；
   - Socket 阻塞：使用 asyncio 异步读写，不使用阻塞式循环等待单个客户端；
   - 当前没有自动更换端口，端口占用时服务端应明确报错。

### 信息点：M1-02 TCP 连接建立与关闭

1. **信息内容**：
   - TCP 三次握手只建立传输连接，不代表用户已经登录；
   - 服务端接收连接后创建 `ClientSession`，登录成功后才绑定 `user_id`；
   - 客户端主动退出使用 `auth.logout`；
   - 客户端异常退出可能产生 FIN、RST 或不完整读取；
   - `IncompleteReadError` 表示消息尚未读取完整时连接关闭，`ConnectionResetError` 表示连接被重置。
2. **具体要求**：
   - 核心代码路径及函数：
     - `server/main.py:handle_client()`
     - `server/connection_manager.py:remove()`
     - `server/client_session.py:close()`
   - TCP 四次挥手：

     ```text
     客户端 FIN → 服务端 ACK
     服务端 FIN → 客户端 ACK
     ```

   - 登录前后状态：

     ```text
     TCP 已连接 + user_id=None  → 只允许认证消息
     TCP 已连接 + user_id=u_xxx → 允许业务消息
     ```

   - 断线后执行：

     ```text
     捕获异常
       ↓
     保存在线用户信息
       ↓
     ConnectionManager.remove()
       ↓
     关闭 writer
       ↓
     清理 user_id 映射
       ↓
     广播 system.user_left
     ```

   - 测试文件：[tests/test_auth_integration.py](../tests/test_auth_integration.py)
3. **设计时遇到的问题与解决方案**：
   - 半开连接：当前通过读取异常识别已报告的断线；暂未实现心跳；
   - 断线未及时发现：后续可增加 `system.ping/system.pong` 和空闲超时；
   - 重复关闭：`remove()` 对不存在的会话直接返回，`close()` 检查 `is_closing()`；
   - 资源未释放：客户端处理函数使用 `finally` 清理；
   - 异常重连：旧会话清理后允许同一账号重新登录，测试确认 `user_id` 保持不变。

### 信息点：M1-03 应用层消息协议设计

1. **信息内容**：
   - 消息使用 JSON 编码，外层使用 4 字节长度前缀；
   - 通用字段包括 `version`、`type`、`request_id`、`timestamp`、`sender`、`target`、`payload`；
   - `sender` 由服务端根据会话确认，不能直接信任客户端字段；
   - 私聊目标使用服务端生成的 `user_id`；
   - 登录、私聊、群聊、Agent 请求和系统通知使用不同 `type`。
2. **具体要求**：
   - 完整协议文档：[docs/protocol.md](protocol.md)
   - 消息类型枚举：

     | 消息类型 | 方向 | 用途 | 状态 |
     |---|---|---|---|
     | `auth.register` | 客户端 → 服务端 | 用户注册 | M1 已实现 |
     | `auth.login` | 客户端 → 服务端 | 用户登录 | M1 已实现 |
     | `auth.logout` | 客户端 → 服务端 | 用户登出 | M1 已实现 |
     | `chat.send` | 客户端 → 服务端 | 群聊请求 | M2 接入 |
     | `chat.broadcast` | 服务端 → 客户端 | 群聊广播 | M2 接入 |
     | `chat.private` | 客户端 → 服务端 | 私聊请求 | M2 接入 |
     | `user.list` | 客户端 ↔ 服务端 | 在线列表 | M2 接入 |
     | `agent.request` | 客户端 → 服务端 | Agent 请求 | M5/M6 接入 |
     | `agent.response` | 服务端 → 客户端 | Agent 结果 | M5/M6 接入 |
     | `system.success` | 服务端 → 客户端 | 成功响应 | M1 已实现 |
     | `system.error` | 服务端 → 客户端 | 错误响应 | M1 已实现 |
     | `system.user_joined` | 服务端 → 客户端 | 上线通知 | M1 已实现 |
     | `system.user_left` | 服务端 → 客户端 | 下线通知 | M1 已实现 |

   - 登录报文：

     ```json
     {
       "version": 1,
       "type": "auth.login",
       "request_id": "req-login-001",
       "payload": {
         "username": "alice",
         "password": "secret123"
       }
     }
     ```

   - 群聊报文：

     ```json
     {
       "version": 1,
       "type": "chat.send",
       "request_id": "req-chat-001",
       "target": {
         "type": "group",
         "id": "public"
       },
       "payload": {
         "content": "大家好"
       }
     }
     ```

   - 私聊报文：

     ```json
     {
       "version": 1,
       "type": "chat.private",
       "request_id": "req-private-001",
       "target": {
         "type": "user",
         "id": "u_123"
       },
       "payload": {
         "content": "你好"
       }
     }
     ```

   - Agent 请求：

     ```json
     {
       "version": 1,
       "type": "agent.request",
       "request_id": "req-agent-001",
       "target": {
         "type": "group",
         "id": "public"
       },
       "payload": {
         "command": "summarize",
         "content": "@Agent 总结最近的聊天"
       }
     }
     ```

   - 错误报文：

     ```json
     {
       "version": 1,
       "type": "system.error",
       "request_id": "req-chat-001",
       "payload": {
         "code": "AUTH_REQUIRED",
         "message": "请先登录"
       }
     }
     ```

   - 主要错误码：

     ```text
     INVALID_MESSAGE
     INVALID_JSON
     MESSAGE_TOO_LARGE
     AUTH_REQUIRED
     AUTH_FAILED
     USERNAME_EXISTS
     INVALID_CREDENTIALS
     ALREADY_AUTHENTICATED
     USER_OFFLINE
     TARGET_NOT_FOUND
     PERMISSION_DENIED
     UNSUPPORTED_TYPE
     INTERNAL_ERROR
     ```

   - 测试结果：协议和认证集成测试共 `15 passed`。
3. **设计时遇到的问题与解决方案**：
   - 协议不统一：统一维护 [docs/protocol.md](protocol.md)；
   - 字段缺失：业务路由层统一检查 `version/type/request_id/payload`；
   - 消息解析失败：`framing.py` 抛出 `ProtocolError`；
   - 客户端版本不兼容：通过 `version` 和新增消息类型扩展；
   - 密码安全：服务端使用 PBKDF2 哈希，不保存明文密码。

### 信息点：M1-04 TCP 粘包与拆包处理

1. **信息内容**：
   - TCP 是字节流，多次 `send()` 不保证对应多次 `recv()`；
   - 项目采用“4 字节大端长度 + UTF-8 JSON 消息体”；
   - 长度字段只表示 JSON 消息体长度，不包括自身；
   - 最大消息体限制为 1 MiB。
2. **具体要求**：
   - 编码函数：[server/protocol/framing.py](../server/protocol/framing.py) 的 `encode_message()`；
   - 解码函数：`read_message()`；
   - 写入函数：`write_message()`；
   - 接收逻辑：

     ```text
     读取 4 字节长度
         ↓
     校验长度是否为 1 至 1 MiB
         ↓
     readexactly(message_length)
         ↓
     UTF-8 解码
         ↓
     JSON 解析
     ```

   - 测试文件：[tests/test_framing.py](../tests/test_framing.py)；
   - 已测试半包和多报文连续到达。
3. **设计时遇到的问题与解决方案**：
   - 读取不完整：使用 `readexactly()` 持续读取；
   - 一次收到多条消息：每次只消费一条，剩余数据保留在 Reader 缓冲区；
   - 超长报文：超过 1 MiB 时抛出 `ProtocolError`；
   - 非法长度字段：长度为 0 或超过上限时拒绝；
   - 非法 JSON/UTF-8：转换为明确的协议错误并关闭当前连接；
   - 测试结果：拆包、粘包、非法消息测试均通过。

### 信息点：M1-05 并发通信模型

1. **信息内容**：
   - 服务端使用 Python `asyncio` 事件循环；
   - `asyncio.start_server()` 接收连接，每个连接由一个 `handle_client()` 协程处理；
   - 读写等待期间不会阻塞其他客户端；
   - 多客户端共享状态由 `ConnectionManager` 统一管理。
2. **具体要求**：
   - 主监听函数：`server/main.py:run_server()`；
   - 客户端任务入口：`server/main.py:handle_client()`；
   - 会话创建：`ConnectionManager.add()`；
   - 共享状态保护：`ConnectionManager._lock`；
   - 单连接写入保护：`ClientSession.send_lock`；
   - 广播使用 `asyncio.gather()` 并行发送；
   - 三客户端并发和生命周期测试位于 [tests/test_auth_integration.py](../tests/test_auth_integration.py)。
3. **设计时遇到的问题与解决方案**：
   - 消息写入错乱：每个会话使用 `send_lock`；
   - 共享字典竞态：使用 `asyncio.Lock`；
   - 单个连接发送失败影响其他用户：发送失败只移除故障会话；
   - 死锁风险：获取广播目标后释放共享锁，再进行网络发送；
   - 资源开销：当前每个连接对应一个 asyncio 任务，后续可增加最大连接数和限流。

### 信息点：M1-06 网络异常与健壮性

1. **信息内容**：
   - 服务端处理连接超时、对端关闭、连接重置、发送失败、重复连接和网络抖动；
   - Agent 模型异常由后续 M5/M6 处理，通信层不因单次 Agent 失败而关闭所有连接；
   - 当前支持客户端异常断线后重新连接和登录。
2. **具体要求**：

   | 异常类型 | 触发条件 | 处理动作 |
   |---|---|---|
   | `IncompleteReadError` | 对端关闭或消息未读完就断开 | 清理当前会话 |
   | `ConnectionResetError` | 对端发送 RST | 清理当前会话 |
   | `ProtocolError` | 非法长度、JSON 或 UTF-8 | 记录错误并关闭连接 |
   | `ConnectionError/OSError` | 发送失败 | 只移除故障会话 |
   | 重复登录 | 同一用户已有在线会话 | 返回 `LOGIN_FAILED` |
   | 未登录发送业务消息 | `session.user_id` 为空 | 返回 `AUTH_REQUIRED` |
   | 重复关闭 | 多个清理路径同时执行 | 清理操作幂等 |

   - 当前没有应用层心跳和空闲超时；
   - 服务端不主动替客户端重连，但允许客户端重新连接；
   - 异常重连测试验证了下线通知、旧会话清理和同一 `user_id` 重新登录；
   - 运行日志示例：

     ```text
     server listening on ('0.0.0.0', 8888)
     client connected: ('127.0.0.1', 64340)
     message received from ('127.0.0.1', 64340):
       {'version': 1, 'type': 'chat.send',
        'payload': {'content': 'smoke test'}}
     client disconnected: ('127.0.0.1', 64340)
     session removed: <session-id>
     client resources released: ('127.0.0.1', 64340)
     ```

3. **设计时遇到的问题与解决方案**：
   - 客户端异常不会影响其他用户：每个连接独立处理，发送失败只清理对应会话；
   - 连接重置后资源未释放：在 `handle_client()` 的 `finally` 中统一移除和关闭；
   - 旧会话阻塞重连：清理 `_user_sessions` 映射后才允许同一账号重新登录；
   - 未解决限制：暂无心跳、空闲超时、TLS 和自动重连机制。

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 | 错误处理 |
| ---- | ------ | -------- | ---- | ---- | -------- |
| `encode_message()` | 客户端网络层、服务端会话 | `server.protocol.framing` | `dict` JSON 消息 | 带长度前缀的 `bytes` | `ProtocolError` |
| `read_message()` | 客户端网络层、服务端会话 | `server.protocol.framing` | `StreamReader` | 一条 `dict` 消息 | `ProtocolError`、`IncompleteReadError` |
| `write_message()` | `ClientSession` | `server.protocol.framing` | `StreamWriter`、消息 `dict` | 无 | `ProtocolError`、连接异常 |
| `ConnectionManager.add()` | `handle_client()` | `ConnectionManager` | `reader`、`writer` | `ClientSession` | 连接异常 |
| `ConnectionManager.bind_user()` | 认证处理 | `ConnectionManager` | `session_id`、`user_id`、`username` | 无 | `KeyError`、重复登录 `ValueError` |
| `ConnectionManager.send_to_user()` | M2/M4 消息路由 | `ConnectionManager` | `user_id`、消息 `dict` | `bool` | 目标离线返回 `False` |
| `ConnectionManager.broadcast()` | M2 群聊、M1 生命周期 | `ConnectionManager` | 消息 `dict`、可选排除会话 | 成功发送数量 | 单个发送失败只清理该会话 |
| `ConnectionManager.get_online_users()` | M2 用户列表 | `ConnectionManager` | 无 | 在线用户列表 | 无 |
| `auth.login` | M3 客户端 | `UserService`、`ConnectionManager` | 用户名、密码 | `system.success` 或 `system.error` | `AUTH_FAILED`、`LOGIN_FAILED` |
| `auth.register` | M3 客户端 | `UserService` | 用户名、密码 | 服务端生成的 `user_id` | `USERNAME_EXISTS`、`INVALID_CREDENTIALS` |
| `agent.request` | M3/M2 | M5/M6 Agent 服务 | Agent 命令和目标 | `agent.response` | Agent 模块返回业务错误 |

## 5. 关键代码说明

| 文件路径 | 类/函数名称 | 功能 | 对应信息点 |
| -------- | ----------- | ---- | ---------- |
| `server/main.py` | `run_server()` | 创建并启动 TCP 监听服务 | M1-01、M1-05 |
| `server/main.py` | `handle_client()` | 处理单个客户端读取、认证、响应和清理 | M1-02、M1-06 |
| `server/main.py` | `handle_auth_message()` | 处理注册、登录和登出 | M1-02、M1-03 |
| `server/config.py` | `HOST`、`PORT` | 服务端监听配置 | M1-01 |
| `server/client_session.py` | `ClientSession.send()` | 串行发送一条消息 | M1-05 |
| `server/client_session.py` | `ClientSession.close()` | 关闭连接并等待资源释放 | M1-02、M1-06 |
| `server/connection_manager.py` | `ConnectionManager.add()` | 注册新连接 | M1-01、M1-02 |
| `server/connection_manager.py` | `ConnectionManager.bind_user()` | 绑定服务端生成的用户 ID | M1-02、M1-03 |
| `server/connection_manager.py` | `ConnectionManager.broadcast()` | 向多个客户端广播消息 | M1-05、M1-06 |
| `server/connection_manager.py` | `ConnectionManager.remove()` | 移除会话并释放资源 | M1-02、M1-06 |
| `server/protocol/framing.py` | `encode_message()` | JSON 编码和长度前缀 | M1-03、M1-04 |
| `server/protocol/framing.py` | `read_message()` | 读取和解析完整 JSON 消息 | M1-03、M1-04 |
| `server/services/user_service.py` | `register()`、`authenticate()` | 用户注册和密码验证 | M1-02、M1-03 |
| `tests/test_framing.py` | 分帧测试 | 验证半包、粘包和非法消息 | M1-04 |
| `tests/test_auth_integration.py` | 生命周期测试 | 验证三客户端、断线和重连 | M1-02、M1-05、M1-06 |

## 6. 模块集成与运行说明

- 安装依赖：

  ```powershell
  cd C:\Users\35036\AI-Chatroom
  python -m pip install -r requirements.txt
  ```

- 配置方式：
  - [server/config.py](../server/config.py) 默认配置：

    ```python
    HOST = "0.0.0.0"
    PORT = 8888
    ```

  - 局域网演示时，客户端连接运行服务端设备的局域网 IP。

- 启动步骤：

  ```powershell
  cd C:\Users\35036\AI-Chatroom
  python -m server.main
  ```

- 如何验证模块正常运行：

  ```powershell
  python -m pytest -q
  ```

  预期结果：

  ```text
  15 passed
  ```

- 如何调用模块接口：
  - 客户端按照 `docs/protocol.md` 组装 JSON；
  - 使用 4 字节大端长度前缀发送；
  - 登录成功后调用 `send_to_user()` 或 `broadcast()`；
  - M3 客户端应通过网络层调用，不应直接操作服务端 Socket。

- 与其他模块联调注意事项：
  1. 不要绕过 `framing.py` 直接发送裸 JSON；
  2. `sender`、`user_id` 和时间戳由服务端确认；
  3. 私聊目标必须使用 `user_id`；
  4. Agent 通过 `agent.request`/`agent.response` 接入；
  5. M2/M4 接入路由时不要修改 TCP 分帧逻辑；
  6. 当前用户数据为内存存储，服务端重启后账号会丢失。

## 7. 汇报要点

- 最值得讲的技术设计（1–2 项）：
  1. 使用 4 字节大端长度前缀解决 TCP 粘包和拆包；
  2. 使用 asyncio + ConnectionManager 实现多客户端并发和故障隔离。

- 最值得展示的功能：
  1. 三个客户端同时连接；
  2. 一个客户端异常断开后其他客户端继续运行；
  3. 同一账号重新连接并恢复原 `user_id`；
  4. 测试结果 `15 passed`。

- 最典型的技术问题及解决方案：
  - TCP 没有应用层消息边界，通过长度前缀和 `readexactly()` 完整读取；
  - 未登录连接收到上线事件会干扰登录响应，通过 `authenticated_only=True` 只通知已登录用户。

- 建议展示的架构图或时序图：
  - 第 2 节网络拓扑图；
  - TCP 三次握手与登录时序图；
  - asyncio 并发架构图；
  - 异常断线重连流程。

- 相关截图与演示视频位置：
  - 当前仓库尚未提交截图和视频；
  - 建议将运行截图和录屏放入 `docs/assets/`，并在此处补充相对路径。

- 可以用一句话总结的模块贡献：

  > M1 为聊天室提供了可靠的 TCP 长连接、统一消息协议、粘包拆包处理和可供多模块复用的并发通信底座。

## 8. 尚存不足

- 未完成的功能：
  - `chat.send`、`chat.private`、`user.list` 的业务路由由 M2/M4 接入；
  - Agent 工具调用和模型服务由 M5/M6 接入；
  - GUI 客户端由 M3 实现；
  - 数据库存储由 M2/M4 实现。

- 已知缺陷：
  - 当前用户数据保存在内存中，服务端重启后丢失；
  - 认证和消息协议当前未启用 TLS；
  - `framing.py` 负责传输层格式校验，完整字段校验需要在业务路由层完成；
  - 当前还没有心跳和空闲连接超时。

- 性能或安全限制：
  - 当前未限制最大连接数量；
  - 当前未实现连接限流和消息频率限制；
  - TCP 明文传输不适合不受信任网络；
  - Agent 服务异常处理需要由后续模块补充。

- 后续改进方向：
  1. 增加 `system.ping/system.pong` 心跳；
  2. 增加空闲连接超时；
  3. 增加 TLS；
  4. 将 `UserService` 替换为数据库实现；
  5. 增加消息字段校验、连接数限制和限流；
  6. 完成 M2/M4 的群聊、私聊和在线用户路由。
