# M3 客户端 GUI 与交互模块技术说明书

## 1. 模块基本信息

| 项目 | 内容 |
| --- | --- |
| 模块名称 | AI-Chatroom 桌面客户端|
| 对应任务 | 3.1 注册登录界面、3.2 聊天室主界面、3.3 私聊群聊切换、3.4 在线用户展示、3.5 异步接收消息，均为 P0 |
| 交付状态 | 五项任务已接入小组 TCP 服务器，并通过三个独立客户端的集成测试 |
| 开发语言与依赖 | Python 3.10+，标准库 Tkinter/ttk、socket、threading、queue、sqlite3。此次在 Windows 上使用 Python 3.13.9、Tk 8.6.15、SQLite 3.51.0 实测 |
| 模块接口 | 桌面入口 `python -m client`。客户端组装 v1 JSON 请求并消费服务器响应，界面和传输层通过消息队列交互 |
| 模块依赖 | A 提供 TCP 服务与协议，B 提供认证、成员、路由与历史存储，D 提供 Agent 处理与回复，E 使用客户端执行整体验收 |

## 2. 模块整体设计

每个客户端窗口对应一次登录。用户可以边输入边收消息，也可以在群聊与私聊间保留各自的草稿。界面采用事件驱动设计，`ChatApp` 负责窗口与操作流程，`ChatStore` 管理会话记录，`TcpTransport` 负责套接字。演示模式用 `DemoTransport` 生成本地事件，供单机演练。

```mermaid
flowchart LR
    A["登录页：方式、账号、密码、连接设置"] --> B["ChatApp 主窗口"]
    B --> C["左侧：会话、未读、连接操作"]
    B --> D["中央：历史、查找、输入与发送"]
    B --> E["右侧：Agent、成员、连接状态"]
    B <--> F["ChatStore：分会话缓存"]
    B --> G["Outbox：本机待发消息"]
    G --> H["TcpTransport：网络收发"]
    H <--> S["TCP 服务器"]
    H --> B
```

| 数据 | 归属和用途 |
| --- | --- |
| `user`、`users`、`current` | 当前账号、已知成员状态、所选会话。会话键为 `group:<群ID>` 或 `dm:<对方用户ID>` |
| `messages`、`drafts`、`unread` | 按会话保存已加载的消息、窗口内草稿、未读数。切换会话不会把上一段文字发给新对象 |
| `pending[request_id]` | 记录请求种类、会话、提交时间，用于匹配响应、判断超时 |
| `Outbox` | 在本机按服务器和账号保存普通待发消息。每条保存唯一请求编号、原会话、正文、时间与入队顺序。服务器确认后移除 |
| `loaded`、`agent_states` | 记录已加载历史的会话及各会话 Agent 状态，避免一个会话的结果覆盖另一个 |
| `anonymous_mode`、`anonymous_check` | 群聊可选的匿名发送状态及控件；切换到私聊或 Agent 私聊时立即隐藏控件并清除状态 |

## 3. 详细功能说明

### M3-01 · GUI 技术选型与结构

**信息内容。** Tkinter 可直接使用 Python 的标准库，适合小组在 Windows 上启动多个独立客户端。ttk 提供输入框、下拉框与会话树，`Text` 控件支持消息分色、输入和滚动，`Toplevel` 显示非阻塞私信提醒。

**具体要求与证据。** 登录页由 `show_login()` 创建，聊天室由 `show_chat()` 创建。切换页面时保留窗口控制器和传输对象。连接失败时，登录页底部会显示原因。代码分工见第 5 节。

**问题与解决。** Windows 显示缩放会放大字体，固定宽度侧栏可能截断项目名。窗口按 DPI 和可用屏幕计算初始尺寸，`ScrollingTitle` 测量实际字宽，超出后自动往返滚动。登录页把错误提示固定在底部，减少表单挤压造成的遮挡。本次截图及联调在 Windows 完成。

### M3-02 · 登录和会话交互流程

**信息内容。** 在登录页选择「小组服务器」。同机默认连接 `127.0.0.1:8888`，跨机时展开「连接设置」。注册成功后客户端自动发送登录请求。只有收到登录成功响应后才进入聊天室。

**具体要求与操作流程。**

