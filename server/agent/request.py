"""agent.request 解析与 agent.response 构造（M5-02）。

触发条件（服务端唯一入口）：
1. 报文的 type 必须是 agent.request；
2. 必须已登录（由 MessageRouter 与会话校验双重保证）；
3. payload.command ∈ {summarize, todo, ask}，缺省时按内容关键字推断；
4. content 中可带 "@Agent" 前缀，服务端会规范化剥离，剥离后为空则使用该命令的默认指令。

设计取舍：不把 chat.send 中以 "@Agent" 开头的文本自动改写为 Agent 请求。
这样一条用户输入只会命中一个触发点，避免“消息既广播一次、Agent 又回答一次”的重复回复；
第三方客户端只要显式发送 agent.request 即可复用该链路。
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from server.agent.errors import AgentRequestError
from server.agent.prompts import AGENT_NAME, AGENT_USER_ID

MAX_CONTENT_CHARS = 2000
MAX_INSTRUCTION_CHARS = 1000

COMMAND_ALIASES = {
    "summarize": "summarize",
    "summary": "summarize",
    "总结": "summarize",
    "摘要": "summarize",
    "todo": "todo",
    "todos": "todo",
    "task": "todo",
    "待办": "todo",
    "ask": "ask",
    "qa": "ask",
    "question": "ask",
    "问答": "ask",
}

DEFAULT_INSTRUCTIONS = {
    "summarize": "总结本会话最近的聊天内容，说明主题、参与人与未决问题。",
    "todo": "提取本会话中明确提到的待办事项，包含责任人、截止时间和依据消息。",
    "ask": "",
}

AT_PREFIX = re.compile(r"^\s*@\s*agent\b[\s:：,，、-]*", re.IGNORECASE)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class AgentRequest:
    request_id: str
    command: str
    instruction: str
    scope_type: str
    scope_id: str

    @property
    def scope_key(self) -> str:
        return f"{self.scope_type}:{self.scope_id}"

    @property
    def mention(self) -> str:
        """用于回显的 @ 前缀。"""
        return "@Agent"


def infer_command(text: str) -> str:
    lowered = text.lower()
    if any(word in text for word in ("总结", "摘要", "归纳", "汇总")) or "summar" in lowered:
        return "summarize"
    if any(word in text for word in ("待办", "任务清单", "行动项")) or "todo" in lowered:
        return "todo"
    return "ask"


def normalize_command(raw: Any, text: str) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return infer_command(text)
    if not isinstance(raw, str):
        raise AgentRequestError("payload.command 必须是字符串")
    command = COMMAND_ALIASES.get(raw.strip().lower())
    if command is None:
        raise AgentRequestError(
            f"不支持的命令 {raw!r}，可选值为 summarize、todo、ask"
        )
    return command


def parse_agent_request(message: dict[str, Any]) -> AgentRequest:
    """把线上报文解析成内部请求；任何不合法输入都以 AgentRequestError 拒绝。"""
    payload = message.get("payload")
    if not isinstance(payload, dict):
        raise AgentRequestError("payload 必须是 JSON 对象")

    target = message.get("target") or payload.get("target")
    if not isinstance(target, dict):
        raise AgentRequestError("agent.request 必须提供 target")
    scope_type = target.get("type")
    if scope_type not in ("group", "user"):
        raise AgentRequestError("target.type 只能是 group 或 user")
    scope_id = target.get("id")
    if not isinstance(scope_id, str) or not scope_id.strip():
        raise AgentRequestError("target.id 不能为空")
    scope_id = scope_id.strip()
    if len(scope_id) > 64:
        raise AgentRequestError("target.id 过长")

    content = payload.get("content", "")
    if content is None:
        content = ""
    if not isinstance(content, str):
        raise AgentRequestError("payload.content 必须是字符串")
    if len(content) > MAX_CONTENT_CHARS:
        raise AgentRequestError(f"payload.content 不能超过 {MAX_CONTENT_CHARS} 个字符")

    body = AT_PREFIX.sub("", content).strip()
    command = normalize_command(payload.get("command"), body)

    instruction = body or DEFAULT_INSTRUCTIONS[command]
    if not instruction:
        raise AgentRequestError("ask 命令需要在 content 中给出具体问题")
    if len(instruction) > MAX_INSTRUCTION_CHARS:
        instruction = instruction[:MAX_INSTRUCTION_CHARS]

    request_id = message.get("request_id")
    if not isinstance(request_id, str) or not request_id:
        request_id = f"agent-{uuid.uuid4().hex[:12]}"

    return AgentRequest(
        request_id=request_id,
        command=command,
        instruction=instruction,
        scope_type=scope_type,
        scope_id=scope_id,
    )


def agent_response_envelope(
    request: AgentRequest,
    *,
    content: str,
    message_id: str | None,
    created_at: str | None,
    task_id: str,
    model: str,
    tool_calls: list[dict[str, Any]],
    todos: list[dict[str, Any]],
    usage: dict[str, Any],
    requester_id: str,
) -> dict[str, Any]:
    """构造 agent.response。私聊场景的 target 指向请求者本人，客户端据此定位会话。"""
    if request.scope_type == "group":
        target = {"type": "group", "id": request.scope_id}
    else:
        target = {"type": "user", "id": requester_id}

    return {
        "version": 1,
        "type": "agent.response",
        "request_id": request.request_id,
        "timestamp": utc_now(),
        "sender": {"user_id": AGENT_USER_ID, "username": AGENT_NAME},
        "target": target,
        "payload": {
            "content": content,
            "message_id": message_id,
            "created_at": created_at or utc_now(),
            "command": request.command,
            "task_id": task_id,
            "model": model,
            "tool_calls": tool_calls,
            "todos": todos,
            "usage": usage,
        },
    }


def agent_status_envelope(
    request: AgentRequest,
    *,
    task_id: str,
    status: str,
    requester_id: str,
) -> dict[str, Any]:
    target = (
        {"type": "group", "id": request.scope_id}
        if request.scope_type == "group"
        else {"type": "user", "id": requester_id}
    )
    return {
        "version": 1,
        "type": "agent.status",
        "request_id": request.request_id,
        "timestamp": utc_now(),
        "target": target,
        "payload": {
            "task_id": task_id,
            "status": status,
            "command": request.command,
        },
    }


def error_envelope(
    request_id: str | None,
    code: str,
    message: str,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "message": message}
    payload.update({key: value for key, value in extra.items() if value is not None})
    return {
        "version": 1,
        "type": "system.error",
        "request_id": request_id,
        "timestamp": utc_now(),
        "payload": payload,
    }
