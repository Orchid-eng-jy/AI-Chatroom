import asyncio
import logging
from datetime import datetime, timezone
from typing import Any
import uuid

from server.connection_manager import ConnectionManager
from member_b.database import Database
from member_b.message_service import MessageService
from member_b.router import MessageRouter
from server.config import HOST, PORT
from server.protocol.framing import ProtocolError, read_message
from server.services.agent_service import AgentService
from tcp_trace import TcpTrace
from member_b.user_service import (
    InvalidCredentialsError,
    UserAlreadyExistsError,
    UserService,
)


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)

logger = logging.getLogger(__name__)


connection_manager = ConnectionManager()
database = Database()
user_service = UserService(database)
agent_service = AgentService(database, connection_manager)
message_service = MessageService(database, connection_manager, agent_service)
message_router = MessageRouter(message_service)


def response_message(
    message: dict[str, Any],
    message_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return {
        "version": 1,
        "type": message_type,
        "request_id": message.get("request_id"),
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "payload": payload,
    }


def event_message(
    message_type: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    return response_message(
        {
            "request_id": f"event-{uuid.uuid4()}",
        },
        message_type,
        payload,
    )


def user_payload(user) -> dict[str, Any]:
    """登录/注册响应里的用户信息；vip 决定客户端是否展示样式面板。"""
    return {
        "user_id": user.user_id,
        "username": user.username,
        "account_number": getattr(user, 'account_number', ''),
        "display_name": user.display_name,
        "bio": user.bio,
        "avatar_type": user.avatar_type,
        "avatar_key": user.avatar_key,
        "avatar_data": user.avatar_data,
        "vip": bool(getattr(user, "is_vip", False)),
    }


async def handle_auth_message(
    session,
    message: dict[str, Any],
) -> dict[str, Any]:
    message_type = message.get("type")
    payload = message.get("payload")

    if not isinstance(payload, dict):
        return response_message(
            message,
            "system.error",
            {
                "code": "INVALID_MESSAGE",
                "message": "payload 必须是 JSON 对象",
            },
        )

    if message_type == "auth.logout":
        if session.user_id is None:
            return response_message(
                message,
                "system.error",
                {
                    "code": "AUTH_REQUIRED",
                    "message": "当前连接尚未登录",
                },
            )

        return response_message(
            message,
            "system.success",
            {"action": "auth.logout"},
        )

    if message_type == "auth.register":
        try:
            if payload.get('account_mode') is True and not isinstance(payload.get('display_name'), str):
                raise ValueError('昵称长度应为 1～24 个字符')
            extra = {'display_name': payload.get('display_name')} if payload.get('account_mode') is True else {}
            user = user_service.register(payload.get('username'), payload.get('password'), **extra)
        except UserAlreadyExistsError as exc:
            return response_message(
                message,
                "system.error",
                {"code": "USERNAME_EXISTS", "message": str(exc)},
            )
        except ValueError as exc:
            return response_message(
                message,
                "system.error",
                {"code": "INVALID_CREDENTIALS", "message": str(exc)},
            )

        return response_message(
            message,
            "system.success",
            {
                "action": "auth.register",
                "user": user_payload(user),
            },
        )

    if message_type == "auth.login":
        if session.user_id is not None:
            return response_message(
                message,
                "system.error",
                {
                    "code": "ALREADY_AUTHENTICATED",
                    "message": "当前连接已经登录",
                },
            )

        try:
            user = user_service.authenticate(
                payload.get('account_number', payload.get("username")),
                payload.get("password"),
            )
        except (InvalidCredentialsError, ValueError):
            return response_message(
                message,
                "system.error",
                {
                    "code": "AUTH_FAILED",
                    "message": "账号或密码错误，请使用数字账号登录",
                },
            )

        try:
            await connection_manager.bind_user(
                session.session_id,
                user.user_id,
                user.username,
            )
        except ValueError as exc:
            return response_message(
                message,
                "system.error",
                {"code": "LOGIN_FAILED", "message": str(exc)},
            )

        return response_message(
            message,
            "system.success",
            {
                "action": "auth.login",
                "user": user_payload(user),
            },
        )

    return response_message(
        message,
        "system.error",
        {
            "code": "UNSUPPORTED_TYPE",
            "message": f"不支持的认证消息类型: {message_type}",
        },
    )


async def handle_client(
    reader: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
) -> None:
    """处理单个 TCP 客户端连接的基础生命周期。"""
    session = await connection_manager.add(reader, writer)
    peer = session.peername
    session.trace = TcpTrace("服务端", writer.get_extra_info("sockname"), peer)
    session.trace.block("连接已建立", ["观测位置   : readexactly -> JSON 解码 -> 业务处理（真实收发）"])
    logger.info("client connected: %s", peer)
    public_user = None

    try:
        while True:
            message = await read_message(reader, trace=session.trace)
            logger.info("message received from %s: type=%r request_id=%r",
                        peer, message.get("type"), message.get("request_id"))

            message_type = message.get("type")
            if message_type in {
                "auth.register",
                "auth.login",
                "auth.logout",
            }:
                response = await handle_auth_message(session, message)
                await session.send(response)

                if (
                    message_type == "auth.login"
                    and response["type"] == "system.success"
                ):
                    public_user = dict(response['payload']['user'])
                    await message_service.replay_private(session)
                    await connection_manager.broadcast(
                        event_message(
                            "system.user_joined",
                            {
                                "user": public_user
                            },
                        ),
                        exclude_session_id=session.session_id,
                        authenticated_only=True,
                    )

                if (
                    message_type == "auth.logout"
                    and response["type"] == "system.success"
                ):
                    break

                continue

            # M2/M4 业务路由；TCP 读取、分帧和发送仍由成员 A 的代码负责。
            response = await message_router.dispatch(session, message)
            if response is not None:
                if response.get('payload', {}).get('action') == 'profile.update':
                    public_user = dict(response['payload']['user'])
                await session.send(response)
    except asyncio.IncompleteReadError:
        logger.info("client disconnected: %s", peer)
    except ProtocolError as exc:
        logger.warning("protocol error from %s: %s", peer, exc)
    except ConnectionResetError:
        logger.info("client connection reset: %s", peer)
    finally:
        user = None
        if session.user_id is not None:
            user = public_user or {
                "user_id": session.user_id,
                "username": session.username,
            }

        await connection_manager.remove(session.session_id)

        if user is not None:
            await connection_manager.broadcast(
                event_message(
                    "system.user_left",
                    {
                        "user": user,
                        "reason": "connection_closed",
                    },
                ),
                authenticated_only=True,
            )

        logger.info("client resources released: %s", peer)


async def run_server() -> None:
    """启动 TCP 服务端并持续监听客户端连接。"""
    server = await asyncio.start_server(
        handle_client,
        host=HOST,
        port=PORT,
    )

    addresses = ", ".join(str(sock.getsockname()) for sock in server.sockets or [])
    logger.info("server listening on %s", addresses)

    async with server:
        await server.serve_forever()


def main() -> None:
    try:
        asyncio.run(run_server())
    except KeyboardInterrupt:
        logger.info("server stopped")


if __name__ == "__main__":
    main()
