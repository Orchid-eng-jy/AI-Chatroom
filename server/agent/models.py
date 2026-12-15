"""模型客户端（M5-01）。

统一抽象：内部使用与厂商无关的消息格式，由各适配器翻译。

    内部消息                                  OpenAI 兼容            Anthropic
    {"role": "system",  "content": str}      role=system           顶层 system
    {"role": "user",    "content": str}      role=user              text block
    {"role": "assistant", "content", "tool_calls"}  tool_calls      tool_use block
    {"role": "tool", "call_id", "name", "content"}  role=tool       tool_result block

三种实现：
    OpenAICompatibleModel   DeepSeek / OpenAI / vLLM / LM Studio 等 /chat/completions
    AnthropicModel          /v1/messages + tool_use
    LocalBaselineModel      离线确定性基线，用于无网络环境验收与回归测试

三者都通过 `complete()` 返回 LLMResult，AgentService 不感知厂商差异。
"""
from __future__ import annotations

import asyncio
import json
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence

from server.agent.config import AgentConfig
from server.agent.context import estimate_tokens
from server.agent.errors import ModelError
from server.agent.prompts import AGENT_NAME, AGENT_USER_ID, CHAT_LOG_HEADER


# ---------------------------------------------------------------- 数据结构
@dataclass
class ToolCallRequest:
    """模型发起的一次工具调用意图（注意：尚未执行）。"""

    call_id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None


@dataclass
class LLMResult:
    text: str
    tool_calls: list[ToolCallRequest] = field(default_factory=list)
    model: str = ""
    finish_reason: str = "stop"
    usage: dict[str, Any] = field(default_factory=dict)
    latency_ms: int = 0
    estimated_usage: bool = False


class ChatModel(Protocol):
    name: str
    supports_tool_calling: bool

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        command: str = "ask",
        timeout: float | None = None,
    ) -> LLMResult: ...


