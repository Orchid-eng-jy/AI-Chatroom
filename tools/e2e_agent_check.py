"""M5/M6 端到端自检脚本：真实 TCP 客户端 + 真实模型 + 真实数据库。

用法（仓库根目录）：
    python tools/e2e_agent_check.py                     # 本地基线模型（离线）
    set AGENT_PROVIDER=openai
    set AGENT_API_BASE=https://api.deepseek.com/v1
    set AGENT_API_KEY=sk-xxx
    set AGENT_MODEL=deepseek-chat
    python tools/e2e_agent_check.py --json out/agent_run.json

脚本会：
1. 用临时 SQLite 库启动真实服务端（随机回环端口）；
2. 三个客户端注册登录，发送带唯一标识的群聊消息与待办消息；
3. 触发 summarize / todo 两类 Agent 任务，打印模型返回与工具调用记录；
4. 用非群成员身份触发越权请求，验证 PERMISSION_DENIED；
5. 直接调用工具层伪造 group_id，验证 TOOL_SCOPE_DENIED；
6. 交叉验证：数据库真实行 vs 工具结果指纹 vs Agent 输出是否包含唯一标识。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.protocol.framing import read_message, write_message  # noqa: E402

RESULT: dict[str, Any] = {
    "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    "checks": [],
}


def record(name: str, ok: bool, detail: Any) -> None:
    RESULT["checks"].append({"name": name, "ok": ok, "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    if isinstance(detail, str):
        print(f"       {detail}")
    else:
        print("       " + json.dumps(detail, ensure_ascii=False, default=str)[:600])


async def read_until(
    reader: asyncio.StreamReader,
    predicate: Callable[[dict[str, Any]], bool],
    *,
    timeout: float = 90.0,
    skipped: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("等待服务端报文超时")
        packet = await asyncio.wait_for(read_message(reader), timeout=remaining)
        if predicate(packet):
            return packet
        if skipped is not None:
            skipped.append(packet)


async def register_login(reader, writer, username: str, password: str = "secret123") -> dict[str, Any]:
    await write_message(
        writer,
        {
            "version": 1,
            "type": "auth.register",
            "request_id": f"reg-{username}",
            "payload": {"username": username, "password": password},
        },
    )
    registered = await read_until(reader, lambda p: p.get("request_id") == f"reg-{username}", timeout=20)
    await write_message(
        writer,
        {
            "version": 1,
            "type": "auth.login",
            "request_id": f"login-{username}",
            "payload": {"account_number": registered['payload']['user']['account_number'], "password": password},
        },
    )
    reply = await read_until(
        reader, lambda p: p.get("request_id") == f"login-{username}", timeout=20
    )
    if reply["type"] != "system.success":
        raise RuntimeError(f"登录失败: {reply}")
    return reply["payload"]["user"]


async def send_chat(reader, writer, group_id: str, content: str, request_id: str) -> dict[str, Any]:
    await write_message(
        writer,
        {
            "version": 1,
            "type": "chat.send",
            "request_id": request_id,
            "target": {"type": "group", "id": group_id},
            "payload": {"content": content},
        },
    )
    return await read_until(
        reader,
        lambda p: p.get("type") == "chat.broadcast" and p.get("request_id") == request_id,
        timeout=20,
    )


def agent_packet(
    *,
    scope_type: str,
    scope_id: str,
    command: str,
    content: str,
    request_id: str,
) -> dict[str, Any]:
    return {
        "version": 1,
        "type": "agent.request",
        "request_id": request_id,
        "target": {"type": scope_type, "id": scope_id},
        "payload": {"command": command, "content": content},
    }


async def agent_request(
    reader,
    writer,
    *,
    scope_type: str,
    scope_id: str,
    command: str,
    content: str,
    request_id: str,
) -> dict[str, Any]:
    await write_message(
        writer,
        agent_packet(
            scope_type=scope_type,
            scope_id=scope_id,
            command=command,
            content=content,
            request_id=request_id,
        ),
    )
    return await read_until(
        reader,
        lambda p: p.get("request_id") == request_id
        and p.get("type") in ("agent.response", "system.error"),
        timeout=120,
    )


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--json", dest="json_out", default="")
    parser.add_argument("--keep", action="store_true", help="保留临时数据库便于人工检查")
    args = parser.parse_args()

    # 注意：不使用 tempfile.mkdtemp（其 0700 权限在受限环境下会导致 sqlite 无法建库）。
    tmpdir = ROOT / f".agent-check-{uuid.uuid4().hex[:8]}"
    tmpdir.mkdir(parents=True, exist_ok=True)
    db_path = tmpdir / "chatroom.db"
    os.environ["CHATROOM_DB_PATH"] = str(db_path)

    # 在导入 server.main 之前设置环境变量，确保 AgentConfig 读取到同一份配置。
    from member_b.database import Database
    from server.agent.tools import ToolContext
    from server.main import handle_client

    from server import main as server_main

    agent = server_main.agent_service
    print("=" * 78)
    print("Agent 配置：", json.dumps(agent.config.describe(), ensure_ascii=False))
    print("工具清单：", json.dumps(agent.tools.describe(), ensure_ascii=False))
    print("=" * 78)

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    suffix = uuid.uuid4().hex[:6]
    clients: list[tuple[asyncio.StreamReader, asyncio.StreamWriter]] = []
    try:
        for _ in range(3):
            clients.append(await asyncio.open_connection("127.0.0.1", port))
        (alice_r, alice_w), (bob_r, bob_w), (carol_r, carol_w) = clients

        alice = await register_login(alice_r, alice_w, f"alice_{suffix}")
        bob = await register_login(bob_r, bob_w, f"bob_{suffix}")
        carol = await register_login(carol_r, carol_w, f"carol_{suffix}")
        record(
            "三个客户端注册登录",
            True,
            {"alice": alice["user_id"], "bob": bob["user_id"], "carol": carol["user_id"]},
        )

        # --- M5-06：未登录连接连 Agent 入口都到不了（路由层拦截）---
        anon_r, anon_w = await asyncio.open_connection("127.0.0.1", port)
        try:
            await write_message(
                anon_w,
                agent_packet(
                    scope_type="group",
                    scope_id="public",
                    command="summarize",
                    content="@Agent 未登录尝试",
                    request_id=f"agent-anon-{suffix}",
                ),
            )
            anon = await read_until(
                anon_r, lambda p: p.get("request_id") == f"agent-anon-{suffix}", timeout=20
            )
            record(
                "未登录请求 Agent 返回 AUTH_REQUIRED",
                anon["type"] == "system.error" and anon["payload"]["code"] == "AUTH_REQUIRED",
                anon["payload"],
            )
        finally:
            anon_w.close()
            try:
                await anon_w.wait_closed()
            except (ConnectionError, OSError):
                pass

        # 造数据：一条带唯一标识的消息 + 两条明确的待办消息
        token = f"M6-VERIFY-{uuid.uuid4().hex[:8].upper()}"
        marker_content = f"联调验证用消息，唯一标识 {token}"
        marker_request_id = f"msg-{token}"
        marker_reply = await send_chat(alice_r, alice_w, "public", marker_content, marker_request_id)
        marker_message_id = marker_reply.get("payload", {}).get("message_id")
        await send_chat(
            alice_r,
            alice_w,
            "public",
            "待办：数据库索引优化由 bob 负责，11月20日之前完成",
            "msg-todo-1",
        )
        await send_chat(
            bob_r,
            bob_w,
            "public",
            "待办：前端历史分页由 alice 负责，本周五之前给出方案；接口文档 carol 跟进",
            "msg-todo-2",
        )
        await send_chat(
            carol_r,
            carol_w,
            "public",
            "补充：联调时间定在周三下午，会议室待定。",
            "msg-todo-3",
        )
        record("写入 4 条群聊消息（含唯一标识与待办）", True, {"token": token})

        # --- M5-04 / M6-02：总结任务 ---
        summary_reply = await agent_request(
            alice_r,
            alice_w,
            scope_type="group",
            scope_id="public",
            command="summarize",
            content="@Agent 总结一下最近的讨论",
            request_id=f"agent-sum-{suffix}",
        )
        if summary_reply["type"] == "agent.response":
            payload = summary_reply["payload"]
            RESULT["agent_summary"] = payload
            record(
                "群聊总结返回 agent.response",
                True,
                {
                    "model": payload.get("model"),
                    "tool_calls": payload.get("tool_calls"),
                    "content_head": payload.get("content", "")[:220],
                },
            )
            record(
                "工具调用真实执行（非模型编造）",
                bool(payload.get("tool_calls")) and payload["tool_calls"][0]["status"] == "ok",
                payload.get("tool_calls"),
            )
        else:
            record("群聊总结返回 agent.response", False, summary_reply)
            RESULT["summary_error"] = summary_reply

        # --- M5-04：待办提取 ---
        todo_reply = await agent_request(
            alice_r,
            alice_w,
            scope_type="group",
            scope_id="public",
            command="todo",
            content="@Agent 提取待办事项",
            request_id=f"agent-todo-{suffix}",
        )
        if todo_reply["type"] == "agent.response":
            payload = todo_reply["payload"]
            RESULT["todo"] = payload
            record(
                "待办提取返回结构化 todos",
                isinstance(payload.get("todos"), list) and len(payload["todos"]) >= 2,
                {
                    "todos": payload.get("todos"),
                    "content_head": payload.get("content", "")[:200],
                },
            )
        else:
            record("待办提取返回结构化 todos", False, todo_reply)
            RESULT["todo_error"] = todo_reply

        # --- M6-05：问答检索唯一标识，验证读取的是真实数据 ---
        ask_reply = await agent_request(
            alice_r,
            alice_w,
            scope_type="group",
            scope_id="public",
            command="ask",
            content=f"@Agent {token} 这条消息是谁发的？",
            request_id=f"agent-ask-{suffix}",
        )
        if ask_reply["type"] == "agent.response":
            body = ask_reply["payload"].get("content", "")
            RESULT["ask"] = ask_reply["payload"]
            record(
                "问答命中数据库中的唯一标识",
                token in body,
                {"content_head": body[:300], "token": token},
            )
        else:
            record("问答命中数据库中的唯一标识", False, ask_reply)

        # --- M6-03：非群成员越权 ---
        await write_message(
            carol_w,
            {
                "version": 1,
                "type": "group.create",
                "request_id": f"create-{suffix}",
                "payload": {"name": f"private_{suffix}"},
            },
        )
        created = await read_until(
            carol_r, lambda p: p.get("request_id") == f"create-{suffix}", timeout=20
        )
        private_group = created["payload"]["group"]["group_id"]
        denied = await agent_request(
            bob_r,
            bob_w,
            scope_type="group",
            scope_id=private_group,
            command="summarize",
            content="@Agent 总结这个群",
            request_id=f"agent-deny-{suffix}",
        )
        record(
            "非群成员请求 Agent 被拒绝",
            denied["type"] == "system.error" and denied["payload"]["code"] == "PERMISSION_DENIED",
            denied["payload"],
        )

        # --- M6-03：模型伪造 group_id 的工具级越权 ---
        ctx = ToolContext(
            task_id="task_scope_probe",
            requester_id=alice["user_id"],
            requester_name=alice["username"],
            scope_type="group",
            scope_id="public",
        )
        agent.logstore.create_task(
            task_id="task_scope_probe",
            request_id="probe",
            requester_id=alice["user_id"],
            requester_name=alice["username"],
            scope_type="group",
            scope_id="public",
            command="summarize",
            instruction="scope probe",
            model="probe",
        )
        outcome = await agent.tools.execute(
            ctx,
            tool_name="get_chat_history",
            arguments={"group_id": private_group, "limit": 5},
            seq=1,
            round_index=1,
        )
        record(
            "伪造 group_id 的工具调用被拒绝",
            (not outcome.ok) and outcome.error_code == "TOOL_SCOPE_DENIED",
            {"code": outcome.error_code, "message": outcome.error_message},
        )
        agent.logstore.finish_task(
            "task_scope_probe",
            status="completed",
            rounds=1,
            tool_call_count=1,
            duration_ms=0,
            error_code=None,
        )

        # --- M6-01：工具参数不合法（超范围 / 未注册工具）---
        bad_limit = await agent.tools.execute(
            ctx,
            tool_name="get_chat_history",
            arguments={"limit": 5000},
            seq=2,
            round_index=1,
        )
        record(
            "超出 maximum 的 limit 被拒绝",
            (not bad_limit.ok) and bad_limit.error_code == "TOOL_ARGUMENTS_INVALID",
            {"code": bad_limit.error_code, "message": bad_limit.error_message},
        )
        unknown = await agent.tools.execute(
            ctx,
            tool_name="drop_all_tables",
            arguments={},
            seq=3,
            round_index=1,
        )
        record(
            "未注册工具被拒绝",
            (not unknown.ok) and unknown.error_code == "TOOL_UNKNOWN",
            {"code": unknown.error_code, "message": unknown.error_message},
        )

        # --- M5-07：模型不可用时的降级（普通聊天不受影响）---
        from server.agent.errors import ModelError

        class _FailingModel:
            name = "failing-model"
            supports_tool_calling = True

            async def complete(self, *args, **kwargs):
                raise ModelError("模拟：模型服务不可用", retryable=False)

        original_model = agent.model
        agent.model = _FailingModel()
        try:
            failed = await agent_request(
                alice_r,
                alice_w,
                scope_type="group",
                scope_id="public",
                command="summarize",
                content="@Agent 再总结一次",
                request_id=f"agent-degrade-{suffix}",
            )
            record(
                "模型不可用时返回 AGENT_UNAVAILABLE",
                failed["type"] == "system.error"
                and failed["payload"]["code"] == "AGENT_UNAVAILABLE",
                failed["payload"],
            )
            await send_chat(
                alice_r, alice_w, "public", "降级期间普通聊天仍可用", f"msg-{suffix}-degrade"
            )
            got = await read_until(
                bob_r,
                lambda p: p.get("type") == "chat.broadcast"
                and p.get("payload", {}).get("content") == "降级期间普通聊天仍可用",
                timeout=20,
            )
            record("Agent 故障期间普通群聊仍正常广播", bool(got), {"type": got["type"]})
        finally:
            agent.model = original_model

        # --- M5-05：同一会话重复触发被拒绝（AGENT_BUSY）---
        class _SlowModel:
            """套一层延迟，保证并发窗口在本地基线与远端模型下都稳定存在。"""

            supports_tool_calling = True

            def __init__(self, inner):
                self.inner = inner
                self.name = getattr(inner, "name", "slow")

            async def complete(self, *args, **kwargs):
                await asyncio.sleep(0.6)
                return await self.inner.complete(*args, **kwargs)

        agent.model = _SlowModel(original_model)
        request_a = f"agent-busy-a-{suffix}"
        request_b = f"agent-busy-b-{suffix}"
        try:
            # 同一 reader 不能并发读，因此先连发两条请求，再顺序读取两个响应。
            await write_message(
                alice_w,
                agent_packet(
                    scope_type="group",
                    scope_id="public",
                    command="summarize",
                    content="@Agent 总结一",
                    request_id=request_a,
                ),
            )
            await asyncio.sleep(0.1)
            await write_message(
                alice_w,
                agent_packet(
                    scope_type="group",
                    scope_id="public",
                    command="summarize",
                    content="@Agent 总结二",
                    request_id=request_b,
                ),
            )
            second = await read_until(
                alice_r,
                lambda p: p.get("request_id") == request_b
                and p.get("type") in ("agent.response", "system.error"),
                timeout=30,
            )
            await read_until(
                alice_r,
                lambda p: p.get("request_id") == request_a
                and p.get("type") in ("agent.response", "system.error"),
                timeout=120,
            )
        finally:
            agent.model = original_model
        record(
            "同会话并发触发返回 AGENT_BUSY",
            second["type"] == "system.error" and second["payload"]["code"] == "AGENT_BUSY",
            second["payload"],
        )

        # --- M6-05：数据库交叉验证 ---
        db: Database = server_main.database
        rows = db.get_group_history("public", limit=200, keyword=token)
        human_rows = [row for row in rows if row.get("sender_username") != "Agent"]
        # 群内 Agent 提问也会以真人文本落库，且问答请求本身包含 token。
        # 精确匹配原始正文仍能检出重复记录，再与实际 TCP 广播的身份核对。
        original_rows = [row for row in human_rows if row.get("content") == marker_content]
        original = original_rows[0] if len(original_rows) == 1 else None
        record(
            "原始唯一标识消息仅保存一条（核对正文与消息身份）",
            original is not None
            and bool(marker_message_id)
            and original["message_id"] == marker_message_id
            and original["sender_id"] == alice["user_id"]
            and original["client_request_id"] == marker_request_id
            and original["message_type"] == "text",
            {
                "total_matches": len(rows),
                "human_matches": len(human_rows),
                "original_matches": len(original_rows),
                "request_id": marker_request_id,
                "broadcast_message_id": marker_message_id,
                "message_id": original["message_id"] if original else None,
            },
        )

        tasks = agent.logstore.list_tasks(limit=12)
        RESULT["tasks"] = tasks
        task_calls: dict[str, Any] = {}
        for task in tasks:
            task_calls[task["task_id"]] = agent.logstore.list_tool_calls(task["task_id"])
        RESULT["tool_calls"] = task_calls

        tool_rows = [row for calls in task_calls.values() for row in calls]
        record(
            "工具调用日志已落库（可追踪调用链）",
            bool(tool_rows),
            {
                "count": len(tool_rows),
                "sample": tool_rows[0] if tool_rows else None,
            },
        )

        if RESULT.get("agent_summary"):
            cited = any(
                call.get("tool") in ("get_chat_history", "search_messages")
                and call.get("status") == "ok"
                for call in RESULT["agent_summary"].get("tool_calls", [])
            )
            record(
                "总结任务的工具结果来自数据库（调用已记录）",
                cited,
                {
                    "usage": RESULT["agent_summary"].get("usage"),
                    "tool_calls": RESULT["agent_summary"].get("tool_calls"),
                },
            )
    finally:
        for _, writer in clients:
            if not writer.is_closing():
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionError, OSError):
                    pass
        server.close()
        await server.wait_closed()
        await agent.drain()

    passed = sum(1 for check in RESULT["checks"] if check["ok"])
    total = len(RESULT["checks"])
    RESULT["result"] = {"passed": passed, "total": total}
    print("=" * 78)
    print(f"结果：{passed}/{total} 项通过")
    print(f"临时数据库：{db_path}{'（已保留）' if args.keep else ''}")
    print("=" * 78)

    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(RESULT, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"结果已写入 {out}")

    return 0 if passed == total else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
