"""Agent 工具定义、参数校验、授权与真实执行（M6-01 ~ M6-03）。

三条硬性约束：
1. 工具参数在服务端按声明的 JSON Schema 校验，模型给出错误类型/超范围参数会被直接拒绝；
2. 会话范围由调用方（AgentService）依据登录会话写入 ToolContext，模型传入的 group_id/peer_id
   只用于“确认”，一旦与授权范围不一致立即拒绝（TOOL_SCOPE_DENIED），而不是静默改写；
3. 每个工具的执行都写入 agent_tool_calls，包含完整执行参数、上下文、返回结果与结果指纹。
"""
from __future__ import annotations

import asyncio
import copy
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable

from member_b.database import Database
from server.agent.errors import ToolArgumentError, ToolError, ToolScopeDenied
from server.agent.logstore import AgentLogStore


# ---------------------------------------------------------------- 数据结构
@dataclass(frozen=True)
class ToolContext:
    """服务端生成的授权上下文，模型无法伪造。"""

    task_id: str
    requester_id: str
    requester_name: str
    scope_type: str          # group | user
    scope_id: str
    group_members: tuple[dict[str, str], ...] = ()

    @property
    def scope_label(self) -> str:
        return f"group:{self.scope_id}" if self.scope_type == "group" else f"user:{self.scope_id}"

    @property
    def scope_payload(self) -> dict[str, str]:
        """工具返回值里的范围描述，字段名与报文 target 保持一致。"""
        return {"type": self.scope_type, "id": self.scope_id}

    @property
    def scope_hint(self) -> str:
        """给模型的显式提示，避免它把客户端的 "group:public" 当成 group_id。"""
        if self.scope_type == "group":
            return f'群聊，group_id 参数只能是 "{self.scope_id}"'
        return f'私聊，peer_id 参数只能是 "{self.scope_id}"'

    @property
    def member_names(self) -> list[str]:
        return [row["username"] for row in self.group_members if row.get("username")]


@dataclass
class ToolOutcome:
    """工具执行结果，同时作为回传模型的内容与日志来源。"""

    ok: bool
    payload: dict[str, Any]
    row_count: int | None = None
    error_code: str | None = None
    error_message: str | None = None
    duration_ms: int = 0

    def to_model_payload(self) -> dict[str, Any]:
        return self.payload


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[["ToolRunner", ToolContext, dict[str, Any]], dict[str, Any]]
    side_effect: bool = False
    prepare_arguments: Callable[["ToolRunner", ToolContext, dict[str, Any]], dict[str, Any]] | None = None


# ---------------------------------------------------------------- Schema 校验
_TYPE_MAP = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "array": list,
    "object": dict,
}


