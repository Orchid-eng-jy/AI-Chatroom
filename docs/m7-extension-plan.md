# M7. 拓展功能设计（三项）

> 对应清单 M7-01（需求与设计依据）、M7-02（实现机制）、M7-03（效果验证）。
> 本文件是**设计稿**，实现与测试记录在各自小节补齐后即可作为交付材料。

## 0. 现状与缺口

| 能力 | 当前实现 | 缺口 |
|---|---|---|
| 历史检索 | 服务端 `chat.history` 支持 `keyword`/`start_time`/`limit≤500`；客户端只能过滤**已加载**的 500 条 | 无索引（`LIKE '%kw%'` 全表扫）、无分页游标、无相关性排序、搜索范围仅本地缓存 |
| 连接健康 | 无心跳；断线依赖 TCP RST 或读写异常；README 标注"心跳机制 暂未实现" | 半开连接发现不了、无 RTT/丢包数据、弱网无提示、重连靠用户手点 |
| Agent 待办 | `save_summary` 把 `todos_json` 存进 `agent_summaries`，客户端只显示文本 | 待办不可勾选、不可指派、不提醒、重启后不可追踪 |

三项拓展分别覆盖**数据检索**、**网络质量**、**AI 业务闭环**三个方向，互不重叠，且都建立在已有模块之上。

---

## E1. 服务端全文检索与游标分页

### E1-1 需求与设计依据（M7-01）

**解决的问题**：群聊消息超过几百条后，用户找不到"上周谁说过截止时间"，客户端搜索只在本地缓存里找，重启即失效。

**目标用户与场景**：

1. 学生 A 想找"数据库索引"相关的历史结论 → 输入关键词，得到跨全量的命中列表；
2. 学生 B 答辩时演示"检索 → 跳转到上下文 → 继续对话"；
3. Agent 的 `search_messages` 工具复用同一套索引（M6 已存在该工具，当前走 `LIKE`）。

**与基本功能的区别**：基本功能是"按会话拉最近 N 条"；拓展是"全量检索 + 相关性排序 + 分页 + 定位"。

**依赖模块**：M1 分帧、M2 路由与权限、M4 SQLite、M3 GUI。

### E1-2 实现机制（M7-02）

**（a）中文检索方案（已实测，是本题最大的技术点）**

SQLite 3.50.4 自带 FTS5，但默认分词器对中文无效：

| 方案 | 实测结果 |
|---|---|
| `unicode61` | 连续中文被当成**一个 token**，`MATCH '索引'` 命中 0 |
| `trigram` | 需要 ≥3 字：`MATCH '索引'` 命中 0，`MATCH '索引优化'` 命中 1 |
| `LIKE '%索引%'` | 命中，但无法用索引，10 万行时线性扫描 |
| **应用层 bigram + 短语查询** | `索引`/`数据库`/`数据库索引`/`小红负责` 全部命中，且可用 `bm25()` 排序、`snippet()` 高亮 |

结论：写入时把正文切成 bigram 序列存进 FTS 列，查询时用同样的切分生成**短语查询**：

```text
正文：数据库索引优化由小红负责
索引列：数据 据库 库索 索引 引优 优化 化由 由小 小红 红负 负责
查询"数据库" -> grams: 数据 据库 -> MATCH '"数据 据库"'  (命中 1)
查询"索引"   -> MATCH '索引'                              (命中 2，bm25 排序正确)
查询"不存在的词" -> 0 命中（短语不连续）
```

**（b）数据层改动**

```sql
-- 派生索引表：与 messages 同库，写入时同步维护
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    message_id UNINDEXED, conversation_type UNINDEXED, scope_id UNINDEXED,
    grams, tokenize='unicode61'
);
-- 分页游标索引
CREATE INDEX IF NOT EXISTS idx_messages_cursor ON messages(created_at, rowid);
```

写入：`Database._insert_message()` 在同一事务里追加一条 `messages_fts` 记录（bigram 由 `text_grams()` 生成）。
删除/撤回（未来）：同事务删除对应行。

**（c）查询接口**

```python
def search_messages(
    self, *, scope_type: str, scope_id: str, viewer_id: str,
    keyword: str, limit: int = 30, before: tuple[str, int] | None = None,
) -> tuple[list[dict], bool]:
    """返回 (rows, has_more)；权限由调用方保证 scope 已鉴权。"""
    expr = phrase_expression(keyword)          # "数据 据库"
    sql = """SELECT m.*, bm25(messages_fts) AS score,
                    snippet(messages_fts, 3, '[', ']', '…', 12) AS highlight
             FROM messages_fts JOIN messages m ON m.message_id = messages_fts.message_id
             WHERE messages_fts MATCH ? AND scope/类型条件
               AND (m.created_at, m.rowid) < (?, ?)     -- 游标
             ORDER BY score LIMIT ?"""
```

**（d）协议改动**（`docs/protocol.md` 5.8 新增）

