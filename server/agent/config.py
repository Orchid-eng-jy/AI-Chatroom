"""Agent 运行参数。

所有参数均可通过环境变量覆盖，默认值面向“离线可复现”的课程演示：
不配置 API Key 时使用本地确定性基线模型，保证工具链路、日志与权限控制
仍可在无网络环境下完整验收（M5-07 降级、M6-05 正确性验证）。
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return default if value is None or not value.strip() else value.strip()


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError:
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class AgentConfig:
    """Agent 全局配置。

    provider: local（本地基线）或 openai（OpenAI 兼容 /chat/completions）。
    """

    provider: str = "local"
    api_base: str = "https://api.openai.com/v1"
    api_key: str = ""
    model: str = "gpt-4o-mini"
    temperature: float = 0.2
    max_tokens: int = 4096
    request_timeout: float = 45.0
    task_timeout: float = 120.0
    max_rounds: int = 6
    max_tool_calls: int = 12
    history_limit: int = 40
    history_message_chars: int = 400
    context_char_budget: int = 6000
    failure_threshold: int = 3
    cooldown_seconds: float = 60.0
    retry_times: int = 2

    @property
    def uses_remote_model(self) -> bool:
        return self.provider == "openai" and bool(self.api_key)

    @property
    def tool_calling_enabled(self) -> bool:
        """M5-01：本地基线与远端模型都走 function calling 链路。"""
        return True

    def describe(self) -> dict[str, object]:
        """脱敏后的配置快照，用于日志与文档（不含 api_key）。"""
        return {
            "provider": self.provider,
            "model": self.model,
            "api_base": "" if self.provider == "local" else self.api_base,
            "api_key_configured": bool(self.api_key),
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
            "request_timeout": self.request_timeout,
            "task_timeout": self.task_timeout,
            "max_rounds": self.max_rounds,
            "max_tool_calls": self.max_tool_calls,
            "history_limit": self.history_limit,
            "context_char_budget": self.context_char_budget,
        }

    @classmethod
    def from_env(cls) -> "AgentConfig":
        provider = _env_str("AGENT_PROVIDER", "").lower()
        api_key = _env_str("AGENT_API_KEY", "")
        if not provider:
            provider = "openai" if api_key else "local"
        if provider not in {"local", "openai"}:
            provider = "local"

        return cls(
            provider=provider,
            api_base=_env_str("AGENT_API_BASE", "https://api.openai.com/v1").rstrip("/"),
            api_key=api_key,
            model=_env_str("AGENT_MODEL", "gpt-4o-mini"),
            temperature=_env_float("AGENT_TEMPERATURE", 0.2),
            max_tokens=_env_int("AGENT_MAX_TOKENS", 4096),
            request_timeout=_env_float("AGENT_REQUEST_TIMEOUT", 45.0),
            task_timeout=_env_float("AGENT_TASK_TIMEOUT", 120.0),
            max_rounds=max(1, _env_int("AGENT_MAX_ROUNDS", 6)),
            max_tool_calls=max(1, _env_int("AGENT_MAX_TOOL_CALLS", 12)),
            history_limit=max(1, _env_int("AGENT_HISTORY_LIMIT", 40)),
            context_char_budget=max(500, _env_int("AGENT_CONTEXT_CHARS", 6000)),
            failure_threshold=max(1, _env_int("AGENT_FAILURE_THRESHOLD", 3)),
            cooldown_seconds=_env_float("AGENT_COOLDOWN_SECONDS", 60.0),
        )

    def with_overrides(self, **changes: object) -> "AgentConfig":
        return replace(self, **changes)
