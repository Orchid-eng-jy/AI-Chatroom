<div align="center">
<img src="client/assets/app_icon.png" width="100" alt="AI-Chatroom 图标" />

# AI-Chatroom

**让多人聊天与 AI 协作发生在同一个桌面工作区。**

Python · asyncio · TCP Socket · Tkinter · SQLite · LLM Agent

![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)
![Version](https://img.shields.io/badge/version-0.3.0-7C3AED)
![Protocol](https://img.shields.io/badge/protocol-TCP%20%2B%20JSON-0EA5E9)
![Agent](https://img.shields.io/badge/Agent-tool%20calling-10B981)

[快速开始](#快速开始) · [AI 助手](#ai-助手) · [系统架构](#系统架构) · [技术文档](#技术文档)

</div>

基于 C/S 架构的多人在线聊天室，将实时通信、消息持久化和 AI Agent 工具调用整合在一个 Python 桌面应用中。项目来自计算机网络课程设计，既可展示 TCP 分帧与并发通信，也可体验群聊总结、待办提取和上下文问答。

## 界面预览

![聊天工作区](docs/images/chatroom.jpg)

> 主界面为包内使用手册提供的本地演示截图；演示模式中的消息和 AI 回复为样例。实际通信请使用服务端模式。

<details>
<summary>查看 Agent 总结示例</summary>

![Agent 总结示例](docs/images/agent-summary.jpg)

截图来自项目使用手册，部分界面可能与当前版本存在细节差异。

</details>

## 功能亮点

| 能力 | 实现内容 |
| --- | --- |
| 多人实时通信 | 注册与数字账号登录、在线状态、群聊、私聊、好友申请和群邀请 |
| 消息连续性 | SQLite 历史记录、关键词与日期搜索、离线私信、断线待发与重连补发 |
| AI 协作 | 群聊总结、待办提取、历史问答、独立 Agent 私聊、回复草稿辅助 |
| 真实工具调用 | 读取历史、搜索消息、查询成员、保存总结；服务端校验会话权限并记录执行过程 |
| 个性化体验 | 头像与简介、会话背景、匿名群聊、两分钟消息撤回、VIP 文字样式 |
| 网络实验 | 4 字节长度前缀分帧、真实 TCP 收发日志、受控拆分与合并代理 |

## 快速开始

需要 **Python 3.10+ 和 Tkinter**，推荐使用独立虚拟环境。Windows 通常随 Python 提供 Tkinter；Linux 需安装系统对应的 Tk 支持。

```bash
git clone https://github.com/Orchid-eng-jy/AI-Chatroom.git
cd AI-Chatroom
python -m venv .venv
```

激活环境：Windows PowerShell 使用 `.\.venv\Scripts\Activate.ps1`；macOS / Linux 使用 `source .venv/bin/activate`。

```bash
python -m pip install -r requirements.txt
python -m tkinter
```

先启动服务端：

```bash
python -m server.main
```

在另一个已激活环境的终端启动客户端，每执行一次可打开一个客户端：

```bash
python -m client
```

1. 点击「注册账号」，填写昵称和密码；记住服务器分配的固定数字账号。
2. 使用不同账号打开多个客户端，即可验证群聊和私聊。
3. 同机默认连接 `127.0.0.1:8888`；跨电脑时展开「连接设置」，填写服务器局域网 IPv4 地址。

仅预览界面可运行 `python -m client --demo`，此模式不连接 TCP 服务端。

**源码与便携版：** 本仓库不包含 `runtime/` 和本地聊天数据。Windows 源码运行可使用 `START_SERVER.cmd` / `START_CLIENT.cmd`；中文「一键启动」及相关入口依赖原便携包自带的 `runtime/`，直接克隆后请使用上面的源码启动命令。

## AI 助手

群聊中发送 `@Agent 总结当前讨论`，或点击右侧「总结」「待办」快捷任务；也可以选择左侧「Agent（私聊助手）」直接提问。

```text
@Agent 总结今天的讨论，并列出尚未解决的问题
@Agent 提取待办事项，列出负责人和时间
@Agent 刚才确定的会议地点是什么？
```

默认使用 `local-baseline-v1` 确定性离线基线，能执行真实工具与权限验证，适合无网络验收；它不具备通用大模型的生成能力。接入支持工具调用的 OpenAI 兼容模型，在**服务端终端**设置：

```powershell
$env:AGENT_PROVIDER="openai"
$env:AGENT_API_BASE="https://api.deepseek.com/v1"
$env:AGENT_MODEL="deepseek-chat"
$env:AGENT_API_KEY="<你的 API Key>"
python -m server.main
```

密钥通过环境变量提供。`.env` 不会被自动加载。

| 配置 | 默认值 / 用途 |
| --- | --- |
| `CHATROOM_DB_PATH` | `data/chatroom.db`，首次启动自动初始化 |
| `CHATROOM_TCP_TRACE` | 默认开启，设为 `0` 关闭终端收发日志 |
| `AGENT_PROVIDER` | 无密钥时默认 `local`；远端接口使用 `openai` |
| `AGENT_TASK_TIMEOUT` | `120` 秒，整个 Agent 任务的时间上限 |
| `AGENT_REQUEST_TIMEOUT` | `45` 秒，单次模型请求参数 |
| `AGENT_MAX_ROUNDS` / `AGENT_MAX_TOOL_CALLS` | `6` / `12`，限制工具循环 |
| `CHATROOM_VIP_NAMES` | 管理员指定 VIP 数字账号，逗号分隔 |

## 系统架构

```mermaid
flowchart LR
    A[多个 Tkinter 客户端] <-->|TCP · 长度前缀 + JSON| B[asyncio 服务端]
    B --> C[认证 / 会话 / 消息路由]
    C --> D[(SQLite)]
    B --> E[Agent 编排与权限校验]
    E <--> F[离线基线 / OpenAI 兼容模型]
    E --> G[历史 / 搜索 / 成员 / 总结工具]
    G --> D
    E --> H[任务与工具执行日志]
    H --> D
```

应用层每帧由 **4 字节无符号大端长度 + UTF-8 JSON** 构成，正文上限 1 MiB。客户端维护接收缓冲，服务端按长度读取，处理 TCP 字节流中的半帧及多帧；请求通过 `request_id` 关联响应。

Agent 先校验登录会话与群成员身份，再执行范围受限的工具；记录原始参数、实际执行参数、授权上下文与返回结果，方便按任务追踪。

```text
client/           桌面界面、网络传输、本机历史与待发队列
server/           异步服务端、通信协议、Agent 编排与工具
member_b/         数据库、用户、社交、消息和业务路由
tools/           端到端验收、TCP 代理及管理脚本
docs/             协议、模块设计、演示指南及界面图片
```

## 验证与网络演示

在仓库根目录运行，脚本使用临时数据库和回环连接：

```bash
python tools/e2e_agent_check.py
python tools/e2e_vip_check.py
```

2026-12-15 本地使用随包 Python 3.13.9 验证：**Agent 17/17、VIP 9/9 通过**。覆盖真实 TCP、数据库、工具执行与越权拦截，以及样式权限、历史回放和离线补投。本次 Agent 验证采用离线基线，未调用远端付费模型。发布包未附带 `tests/`，因此不提供依赖该目录的测试命令。

受控拆包 / 合并演示：先启动服务端，再运行代理：

```bash
python tools/tcp_fragment_proxy.py
```

发送客户端直连 `8888`，接收客户端连接代理 `8889`。代理终端输入 `split` 或 `merge`，再发送聊天消息，观察接收端的真实缓冲与解析日志。代理写入次数不等于 TCP 包数或 `recv()` 次数。[完整操作说明](docs/usage.md)

## 技术文档

| 文档 | 内容 |
| --- | --- |
| [详细使用指南](docs/usage.md) | 启动、TCP 日志、代理演示、VIP 管理及常见问题 |
| [系统架构](docs/architecture.md) | 模块与数据流 |
| [通信协议](docs/protocol.md) | 报文约定、错误码与分帧 |
| [客户端说明](client/README.md) | 会话、历史与重连 |
| [Agent 核心](docs/m5-agent-core.md) | 上下文、模型接入和任务编排 |
| [Agent 工具](docs/m6-agent-tools.md) | 工具执行、权限边界和日志 |
| [数据库与持久化](docs/m4-database-persistence.md) | 数据模型及存储机制 |
| [课堂展示流程](docs/demo-script.md) | 多客户端演示步骤 |

当前版本面向本机与受控局域网教学演示，未实现 TLS、心跳及空闲超时。匿名仅隐藏面向其他成员的身份，服务器仍保存真实发送者用于权限校验与审计。