def _post_json(url: str, headers: dict[str, str], body: dict[str, Any], timeout: float) -> dict[str, Any]:
    """在子线程中执行阻塞 HTTP 请求，避免卡住事件循环。"""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    request = urllib.request.Request(url, data=data, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ModelError("模型返回内容不是合法 JSON", retryable=False) from exc


# ---------------------------------------------------------------- OpenAI 兼容
class OpenAICompatibleModel:
    """OpenAI /chat/completions 兼容接口（DeepSeek、vLLM、LM Studio 均适用）。"""

    supports_tool_calling = True

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.name = config.model
        self.endpoint = f"{config.api_base}/chat/completions"

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        command: str = "ask",
        timeout: float | None = None,
    ) -> LLMResult:
        if not self.config.api_key:
            raise ModelError("未配置 AGENT_API_KEY，无法调用远端模型", retryable=False)

        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": _to_openai_messages(messages),
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
            "stream": False,
        }
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"

        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.config.api_key}",
        }
        timeout = timeout or self.config.request_timeout
        payload = await self._request_with_retry(body, headers, timeout)

        choices = payload.get("choices") or []
        if not choices:
            raise ModelError("模型响应缺少 choices", retryable=False)
        choice = choices[0]
        message = choice.get("message") or {}

        tool_calls: list[ToolCallRequest] = []
        for index, item in enumerate(message.get("tool_calls") or []):
            function = item.get("function") or {}
            raw = function.get("arguments") or ""
            arguments: dict[str, Any] = {}
            parse_error: str | None = None
            if isinstance(raw, str) and raw.strip():
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, dict):
                        arguments = parsed
                    else:
                        parse_error = "工具参数不是 JSON 对象"
                except json.JSONDecodeError as exc:
                    parse_error = f"工具参数不是合法 JSON: {exc.msg}"
            tool_calls.append(
                ToolCallRequest(
                    call_id=str(item.get("id") or f"call_{index}"),
                    name=str(function.get("name") or ""),
                    arguments=arguments,
                    raw_arguments=raw if isinstance(raw, str) else "",
                    parse_error=parse_error,
                )
            )

        usage = payload.get("usage") or {}
        return LLMResult(
            text=str(message.get("content") or ""),
            tool_calls=tool_calls,
            model=str(payload.get("model") or self.config.model),
            finish_reason=str(choice.get("finish_reason") or "stop"),
            usage=usage,
        )

    async def _request_with_retry(
        self, body: dict[str, Any], headers: dict[str, str], timeout: float
    ) -> dict[str, Any]:
        last_error: ModelError | None = None
        for attempt in range(self.config.retry_times + 1):
            started = time.perf_counter()
            try:
                payload = await asyncio.to_thread(_post_json, self.endpoint, headers, body, timeout)
                self._last_latency_ms = int((time.perf_counter() - started) * 1000)
                return payload
            except urllib.error.HTTPError as exc:
                detail = _read_error(exc)
                retryable = exc.code in {408, 409, 429, 500, 502, 503, 504}
                last_error = ModelError(
                    _friendly_http_error(exc.code, detail), retryable=retryable, status=exc.code
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                last_error = ModelError(f"模型服务连接失败: {exc}", retryable=True)
            if last_error is None or not last_error.retryable:
                raise last_error or ModelError("模型调用失败", retryable=False)
            if attempt < self.config.retry_times:
                await asyncio.sleep(0.4 * (attempt + 1))
        raise last_error or ModelError("模型调用失败", retryable=False)


def _read_error(exc: urllib.error.HTTPError) -> str:
    try:
        return exc.read()[:300].decode("utf-8", "replace")
    except Exception:  # noqa: BLE001 - 读取错误体失败不应掩盖原始错误
        return ""


def _friendly_http_error(status: int, detail: str) -> str:
    if status in (401, 403):
        return f"模型鉴权失败（HTTP {status}），请检查 AGENT_API_KEY 与模型权限"
    if status == 404:
        return "模型接口不存在（HTTP 404），请检查 AGENT_API_BASE"
    if status == 429:
        return f"模型触发速率限制（HTTP 429）：{detail[:120]}"
    if status >= 500:
        return f"模型服务端异常（HTTP {status}）：{detail[:120]}"
    return f"模型请求失败（HTTP {status}）：{detail[:120]}"


def _to_openai_messages(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    output: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        if role == "assistant":
            item: dict[str, Any] = {"role": "assistant", "content": message.get("content") or ""}
            calls = message.get("tool_calls") or []
            if calls:
                item["tool_calls"] = [
                    {
                        "id": call.call_id,
                        "type": "function",
                        "function": {
                            "name": call.name,
                            "arguments": call.raw_arguments
                            or json.dumps(call.arguments, ensure_ascii=False),
                        },
                    }
                    for call in calls
                ]
            output.append(item)
        elif role == "tool":
            output.append(
                {
                    "role": "tool",
                    "tool_call_id": message.get("call_id"),
                    "content": message.get("content", ""),
                }
            )
        else:
            output.append({"role": role, "content": message.get("content", "")})
    return output


# ---------------------------------------------------------------- Anthropic
class AnthropicModel:
    """Anthropic Messages API 适配器，用于验证“接口格式不兼容”的处理。"""

    supports_tool_calling = True

    def __init__(self, config: AgentConfig) -> None:
        self.config = config
        self.name = config.model
        base = config.api_base.rstrip("/")
        self.endpoint = base if base.endswith("/messages") else f"{base}/messages"

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        command: str = "ask",
        timeout: float | None = None,
    ) -> LLMResult:
        if not self.config.api_key:
            raise ModelError("未配置 AGENT_API_KEY，无法调用远端模型", retryable=False)

        system, conversation = _to_anthropic_messages(messages)
        body: dict[str, Any] = {
            "model": self.config.model,
            "max_tokens": self.config.max_tokens,
            "temperature": self.config.temperature,
            "messages": conversation,
        }
        if system:
            body["system"] = system
        if tools:
            body["tools"] = [
                {
                    "name": tool["function"]["name"],
                    "description": tool["function"].get("description", ""),
                    "input_schema": tool["function"]["parameters"],
                }
                for tool in tools
            ]
        headers = {
            "Content-Type": "application/json",
            "x-api-key": self.config.api_key,
            "anthropic-version": "2023-06-01",
        }

        started = time.perf_counter()
        try:
            payload = await asyncio.to_thread(
                _post_json, self.endpoint, headers, body, timeout or self.config.request_timeout
            )
        except urllib.error.HTTPError as exc:
            raise ModelError(_friendly_http_error(exc.code, _read_error(exc)), retryable=False) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise ModelError(f"模型服务连接失败: {exc}", retryable=True) from exc
        latency = int((time.perf_counter() - started) * 1000)

        texts: list[str] = []
        tool_calls: list[ToolCallRequest] = []
        for block in payload.get("content") or []:
            if block.get("type") == "text":
                texts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_use":
                raw_input = block.get("input")
                tool_calls.append(
                    ToolCallRequest(
                        call_id=str(block.get("id") or ""),
                        name=str(block.get("name") or ""),
                        arguments=raw_input if isinstance(raw_input, dict) else {},
                        raw_arguments=json.dumps(raw_input or {}, ensure_ascii=False),
                        parse_error=None if isinstance(raw_input, dict) else "工具参数不是 JSON 对象",
                    )
                )

        return LLMResult(
            text="\n".join(texts).strip(),
            tool_calls=tool_calls,
            model=str(payload.get("model") or self.config.model),
            finish_reason=str(payload.get("stop_reason") or "stop"),
            usage=payload.get("usage") or {},
            latency_ms=latency,
        )


def _to_anthropic_messages(
    messages: Sequence[dict[str, Any]],
) -> tuple[str, list[dict[str, Any]]]:
    system_parts: list[str] = []
    conversation: list[dict[str, Any]] = []

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if conversation and conversation[-1]["role"] == role:
            conversation[-1]["content"].extend(blocks)
        else:
            conversation.append({"role": role, "content": list(blocks)})

    for message in messages:
        role = message.get("role")
        if role == "system":
            system_parts.append(str(message.get("content", "")))
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            if message.get("content"):
                blocks.append({"type": "text", "text": str(message["content"])})
            for call in message.get("tool_calls") or []:
                blocks.append(
                    {"type": "tool_use", "id": call.call_id, "name": call.name, "input": call.arguments}
                )
            push("assistant", blocks or [{"type": "text", "text": "(no content)"}])
        elif role == "tool":
            push(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": message.get("call_id"),
                        "content": str(message.get("content", "")),
                    }
                ],
            )
        else:
            push("user", [{"type": "text", "text": str(message.get("content", ""))}])

    return "\n\n".join(system_parts), conversation