```mermaid
flowchart TD
    A["输入账号，点击注册或登录"] --> B{"本地校验通过？"}
    B -- 否 --> A
    B -- 是 --> C["后台建立 TCP 连接"]
    C --> D{"注册新账号？"}
    D -- 是 --> E["auth.register → system.success"]
    E --> F["auth.login → system.success"]
    D -- 否 --> F
    F --> G["group.list / user.list → 群组、在线成员和私聊联系人"]
    G --> H["选择会话 → chat.history → 显示历史"]
    H --> I["发送 → 群聊回显或私聊确认"]
    I --> H
    H --> J["退出登录 → 关闭 TCP 连接，返回登录页"]
```

**问题与解决。** `authenticate()` 在发起连接前校验用户名、密码与端口。连接和认证期间禁用重复提交。重复用户名或重复登录由服务器判断，`system.error` 的说明显示在页面底部。连接阶段超时阈值为 8 秒，认证为 12 秒。失败后恢复登录控件，已进入聊天室的用户可在原窗口重新连接。三客户端测试覆盖短密码、重复注册、服务器不可达与恢复后重连。

### M3-03 · 消息展示与用户交互

**信息内容。** 聊天记录显示发送人、时间、正文和本人消息的状态。自己的消息靠右，普通来信靠左，系统消息居中，Agent 回复单独着色。接收私信会弹出预览，未查看的会话显示红点与未读数。用户打开会话后清除该会话的未读标记。

**具体要求与控件映射。**

| 界面控件 | 对应函数 | 行为与报文 |
| --- | --- | --- |
| ① 会话列表、右上角「发起私聊」 | `choose_conversation()`、`switch_conversation()`、`find_private_contact()` | 切换时保存草稿，首次进入加载 `chat.history`。输入对方的注册用户名可通过 `user.lookup` 打开私聊 |
| ② 消息区、查找、刷新记录 | `render_messages()`、`search_history()`、`load_history()` | 支持关键词和日期范围。联网查服务器完整会话记录，离线查本机已保存记录。普通窗口最多展示 500 条，后台同步每会话最近 100 条 |
| ③ 输入框和发送按钮 | `enter_send()`、`send_message()` | Enter 发送，Shift+Enter 换行。普通文本限 1–5000 个字符。线上发送 `chat.send` 或 `chat.private`，离线时先入本机队列 |
| ④ Agent 快捷按钮 | `agent_prompt()`、`send_message()`、`set_agent()` | 快捷按钮填入指令，用户提交后发 `agent.request`。状态和回复回到原会话 |
| ⑤ 连接按钮、右侧成员 | `simulate_disconnect()`、`reconnect()`、`refresh_members()` | 重连重新认证，刷新成员和会话历史并补发。成员变化来自 `user.list` 与上下线推送 |
| ⑥ 匿名发送复选框、Agent 私聊会话 | `update_enabled()`、`ensure_agent_conversation()`、`send_message()` | 只在群聊中显示匿名复选框；左侧固定提供「Agent（私聊助手）」会话，私聊正文直接作为问答任务，不要求 `@Agent` |

**问题与解决。** 历史、实时回显和本地发送占位可能指向同一条消息。`ChatStore.add()` 按服务端消息编号或本人的请求编号合并；历史响应还需匹配发起请求的会话。用户阅读旧记录时保留滚动位置，主动发送时滚动到末尾。集成测试验证刷新后只有一条同样的消息，甲给乙的私信也不会出现在丙的聊天记录中。

### M3-04 · 网络通信与 GUI 线程协作

**信息内容。** TCP 只提供字节流。发送线程写入「4 字节大端长度前缀 + UTF-8 JSON」，接收线程把字节交给 `Decoder.feed()`。一条消息可以跨多次读取，一次读取也可解析出多条。Tk 主线程只处理完整事件。

**具体要求与关键代码。** `TcpTransport._receive()` 建立连接并执行 `recv(65536)`，`_send()` 执行 `sendall()`。发送队列容量为 256，接收事件队列为 2000。主线程在 `ChatApp.poll()` 中每轮最多处理 100 个事件，以便把控制权交回界面。

```mermaid
sequenceDiagram
    participant T as Tk 主线程
    participant W as 发送线程
    participant S as TCP 服务器
    participant R as 接收线程
    T->>W: outgoing.put_nowait(报文)
    W->>S: sendall(带长度前缀的 JSON)
    S-->>R: TCP 字节流
    R->>R: Decoder.feed() 拆出完整报文
    R-->>T: 放入 events 队列
    T->>T: after(50 ms) → poll → handle_server → 更新会话
```

