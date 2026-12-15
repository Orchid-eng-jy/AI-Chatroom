"""Reproduce framing evidence using production code (no third-party packages).

Run from the project root:
    python tools/framing_evidence.py --case client --log docs/evidence/tcp-client.log
    python tools/framing_evidence.py --case server --log docs/evidence/tcp-server.log

Client cases control Decoder.feed inputs; they are NOT TCP packet captures.
The server case uses a real loopback TCP connection and observes transport
callbacks. A write, a callback, and a TCP packet need not share boundaries.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
from pathlib import Path
import struct
import sys
from datetime import datetime

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from client.protocol import Decoder, ProtocolError as ClientError  # noqa: E402
from server.protocol.framing import (  # noqa: E402
    MAX_MESSAGE_SIZE, ProtocolError, encode_message, read_message,
)


def check(condition, detail):
    # Keep checks active even if the interpreter is invoked with -O.
    if not condition:
        raise AssertionError(detail)


def message(number):
    return {"type": "chat.send", "request_id": f"M{number}",
            "payload": {"content": ("第一条消息" if number == 1 else "第二条消息")}}


def run_client(log, first, second):
    log("客户端实测：直接调用 client.protocol.Decoder.feed")
    log("输入分块由测试控制；不是抓包，也不代表实际 recv 次数。")
    cases = [
        ("A 拆分：首部也被切开", [first[:2], first[2:6], first[6:]],
         [[], [], [message(1)]], [first[:2], first[:6], b""]),
        ("B 合并：两帧一次输入", [first + second],
         [[message(1), message(2)]], [b""]),
        ("C 混合：完整帧 + 下一帧的前 6 字节", [first + second[:6], second[6:]],
         [[message(1)], [message(2)]], [second[:6], b""]),
    ]
    for title, chunks, expected_messages, expected_buffers in cases:
        log("")
        log(title)
        decoder = Decoder()
        for step, (chunk, wanted, remainder) in enumerate(
                zip(chunks, expected_messages, expected_buffers), 1):
            before = len(decoder.buffer)
            actual = decoder.feed(chunk)
            check(actual == wanted, f"{title}: wrong messages at step {step}")
            check(decoder.buffer == remainder, f"{title}: wrong remaining bytes")
            ids = ", ".join(item["request_id"] for item in actual) or "无"
            log(f"  feed#{step}: 输入 {len(chunk):3} B | 缓冲 {before:3} -> "
                f"{len(decoder.buffer):3} B | 输出 {len(actual)} 条 [{ids}]")
        decoder.finish()
        log("  [PASS] 内容、顺序、剩余字节均与期望完全一致")
    log("")
    log("结论：半帧保留；合并输入循环取帧；取出完整帧后保留余下半帧。")


class TracedReader:
    """Log/delegate reads; production read_message remains unchanged."""

    def __init__(self, reader, log):
        self.reader = reader
        self.log = log
        self.body_started = asyncio.Event()
        self.calls = 0

    async def readexactly(self, count):
        self.calls += 1
        self.log(f"  readexactly({count}) 开始等待")
        if self.calls == 2:
            self.body_started.set()
        result = await self.reader.readexactly(count)
        self.log(f"  readexactly({count}) 返回 {len(result)} B")
        return result


async def run_server(log, frame):
    log("服务端实测：真实回环 TCP + server.protocol.framing.read_message")
    log("TracedReader 只记录并转发 readexactly，不替换分帧逻辑。")
    loop = asyncio.get_running_loop()
    incoming = asyncio.Queue()
    connected = loop.create_future()
    decoded = loop.create_future()

    class ObservedProtocol(asyncio.StreamReaderProtocol):
        def data_received(self, data):
            super().data_received(data)
            # Observe actual asyncio transport callbacks, not writer intentions.
            incoming.put_nowait(len(data))
            log(f"  TCP transport.data_received: {len(data)} B")

    async def handle(reader, writer):
        try:
            traced = TracedReader(reader, log)
            connected.set_result(traced)
            actual = await read_message(traced)
            decoded.set_result(actual)
        except Exception as exc:
            if not decoded.done():
                decoded.set_exception(exc)
        finally:
            writer.close()
            await writer.wait_closed()

    def protocol_factory():
        return ObservedProtocol(asyncio.StreamReader(), handle)

    server = await loop.create_server(protocol_factory, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    log(f"监听 127.0.0.1:{port}（随机端口，无业务账号/数据库）")
    client_writer = None
    received = 0
    callbacks = 0

    async def send_and_observe(chunk, total):
        nonlocal received, callbacks
        log(f"  发送端 write: {len(chunk)} B")
        client_writer.write(chunk)
        await client_writer.drain()
        while received < total:
            received += await incoming.get()
            callbacks += 1
        check(received == total, "unexpected byte count")

    try:
        _, client_writer = await asyncio.open_connection("127.0.0.1", port)
        traced = await connected
        await send_and_observe(frame[:2], 2)
        check(not decoded.done(), "partial header produced a message")
        log("  [PASS] 已到达 2 B < 首部 4 B：未返回消息")
        await send_and_observe(frame[2:6], 6)
        await traced.body_started.wait()
        check(not decoded.done(), "partial body produced a message")
        log(f"  [PASS] 已到达 6 B：首部完整，正文仅 2/{len(frame)-4} B，仍等待")
        await send_and_observe(frame[6:], len(frame))
        actual = await decoded
        check(actual == message(1), "server decoded the wrong content")
        log(f"  [PASS] 正文到齐：返回 {actual['request_id']} / "
            f"{actual['payload']['content']}，与发送对象完全相同")
        log(f"观测值：{callbacks} 次 transport 回调，累计 {received} B；不是 TCP 包数。")
    finally:
        if client_writer is not None:
            client_writer.close()
            await client_writer.wait_closed()
        server.close()
        await server.wait_closed()


async def run_limits(log, frame):
    for length in (0, MAX_MESSAGE_SIZE + 1):
        header = struct.pack("!I", length)
        try:
            Decoder().feed(header)
        except ClientError:
            pass
        else:
            raise AssertionError("client accepted invalid length")
        reader = asyncio.StreamReader()
        reader.feed_data(header)
        try:
            await read_message(reader)
        except ProtocolError:
            pass
        else:
            raise AssertionError("server accepted invalid length")
        log(f"[PASS] 非法长度 {length} B：客户端与服务端均拒绝")
    decoder = Decoder()
    decoder.feed(frame[:-1])
    try:
        decoder.finish()
    except ClientError:
        log("[PASS] 客户端 EOF 残留半帧：报错，未交付消息")
    else:
        raise AssertionError("client accepted truncated EOF")
    reader = asyncio.StreamReader()
    reader.feed_data(frame[:-1])
    reader.feed_eof()
    try:
        await read_message(reader)
    except asyncio.IncompleteReadError:
        log("[PASS] 服务端 EOF 正文不足：IncompleteReadError")
    else:
        raise AssertionError("server accepted truncated EOF")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=("all", "client", "server", "limits"), default="all")
    parser.add_argument("--log", type=Path, help="save the actual output as UTF-8")
    args = parser.parse_args()
    # Keep Chinese console output readable even in a redirected Windows shell.
    sys.stdout.reconfigure(encoding="utf-8")
    lines = []

    def log(text):
        lines.append(text)
        print(text, flush=True)

    first, second = (encode_message(message(i)) for i in (1, 2))
    log("TCP 消息边界 · 实际运行证据")
    log("运行时间：" + datetime.now().astimezone().isoformat(timespec="seconds"))
    log(f"命令：python tools/framing_evidence.py --case {args.case}")
    for source in (Decoder, read_message):
        path = Path(inspect.getsourcefile(source))
        digest = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
        log(f"源码：{path.relative_to(ROOT).as_posix()}  SHA256={digest}")
    body = first[4:]
    log(f"M1 正文：{body.decode('utf-8')}")
    log(f"M1：JSON {len(body.decode('utf-8'))} 字符 / UTF-8 {len(body)} B；"
        f"首部 {first[:4].hex(' ').upper()}；整帧 {len(first)} B")
    log(f"M2：正文 {len(second)-4} B；整帧 {len(second)} B；内容：第二条消息")
    log("")
    try:
        if args.case in ("all", "client"):
            run_client(log, first, second)
        if args.case in ("all", "server"):
            asyncio.run(asyncio.wait_for(run_server(log, first), timeout=10))
        if args.case in ("all", "limits"):
            asyncio.run(asyncio.wait_for(run_limits(log, first), timeout=10))
        log("")
        log("RESULT: PASS（以上判断由实际返回值/缓冲字节断言得出）")
    except Exception as exc:
        log(f"RESULT: FAIL ({type(exc).__name__}: {exc})")
        raise
    finally:
        if args.log:
            args.log.parent.mkdir(parents=True, exist_ok=True)
            args.log.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
