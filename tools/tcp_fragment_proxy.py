"""Interactive one-client TCP proxy; split or merge live chat deliveries.

Run: python tools/tcp_fragment_proxy.py
Point receiver B at 127.0.0.1:8889; keep sender A on the real server :8888.
After B logs in, type 'split' for one chat frame or 'merge' for two frames.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime
import json
import struct
import sys
import threading

MAX_BODY = 1024 * 1024
CHAT_DELIVERIES = {"chat.broadcast", "chat.private"}
MAX_MERGE_BUFFER = 4 * (MAX_BODY + 4)


def split_bytes(frame, sizes):
    """Cut raw bytes without decoding/re-encoding or changing their order."""
    parts = []
    offset = 0
    for size in sizes:
        if size <= 0:
            raise ValueError("分段大小必须大于 0")
        part = frame[offset:offset + size]
        if part:
            parts.append(part)
        offset += size
    if offset < len(frame):
        parts.append(frame[offset:])
    return parts


class FragmentProxy:
    def __init__(self, server_host, server_port, sizes=(2, 4), delay=.5, merge_timeout=30):
        self.server_host, self.server_port = server_host, server_port
        self.sizes, self.delay = sizes, delay
        self.armed = False
        self.busy = False
        self.active = False
        self.tasks = set()
        self.merge_armed = False
        self.pending_frames = []
        self.pending_chats = []
        self.pending_bytes = 0
        self.pending_writer = None
        self.merge_timeout = merge_timeout
        self.merge_timer = None
        self.merge_token = None
        self.write_lock = asyncio.Lock()

    def log(self, text):
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        print(f"[代理 {now}] {text}", flush=True)

    async def command(self, command):
        command = command.strip().lower()
        if command == "status":
            self.log(f"B 已连接={self.active} | 待拆分={self.armed} | 正在拆分={self.busy} | "
                     f"待合并={self.merge_armed} | 已暂存聊天 {len(self.pending_chats)}/2 条 | "
                     f"暂存 {len(self.pending_frames)} 帧 / {self.pending_bytes} B")
            return
        if command in {"split", "merge"}:
            if not self.active:
                self.log("尚无接收客户端。先让 B 连接代理并完成登录，再输入 split。")
            elif self.busy:
                self.log("当前帧正在分批转发，请完成后再设置下一帧。")
            else:
                async with self.write_lock:
                    if command == "merge" and self.merge_armed:
                        self.log(f"已经在等待合并：已暂存聊天 {len(self.pending_chats)}/2 条，继续发送即可。")
                        return
                    await self._flush_pending("切换转发模式")
                    self.armed = command == "split"
                    self.merge_armed = command == "merge"
                if command == "split":
                    self.log("已就绪：下一条发给 B 的群聊广播/私聊消息将分批转发；登录和历史消息正常通过。")
                else:
                    self.log("已就绪：等待接下来两条真实聊天消息，收齐后将原始帧拼接并一次 write() 转发。")
        elif command == "normal":
            async with self.write_lock:
                self.armed = False
                await self._flush_pending("normal 取消合并")
            self.log("已恢复正常转发；已暂存的帧已按原顺序释放，正在拆分的帧会完整发完。")
        else:
            self.log("命令：split（拆分下一条） / merge（合并接下来两条） / normal（取消并释放暂存） / status / quit")

    def _reset_merge(self):
        if self.merge_timer is not None and self.merge_timer is not asyncio.current_task():
            self.merge_timer.cancel()
        self.merge_timer = self.merge_token = None
        self.merge_armed = False
        self.pending_frames = []
        self.pending_chats = []
        self.pending_bytes = 0
        self.pending_writer = None

    async def _flush_pending(self, reason, *, merged=False):
        """Caller holds write_lock: preserve order across commands and I/O."""
        frames, chats, writer = self.pending_frames, self.pending_chats, self.pending_writer
        self._reset_merge()
        if not frames:
            return
        data = b"".join(frames)
        try:
            writer.write(data)
            await writer.drain()
        except (OSError, ConnectionError):
            self.log(f"{reason}：连接已不可写，暂存的 {len(frames)} 帧 / {len(data)} B 无法交付。")
            raise
        if merged:
            self.log(f"合并完成：{len(chats)} 条真实聊天消息 | {len(frames)} 个原始帧 | "
                     f"共 {len(data)} B | 一次 write() + drain() 完成")
            for index, (size, kind, request_id) in enumerate(chats, 1):
                self.log(f"  聊天帧 {index}：{size} B | type={kind} | request_id={request_id}")
            if len(frames) > len(chats):
                self.log("其间的其他类型帧也已原位拼接，以保持原字节流顺序。")
            self.log("自动恢复正常转发。是否一次 recv 解析出多条消息，以 B 的实际日志为准。")
        else:
            self.log(f"{reason}：已按原顺序释放 {len(frames)} 帧 / {len(data)} B，未继续等待合并。")

    async def flush_pending(self, reason):
        async with self.write_lock:
            await self._flush_pending(reason)

    async def _merge_expiry(self, token):
        await asyncio.sleep(self.merge_timeout)
        async with self.write_lock:
            if self.merge_token is token:
                try:
                    await self._flush_pending(f"等待第二条聊天消息超过 {self.merge_timeout:g} 秒")
                except (OSError, ConnectionError):
                    pass  # failure already reported; the connection handler will close

    async def forward_frame(self, writer, frame):
        async with self.write_lock:
            await self._forward_frame(writer, frame)

    async def _forward_frame(self, writer, frame):
        try:
            obj = json.loads(frame[4:].decode("utf-8"))
            kind = obj.get("type") if isinstance(obj, dict) else None
        except (ValueError, UnicodeError, RecursionError):
            kind = None
        if self.merge_armed and (self.pending_frames or kind in CHAT_DELIVERIES):
            self.pending_writer = writer
            self.pending_frames.append(frame)
            self.pending_bytes += len(frame)
            if kind in CHAT_DELIVERIES:
                self.pending_chats.append((len(frame), kind, json.dumps(obj.get("request_id"))))
                self.log(f"合并暂存 {len(self.pending_chats)}/2：真实聊天帧 {len(frame)} B | "
                         f"type={kind} | request_id={self.pending_chats[-1][2]}")
            if len(self.pending_chats) == 2:
                await self._flush_pending("两条聊天消息已收齐", merged=True)
            elif self.pending_bytes > MAX_MERGE_BUFFER:
                await self._flush_pending("暂存达到容量上限，取消合并")
            elif self.merge_timer is None:
                self.merge_token = object()
                self.merge_timer = asyncio.create_task(self._merge_expiry(self.merge_token))
                self.log(f"第一条暂不发给 B，等待第二条；输入 normal 可立即释放，{self.merge_timeout:g} 秒后自动释放。")
            return
        if not self.armed or kind not in CHAT_DELIVERIES:
            writer.write(frame)
            await writer.drain()
            return
        self.armed, self.busy = False, True
        parts = split_bytes(frame, self.sizes)
        self.log(f"命中真实消息 type={kind} request_id={json.dumps(obj.get('request_id'))}")
        self.log(f"原帧 {len(frame)} B，分段 {[len(part) for part in parts]} B；间隔 {self.delay*1000:g} ms")
        try:
            for index, part in enumerate(parts, 1):
                writer.write(part)
                await writer.drain()
                self.log(f"第 {index}/{len(parts)} 段已写入：{len(part)} B")
                if index < len(parts):
                    await asyncio.sleep(self.delay)
            self.log("该帧已完整转发，自动恢复正常转发。以 B 的 recv/缓冲日志判定实际读取边界。")
        finally:
            self.busy = False

    async def downstream(self, reader, writer):
        # Read frame boundaries here to target chat only; forward original bytes.
        while True:
            try:
                header = await reader.readexactly(4)
            except asyncio.IncompleteReadError as exc:
                await self.flush_pending("服务端字节流结束")
                if exc.partial:
                    writer.write(exc.partial)
                    await writer.drain()
                return
            size = struct.unpack("!I", header)[0]
            if not 0 < size <= MAX_BODY:
                await self.flush_pending("服务端出现非法帧首部")
                writer.write(header)  # let the real client reject its header
                await writer.drain()
                return
            try:
                body = await reader.readexactly(size)
            except asyncio.IncompleteReadError as exc:
                await self.flush_pending("服务端正文提前结束")
                writer.write(header + exc.partial)
                await writer.drain()
                return
            await self.forward_frame(writer, header + body)

    async def upstream(self, reader, writer):
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()

    async def handle(self, client_reader, client_writer):
        if self.active:
            self.log("代理只接收 B 一个客户端；其他客户端请直连真实服务器。")
            client_writer.close()
            await client_writer.wait_closed()
            return
        self.active = True
        self.tasks.add(asyncio.current_task())
        server_writer = None
        forwarding = []
        try:
            server_reader, server_writer = await asyncio.open_connection(self.server_host, self.server_port)
            self.log("B 已连接，默认正常转发。登录完成后输入 split 或 merge。")
            forwarding = [asyncio.create_task(self.upstream(client_reader, server_writer)),
                          asyncio.create_task(self.downstream(server_reader, client_writer))]
            done, _ = await asyncio.wait(forwarding, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
        except (OSError, ConnectionError) as exc:
            self.log(f"连接结束：{exc}")
        finally:
            for task in forwarding:
                task.cancel()
            await asyncio.gather(*forwarding, return_exceptions=True)
            try:
                await self.flush_pending("连接结束，释放暂存")
            except (OSError, ConnectionError):
                pass
            for writer in (client_writer, server_writer):
                if writer is not None:
                    writer.close()
                    try:
                        await writer.wait_closed()
                    except (OSError, ConnectionError):
                        pass
            self.active = self.armed = False
            self.tasks.discard(asyncio.current_task())
            self.log("B 已断开；待触发设置已清除。")


async def run(args):
    proxy = FragmentProxy(args.server_host, args.server_port, args.chunks, args.delay_ms / 1000,
                          merge_timeout=args.merge_timeout)
    server = await asyncio.start_server(proxy.handle, "127.0.0.1", args.listen_port)
    loop, commands = asyncio.get_running_loop(), asyncio.Queue()
    proxy.log(f"监听 127.0.0.1:{args.listen_port} -> {args.server_host}:{args.server_port}")
    await proxy.command("help")

    def read_commands():
        for line in sys.stdin:
            loop.call_soon_threadsafe(commands.put_nowait, line)
            if line.strip().lower() == "quit":
                return
        loop.call_soon_threadsafe(commands.put_nowait, "quit")

    threading.Thread(target=read_commands, daemon=True).start()
    try:
        async with server:
            while True:
                command = await commands.get()
                if command.strip().lower() == "quit":
                    break
                try:
                    await proxy.command(command)
                except (OSError, ConnectionError) as exc:
                    proxy.log(f"执行命令时连接已中断：{exc}")
    finally:
        for task in list(proxy.tasks):
            task.cancel()
        await asyncio.gather(*list(proxy.tasks), return_exceptions=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-host", default="127.0.0.1")
    parser.add_argument("--server-port", type=int, default=8888)
    parser.add_argument("--listen-port", type=int, default=8889)
    parser.add_argument("--chunks", default="2,4", help="分段字节数，最后自动补发剩余字节")
    parser.add_argument("--delay-ms", type=int, default=500, help="各段间隔毫秒数，默认 500")
    parser.add_argument("--merge-timeout", type=float, default=30, help="收到第一条后等待第二条的秒数，默认 30")
    args = parser.parse_args()
    try:
        args.chunks = tuple(int(item) for item in args.chunks.split(","))
        if not args.chunks or any(size <= 0 for size in args.chunks):
            raise ValueError
    except ValueError:
        parser.error("--chunks 必须为逗号分隔的正整数，例如 2,4")
    if args.delay_ms < 0 or not 0 < args.merge_timeout <= 3600 or not all(1 <= port <= 65535 for port in (args.listen_port, args.server_port)):
        parser.error("间隔必须非负；合并等待时间必须为 0～3600 秒（不含 0）；端口必须为 1～65535")
    if args.listen_port == args.server_port and args.server_host in {"127.0.0.1", "localhost"}:
        parser.error("代理端口与本地真实服务器端口必须不同")
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except OSError as exc:
        parser.exit(1, f"代理启动失败：{exc}\n")


if __name__ == "__main__":
    main()
