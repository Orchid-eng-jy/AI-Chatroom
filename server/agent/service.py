"""Agent 执行编排（M5-05、M5-07）。

状态机：
    queued ──► running ──► tool_calling ──► running ──► completed
                     │                         │
                     ├──► failed（模型/工具/内部错误）
                     └──► timeout（整体超时）

并发与隔离：
- 每个任务是一个独立 asyncio Task，不占用其他客户端连接的读循环；
- 同一 (请求者, 会话) 同时只允许 1 个任务，避免重复触发产生两份回复；
- 模型调用失败不抛出到 handle_client，只影响本次请求；
- 连续 N 次失败触发熔断，冷却期内快速失败（AGENT_UNAVAILABLE）。
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
import time
import uuid
from typing import Any

from member_b.database import Database
from server.agent.config import AgentConfig
from server.agent.context import ContextBuilder
from server.agent.errors import (
    AgentBusyError,
    AgentError,
    AgentExecutionError,
    AgentPermissionError,
    AgentRequestError,
    AgentTimeoutError,
    AgentUnavailableError,
    ModelError,
)
from server.agent.logstore import AgentLogStore, utc_now
from server.agent.models import ChatModel, build_model
from server.agent.prompts import (
    AGENT_NAME,
    AGENT_USER_ID,
    build_system_prompt,
    build_user_prompt,
)
from server.agent.request import (
    AT_PREFIX,
    AgentRequest,
    agent_response_envelope,
    agent_status_envelope,
    error_envelope,
    parse_agent_request,
)
from server.agent.tools import ToolContext, ToolRunner

logger = logging.getLogger(__name__)

MAX_FINAL_CHARS = 4000
CODE_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE)


class AgentService:
    """对外只暴露 handle_request：返回给当前连接的响应（或 None）。"""

    def __init__(
        self,
        db: Database,
        connection_manager: Any,
        *,
        config: AgentConfig | None = None,
        model: ChatModel | None = None,
        logstore: AgentLogStore | None = None,
        tool_runner: ToolRunner | None = None,
        context_builder: ContextBuilder | None = None,
    ) -> None:
        self.db = db
        self.connection_manager = connection_manager
        self.config = config or AgentConfig.from_env()
        self.logstore = logstore or AgentLogStore(db)
        self.model = model or build_model(self.config)
        self.tools = tool_runner or ToolRunner(db, self.logstore)
        self.context = context_builder or ContextBuilder(
            db,
            history_limit=self.config.history_limit,
            message_chars=self.config.history_message_chars,
            char_budget=self.config.context_char_budget,
        )

        self._inflight: dict[str, str] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0
        self.agent_username = self._ensure_agent_user()

    # ------------------------------------------------------------ 初始化
    def _ensure_agent_user(self) -> str:
        """保证 messages.sender_id 外键可用：Agent 也是一个真实用户行。"""
        existing = self.db.get_user_by_id(AGENT_USER_ID)
        if existing:
            return str(existing["username"])
        for name in ("Agent", "Agent(AI)", "AI助手"):
            try:
                with self.db.connection() as conn:
                    conn.execute(
                        """INSERT INTO users(user_id, username, password_salt, password_hash, created_at)
                           VALUES (?, ?, '', '', ?)""",
                        (AGENT_USER_ID, name, utc_now()),
                    )
                return name
            except sqlite3.IntegrityError:
                continue
        raise RuntimeError("无法创建 Agent 系统用户（用户名冲突）")

    @property
    def model_name(self) -> str:
        return str(getattr(self.model, "name", self.config.model))

    # ------------------------------------------------------------ 入口
    async def handle_request(self, session: Any, message: dict[str, Any]) -> dict[str, Any] | None:
        request_id = message.get("request_id")
        try:
            request = parse_agent_request(message)
            self._authorize(session, request)
        except AgentRequestError as exc:
            return error_envelope(request_id, exc.code, exc.message)
        except AgentPermissionError as exc:
            return error_envelope(request_id, exc.code, exc.message)

        if self._circuit_open():
            return error_envelope(
                request.request_id,
                "AGENT_UNAVAILABLE",
                "AI Agent 暂时不可用（近期连续失败，已熔断），普通聊天不受影响。",
            )

        scope_key = f"{session.user_id}:{request.scope_key}"
        if scope_key in self._inflight:
            return error_envelope(
                request.request_id,
                "AGENT_BUSY",
                "当前会话已有 Agent 任务在执行，请等待结果后再试。",
            )

        task_id = f"task_{uuid.uuid4().hex[:10]}"
        self._inflight[scope_key] = task_id
        try:
            self.logstore.create_task(
                task_id=task_id,
                request_id=request.request_id,
                requester_id=session.user_id,
                requester_name=(self.db.get_user_by_id(session.user_id) or {}).get('display_name') or session.username or "",
                scope_type=request.scope_type,
                scope_id=request.scope_id,
                command=request.command,
                instruction=request.instruction,
                model=self.model_name,
            )

            request_message_id = None
            if request.scope_type == "group":
                saved = await self._broadcast_group_request(session, request, message)
                request_message_id = saved["message_id"]

            task = asyncio.create_task(
                self._run(request, task_id, session.user_id, session.username or "", request_message_id)
            )
        except AgentRequestError as exc:
            self._inflight.pop(scope_key, None)
            self.logstore.finish_task(task_id, status="failed", error_code=exc.code,
                                      error_message=exc.message)
            return error_envelope(request.request_id, exc.code, exc.message)
        except Exception as exc:
            self._inflight.pop(scope_key, None)
            try:
                self.logstore.finish_task(task_id, status="failed", error_code="AGENT_FAILED",
                                          error_message=str(exc))
            except Exception:
                logger.exception("agent task setup failed: %s", task_id)
            raise
        self._tasks.add(task)
        task.add_done_callback(lambda finished: self._tasks.discard(finished))

        await self._send(
            session.user_id,
            agent_status_envelope(
                request,
                task_id=task_id,
                status="running",
                requester_id=session.user_id,
            ),
        )
        logger.info(
            "agent task queued: task=%s user=%s scope=%s command=%s",
            task_id,
            session.user_id,
            request.scope_key,
            request.command,
        )
        return None

    async def _broadcast_group_request(
        self, session: Any, request: AgentRequest, message: dict[str, Any]
    ) -> dict[str, Any]:
        content = message["payload"]["content"].strip()
        if not AT_PREFIX.match(content):
            content = f"@Agent {content}".strip()
        saved = self.db.insert_group_message(
            session.user_id, request.scope_id, content, request_id=request.request_id
        )
        if saved.get("is_recalled"):
            raise AgentRequestError("该消息已撤回，不能再次发送", code="MESSAGE_RECALLED")
        profile = self.db.get_user_by_id(session.user_id) or {}
        sender_name = profile.get("display_name") or session.username or ""
        envelope = {
            "version": 1,
            "type": "chat.broadcast",
            "request_id": request.request_id,
            "timestamp": utc_now(),
            "sender": {
                "user_id": session.user_id,
                "username": sender_name,
                "display_name": sender_name,
                "bio": profile.get("bio") or "",
                "avatar_type": profile.get("avatar_type") or "preset",
                "avatar_key": profile.get("avatar_key") or "avatar_1",
                "avatar_data": profile.get("avatar_data") or "",
            },
            "target": {"type": "group", "id": request.scope_id},
            "payload": {
                "content": content,
                "message_id": saved["message_id"],
                "created_at": saved["created_at"],
                "kind": "text",
            },
        }
        member_ids = ([session.user_id] if saved.get("duplicate")
                      else self.db.list_group_member_ids(request.scope_id))
        await asyncio.gather(*(
            self.connection_manager.send_to_user(user_id, envelope)
            for user_id in member_ids
        ), return_exceptions=True)
        return saved

    def _authorize(self, session: Any, request: AgentRequest) -> None:
        """权限判定只看登录会话，不看报文里的 sender。"""
        if session.user_id is None:
            raise AgentPermissionError("请先登录后再请求 Agent")

        if request.scope_type == "group":
            group = self.db.get_group(request.scope_id)
            if group is None:
                raise AgentRequestError("目标群组不存在", code="TARGET_NOT_FOUND")
            if not self.db.is_group_member(request.scope_id, session.user_id):
                raise AgentPermissionError("你不是该群组成员，无法对该群聊使用 Agent")
            return

        peer = self.db.get_user_by_id(request.scope_id)
        if peer is None:
            raise AgentRequestError("目标用户不存在", code="TARGET_NOT_FOUND")
        if peer["user_id"] == session.user_id:
            raise AgentPermissionError("不能对自己发起 Agent 私聊任务")

    # ------------------------------------------------------------ 执行
    async def _run(self, request: AgentRequest, task_id: str, requester_id: str,
                   requester_name: str, request_message_id: str | None = None) -> None:
        started = time.perf_counter()
        status = "failed"
        error_code: str | None = None
        error_message: str | None = None
        metrics: dict[str, Any] = {}
        try:
            self.logstore.mark_running(task_id)
            metrics = await asyncio.wait_for(
                self._execute(request, task_id, requester_id, requester_name, request_message_id),
                timeout=self.config.task_timeout,
            )
            status = "completed"
        except asyncio.TimeoutError:
            status = "timeout"
            error_code = "AGENT_TIMEOUT"
            error_message = f"Agent 任务超过 {self.config.task_timeout:.0f} 秒未完成"
        except ModelError as exc:
            error_code = exc.code
            error_message = exc.message
        except AgentUnavailableError as exc:
            error_code = exc.code
            error_message = exc.message
        except AgentTimeoutError as exc:
            status = "timeout"
            error_code = exc.code
            error_message = exc.message
        except AgentError as exc:
            error_code = exc.code
            error_message = exc.message
        except asyncio.CancelledError:
            status = "failed"
            error_code = "AGENT_CANCELLED"
            error_message = "任务被取消"
            raise
        except Exception as exc:  # noqa: BLE001 - 任何异常都不能影响普通聊天
            logger.exception("agent task crashed: %s", task_id)
            error_code = "AGENT_FAILED"
            error_message = f"Agent 内部错误：{type(exc).__name__}"
        finally:
            self._inflight.pop(f"{requester_id}:{request.scope_key}", None)
            duration_ms = int((time.perf_counter() - started) * 1000)
            self.logstore.finish_task(
                task_id,
                status=status,
                rounds=int(metrics.get("rounds") or 0),
                tool_call_count=int(metrics.get("tool_count") or 0),
                output_chars=int(metrics.get("output_chars") or 0),
                duration_ms=duration_ms,
                error_code=error_code,
                error_message=error_message,
                model=str(metrics.get("model") or self.model_name),
            )
            if status == "completed":
                self._record_success()
            else:
                self._record_failure()
                await self._send(
                    requester_id,
                    error_envelope(
                        request.request_id,
                        error_code or "AGENT_FAILED",
                        (error_message or "Agent 任务失败") + "。普通聊天不受影响，可继续发送消息。",
                        task_id=task_id,
                    ),
                )
            logger.info(
                "agent task finished: task=%s status=%s duration_ms=%s code=%s",
                task_id,
                status,
                duration_ms,
                error_code,
            )

    async def _execute(
        self,
        request: AgentRequest,
        task_id: str,
        requester_id: str,
        requester_name: str,
        request_message_id: str | None = None,
    ) -> dict[str, Any]:
        ctx = self._build_context(request, task_id, requester_id, requester_name)
        bundle = self.context.build(
            request.scope_type,
            request.scope_id,
            requester_id,
            scope_label=ctx.scope_label,
            exclude_message_id=request_message_id,
        )
        private_agent_chat = (
            request.scope_type == "user"
            and request.scope_id == AGENT_USER_ID
        )
        if bundle.is_empty and not private_agent_chat:
            raise AgentExecutionError("该会话还没有可分析的聊天记录")

        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": build_system_prompt(
                    request.command,
                    scope_label=ctx.scope_hint,
                    members=ctx.member_names,
                ),
            },
            {
                "role": "user",
                "content": build_user_prompt(request.instruction, bundle.text, omitted=bundle.omitted),
            },
        ]

        schemas = self.tools.schemas()
        remaining_calls = self.config.max_tool_calls
        tool_count = 0
        rounds = 0
        final_text = ""
        model_name = self.model_name
        usage: dict[str, Any] = {}
        seq = 0
        force_final = False
        final_hint = "请根据已经取得的聊天记录直接给出最终答复，不要再调用工具。"
        if request.command == "todo":
            final_hint += "只输出完整的待办 JSON 对象；没有明确待办时，todos 返回空数组。"

        for round_index in range(1, self.config.max_rounds + 1):
            rounds = round_index
            result = await asyncio.wait_for(
                self.model.complete(
                    messages,
                    [] if force_final or remaining_calls == 0 else schemas,
                    command=request.command,
                    timeout=self.config.request_timeout,
                ),
                timeout=self.config.request_timeout + 5,
            )
            model_name = result.model or model_name
            usage = result.usage or usage

            if not result.tool_calls:
                final_text = (result.text or "").strip()
                if final_text:
                    break
                logger.warning(
                    "model returned empty final text: task=%s round=%s finish_reason=%s",
                    task_id,
                    round_index,
                    result.finish_reason,
                )
                force_final = True
                messages.append({"role": "user", "content": final_hint})
                continue

            calls = result.tool_calls[:remaining_calls]
            if not calls:
                logger.warning("tool call budget exhausted: task=%s", task_id)
                force_final = True
                messages.append({"role": "user", "content": final_hint})
                continue

            messages.append(
                {
                    "role": "assistant",
                    "content": result.text or "",
                    "tool_calls": calls,
                }
            )

            for call in calls:
                seq += 1
                remaining_calls -= 1
                tool_count += 1
                outcome = await self.tools.execute(
                    ctx,
                    tool_name=call.name,
                    arguments=call.arguments,
                    seq=seq,
                    round_index=round_index,
                    precheck_error=call.parse_error,
                )
                messages.append(
                    {
                        "role": "tool",
                        "call_id": call.call_id,
                        "name": call.name,
                        "content": json.dumps(outcome.payload, ensure_ascii=False),
                    }
                )
                logger.info(
                    "tool executed: task=%s tool=%s ok=%s rows=%s duration_ms=%s",
                    task_id,
                    call.name,
                    outcome.ok,
                    outcome.row_count,
                    outcome.duration_ms,
                )

        if not final_text:
            raise AgentExecutionError(
                f"模型在 {rounds} 轮内没有给出非空最终回复"
            )

        todos: list[dict[str, Any]]
        content, todos = self._finalize(request.command, final_text)

        message_id: str | None = None
        created_at = utc_now()
        if request.scope_type == "group":
            saved = self.db.insert_group_message(
                AGENT_USER_ID, request.scope_id, content, message_type="agent"
            )
            message_id = saved["message_id"]
            created_at = saved["created_at"]

        envelope = agent_response_envelope(
            request,
            content=content,
            message_id=message_id,
            created_at=created_at,
            task_id=task_id,
            model=model_name,
            tool_calls=self._summarize_tool_calls(task_id),
            todos=todos,
            usage=usage,
            requester_id=requester_id,
        )
        await self._deliver(request, envelope, requester_id)

        return {
            "rounds": rounds,
            "tool_count": tool_count,
            "output_chars": len(content),
            "model": model_name,
        }

    def _build_context(
        self,
        request: AgentRequest,
        task_id: str,
        requester_id: str,
        requester_name: str,
    ) -> ToolContext:
        members: tuple[dict[str, str], ...] = ()
        if request.scope_type == "group":
            rows = []
            for user_id in self.db.list_group_member_ids(request.scope_id):
                user = self.db.get_user_by_id(user_id)
                if user:
                    rows.append(
                        {"user_id": user_id, "username": user.get('display_name') or user["username"], "role": "member"}
                    )
            members = tuple(rows)
        else:
            peer = self.db.get_user_by_id(request.scope_id) or {}
            members = (
                {"user_id": requester_id, "username": requester_name, "role": "member"},
                {"user_id": request.scope_id, "username": str(peer.get('display_name') or peer.get("username", "")), "role": "member"},
            )
        return ToolContext(
            task_id=task_id,
            requester_id=requester_id,
            requester_name=requester_name,
            scope_type=request.scope_type,
            scope_id=request.scope_id,
            group_members=members,
        )

    # ------------------------------------------------------------ 输出处理
    def _finalize(self, command: str, text: str) -> tuple[str, list[dict[str, Any]]]:
        if command != "todo":
            return self._clip(text), []

        payload = self._parse_json_block(text)
        if payload is None:
            return self._clip(text), []

        summary = str(payload.get("summary") or "").strip()
        raw_todos = payload.get("todos")
        todos: list[dict[str, Any]] = []
        if isinstance(raw_todos, list):
            for item in raw_todos[:10]:
                if not isinstance(item, dict):
                    continue
                task = str(item.get("task") or "").strip()
                if not task:
                    continue
                todos.append(
                    {
                        "task": task[:200],
                        "owner": _nullable_str(item.get("owner")),
                        "deadline": _nullable_str(item.get("deadline")),
                        "source_message_id": _nullable_str(item.get("source_message_id")),
                    }
                )

        lines = [f"【{str(payload.get('title') or '待办提取').strip()}】共 {len(todos)} 条"]
        if summary:
            lines.append(summary)
        if todos:
            lines.append("")
            for index, todo in enumerate(todos, start=1):
                owner = todo["owner"] or "未指定"
                deadline = todo["deadline"] or "未提及"
                lines.append(f"{index}. {todo['task']}（责任人：{owner}；截止：{deadline}）")
        else:
            lines.append("未在聊天记录中发现明确待办。")

        return self._clip("\n".join(lines)), todos

    @staticmethod
    def _parse_json_block(text: str) -> dict[str, Any] | None:
        candidate = CODE_FENCE.sub("", text.strip())
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start == -1 or end <= start:
            return None
        try:
            parsed = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError:
            return None
        return parsed if isinstance(parsed, dict) else None

    def _summarize_tool_calls(self, task_id: str) -> list[dict[str, Any]]:
        summary = []
        for row in self.logstore.list_tool_calls(task_id):
            summary.append(
                {
                    "tool": row["tool_name"],
                    "status": row["status"],
                    "arguments": json.loads(row["arguments_json"] or "{}"),
                    "duration_ms": row["duration_ms"],
                    "row_count": row["row_count"],
                    "error_code": row["error_code"],
                }
            )
        return summary

    @staticmethod
    def _clip(text: str) -> str:
        text = (text or "").strip()
        if len(text) > MAX_FINAL_CHARS:
            return text[:MAX_FINAL_CHARS] + "\n…（内容过长已截断）"
        return text

    # ------------------------------------------------------------ 投递
    async def _deliver(self, request: AgentRequest, envelope: dict[str, Any], requester_id: str) -> None:
        if request.scope_type == "group":
            member_ids = self.db.list_group_member_ids(request.scope_id)
            if not member_ids:
                member_ids = [requester_id]
        else:
            member_ids = [requester_id]

        results = await asyncio.gather(
            *(self.connection_manager.send_to_user(user_id, envelope) for user_id in member_ids),
            return_exceptions=True,
        )
        delivered = sum(1 for item in results if item is True)
        logger.info(
            "agent response delivered: task_scope=%s delivered=%s/%s",
            request.scope_key,
            delivered,
            len(member_ids),
        )

    async def _send(self, user_id: str, envelope: dict[str, Any]) -> None:
        try:
            await self.connection_manager.send_to_user(user_id, envelope)
        except Exception:  # noqa: BLE001 - 通知失败不影响任务本身
            logger.warning("agent notify failed for user=%s", user_id)

    # ------------------------------------------------------------ 熔断
    def _circuit_open(self) -> bool:
        return time.monotonic() < self._circuit_open_until

    def _record_success(self) -> None:
        self._consecutive_failures = 0
        self._circuit_open_until = 0.0

    def _record_failure(self) -> None:
        self._consecutive_failures += 1
        if self._consecutive_failures >= self.config.failure_threshold:
            self._circuit_open_until = time.monotonic() + self.config.cooldown_seconds
            logger.warning(
                "agent circuit opened after %s failures, cooldown %.0fs",
                self._consecutive_failures,
                self.config.cooldown_seconds,
            )

    # ------------------------------------------------------------ 观测
    def describe(self) -> dict[str, Any]:
        return {
            "config": self.config.describe(),
            "model": self.model_name,
            "tools": self.tools.describe(),
            "agent_user_id": AGENT_USER_ID,
            "agent_username": self.agent_username,
            "inflight": dict(self._inflight),
            "consecutive_failures": self._consecutive_failures,
            "circuit_open": self._circuit_open(),
        }

    async def drain(self) -> None:
        """等待进行中的任务结束，供测试与优雅退出使用。"""
        if self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)


def _nullable_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
