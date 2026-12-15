"""M5/M6 Agent 模块的组装入口。

历史说明：团队的目录约定把 Agent 放在 server/services/agent_service.py，
但 M5/M6 需要提示词、上下文、工具、模型适配器、日志等多个内聚模块，
因此实现拆分到 server/agent/ 包，本文件仅做装配。
"""

from server.agent.service import AgentService

__all__ = ["AgentService"]