```json
// C→S
{"version":1,"type":"chat.search","request_id":"req-101",
 "target":{"type":"group","id":"public"},
 "payload":{"keyword":"数据库索引","limit":30,"before":{"created_at":"2026-11-17T04:41:43Z","rowid":812}}}
// S→C
{"version":1,"type":"chat.search","request_id":"req-101",
 "payload":{"keyword":"数据库索引","count":2,"has_more":false,
   "messages":[{"message_id":"msg_...","sender":"小红","content":"…","created_at":"…",
                "highlight":"数据库[索引]优化由小红负责","score":-1.17e-6}]}}
```

**（e）客户端**：搜索框输入后 300 ms 防抖，取消上一次请求（`request_id` 丢弃过期响应）；结果列表显示高亮片段与时间；点击结果 → `chat.history(before_message_id)` 拉取前后各 10 条并滚动定位。

### E1-3 验证方案（M7-03）

| 类型 | 用例 | 判定 |
|---|---|---|
| 正常 | 2 字词"索引"、3 字词"数据库"、5 字词"数据库索引" | 命中数与预期一致，bm25 顺序合理 |
| 边界 | 空关键词、仅标点、超长 200 字 | 空关键词返回 `INVALID_MESSAGE`；标点返回 0 条 |
| 权限 | 非群成员检索私有群 | `PERMISSION_DENIED`，且不泄露条数 |
| 分页 | 5000 条消息翻 3 页 | 无重复、无遗漏，`has_more` 正确 |
| 性能 | 10 000 条消息，100 次查询 | 记录 P50/P95（预期 < 10 ms），与 `LIKE` 对比 |

---

## E2. 心跳与 RTT / 弱网监测

### E2-1 需求与设计依据（M7-01）

**解决的问题**：当前无法区分"对方没说话"和"连接已死"；拔掉网线后客户端仍显示在线，服务端要到 TCP 超时才清理；用户不知道当前网络质量。

**目标场景**：

1. 客户端常驻显示 `RTT 12 ms · 丢包 0%`，答辩时展示网络状态；
2. 弱网（RTT > 300 ms 或丢包 > 20%）时黄色提示，避免"发了没人回"的错觉；
3. 服务端 30 s 收不到任何帧 → 主动清理并广播 `user_left(reason=timeout)`，解决 M1 中"半开连接"问题。

**依赖模块**：M1 连接生命周期、M2 在线用户表、M3 状态展示。

### E2-2 实现机制（M7-02）

**（a）协议**（`system.ping` / `system.pong` 在 protocol.md 第 11 节已预留）

```json
{"version":1,"type":"system.ping","request_id":"ping-7","payload":{"client_sent_at":1763大…}}
{"version":1,"type":"system.pong","request_id":"ping-7","payload":{"client_sent_at":1763…,"server_time":"2026-11-24T08:40:00Z","echo":"ping-7"}}
```

- 客户端每 **10 s** 发一次 ping（有业务流量时也不跳过，保证采样连续）；
- 服务端收到后立即回 pong，并更新 `ClientSession.last_seen_at`；
- 客户端记录 `sent_at`，收到 pong 时用**单调时钟**算 RTT，避免系统时间调整影响。

**（b）服务端**

```python
# ClientSession: last_seen_at: float
# ConnectionManager 每次收发业务帧/心跳都 touch
async def _heartbeat_sweep(self):
    while True:
        await asyncio.sleep(5)
        for session in list(self._sessions.values()):
            if time.monotonic() - session.last_seen_at > self.idle_timeout:   # 30s
                await self.remove(session.session_id)
                await self.broadcast(event("system.user_left", {...,"reason":"timeout"}))
```

**（c）客户端指标**

```text
RTT_i     = recv_time - send_time                    # 毫秒
rtt_ewma  = 0.8 * rtt_ewma + 0.2 * RTT_i             # 平滑
jitter    = 0.8 * jitter + 0.2 * |RTT_i - RTT_{i-1}|
loss      = 未回 pong 数 / 发送 ping 数（滑动窗口 10 次）
状态      绿：RTT<150 且 loss=0；黄：RTT<400 且 loss<30%；红：连续 3 次未回
红色 -> 自动重连：退避 1/2/4/8/16 s，最多 5 次，期间禁用发送但保留草稿与 outbox
```

**（d）UI**：「连接观察」卡片增加三行：`RTT 12 ms`、`丢包 0% (0/10)`、`抖动 3 ms`；红色时显示"网络较差，正在重连（第 2 次）"。

### E2-3 验证方案（M7-03）

- 提供 `tools/net_proxy.py`：本地 TCP 转发代理，可配置 `--delay 300 --jitter 50 --drop 0.1 --cut-after 60`；
- 客户端把端口指向代理，观察 RTT/丢包是否与注入参数一致（延迟 300 ms → RTT ≈ 300~400 ms）；
- `--cut-after 60` 断开代理 → 3 次 ping 未回后触发自动重连，退避序列符合预期；
- 服务端侧：`kill -9` 客户端不告而别 → 30 s 内 `system.user_left` 广播，其他客户端列表更新；
- 记录：正常/弱网/断链三组截图 + 服务端日志（`session timeout` 条目）。

