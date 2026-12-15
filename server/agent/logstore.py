"""Agent 任务与工具调用日志（M6-04）。

三张表：
    agent_tasks       一次 Agent 任务一行，记录请求者、范围、命令、状态与耗时
    agent_tool_calls  每次工具执行一行，用 task_id + seq 关联到任务，形成可追踪调用链
    agent_summaries   save_summary 工具真实落库的摘要结果

日志保存原始参数、实际执行参数、授权上下文及完整工具返回（result_json），
同时保留结果预览（result_preview）和结果指纹（result_digest）供快速检索。
"""
from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from member_b.database import Database

PREVIEW_CHARS = 200


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def digest_of(payload: Any) -> str:
    """对规范化 JSON 取指纹，用于“工具结果是否与数据库一致”的交叉验证。"""
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def preview_of(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    if len(text) <= PREVIEW_CHARS:
        return text
    return text[:PREVIEW_CHARS] + "…"


TASK_STATUSES = ("queued", "running", "completed", "failed", "timeout", "rejected")


class AgentLogStore:
    """与业务库共用同一个 SQLite 连接，保证任务日志和聊天记录同库一致。"""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.ensure_schema()

    def ensure_schema(self) -> None:
        with self.db.connection() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS agent_tasks (
                    task_id TEXT PRIMARY KEY,
                    request_id TEXT,
                    requester_id TEXT NOT NULL,
                    requester_name TEXT NOT NULL,
                    scope_type TEXT NOT NULL CHECK(scope_type IN ('group', 'user')),
                    scope_id TEXT NOT NULL,
                    command TEXT NOT NULL,
                    instruction TEXT NOT NULL,
                    model TEXT,
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    duration_ms INTEGER,
                    rounds INTEGER NOT NULL DEFAULT 0,
                    tool_call_count INTEGER NOT NULL DEFAULT 0,
                    output_chars INTEGER NOT NULL DEFAULT 0,
                    error_code TEXT,
                    error_message TEXT
                );

                CREATE TABLE IF NOT EXISTS agent_tool_calls (
                    call_id TEXT PRIMARY KEY,
                    task_id TEXT NOT NULL,
                    seq INTEGER NOT NULL,
                    round INTEGER NOT NULL,
                    tool_name TEXT NOT NULL,
                    arguments_json TEXT NOT NULL,
                    effective_arguments_json TEXT,
                    execution_context_json TEXT,
                    status TEXT NOT NULL CHECK(status IN ('ok', 'denied', 'error')),
                    error_code TEXT,
                    error_message TEXT,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    row_count INTEGER,
                    result_digest TEXT,
                    result_preview TEXT,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY(task_id) REFERENCES agent_tasks(task_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_agent_tool_calls_task
                    ON agent_tool_calls(task_id, seq);

                CREATE TABLE IF NOT EXISTS agent_summaries (
                    summary_id TEXT PRIMARY KEY,
                    scope_type TEXT NOT NULL,
                    scope_id TEXT NOT NULL,
                    task_id TEXT NOT NULL,
                    created_by TEXT NOT NULL,
                    title TEXT,
                    content TEXT NOT NULL,
                    todos_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_agent_summaries_scope
                    ON agent_summaries(scope_type, scope_id, created_at);
                """
            )
            # 兼容升级前的数据库；历史记录没有完整执行快照，保持 NULL。
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(agent_tool_calls)")}
            for name in ("effective_arguments_json", "execution_context_json", "result_json"):
                if name not in columns:
                    conn.execute(f"ALTER TABLE agent_tool_calls ADD COLUMN {name} TEXT")

    # ---- 任务 ----
    def create_task(
        self,
        *,
        task_id: str,
        request_id: str | None,
        requester_id: str,
        requester_name: str,
        scope_type: str,
        scope_id: str,
        command: str,
        instruction: str,
        model: str | None,
    ) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """INSERT INTO agent_tasks
                   (task_id, request_id, requester_id, requester_name, scope_type, scope_id,
                    command, instruction, model, status, started_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)""",
                (
                    task_id,
                    request_id,
                    requester_id,
                    requester_name,
                    scope_type,
                    scope_id,
                    command,
                    instruction,
                    model,
                    utc_now(),
                ),
            )

    def mark_running(self, task_id: str) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE agent_tasks SET status = 'running' WHERE task_id = ? AND status = 'queued'",
                (task_id,),
            )

    def finish_task(
        self,
        task_id: str,
        *,
        status: str,
        rounds: int = 0,
        tool_call_count: int = 0,
        output_chars: int = 0,
        duration_ms: int = 0,
        error_code: str | None = None,
        error_message: str | None = None,
        model: str | None = None,
    ) -> None:
        if status not in TASK_STATUSES:
            raise ValueError(f"未知任务状态: {status}")
        with self.db.connection() as conn:
            conn.execute(
                """UPDATE agent_tasks
                   SET status = ?, finished_at = ?, duration_ms = ?, rounds = ?, tool_call_count = ?,
                       output_chars = ?, error_code = ?, error_message = ?,
                       model = COALESCE(?, model)
                   WHERE task_id = ?""",
                (
                    status,
                    utc_now(),
                    duration_ms,
                    rounds,
                    tool_call_count,
                    output_chars,
                    error_code,
                    error_message,
                    model,
                    task_id,
                ),
            )

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                "SELECT * FROM agent_tasks WHERE task_id = ?", (task_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_tasks(self, *, limit: int = 20) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_tasks ORDER BY started_at DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(row) for row in rows]

    # ---- 工具调用 ----
    def log_tool_call(
        self,
        *,
        task_id: str,
        seq: int,
        round_index: int,
        tool_name: str,
        arguments: dict[str, Any],
        status: str,
        duration_ms: int,
        result: Any | None = None,
        row_count: int | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        effective_arguments: dict[str, Any] | None = None,
        execution_context: dict[str, Any] | None = None,
    ) -> str:
        call_id = f"call_{uuid.uuid4().hex[:12]}"
        with self.db.connection() as conn:
            conn.execute(
                """INSERT INTO agent_tool_calls
                   (call_id, task_id, seq, round, tool_name, arguments_json, status, error_code,
                    error_message, duration_ms, row_count, result_digest, result_preview, created_at,
                    effective_arguments_json, execution_context_json, result_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    call_id,
                    task_id,
                    seq,
                    round_index,
                    tool_name,
                    json.dumps(arguments, ensure_ascii=False, sort_keys=True),
                    status,
                    error_code,
                    error_message,
                    duration_ms,
                    row_count,
                    digest_of(result) if result is not None else None,
                    preview_of(result) if result is not None else None,
                    utc_now(),
                    json.dumps(effective_arguments, ensure_ascii=False, sort_keys=True)
                    if effective_arguments is not None else None,
                    json.dumps(execution_context, ensure_ascii=False, sort_keys=True)
                    if execution_context is not None else None,
                    json.dumps(result, ensure_ascii=False, sort_keys=True)
                    if result is not None else None,
                ),
            )
        return call_id

    def list_tool_calls(self, task_id: str) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM agent_tool_calls WHERE task_id = ? ORDER BY seq", (task_id,)
            ).fetchall()
            return [dict(row) for row in rows]

    # ---- 摘要落库 ----
    def save_summary(
        self,
        *,
        scope_type: str,
        scope_id: str,
        task_id: str,
        created_by: str,
        title: str | None,
        content: str,
        todos: list[dict[str, Any]],
    ) -> str:
        summary_id = f"sum_{uuid.uuid4().hex[:12]}"
        with self.db.connection() as conn:
            conn.execute(
                """INSERT INTO agent_summaries
                   (summary_id, scope_type, scope_id, task_id, created_by, title, content, todos_json, created_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    summary_id,
                    scope_type,
                    scope_id,
                    task_id,
                    created_by,
                    title,
                    content,
                    json.dumps(todos, ensure_ascii=False),
                    utc_now(),
                ),
            )
        return summary_id

    def list_summaries(self, scope_type: str, scope_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """SELECT * FROM agent_summaries
                   WHERE scope_type = ? AND scope_id = ?
                   ORDER BY created_at DESC LIMIT ?""",
                (scope_type, scope_id, limit),
            ).fetchall()
            return [dict(row) for row in rows]
