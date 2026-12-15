"""M7 VIP 样式端到端验收（真实 TCP + 真实 SQLite，无需图形界面）。

用法（仓库根目录）：
    python tools/e2e_vip_check.py

脚本用随机回环端口启动真实服务端，覆盖：
VIP 标记下发、样式广播、非 VIP 拒绝、普通消息不受影响、历史回放、
非法颜色拒绝、离线私聊补投、数据库落库一致性。
"""
from __future__ import annotations

import asyncio
import json
import os
import pathlib
import sys
import uuid

ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from server.protocol.framing import read_message, write_message  # noqa: E402

CHECKS: list[tuple[str, bool, object]] = []


def record(name: str, ok: bool, detail: object) -> None:
    CHECKS.append((name, ok, detail))
    text = detail if isinstance(detail, str) else json.dumps(detail, ensure_ascii=False, default=str)
    print(f"[{'PASS' if ok else 'FAIL'}] {name}")
    print(f"       {text[:300]}")


async def read_until(reader, predicate, *, timeout: float = 20.0, skipped: list | None = None):
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            raise TimeoutError("等待服务端报文超时")
        packet = await asyncio.wait_for(read_message(reader), timeout=remaining)
        if predicate(packet):
            return packet
        if skipped is not None:
            skipped.append(packet)