**问题与解决。** 在按钮回调里等待网络会阻塞输入，后台线程直接修改 Tk 控件又会造成线程冲突。当前实现把两种操作分别交给网络线程和 Tk 主线程。关闭窗口时设置停止标志，关闭套接字以唤醒接收线程，并取消 Tk 的轮询定时器。三个窗口并发收发及反复断线的验证见第 6 节。

### M3-05 · 客户端状态与异常反馈

**信息内容与状态变更。**

| 状态 | 进入条件 | 界面与下一步 |
| --- | --- | --- |
| `offline` | 初次启动或连接中断 | 登录页允许提交。在已登录的聊天页，普通消息可入队并显示「等待联网」，可点击「重新连接」 |
| `connecting` | 发起连接或重连 | 显示等待提示，禁用重复连接 |
| `authenticating` | 套接字已连接 | 等待账号验证。失败回到断开状态并显示原因 |
| `online` | 登录成功 | 刷新群组与成员，加载历史。按入队顺序逐条发送普通消息，收到确认后再发下一条 |

**具体要求与证据。** 发送方断线时，文本先保存在本机，状态为「等待联网」。发送方在线、接收方离线时，服务器保存私信，发送方看到「已保存离线留言」。在线推送或群聊回显可显示「服务端已确认」。对方确认已读属于另一项功能。群成员资格失效时显示发送失败及服务端原因。演示模式还可模拟 Agent 不可用。

**问题与解决。** 发送方在服务器落库后、收到确认前掉线，重连可能产生重复消息。客户端把原 `request_id` 连同正文保存在本机 SQLite；服务端按 `(sender_id, client_request_id)` 唯一约束识别重试，返回原消息编号。这样即使关闭客户端，同机同账号再次登录同一服务器也能继续补发。普通消息收到明确拒绝后标为「发送失败」。Agent 任务需要在线，断线或超时会显示结果未知，避免自动重复执行。

## 4. 跨模块接口说明

| 接口 | 调用方 | 被调用方 | 输入 | 输出 | 错误处理 |
| --- | --- | --- | --- | --- | --- |
| `auth.register`、`auth.login` | M3 登录页 | M1、M2 | 用户名、密码、请求编号 | `system.success`，登录响应含用户身份 | 展示校验、账号冲突、密码或连接错误 |
| `group.list`、`user.list`、`user.lookup` | M3 会话栏 | M2、M4 | 当前连接身份，查找时附用户名 | 群列表、在线成员与私聊联系人、目标用户 ID | 找不到用户时保留当前会话 |
| `chat.send`、`chat.private` | M3 发送队列 | M2、M4 | 请求编号、目标类型和 ID、正文 | 群聊回显 `chat.broadcast`；私聊回 `system.success`，接收方收到 `chat.private` | 明确拒绝显示失败，断线后保留原编号重试 |
| `chat.private.received` | M3 收件端 | M2、M4 | 服务端消息编号 | 服务器清除该用户的待投递项 | 接收确认丢失时可再次投递，客户端按消息编号合并 |
| `chat.history` | M3 历史区 | M2、M4 | 目标、条数上限 | 当前账号有权访问的消息列表 | 校验响应会话和参与者，服务端拒绝时展示原因 |
| `system.user_joined`、`system.user_left` | M1/M2 | M3 成员列表 | 用户 ID、用户名 | 更新在线标识，保留已有私聊入口 | 重新登录时重新请求成员列表 |
| `agent.request` | M3 助手入口 | M5、M6 | 请求编号、命令、目标会话、任务文本 | `agent.status`、`agent.response` 或错误 | 在原会话更新任务状态，普通聊天仍可使用 |

完整报文示例见[项目协议](protocol.md)。服务端负责身份验证、授权、存储和投递，客户端负责展示、待发队列和接收确认。

## 5. 关键代码说明