def validate_arguments(schema: dict[str, Any], arguments: Any) -> dict[str, Any]:
    """按工具声明的子集 JSON Schema 校验参数。

    只实现工具声明实际用到的关键字（type/required/properties/enum/minimum/maximum/
    minLength/maxLength/maxItems/items/additionalProperties），避免引入第三方依赖。
    """
    if not isinstance(arguments, dict):
        raise ToolArgumentError("工具参数必须是 JSON 对象")

    properties: dict[str, Any] = schema.get("properties", {})
    required = schema.get("required", [])

    for name in required:
        if name not in arguments or arguments[name] is None:
            raise ToolArgumentError(f"缺少必填参数 {name}")

    cleaned: dict[str, Any] = {}
    for name, value in arguments.items():
        spec = properties.get(name)
        if spec is None:
            raise ToolArgumentError(f"参数 {name} 未在工具声明中定义")
        if value is None:
            continue
        expected = spec.get("type")
        py_type = _TYPE_MAP.get(expected or "")
        if py_type is not None:
            # bool 是 int 的子类，需要单独排除，避免 true 被当成整数。
            if expected in ("integer", "number") and isinstance(value, bool):
                raise ToolArgumentError(f"参数 {name} 应为 {expected}，收到 boolean")
            if not isinstance(value, py_type):
                raise ToolArgumentError(f"参数 {name} 应为 {expected}，收到 {type(value).__name__}")

        if "enum" in spec and value not in spec["enum"]:
            raise ToolArgumentError(f"参数 {name} 只能是 {spec['enum']} 之一")
        if isinstance(value, str):
            if "minLength" in spec and len(value) < spec["minLength"]:
                raise ToolArgumentError(f"参数 {name} 长度不能小于 {spec['minLength']}")
            if "maxLength" in spec and len(value) > spec["maxLength"]:
                raise ToolArgumentError(f"参数 {name} 长度不能超过 {spec['maxLength']}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in spec and value < spec["minimum"]:
                raise ToolArgumentError(f"参数 {name} 不能小于 {spec['minimum']}")
            if "maximum" in spec and value > spec["maximum"]:
                raise ToolArgumentError(f"参数 {name} 不能大于 {spec['maximum']}")
        if isinstance(value, list):
            if "maxItems" in spec and len(value) > spec["maxItems"]:
                raise ToolArgumentError(f"参数 {name} 最多 {spec['maxItems']} 项")
            item_spec = spec.get("items")
            if item_spec:
                for index, item in enumerate(value):
                    _validate_scalar(item_spec, item, name, index)
        cleaned[name] = value

    return cleaned


def _validate_scalar(spec: dict[str, Any], value: Any, name: str, index: int) -> None:
    expected = spec.get("type")
    if expected == "object":
        if not isinstance(value, dict):
            raise ToolArgumentError(f"参数 {name}[{index}] 应为 object")
        validate_arguments(spec, value)
    elif expected == "string":
        if not isinstance(value, str):
            raise ToolArgumentError(f"参数 {name}[{index}] 应为 string")


# ---------------------------------------------------------------- 执行器
class ToolRunner:
    """工具注册表 + 执行器。无状态，可被多个任务并发复用。"""

    def __init__(self, db: Database, logstore: AgentLogStore) -> None:
        self.db = db
        self.logstore = logstore
        self._definitions: dict[str, ToolDefinition] = {}
        self._register_defaults()

    # ---- 注册 ----
    def register(self, definition: ToolDefinition) -> None:
        if definition.name in self._definitions:
            raise ValueError(f"工具重复注册: {definition.name}")
        self._definitions[definition.name] = definition

    def _register_defaults(self) -> None:
        for definition in (
            ToolDefinition(
                name="get_chat_history",
                description="读取当前会话最近的消息。只能读取本次任务已授权的会话。",
                parameters={
                    "type": "object",
                    "properties": {
                        "limit": {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                            "description": "返回条数，默认 30",
                        },
                        "group_id": {
                            "type": "string",
                            "maxLength": 64,
                            "description": "群聊 ID；仅用于确认范围，必须等于当前授权群聊",
                        },
                        "peer_id": {
                            "type": "string",
                            "maxLength": 64,
                            "description": "私聊对方 user_id；必须等于当前授权对象",
                        },
                    },
                    "required": [],
                    "additionalProperties": False,
                },
                handler=_tool_get_chat_history,
                prepare_arguments=_prepare_get_chat_history,
            ),
            ToolDefinition(
                name="search_messages",
                description="在当前会话中按关键词和时间范围检索历史消息。",
                parameters={
                    "type": "object",
                    "properties": {
                        "keyword": {"type": "string", "minLength": 1, "maxLength": 80},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 50},
                        "start_time": {"type": "string", "maxLength": 40},
                        "end_time": {"type": "string", "maxLength": 40},
                        "group_id": {"type": "string", "maxLength": 64},
                        "peer_id": {"type": "string", "maxLength": 64},
                    },
                    "required": ["keyword"],
                    "additionalProperties": False,
                },
                handler=_tool_search_messages,
                prepare_arguments=_prepare_search_messages,
            ),
            ToolDefinition(
                name="get_group_members",
                description="列出当前会话的成员，用于判断责任人是否存在。",
                parameters={
                    "type": "object",
                    "properties": {
                        "group_id": {"type": "string", "maxLength": 64},
                    },
                    "required": [],
                    "additionalProperties": False,
                },
                handler=_tool_get_group_members,
                prepare_arguments=_prepare_scoped_arguments,
            ),
            ToolDefinition(
                name="save_summary",
                description="把总结或待办保存到数据库，供之后查询。仅写入当前会话。",
                parameters={
                    "type": "object",
                    "properties": {
                        "title": {"type": "string", "maxLength": 120},
                        "content": {"type": "string", "minLength": 1, "maxLength": 4000},
                        "todos": {
                            "type": "array",
                            "maxItems": 20,
                            "items": {
                                "type": "object",
                                "properties": {
                                    "task": {"type": "string", "minLength": 1, "maxLength": 200},
                                    "owner": {"type": "string", "maxLength": 40},
                                    "deadline": {"type": "string", "maxLength": 60},
                                },
                                "required": ["task"],
                                "additionalProperties": False,
                            },
                        },
                    },
                    "required": ["content"],
                    "additionalProperties": False,
                },
                handler=_tool_save_summary,
                side_effect=True,
                prepare_arguments=_prepare_save_summary,
            ),
        ):
            self.register(definition)

    # ---- 对模型的声明 ----
    def schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": definition.name,
                    "description": definition.description,
                    "parameters": definition.parameters,
                },
            }
            for definition in self._definitions.values()
        ]

    def names(self) -> list[str]:
        return list(self._definitions)

    def describe(self) -> list[dict[str, Any]]:
        """供文档与自检脚本输出的工具清单。"""
        return [
            {
                "name": definition.name,
                "side_effect": definition.side_effect,
                "required": definition.parameters.get("required", []),
                "properties": list(definition.parameters.get("properties", {})),
            }
            for definition in self._definitions.values()
        ]

    # ---- 执行 ----
    async def execute(
        self,
        ctx: ToolContext,
        *,
        tool_name: str,
        arguments: Any,
        seq: int,
        round_index: int,
        precheck_error: str | None = None,
    ) -> ToolOutcome:
        # 执行和落库在同一工作线程完成，避免等待者超时取消后丢失已执行工具的日志。
        return await asyncio.to_thread(
            self._execute_and_log,
            ctx,
            tool_name=tool_name,
            arguments=arguments,
            seq=seq,
            round_index=round_index,
            precheck_error=precheck_error,
        )

    def _execute_and_log(
        self,
        ctx: ToolContext,
        *,
        tool_name: str,
        arguments: Any,
        seq: int,
        round_index: int,
        precheck_error: str | None,
    ) -> ToolOutcome:
        started = time.perf_counter()
        definition = self._definitions.get(tool_name)
        # 快照与真正交给 handler 的对象分开，handler 原地修改参数不会改写审计记录。
        raw_arguments = copy.deepcopy(arguments)
        effective_arguments: dict[str, Any] | None = None
        execution_context = asdict(ctx)

        if precheck_error:
            outcome = ToolOutcome(
                ok=False,
                payload={
                    "status": "error",
                    "code": "TOOL_ARGUMENTS_INVALID",
                    "message": precheck_error,
                },
                error_code="TOOL_ARGUMENTS_INVALID",
                error_message=precheck_error,
            )
        elif definition is None:
            outcome = ToolOutcome(
                ok=False,
                payload={
                    "status": "error",
                    "code": "TOOL_UNKNOWN",
                    "message": f"未注册的工具: {tool_name}",
                    "available": self.names(),
                },
                error_code="TOOL_UNKNOWN",
                error_message=f"未注册的工具: {tool_name}",
            )
        else:
            try:
                cleaned = validate_arguments(definition.parameters, arguments)
                prepared = (
                    definition.prepare_arguments(self, ctx, cleaned)
                    if definition.prepare_arguments else cleaned
                )
                effective_arguments = copy.deepcopy(prepared)
                payload = definition.handler(self, ctx, prepared)
                outcome = ToolOutcome(
                    ok=True,
                    payload={"status": "ok", **payload},
                    row_count=_row_count(payload),
                )
            except ToolScopeDenied as exc:
                outcome = ToolOutcome(
                    ok=False,
                    payload={"status": "denied", "code": exc.code, "message": exc.message},
                    error_code=exc.code,
                    error_message=exc.message,
                )
            except ToolArgumentError as exc:
                outcome = ToolOutcome(
                    ok=False,
                    payload={"status": "error", "code": exc.code, "message": exc.message},
                    error_code=exc.code,
                    error_message=exc.message,
                )
            except (ToolError, ValueError, KeyError, TypeError) as exc:
                outcome = ToolOutcome(
                    ok=False,
                    payload={
                        "status": "error",
                        "code": getattr(exc, "code", "TOOL_ERROR"),
                        "message": str(exc),
                    },
                    error_code=getattr(exc, "code", "TOOL_ERROR"),
                    error_message=str(exc),
                )
            except Exception as exc:  # 工具内部异常不能打断整个任务
                outcome = ToolOutcome(
                    ok=False,
                    payload={
                        "status": "error",
                        "code": "TOOL_INTERNAL_ERROR",
                        "message": "工具执行失败",
                    },
                    error_code="TOOL_INTERNAL_ERROR",
                    error_message=f"{type(exc).__name__}: {exc}"[:300],
                )

        outcome.duration_ms = int((time.perf_counter() - started) * 1000)
        status = "ok" if outcome.ok else ("denied" if outcome.error_code == "TOOL_SCOPE_DENIED" else "error")
        self.logstore.log_tool_call(
            task_id=ctx.task_id,
            seq=seq,
            round_index=round_index,
            tool_name=tool_name,
            arguments=raw_arguments if isinstance(raw_arguments, dict) else {"_raw": raw_arguments},
            effective_arguments=effective_arguments,
            execution_context=execution_context,
            status=status,
            duration_ms=outcome.duration_ms,
            result=outcome.payload,
            row_count=outcome.row_count,
            error_code=outcome.error_code,
            error_message=outcome.error_message,
        )
        return outcome