---

## E3. 群待办看板与到期提醒

### E3-1 需求与设计依据（M7-01）

**解决的问题**：Agent 已经把群聊提炼成结构化待办，但这些待办只是一段文本——无法勾选、无法指派、不会提醒、重启后找不到。

**目标场景**：

1. `@Agent 提取待办` 后，右栏"待办"卡片自动出现可勾选列表（责任人、截止倒计时）；
2. 成员点勾选 → 全群同步状态（`todo.changed`）；
3. 截止前 24 h 服务端自动发一条提醒；
4. 下周回看"上周还有哪些没做完"。

**依赖模块**：M5/M6（Agent 工具）、M2（广播与权限）、M4（持久化）、M3（UI）。

### E3-2 实现机制（M7-02）

**（a）数据表**

```sql
CREATE TABLE IF NOT EXISTS todos (
    todo_id      TEXT PRIMARY KEY,
    group_id     TEXT NOT NULL,
    task         TEXT NOT NULL,
    owner_id     TEXT,                       -- NULL = 未指派
    deadline_at  TEXT,                       -- UTC ISO；NULL = 无截止
    status       TEXT NOT NULL DEFAULT 'pending'
                 CHECK(status IN ('pending','done','cancelled')),
    source_message_id TEXT,
    created_by   TEXT NOT NULL,
    agent_task_id TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    reminded_at  TEXT
);
CREATE INDEX IF NOT EXISTS idx_todos_group ON todos(group_id, status, deadline_at);
```

**（b）协议**

| 报文 | 方向 | payload |
|---|---|---|
| `todo.list` | C→S | `{target:{group,id}}` → `{todos:[…]}` |
| `todo.update` | C→S | `{todo_id, status}` → `system.success` + 广播 `todo.changed` |
| `todo.changed` | S→C | `{todo}` |

**（c）Agent 集成**

- `save_summary` 落库 `agent_summaries` 的同时，把 `todos[]` 写入 `todos`（`agent_task_id` 关联，便于追溯"哪次对话产生的"）；
- 新增工具 `list_todos`（只读）、`update_todo`（写，仅限本群、仅限 pending→done）；
- 提示词补充："给不出责任人时 owner 为 null，不要猜"。

**（d）到期提醒**

```python
async def _todo_reminder_loop(self):
    while True:
        await asyncio.sleep(60)
        rows = db.due_todos(now + 24h)          # status='pending' AND deadline_at <= 阈值 AND reminded_at IS NULL
        for todo in rows:
            await broadcast_to_group(todo.group_id, event("system.notice",
                 {"text": f"待办即将到期：{todo.task}（责任人：{name or '未指定'}）"}))
            db.mark_reminded(todo.todo_id, now)   # 幂等，避免重复提醒
```

**（e）客户端**：右栏新增"待办"卡片，按 `deadline_at` 排序；勾选只发 `todo_id`（不传状态以外的字段），服务端校验成员身份后广播；过期未完成显示红色倒计时。

### E3-3 验证方案（M7-03）

| 类型 | 用例 | 判定 |
|---|---|---|
| 正常 | Agent 提取 4 条待办 → 看板显示 4 条，责任人/截止正确 | 与 `payload.todos` 一致 |
| 持久化 | 重启服务端后 `todo.list` | 4 条仍在，状态不变 |
| 权限 | 非群成员 `todo.update` | `PERMISSION_DENIED` |
| 幂等 | 同一待办重复勾选 | 第二次返回成功但不重复广播 |
| 提醒 | 把 deadline 改为 1 小时后 | 60 s 内收到提醒，且只提醒一次 |
| 性能 | 100 条待办渲染 + 更新 | 列表刷新 < 200 ms |

---

## 实施顺序与工作量

| 顺序 | 功能 | 预估 | 理由 |
|---|---|---|---|
| 1 | E2 心跳与 RTT | 0.5~1 天 | 改动最小，且补上文档里明确的"未实现"项；答辩演示直观 |
| 2 | E1 全文检索 | 1~1.5 天 | 技术含量最高（中文分词实测方案已备），有性能数据可讲 |
| 3 | E3 待办看板 | 1.5~2 天 | 产品闭环最完整，工作量最大，放在最后 |

若答辩更看重"AI 闭环"，可把 E3 提前到第 1 位，E2 与 E1 顺延。

## 交付材料对照（M7-01 ~ M7-03）

| 清单要求 | 本设计的落点 |
|---|---|
| 每项功能需求说明、流程图、界面截图 | 各节 E*-1（场景）+ E*-2（数据流）；截图在实现后补 `docs/evidence/m7-*.png` |
| 依赖哪些已有模块 | 各节 E*-1 末尾 |
| 数据流、算法、协议/数据库改动 | E1-2 / E2-2 / E3-2 |
| 关键函数、接口定义、报文实例 | 各节代码块与报文示例 |
| 正常/异常测试、真实截图、性能数据 | 各节 E*-3 |