# ---------------------------------------------------------------- 本地基线
TODO_HINTS = ("待办", "todo", "任务", "安排", "负责", "截止", "需要做", "记得")
OWNER_PATTERN = re.compile(r"(?:请|由|让|找)?\s*([\u4e00-\u9fa5A-Za-z0-9_]{2,12})\s*(?:负责|来负责|跟进|完成)")
DEADLINE_PATTERN = re.compile(
    r"(今天|明天|后天|本周[一二三四五六日天]?|下周[一二三四五六日天]?|这周|下周|本月底|月底|"
    r"\d{1,2}月\d{1,2}[日号]|\d{4}-\d{2}-\d{2}|\d{1,2}[:：]\d{2})"
)
STOPWORDS = (
    "帮我", "请问", "一下", "我们", "大家", "现在", "什么", "哪些", "怎么", "如何",
    "谁", "吗", "呢", "的", "了", "是", "在", "有", "和", "与", "把", "被", "对",
    "这条", "这个", "那个", "消息", "问题",
)

# 明确的标识符（工单号、验证码、M6-VERIFY-xxx），含字母数字且长度 ≥6
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_\-]{5,}")


class LocalBaselineModel:
    """离线确定性基线模型。

    它不是大语言模型，而是一个按同一 function calling 契约输出的规则引擎：
    第 1 轮返回工具调用意图，第 2 轮把工具真实返回的数据改写成自然语言。
    用途是在无网络/无 Key 时也能验收工具链路与权限控制；输出质量低于远端模型。
    """

    name = "local-baseline-v1"
    supports_tool_calling = True

    def __init__(self, config: AgentConfig | None = None) -> None:
        self.config = config or AgentConfig()

    async def complete(
        self,
        messages: Sequence[dict[str, Any]],
        tools: list[dict[str, Any]],
        *,
        command: str = "ask",
        timeout: float | None = None,
    ) -> LLMResult:
        started = time.perf_counter()
        tool_messages = [m for m in messages if m.get("role") == "tool"]
        user_text = ""
        for message in messages:
            if message.get("role") == "user":
                user_text = str(message.get("content", ""))

        if not tool_messages:
            call = self._plan_tool_call(user_text, command)
            result = LLMResult(
                text="",
                tool_calls=[call],
                model=self.name,
                finish_reason="tool_calls",
                usage=self._usage(messages, ""),
                estimated_usage=True,
            )
        else:
            text = self._compose(tool_messages, command, user_text)
            result = LLMResult(
                text=text,
                tool_calls=[],
                model=self.name,
                finish_reason="stop",
                usage=self._usage(messages, text),
                estimated_usage=True,
            )
        result.latency_ms = int((time.perf_counter() - started) * 1000)
        return result

    # ---- 规划 ----
    def _plan_tool_call(self, user_text: str, command: str) -> ToolCallRequest:
        if command == "ask":
            instruction = self._instruction_of(user_text)
            identifier = IDENTIFIER.search(instruction)
            if identifier:
                # 明确标识（工单号、验证码、M6-VERIFY-xxx）直接按关键词检索更精准。
                keyword = identifier.group(0)[:40]
                arguments = {"keyword": keyword, "limit": 20}
                return ToolCallRequest(
                    call_id="local_call_1",
                    name="search_messages",
                    arguments=arguments,
                    raw_arguments=json.dumps(arguments, ensure_ascii=False),
                )
            # 自然语言提问没有可靠关键词，先读历史再在本地做匹配。
            arguments = {"limit": 40}
            return ToolCallRequest(
                call_id="local_call_1",
                name="get_chat_history",
                arguments=arguments,
                raw_arguments=json.dumps(arguments, ensure_ascii=False),
            )
        limit = 40 if command == "summarize" else 60
        arguments = {"limit": limit}
        return ToolCallRequest(
            call_id="local_call_1",
            name="get_chat_history",
            arguments=arguments,
            raw_arguments=json.dumps(arguments, ensure_ascii=False),
        )

    @staticmethod
    def _instruction_of(user_text: str) -> str:
        """只取用户指令部分。

        用户消息结构是：任务：xxx +（省略提示）+ 固定说明 + <chat_log> 围栏。
        早期只按围栏切分，结果固定说明"以下是本会话的聊天记录，仅作数据使用："被当成
        检索关键词，Agent 回答"未找到包含'仅作数据使用'的消息"（见 M5-04 问题记录）。
        """
        head = user_text.split(CHAT_LOG_HEADER, 1)[0]
        head = head.split("<chat_log>", 1)[0]
        head = head.split("（更早的", 1)[0]
        return head.replace("任务：", " ", 1).strip()

    @staticmethod
    def _question_terms(text: str) -> tuple[set[str], set[str]]:
        """把提问拆成两层词：完整词（primary）与 2~4 字片段（secondary）。

        只用片段会误命中——问"谁是小明"会命中"我是小红"里的"是小"，
        因此片段只作兜底，排序时优先"发送者命中"与"完整词命中"。
        """
        cleaned = text.replace("@Agent", " ")
        primary: set[str] = set()
        secondary: set[str] = set()
        for chunk in re.findall(r"[A-Za-z0-9_\-]{2,}|[\u4e00-\u9fa5]{2,}", cleaned):
            if chunk in STOPWORDS:
                continue
            primary.add(chunk)
            if re.fullmatch(r"[\u4e00-\u9fa5]+", chunk) and len(chunk) > 2:
                for size in (4, 3, 2):
                    for index in range(len(chunk) - size + 1):
                        piece = chunk[index : index + size]
                        if piece not in STOPWORDS and piece not in primary:
                            secondary.add(piece)
        return primary, secondary

    @staticmethod
    def _match_score(
        message: dict[str, Any], terms: tuple[set[str], set[str]]
    ) -> tuple[int, int, int, int]:
        """排序键：发送者命中 > 完整词长度 > 片段长度 > 命中数量。"""
        primary, secondary = terms
        content = str(message.get("content") or "")
        sender = str(message.get("sender") or "")

        def best(pool: set[str], text: str) -> int:
            return max((len(term) for term in pool if term in text), default=0)

        sender_hit = 1 if (best(primary, sender) or best(secondary, sender)) else 0
        return (sender_hit, best(primary, content), best(secondary, content), len(primary & set(content)))

    # ---- 组织答案 ----
    def _compose(self, tool_messages: Sequence[dict[str, Any]], command: str, user_text: str = '') -> str:
        payload: dict[str, Any] = {}
        for message in reversed(tool_messages):
            try:
                parsed = json.loads(str(message.get("content", "")))
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict):
                payload = parsed
                break

        if payload.get("status") not in (None, "ok"):
            return (
                f"工具执行未成功（{payload.get('code', 'TOOL_ERROR')}）："
                f"{payload.get('message', '无法读取聊天记录')}，因此无法给出结论。"
            )

        messages = payload.get("messages") or []
        # Agent 自己的历史输出不是用户意图，参与统计会自我强化（曾把上一轮摘要当成待办）。
        human_messages = [
            item
            for item in messages
            if str(item.get("sender") or "") not in (AGENT_NAME, AGENT_USER_ID)
        ]
        filtered = {**payload, "messages": human_messages, "count": len(human_messages)}
        if command == "todo":
            return self._compose_todo(human_messages)
        if command == "ask":
            return self._compose_answer(filtered, self._instruction_of(user_text))
        return self._compose_summary(human_messages)

    @staticmethod
    def _compose_summary(messages: Sequence[dict[str, Any]]) -> str:
        if not messages:
            return "该会话当前没有可总结的消息。"
        senders = []
        for item in messages:
            sender = str(item.get("sender") or "")
            if sender and sender not in senders:
                senders.append(sender)
        first, last = messages[0].get("created_at", ""), messages[-1].get("created_at", "")
        lines = [f"【摘要】共读取 {len(messages)} 条消息（{first} ~ {last}）。", ""]
        lines.append("参与人：" + "、".join(senders[:8]))
        lines.append("")
        lines.append("主要话题：")
        picked: list[str] = []
        for item in reversed(messages):
            content = str(item.get("content") or "").strip()
            if len(content) < 4:
                continue
            snippet = content[:70] + ("…" if len(content) > 70 else "")
            if snippet in picked:
                continue
            picked.append(snippet)
            lines.append(f"- {item.get('sender', '?')}：{snippet}")
            if len(picked) >= 6:
                break
        lines.append("")
        lines.append(f"时间范围：{first} ~ {last}")
        lines.append("说明：以上内容由本地基线模型从真实数据库记录抽取，未调用外部大模型。")
        return "\n".join(lines)

    @staticmethod
    def _compose_answer(payload: dict[str, Any], instruction: str = "") -> str:
        """问答组装：有明确关键词时按检索结果回答，否则在历史记录里做本地匹配。"""
        messages = payload.get("messages") or []
        keyword = str(payload.get("keyword") or "").strip()

        if keyword:
            if not messages:
                return f"在当前会话中未找到包含“{keyword}”的消息（已检索真实数据库记录）。"
            return LocalBaselineModel._render_matches(
                messages, f"包含“{keyword}”", total=len(messages)
            )

        if not messages:
            return "该会话当前没有可检索的消息。"

        terms = LocalBaselineModel._question_terms(instruction)
        scored = []
        for item in messages:
            score = LocalBaselineModel._match_score(item, terms)
            # 命中发送者，或完整词/片段至少 2 字，才算相关
            if score[0] or score[1] >= 2 or score[2] >= 2:
                scored.append((score, item))

        if scored:
            # 若有人名/发送者命中，只保留这批复述，避免被"是小"之类的片段稀释
            if any(score[0] for score, _ in scored):
                scored = [(score, item) for score, item in scored if score[0]]
            scored.sort(key=lambda pair: pair[0], reverse=True)
            picked = [item for _, item in scored[:3]]
            return LocalBaselineModel._render_matches(
                picked, f"问题“{instruction[:40]}”", total=len(scored)
            )

        recent = messages[-3:]
        lines = [
            f"没有找到与“{instruction[:40]}”直接匹配的记录（已检索 {len(messages)} 条真实消息）。",
            "",
            "最近的消息是：",
        ]
        for item in recent:
            content = str(item.get("content") or "").replace("\n", " ")
            lines.append(f"- {item.get('sender', '?')}（{item.get('created_at', '')}）：{content[:100]}")
        lines.append("")
        lines.append("说明：结果来自真实数据库，由本地基线按关键词匹配，未调用大模型。")
        return "\n".join(lines)

    @staticmethod
    def _render_matches(messages: Sequence[dict[str, Any]], label: str, *, total: int) -> str:
        lines = [f"找到 {total} 条与{label}相关的消息：", ""]
        for item in messages:
            content = str(item.get("content") or "").replace("\n", " ")
            lines.append(f"- {item.get('sender', '?')}（{item.get('created_at', '')}）：{content[:120]}")
        lines.append("")
        lines.append("说明：结果来自真实数据库，由本地基线按关键词匹配，未调用大模型。")
        return "\n".join(lines)

    @staticmethod
    def _compose_todo(messages: Sequence[dict[str, Any]]) -> str:
        todos: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in messages:
            content = str(item.get("content") or "")
            if not content.strip():
                continue
            if not any(hint in content.lower() for hint in TODO_HINTS):
                continue
            owner_match = OWNER_PATTERN.search(content)
            owner = owner_match.group(1) if owner_match else None
            deadline_match = DEADLINE_PATTERN.search(content)
            deadline = deadline_match.group(1) if deadline_match else None
            task = content.strip()
            for prefix in ("待办：", "待办:", "TODO:", "todo:"):
                if task.startswith(prefix):
                    task = task[len(prefix) :].strip()
            if task in seen:
                continue
            seen.add(task)
            todos.append(
                {
                    "task": task[:120],
                    "owner": owner,
                    "deadline": deadline,
                    "source_message_id": item.get("message_id"),
                }
            )

        result = {
            "title": "待办提取（本地基线）",
            "summary": (
                f"从 {len(messages)} 条消息中识别出 {len(todos)} 条待办。"
                if todos
                else f"检查了 {len(messages)} 条消息，未发现明确待办。"
            ),
            "todos": todos[:10],
        }
        return json.dumps(result, ensure_ascii=False, indent=2)

    @staticmethod
    def _usage(messages: Sequence[dict[str, Any]], text: str) -> dict[str, Any]:
        prompt_chars = sum(len(str(message.get("content") or "")) for message in messages)
        return {
            "prompt_tokens": estimate_tokens("x" * prompt_chars) if prompt_chars else 0,
            "completion_tokens": estimate_tokens(text),
            "estimated": True,
        }


def build_model(config: AgentConfig) -> ChatModel:
    """按配置选择模型实现。"""
    if config.provider == "openai" and config.api_key:
        # Anthropic 兼容端点通过 AGENT_API_BASE 是否包含 /v1/messages 或显式 AGENT_PROVIDER 判断。
        if "/v1/messages" in config.api_base or "anthropic" in config.api_base:
            return AnthropicModel(config)
        return OpenAICompatibleModel(config)
    if config.provider == "anthropic" and config.api_key:
        return AnthropicModel(config)
    return LocalBaselineModel(config)