| 文件路径 | 类或函数 | 功能 | 对应信息点 |
| --- | --- | --- | --- |
| [client/app.py](../client/app.py) | `ChatApp.show_login / show_chat / authenticate` | 页面布局、校验、注册登录 | M3-01、02 |
| [client/app.py](../client/app.py) | `switch_conversation / handle_server / render_messages` | 会话切换、推送分发、消息渲染 | M3-02、03 |
| [client/chat_widgets.py](../client/chat_widgets.py) | `PrivateAlert / ScrollingTitle` | 私信预览、自动滚动标题 | M3-01、03 |
| [client/model.py](../client/model.py) | `ChatStore.add / status / search` | 分会话缓存、去重、状态和查找 | M3-03、05 |
| [client/transport.py](../client/transport.py) | `TcpTransport / DemoTransport` | 真实网络收发与单机演示事件 | M3-04 |
| [client/protocol.py](../client/protocol.py)、[client/wire.py](../client/wire.py) | `Decoder.feed / encode / packet_for / history_message` | 编解码、动作转换与历史校验 | M3-03、04 |
| [client/outbox.py](../client/outbox.py)、[client/app.py](../client/app.py) | `Outbox.add / remove`、`flush_outbox / reconnect / poll` | 待发消息落盘、确认移除、重连与主线程调度 | M3-04、05 |

## 6. 模块集成与运行说明

1. 在项目根目录开启两个终端，第一个执行 `python -m server.main`，第二个执行 `python -m client`。Windows 也可双击 `START_SERVER.cmd` 和 `START_CLIENT.cmd`。Tkinter 可用时，客户端运行无需第三方 Python 包。
2. 再启动两个客户端，分别注册或登录三个账号。在同机使用默认地址，跨机时填写服务端所在电脑的局域网地址和监听端口。各窗口连接同一台服务器。
3. 甲给群里发一条带独特文字的消息，观察三个窗口。甲给乙私发另一条，检查乙的弹窗与左侧红点，丙保持在群聊。甲点「模拟断线」，在私聊和群聊中各发一条，点击「重新连接」后核对补发顺序，再点「刷新记录」核对条数。
4. 联调时同时使用本仓库当前的客户端和服务端。服务器保留原数据库并在启动时更新表结构。真实模式的本机队列默认保存在 Windows 用户目录 `%LOCALAPPDATA%\AI-Chatroom\outbox.sqlite3`。演示模式用 `python -m client --demo` 启动，样例和待发队列仅在该次会话内使用。

**本次验证（2026-11-17，Windows）。** 在真实回环 TCP 连接与隔离的临时数据库上，三客户端测试验证了群聊广播、私聊隔离、弹窗与未读、离线收件与发件、重连前后的草稿，以及服务器已保存但发送方未收到确认时的重复保护。完整项目测试结果为 **70 passed in 10.35s**，包含其他成员模块。复现窗口联调用例可执行以下命令。

```powershell
python -m unittest tests.test_client_group_server -v
```

按上述命令独立复跑后，`test_demo_reconnect` 和 `test_three_clients` 均为 `ok`，共用时 6.915 秒。[三客户端与演示模式联调代码](../tests/test_client_group_server.py) · [重试与持久化验证](../member_b/tests/test_database.py)

## 7. 汇报要点

- **值得讲的设计。** 用 M3-04 的时序图解释后台收到半个报文时，为何窗口还能输入和切换会话。再用 M3-05 的状态表解释本机待发、服务器确认和收件人上线补投的差别。
- **现场操作。** 让甲断线，先发一条私信，再发一条群消息。甲窗口立即显示两个待发项，重连后乙收到私信，丙只收到群消息。最后刷新记录，验证每条只出现一次。[课堂展示步骤](demo-script.md)
- **可用素材。** 本机课堂展示材料位于 `docs/evidence/m3/`，组内演示视频可按三窗口脚本录制。
- **一句话介绍。** 我负责让用户能在一个桌面窗口里登录、切换会话、收发消息，并在断线后把已经点过发送的消息可靠地补发出去。

本机记录保存、离线搜索和离线补发的更新设计见[聊天拓展模块技术说明书](m7-chat-extensions.md)。

## 8. 尚存不足

- 重连由用户点击触发。离线期间可向已有会话发消息，首次按用户名查找联系人、执行 Agent 任务仍需联网。
- 界面一次同步最近 100 条历史，尚无向前翻页。联网搜索覆盖当前会话的服务器记录，每次最多显示最近 500 条匹配项。离线搜索覆盖本机已同步记录。
- 客户端和服务端使用明文 TCP，本机待发数据库也未加密，适用于本机或受控教学网络。当前未实现心跳或 RTT 显示。
- 主线程每 50 毫秒检查事件，并在当前会话重绘已加载消息。已有三客户端功能验证；高并发容量与跨平台显示效果尚待专门测试。
