"""应用层消息路由（M2）。TCP 收发和分帧仍由 M1 的 main/ClientSession 负责。"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from member_b.message_service import MessageService


class MessageRouter:
    """将已认证连接上的业务请求交给对应业务处理器。"""

    def __init__(self, message_service: MessageService) -> None:
        self.message_service = message_service

    async def dispatch(
        self,
        session: Any,
        message: dict[str, Any],
    ) -> dict[str, Any] | None:
        if session.user_id is None:
            return {
                "version": 1,
                "type": "system.error",
                "request_id": message.get("request_id"),
                "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
                "payload": {
                    "code": "AUTH_REQUIRED",
                    "message": "请先登录",
                },
            }
        return await self.message_service.handle_message(session, message)
