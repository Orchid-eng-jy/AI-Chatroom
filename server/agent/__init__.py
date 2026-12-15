"""AI Agent 模块（M5 核心 + M6 真实工具调用）。

分层：
    config      运行参数（模型、超时、轮次、上下文预算）
    errors      统一错误码
    prompts     系统提示词与任务模板（M5-03）
    context     聊天上下文抽取、注入防护与截断（M5-03）
    models      模型客户端：OpenAI 兼容远端 / 本地确定性基线（M5-01）
    tools       工具注册表、参数校验、授权与真实执行（M6-01~M6-03）
    logstore    任务与工具调用日志（M6-04）
    service     Agent 执行编排与降级（M5-05、M5-07）

对外入口见 server/services/agent_service.py。
"""

from server.agent.config import AgentConfig
from server.agent.errors import AgentError

__all__ = ["AgentConfig", "AgentError"]
