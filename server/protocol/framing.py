import asyncio
import json
import struct
from typing import Any

from tcp_trace import frame_lines, message_lines


HEADER_SIZE = 4
MAX_MESSAGE_SIZE = 1024 * 1024


class ProtocolError(ValueError):
    """应用层协议格式错误。"""


def encode_message(message: dict[str, Any]) -> bytes:
    """将 JSON 消息编码为 4 字节长度前缀 + UTF-8 JSON。"""
    if not isinstance(message, dict):
        raise ProtocolError("消息必须是 JSON 对象")

    try:
        body = json.dumps(
            message,
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise ProtocolError("消息无法序列化为 JSON") from exc

    if not body:
        raise ProtocolError("消息不能为空")

    if len(body) > MAX_MESSAGE_SIZE:
        raise ProtocolError("消息超过最大长度限制")

    header = struct.pack(">I", len(body))
    return header + body


async def read_message(reader, *, trace=None) -> dict[str, Any]:
    """从 asyncio StreamReader 中读取一条完整消息。"""
    if trace is not None:
        trace.receive_count += 1
        trace.block(f"接收 #{trace.receive_count:04d} / 读取首部", [
            "读取请求   : readexactly(4 B)",
            "说明       : 从字节流取足指定字节；可能已有缓冲，不代表网络分包",
        ])
    try:
        header = await reader.readexactly(HEADER_SIZE)
    except asyncio.IncompleteReadError as exc:
        if trace is not None:
            trace.block("连接结束 / 首部读取终止", [f"实际读取   : {len(exc.partial)}/4 B"])
        raise
    message_length = struct.unpack(">I", header)[0]

    if message_length == 0:
        if trace is not None:
            trace.block("接收失败", ["非法长度   : 0 B"])
        raise ProtocolError("消息长度不能为 0")

    if message_length > MAX_MESSAGE_SIZE:
        if trace is not None:
            trace.block("接收失败", [f"非法长度   : {message_length} B，超过 1 MiB 上限"])
        raise ProtocolError("消息超过最大长度限制")

    if trace is not None:
        trace.block(f"接收 #{trace.receive_count:04d} / 首部已读完", [
            *frame_lines(header, message_length),
            f"读取请求   : readexactly({message_length} B) 正文",
        ])
    try:
        body = await reader.readexactly(message_length)
    except asyncio.IncompleteReadError as exc:
        if trace is not None:
            trace.block("连接结束 / 正文不足", [f"实际读取   : {len(exc.partial)}/{message_length} B，未交付消息"])
        raise

    try:
        text = body.decode("utf-8")
        message = json.loads(text)
    except UnicodeDecodeError as exc:
        raise ProtocolError("消息不是合法 UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise ProtocolError("消息不是合法 JSON") from exc

    if not isinstance(message, dict):
        raise ProtocolError("消息根节点必须是 JSON 对象")

    if trace is not None:
        trace.block(f"接收 #{trace.receive_count:04d} / 完整帧已解析", [
            *frame_lines(header, len(body)),
            f"正文编码   : {len(text)} 个 JSON 字符 -> {len(body)} 个 UTF-8 字节",
            *message_lines(message), "接收结果   : 返回 1 条完整消息，交给业务处理",
        ])
    return message


async def write_message(writer, message: dict[str, Any], *, trace=None) -> None:
    """向 asyncio StreamWriter 写入一条完整消息。"""
    frame = encode_message(message)
    writer.write(frame)
    await writer.drain()
    if trace is not None:
        trace.sent(frame, message, "write() + drain()")