def _row_count(payload: dict[str, Any]) -> int | None:
    for key in ("messages", "members", "todos"):
        value = payload.get(key)
        if isinstance(value, list):
            return len(value)
    if "count" in payload and isinstance(payload["count"], int):
        return payload["count"]
    return None


# ---------------------------------------------------------------- 范围解析
def _normalize_scope_value(value: str) -> str:
    """只做前缀归一化，不做任何跨范围放宽。

    模型常见写法是客户端 cid（如 "group:public"、"dm:u_xxx"）。把它归一成纯 ID
    后仍必须与授权范围完全相等，因此不会扩大访问权限。
    """
    text = value.strip()
    for prefix in ("group:", "user:", "dm:"):
        if text.startswith(prefix):
            return text[len(prefix) :]
    return text


def resolve_scope(ctx: ToolContext, arguments: dict[str, Any]) -> tuple[str, str]:
    """把模型给的范围参数与授权范围比对，不一致直接拒绝。"""
    requested_group = arguments.get("group_id")
    requested_peer = arguments.get("peer_id")

    if ctx.scope_type == "group":
        if requested_peer:
            raise ToolScopeDenied("当前任务范围是群聊，不能读取私聊记录")
        if requested_group and _normalize_scope_value(str(requested_group)) != ctx.scope_id:
            raise ToolScopeDenied(f'只能读取当前任务授权的群聊（group_id="{ctx.scope_id}"）')
        return "group", ctx.scope_id

    if requested_group:
        raise ToolScopeDenied("当前任务范围是私聊，不能读取群聊记录")
    if requested_peer and _normalize_scope_value(str(requested_peer)) != ctx.scope_id:
        raise ToolScopeDenied(f'只能读取当前任务授权的私聊对象（peer_id="{ctx.scope_id}"）')
    return "user", ctx.scope_id


