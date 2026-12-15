"""Agent 服务对外入口（M5/M6）。

实现主体在 server.agent 包，这里保留团队约定的 `server.services.agent_service`
路径，便于 server/main.py 直接导入，也方便后续替换实现而不改调用方。
"""

from server.agent.service import AgentService

__all__ = ["AgentService"]
