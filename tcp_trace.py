"""Readable terminal tracing for the application's actual TCP I/O paths."""
from __future__ import annotations

from datetime import datetime
import json
import logging
import os
import sys
import threading


LOGGER = logging.getLogger("chatroom.tcp")
_CONFIG_LOCK = threading.Lock()


def _configure():
    with _CONFIG_LOCK:
        if not LOGGER.handlers:
            handler = logging.StreamHandler(sys.stdout)
            handler.setFormatter(logging.Formatter("%(message)s"))
            LOGGER.addHandler(handler)
        LOGGER.propagate = False
        enabled = os.getenv("CHATROOM_TCP_TRACE", "1").lower() not in {"0", "false", "off"}
        LOGGER.setLevel(logging.INFO if enabled else logging.CRITICAL + 1)


def _endpoint(address):
    if isinstance(address, tuple) and len(address) >= 2:
        return f"{address[0]}:{address[1]}"
    return str(address or "未知")


def _preview(value, limit=120):
    # Escape control characters so one message cannot forge log lines.
    truncated = isinstance(value, str) and len(value) > limit
    text = json.dumps(value[:limit] if truncated else value, ensure_ascii=False)
    return text[:limit] + "…（截断）" if truncated or len(text) > limit else text


def message_lines(message):
    lines = [f"消息类型   : {_preview(message.get('type'))}",
             f"request_id : {_preview(message.get('request_id'))}"]
    payload = message.get("payload")
    if isinstance(payload, dict):
        if payload.get("message_id") is not None:
            lines.append(f"message_id : {_preview(payload['message_id'])}")
        kind = message.get("type")
        if isinstance(kind, str) and kind.startswith(("chat.", "agent.", "reply.")):
            if isinstance(payload.get("content"), str):
                lines.append(f"内容预览   : {_preview(payload['content'])}")
    # Do not dump payloads: auth contains passwords, avatars contain base64.
    return lines


def frame_lines(header, body_length):
    return [f"长度首部   : {header.hex(' ').upper()}（4 B，无符号大端）",
            f"帧长度     : Header 4 B + Body {body_length} B = {body_length + 4} B"]


class TcpTrace:
    """One connection; emit each block as one locked logging record."""

    def __init__(self, role, local=None, peer=None):
        _configure()
        self.role = role
        self.connection = f"{_endpoint(local)} -> {_endpoint(peer)}"
        self.receive_count = 0
        self.send_count = 0

    @property
    def enabled(self):
        return LOGGER.isEnabledFor(logging.INFO)

    def block(self, event, lines):
        if not self.enabled:
            return
        now = datetime.now().astimezone().isoformat(timespec="milliseconds")
        LOGGER.info("\n[TCP %s] [%s] %s\n  连接       : %s\n%s\n%s",
                    now, self.role, event, self.connection,
                    "\n".join("  " + line for line in lines), "-" * 72)

    def sent(self, frame, message, operation):
        if not self.enabled:
            return
        self.send_count += 1
        self.block(f"发送 #{self.send_count:04d}", [
            *frame_lines(frame[:4], len(frame) - 4), *message_lines(message),
            f"发送结果   : {operation} 完成（本机写入完成，不代表对端已处理）",
        ])