# ---------------------------------------------------------------- 实际执行参数
def _prepare_scoped_arguments(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope_type, scope_id = resolve_scope(ctx, arguments)
    return {"scope_type": scope_type, "scope_id": scope_id, "requester_id": ctx.requester_id}


def _prepare_get_chat_history(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    return {**_prepare_scoped_arguments(runner, ctx, arguments), "limit": int(arguments.get("limit", 30))}


def _prepare_search_messages(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope = _prepare_scoped_arguments(runner, ctx, arguments)
    keyword = str(arguments["keyword"]).strip()
    if not keyword:
        raise ToolArgumentError("keyword 不能为空白")
    return {
        **scope,
        "keyword": keyword,
        "limit": int(arguments.get("limit", 20)),
        "start_time": arguments.get("start_time"),
        "end_time": arguments.get("end_time"),
    }


# ---------------------------------------------------------------- 具体工具
def _tool_get_chat_history(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope_type, scope_id = arguments["scope_type"], arguments["scope_id"]
    limit = arguments["limit"]
    if scope_type == "group":
        rows = runner.db.get_group_history(scope_id, limit=limit)
    else:
        rows = runner.db.get_private_history(arguments["requester_id"], scope_id, limit=limit)
    messages = [_serialize_message(row) for row in rows]
    return {
        "scope": ctx.scope_payload,
        "count": len(messages),
        "messages": messages,
        "has_more": len(messages) == limit,
    }


def _tool_search_messages(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope_type, scope_id = arguments["scope_type"], arguments["scope_id"]
    keyword = arguments["keyword"]
    filters = {
        "limit": arguments["limit"],
        "keyword": keyword,
        "start_time": arguments["start_time"],
        "end_time": arguments["end_time"],
    }
    if scope_type == "group":
        rows = runner.db.get_group_history(scope_id, **filters)
    else:
        rows = runner.db.get_private_history(arguments["requester_id"], scope_id, **filters)
    messages = [_serialize_message(row) for row in rows]
    return {
        "scope": ctx.scope_payload,
        "keyword": keyword,
        "count": len(messages),
        "messages": messages,
    }


def _tool_get_group_members(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope_type, scope_id = arguments["scope_type"], arguments["scope_id"]
    if scope_type == "user":
        peer = runner.db.get_user_by_id(scope_id)
        members = [
            {"user_id": arguments["requester_id"], "username": ctx.requester_name, "role": "member"},
        ]
        if peer:
            members.append(
                {"user_id": peer["user_id"], "username": peer.get('display_name') or peer["username"], "role": "member"}
            )
        return {"scope": ctx.scope_payload, "count": len(members), "members": members}

    member_ids = runner.db.list_group_member_ids(scope_id)
    members = []
    for user_id in member_ids:
        user = runner.db.get_user_by_id(user_id)
        if user:
            members.append(
                {"user_id": user_id, "username": user.get('display_name') or user["username"], "role": "member"}
            )
    return {"scope": ctx.scope_payload, "count": len(members), "members": members}


def _prepare_save_summary(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    scope = _prepare_scoped_arguments(runner, ctx, arguments)
    content = str(arguments["content"]).strip()
    if not content:
        raise ToolArgumentError("content 不能为空白")
    title = arguments.get("title")
    if isinstance(title, str):
        title = title.strip() or None

    allowed = set(ctx.member_names)
    if scope["scope_type"] == "user":
        peer = runner.db.get_user_by_id(scope["scope_id"])
        if peer:
            allowed.add(peer.get('display_name') or peer["username"])
        allowed.add(ctx.requester_name)

    raw_todos = arguments.get("todos") or []
    todos: list[dict[str, Any]] = []
    dropped: list[str] = []
    seen: set[str] = set()
    for item in raw_todos:
        task = str(item.get("task", "")).strip()
        if not task:
            continue
        key = task.lower()
        if key in seen:
            continue
        seen.add(key)
        owner = item.get("owner")
        owner = str(owner).strip() if isinstance(owner, str) and owner.strip() else None
        if owner and allowed and owner not in allowed:
            # 责任人不在会话成员中，判定为模型编造，丢弃并记录。
            dropped.append(owner)
            owner = None
        todos.append(
            {
                "task": task,
                "owner": owner,
                "deadline": (str(item["deadline"]).strip() if item.get("deadline") else None),
            }
        )

    return {
        **scope,
        "task_id": ctx.task_id,
        "title": title,
        "content": content,
        "todos": todos,
        "dropped_owners": sorted(set(dropped)),
    }


def _tool_save_summary(
    runner: ToolRunner, ctx: ToolContext, arguments: dict[str, Any]
) -> dict[str, Any]:
    summary_id = runner.logstore.save_summary(
        scope_type=arguments["scope_type"],
        scope_id=arguments["scope_id"],
        task_id=arguments["task_id"],
        created_by=arguments["requester_id"],
        title=arguments["title"],
        content=arguments["content"],
        todos=arguments["todos"],
    )
    return {
        "summary_id": summary_id,
        "scope": ctx.scope_payload,
        "todo_count": len(arguments["todos"]),
        "dropped_owners": arguments["dropped_owners"],
    }


def _serialize_message(row: dict[str, Any]) -> dict[str, Any]:
    content = str(row.get("content") or "")
    if len(content) > 800:
        content = content[:800] + "…"
    if row.get("message_type") == "anonymous":
        sender = str(row.get("anonymous_name") or "未命名")
        sender_id = None
    else:
        sender = row.get('sender_display_name') or row.get("sender_username") or row.get("sender_id")
        sender_id = row.get("sender_id")
    return {
        "message_id": row.get("message_id"),
        "sender": sender,
        "sender_id": sender_id,
        "content": content,
        "created_at": row.get("created_at"),
    }
