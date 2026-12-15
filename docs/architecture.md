# 系统架构

本文档描述服务端分层、并发模型与模块依赖，重点覆盖 M1/M2/M4 与 M5/M6 的衔接方式。

## 1. 分层

```text
┌──────────────────────────────────────────────────────────────────────┐
│ 客户端  client/                                                       │
│   app.py（Tkinter GUI） ├─ transport.py（读写线程/事件队列）           │
│   wire.py（协议编解码） ├─ model.py（会话消息存储）                     │
└───────────────────────────────┬──────────────────────────────────────┘
                                │ TCP + 4 字节大端长度前缀 + UTF-8 JSON
┌───────────────────────────────▼──────────────────────────────────────┐
│ 网络接入层  server/                                                   │
│   main.py（asyncio.start_server、连接生命周期、认证消息）              │
│   connection_manager.py（会话表、按用户投递、广播）                     │
│   client_session.py（单连接写锁）                                      │
│   protocol/framing.py（分帧、长度上限、错误）                           │
├──────────────────────────────────────────────────────────────────────┤
│ 服务端业务层  member_b/                                                │
│   router.py（登录态前置校验）                                          │
│   message_service.py（群聊/私聊/历史/群组/Agent 转发）                  │
│   user_service.py（注册登录、PBKDF2 哈希）                              │
│   database.py（SQLite 仓储、事务、索引）                                │
├──────────────────────────────────────────────────────────────────────┤
│ Agent 层  server/agent/                                               │
│   service.py（任务状态机、工具循环、超时、熔断、投递）                   │
│   request.py（agent.request 解析 / agent.response 构造）               │
│   prompts.py · context.py（提示词与上下文构造）                         │
│   models.py（OpenAI 兼容 / Anthropic / 本地基线）                       │
│   tools.py（工具声明、校验、授权、执行）                                │
│   logstore.py（任务与工具日志）                                         │
└──────────────────────────────────────────────────────────────────────┘
```

## 2. 消息调用链

```text
Socket 字节流
  → framing.read_message()           取出完整 JSON
  → main.handle_client()             认证类消息走 handle_auth_message
  → router.MessageRouter.dispatch()  未登录直接 AUTH_REQUIRED
  → message_service.handle_message() 按 type 分发
       ├─ chat.send / chat.private / chat.history / group.* → 数据库 + 广播
       └─ agent.request → AgentService.handle_request()
                            → 建任务 + asyncio.Task
                            → 模型 → 工具 → 模型 → 落库 → 广播 agent.response
```

## 3. 并发模型

| 层面 | 机制 | 说明 |
|---|---|---|
| 连接 | 每连接一个协程 | `asyncio.start_server` 的回调即协程 |
| 共享状态 | `ConnectionManager._lock`（`asyncio.Lock`） | 会话表增删改查 |
| 单连接写 | `ClientSession.send_lock` | 防止多协程交错写入 |
| 数据库 | `Database._lock`（`threading.RLock`）+ WAL | 允许 `to_thread` 中的查询与主协程共存 |
| Agent 任务 | 独立 `asyncio.Task` + `(user, scope)` 去重 | 不阻塞读循环 |
| 阻塞调用 | `asyncio.to_thread` | 模型 HTTP、SQLite 查询 |

## 4. 目录树（服务端）

```text
server/
├── main.py                 启动、连接处理、认证消息、事件广播
├── config.py               HOST / PORT
├── connection_manager.py   会话与投递
├── client_session.py       连接封装（写锁、关闭）
├── protocol/
│   ├── framing.py          4 字节长度前缀 + JSON
│   ├── messages.py         历史占位（协议见 docs/protocol.md）
│   └── errors.py           历史占位（错误码见 server/agent/errors.py）
├── services/
│   ├── agent_service.py    AgentService 装配入口
│   └── message_service.py  历史占位
└── agent/
    ├── config.py           运行参数
    ├── errors.py           错误码
    ├── request.py          请求解析与响应构造
    ├── prompts.py          提示词与待办契约
    ├── context.py          上下文构造与围栏
    ├── models.py           模型适配器
    ├── tools.py            工具层
    ├── logstore.py         任务/工具日志
    └── service.py          编排
```

## 5. 关键设计取舍

1. **业务层不直接写 Socket**：`MessageService` 只返回响应报文，由 `handle_client` 统一发送；Agent 的异步回复通过 `ConnectionManager.send_to_user` 主动投递。
2. **Agent 与聊天解耦**：`AgentService` 只依赖 `Database` 与 `ConnectionManager` 的公开方法，可单独测试（见 `tests/test_agent_service.py` 的假连接管理器）。
3. **权限三层校验**：路由层（登录态）→ 服务层（群成员/对象存在）→ 工具层（参数范围），任一层失效都不会越权。
4. **模型可替换**：内部消息格式与厂商无关，`AgentService` 不感知 OpenAI/Anthropic/本地基线差异。
