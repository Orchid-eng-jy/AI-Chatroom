"""聊天上下文构造（M5-03）。

职责：
1. 按服务端已授权的会话范围取出最近 N 条消息（不信任客户端传来的范围）；
2. 转成带序号、时间、发送者的纯文本，放进 <chat_log> 围栏；
3. 控制单条长度与总字符预算，超出预算时丢弃最早消息并记录省略条数；
4. 转义 "<" ">" 防止聊天内容提前闭合围栏，从而绕过“数据不得当指令”的约束。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from member_b.database import Database

FENCE_OPEN = "<chat_log>"
FENCE_CLOSE = "</chat_log>"


def escape_chat_text(text: str) -> str:
    """转义围栏字符，避免聊天内容伪造 </chat_log> 闭合标签。"""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def estimate_tokens(text: str) -> int:
    """粗略 token 估算：中文约 1.6 字/token，英文约 4 字符/token。"""
    if not text:
        return 0
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    rest = len(text) - cjk
    return int(cjk / 1.6 + rest / 4) + 1


@dataclass(frozen=True)
class TranscriptLine:
    seq: int
    message_id: str
    created_at: str
    sender: str
    content: str

    def render(self) -> str:
        body = self.content.replace("\r", " ").replace("\n", " ⏎ ")
        return f"[{self.seq}] {self.created_at} {self.sender}: {body}"


@dataclass
class ContextBundle:
    """构造结果，同时保留统计信息用于日志与文档。"""

    text: str
    lines: list[TranscriptLine] = field(default_factory=list)
    included: int = 0
    omitted: int = 0
    chars: int = 0
    estimated_tokens: int = 0
    participants: list[str] = field(default_factory=list)
    scope_label: str = ""

    @property
    def is_empty(self) -> bool:
        return self.included == 0


class ContextBuilder:
    """按预算裁剪聊天记录，生成模型可直接消费的上下文块。"""

    def __init__(
        self,
        db: Database,
        *,
        history_limit: int = 40,
        message_chars: int = 400,
        char_budget: int = 6000,
    ) -> None:
        self.db = db
        self.history_limit = max(1, history_limit)
        self.message_chars = max(50, message_chars)
        self.char_budget = max(200, char_budget)

    # ---- 数据获取：范围由调用方在鉴权后给出 ----
    def load_rows(self, scope_type: str, scope_id: str, requester_id: str) -> list[dict[str, Any]]:
        if scope_type == "group":
            return self.db.get_group_history(scope_id, limit=self.history_limit)
        return self.db.get_private_history(requester_id, scope_id, limit=self.history_limit)

    def build(
        self,
        scope_type: str,
        scope_id: str,
        requester_id: str,
        *,
        scope_label: str = "",
        group_name: str | None = None,
        exclude_message_id: str | None = None,
    ) -> ContextBundle:
        if exclude_message_id and scope_type == "group":
            rows = self.db.get_group_history(scope_id, limit=self.history_limit + 1)
            rows = [row for row in rows if row["message_id"] != exclude_message_id][-self.history_limit:]
        else:
            rows = self.load_rows(scope_type, scope_id, requester_id)
        lines: list[TranscriptLine] = []
        for index, row in enumerate(rows, start=1):
            content = str(row.get("content") or "")
            if len(content) > self.message_chars:
                content = content[: self.message_chars] + "…（已截断）"
            if row.get("message_type") == "anonymous":
                sender = str(row.get("anonymous_name") or "未命名")
            else:
                sender = str(
                    row.get("sender_username")
                    or row.get("sender_id")
                    or "unknown"
                )
            lines.append(
                TranscriptLine(
                    seq=index,
                    message_id=str(row.get("message_id") or ""),
                    created_at=str(row.get("created_at") or ""),
                    sender=sender,
                    content=escape_chat_text(content),
                )
            )

        participants = sorted({line.sender for line in lines})
        # 从最新一条开始向前累加，保证保留的是“最近”的对话。
        kept: list[str] = []
        used = len(FENCE_OPEN) + len(FENCE_CLOSE) + 2
        for line in reversed(lines):
            rendered = line.render()
            if kept and used + len(rendered) + 1 > self.char_budget:
                break
            kept.append(rendered)
            used += len(rendered) + 1

        kept.reverse()
        omitted = len(lines) - len(kept)
        text = "\n".join([FENCE_OPEN, *kept, FENCE_CLOSE]) if kept else f"{FENCE_OPEN}\n{FENCE_CLOSE}"
        label = scope_label or (group_name or scope_id)
        return ContextBundle(
            text=text,
            lines=[line for line in lines if line.render() in kept],
            included=len(kept),
            omitted=omitted,
            chars=len(text),
            estimated_tokens=estimate_tokens(text),
            participants=participants,
            scope_label=label,
        )
