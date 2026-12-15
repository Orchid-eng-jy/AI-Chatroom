import asyncio
import logging
import uuid
from typing import Any

from server.client_session import ClientSession


logger = logging.getLogger(__name__)


class ConnectionManager:
    """维护当前客户端连接，并提供发送和广播接口。"""

    def __init__(self) -> None:
        self._sessions: dict[str, ClientSession] = {}
        self._user_sessions: dict[str, str] = {}
        self._lock = asyncio.Lock()

    async def add(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> ClientSession:
        session = ClientSession(
            reader=reader,
            writer=writer,
            session_id=str(uuid.uuid4()),
        )

        async with self._lock:
            self._sessions[session.session_id] = session

        logger.info("session added: %s", session.session_id)
        return session

    async def bind_user(
        self,
        session_id: str,
        user_id: str,
        username: str,
    ) -> None:
        async with self._lock:
            session = self._sessions.get(session_id)
            if session is None:
                raise KeyError(f"session not found: {session_id}")

            existing_session_id = self._user_sessions.get(user_id)
            if (
                existing_session_id is not None
                and existing_session_id != session_id
            ):
                raise ValueError(f"user already online: {user_id}")

            if session.user_id is not None:
                self._user_sessions.pop(session.user_id, None)

            session.user_id = user_id
            session.username = username
            self._user_sessions[user_id] = session_id

    async def remove(self, session_id: str) -> None:
        async with self._lock:
            session = self._sessions.pop(session_id, None)
            if session is None:
                return

            if session.user_id is not None:
                self._user_sessions.pop(session.user_id, None)

        await session.close()
        logger.info("session removed: %s", session_id)

    async def send_to_session(
        self,
        session_id: str,
        message: dict[str, Any],
    ) -> bool:
        session = await self._get_session(session_id)
        if session is None:
            return False

        return await self._send_safely(session, message)

    async def send_to_user(
        self,
        user_id: str,
        message: dict[str, Any],
    ) -> bool:
        async with self._lock:
            session_id = self._user_sessions.get(user_id)

        if session_id is None:
            return False

        return await self.send_to_session(session_id, message)

    async def broadcast(
        self,
        message: dict[str, Any],
        exclude_session_id: str | None = None,
        authenticated_only: bool = False,
    ) -> int:
        async with self._lock:
            sessions = [
                session
                for session_id, session in self._sessions.items()
                if session_id != exclude_session_id
                and (
                    not authenticated_only
                    or session.user_id is not None
                )
            ]

        results = await asyncio.gather(
            *(
                self._send_safely(session, message)
                for session in sessions
            )
        )
        return sum(results)

    async def get_online_users(self) -> list[dict[str, str]]:
        async with self._lock:
            return [
                {
                    "user_id": session.user_id,
                    "username": session.username or "",
                }
                for session in self._sessions.values()
                if session.user_id is not None
            ]

    async def _get_session(self, session_id: str) -> ClientSession | None:
        async with self._lock:
            return self._sessions.get(session_id)

    async def _send_safely(
        self,
        session: ClientSession,
        message: dict[str, Any],
    ) -> bool:
        try:
            await session.send(message)
            return True
        except (ConnectionError, OSError, asyncio.IncompleteReadError) as exc:
            logger.warning(
                "send failed for session %s: %s",
                session.session_id,
                exc,
            )
            await self.remove(session.session_id)
            return False