async def main() -> int:
    tmp = ROOT / f".vip-e2e-{uuid.uuid4().hex[:8]}"
    tmp.mkdir(parents=True, exist_ok=True)
    os.environ["CHATROOM_DB_PATH"] = str(tmp / "chatroom.db")
    os.environ["CHATROOM_VIP_NAMES"] = "vip_e2e"

    from server.main import handle_client
    from server import main as server_main

    import logging

    logging.disable(logging.CRITICAL)   # 只保留脚本自身的 PASS/FAIL 输出

    server = await asyncio.start_server(handle_client, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    peers: list[asyncio.StreamWriter] = []

    async def connect():
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        peers.append(writer)
        return reader, writer

    async def register(reader, writer, username):
        await write_message(writer, {"version": 1, "type": "auth.register", "request_id": f"reg-{username}",
                                     "payload": {"username": username, "password": "secret123"}})
        reply = await read_until(reader, lambda p: p.get("request_id") == f"reg-{username}")
        assert reply["type"] == "system.success", reply
        return reply["payload"]["user"]

    async def login(reader, writer, username):
        account = server_main.database.get_user_by_username(username)['account_number']
        await write_message(writer, {"version": 1, "type": "auth.login", "request_id": f"login-{username}",
                                     "payload": {"account_number": account, "password": "secret123"}})
        reply = await read_until(reader, lambda p: p.get("request_id") == f"login-{username}")
        assert reply["type"] == "system.success", reply
        return reply["payload"]["user"]

    async def send_chat(writer, *, request_id, content, style=None, target=None):
        payload = {"content": content}
        if style is not None:
            payload["style"] = style
        await write_message(writer, {"version": 1, "type": "chat.send" if (target or {}).get("type") != "user"
                                     else "chat.private",
                                     "request_id": request_id,
                                     "target": target or {"type": "group", "id": "public"},
                                     "payload": payload})

    try:
        # 预先注册一个用户但不登录，用于验证离线私聊补投
        offline_r, offline_w = await connect()
        offline_user = await register(offline_r, offline_w, "offline_e2e")
        offline_w.close()

        vip_r, vip_w = await connect()
        plain_r, plain_w = await connect()
        vip_user = await login(vip_r, vip_w, "vip_e2e") if await register(vip_r, vip_w, "vip_e2e") else None
        plain_user = await login(plain_r, plain_w, "plain_e2e") if await register(plain_r, plain_w, "plain_e2e") else None

        record("VIP 标记由服务端下发", vip_user["vip"] is True and plain_user["vip"] is False,
               {"vip": vip_user["vip"], "plain": plain_user["vip"]})

        # 1) VIP 渐变消息广播
        await send_chat(vip_w, request_id="m-vip", content="VIP 渐变消息",
                        style={"color": "violet", "effects": ["gradient", "bold"]})
        got = await read_until(plain_r, lambda p: p.get("type") == "chat.broadcast"
                               and p.get("request_id") == "m-vip")
        record("对端收到归一化样式", got["payload"]["style"] == {"color": "#7C3AED", "effects": ["bold", "gradient"]},
               got["payload"]["style"])

        # 2) 非 VIP 带样式被拒绝
        await send_chat(plain_w, request_id="m-plain-style", content="冒充彩色",
                        style={"color": "rose", "effects": ["bold"]})
        denied = await read_until(plain_r, lambda p: p.get("request_id") == "m-plain-style"
                                  and p.get("type") in ("system.error", "chat.broadcast"))
        record("非 VIP 带样式被拒绝", denied["type"] == "system.error"
               and denied["payload"]["code"] == "VIP_REQUIRED", denied["payload"])

        # 3) 非 VIP 普通消息不受影响
        await send_chat(plain_w, request_id="m-plain-ok", content="普通消息照常")
        normal = await read_until(vip_r, lambda p: p.get("type") == "chat.broadcast"
                                  and p.get("request_id") == "m-plain-ok")
        record("普通消息不受影响", "style" not in normal["payload"], normal["payload"].get("content"))

        # 4) 历史回放样式
        await write_message(vip_w, {"version": 1, "type": "chat.history", "request_id": "h1",
                                    "target": {"type": "group", "id": "public"}, "payload": {"limit": 10}})
        hist = await read_until(vip_r, lambda p: p.get("request_id") == "h1")
        styled = [m for m in hist["payload"]["messages"] if m["content"] == "VIP 渐变消息"]
        record("历史回放携带样式（对象）", bool(styled) and styled[0]["style"] == {"color": "#7C3AED", "effects": ["bold", "gradient"]},
               styled[0]["style"] if styled else "未找到")

        # 5) 非法颜色对 VIP 也拒绝
        await send_chat(vip_w, request_id="m-bad", content="坏颜色",
                        style={"color": "red;background:url(x)"})
        bad = await read_until(vip_r, lambda p: p.get("request_id") == "m-bad")
        record("非法颜色被拒绝", bad["type"] == "system.error"
               and bad["payload"]["code"] == "INVALID_MESSAGE", bad["payload"])

        # 6) 离线私聊带样式，登录后补投
        await send_chat(vip_w, request_id="m-dm", content="给离线的彩色私聊",
                        style={"color": "gold", "effects": ["glow", "italic"]},
                        target={"type": "user", "id": offline_user["user_id"]})
        ack = await read_until(vip_r, lambda p: p.get("request_id") == "m-dm")
        record("离线私聊入队", ack["type"] == "system.success"
               and ack["payload"].get("delivery") == "queued", ack["payload"])

        back_r, back_w = await connect()
        await login(back_r, back_w, "offline_e2e")
        replayed = await read_until(back_r, lambda p: p.get("type") == "chat.private")
        record("上线后补投并保留样式",
               replayed["payload"].get("style") == {"color": "#A16207", "effects": ["italic", "glow"]},
               replayed["payload"].get("style"))

        # 7) 数据库落库一致性（交叉验证，不依赖客户端）
        rows = server_main.database.get_group_history("public", limit=50)
        stored = [r for r in rows if r["content"] == "VIP 渐变消息"]
        record("数据库 style 列已落库",
               bool(stored) and json.loads(stored[0]["style"]) == {"color": "#7C3AED", "effects": ["bold", "gradient"]},
               stored[0]["style"] if stored else "未找到")
    finally:
        for writer in peers:
            if not writer.is_closing():
                writer.close()
                try:
                    await writer.wait_closed()
                except (ConnectionError, OSError):
                    pass
        server.close()
        await server.wait_closed()

    passed = sum(1 for _, ok, _ in CHECKS if ok)
    print("=" * 66)
    print(f"结果：{passed}/{len(CHECKS)} 项通过")
    print("=" * 66)
    if passed != len(CHECKS):
        for name, ok, detail in CHECKS:
            if not ok:
                print("失败项:", name, detail)
    return 0 if passed == len(CHECKS) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
