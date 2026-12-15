"""Agent 错误类型与错误码。

错误码与 docs/protocol.md 第 7 节的 system.error 约定保持一致，
客户端据此显示“任务失败 · 普通聊天可继续”等提示。
"""
from __future__ import annotations


class AgentError(Exception):
    """Agent 模块的基类异常。"""

    code = "AGENT_FAILED"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        if code is not None:
            self.code = code

    def as_payload(self, **extra: object) -> dict[str, object]:
        payload: dict[str, object] = {"code": self.code, "message": self.message}
        payload.update(extra)
        return payload


class AgentRequestError(AgentError):
    """请求报文不合法（类型、长度、目标、命令）。"""

    code = "INVALID_MESSAGE"


class AgentPermissionError(AgentError):
    """请求者无权访问目标会话。"""

    code = "PERMISSION_DENIED"


class AgentBusyError(AgentError):
    """同一请求者在同一会话已有未完成的 Agent 任务。"""

    code = "AGENT_BUSY"


class AgentUnavailableError(AgentError):
    """模型服务不可用（未配置、熔断中、远端返回致命错误）。"""

    code = "AGENT_UNAVAILABLE"


class AgentTimeoutError(AgentError):
    """任务整体超时。"""

    code = "AGENT_TIMEOUT"


class AgentExecutionError(AgentError):
    """模型返回内容无法继续处理（轮次耗尽、输出为空等）。"""

    code = "AGENT_FAILED"


class ModelError(AgentError):
    """模型调用失败；retryable 决定是否重试。"""

    code = "AGENT_UNAVAILABLE"

    def __init__(
        self,
        message: str,
        *,
        retryable: bool = False,
        status: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message, code=code)
        self.retryable = retryable
        self.status = status


class ToolError(AgentError):
    """工具参数或内部执行错误，会作为工具结果回传给模型。"""

    code = "TOOL_ERROR"


class ToolScopeDenied(ToolError):
    """工具请求越过了服务端授权的会话范围。"""

    code = "TOOL_SCOPE_DENIED"


class ToolArgumentError(ToolError):
    """工具参数不符合声明（类型、长度、必填）。"""

    code = "TOOL_ARGUMENTS_INVALID"
