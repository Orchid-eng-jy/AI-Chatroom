import asyncio
from dataclasses import dataclass, field
from typing import Any

from server.protocol.framing import write_message
from tcp_trace import TcpTrace


@dataclass
class ClientSession:
    """表示一个已建立的 TCP 客户端连接。"""

    reader: asyncio.StreamReader
    writer: asyncio.StreamWriter
    session_id: str
    user_id: str | None = None
    username: str | None = None
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    trace: TcpTrace | None = None

    async def send(self, message: dict[str, Any]) -> None:
        """串行发送消息，避免多个协程同时写入同一个连接。"""
        async with self.send_lock:
            await write_message(self.writer, message, trace=self.trace)

    async def close(self) -> None:
        """关闭连接并等待底层资源释放。"""
        if not self.writer.is_closing():
            self.writer.close()

        try:
            await self.writer.wait_closed()
        except (ConnectionError, OSError):
            pass

    @property
    def peername(self) -> Any:
        return self.writer.get_extra_info("peername")
