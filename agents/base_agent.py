from __future__ import annotations

from abc import ABC, abstractmethod

from governance.audit import log_event
from governance.identity import get_agent_identity
from governance.rbac import check_permission
from schemas.agent import AgentIdentity
from schemas.audit import ActionType, Outcome


class BaseAgent(ABC):
    def __init__(self, agent_id: str, session_id: str) -> None:
        self.agent_id = agent_id
        self.session_id = session_id
        self.identity: AgentIdentity = get_agent_identity(agent_id)

    def check_permission(self, action: str) -> None:
        check_permission(self.agent_id, action)

    def audit(
        self,
        action_type: ActionType,
        resource: str,
        outcome: Outcome,
        *,
        task_id: str | None = None,
        milestone: str | None = None,
        detail: str = "",
        triggered_by: str = "",
    ) -> None:
        log_event(
            session_id=self.session_id,
            agent_id=self.agent_id,
            action_type=action_type,
            resource=resource,
            outcome=outcome,
            task_id=task_id,
            milestone=milestone,
            detail=detail,
            triggered_by=triggered_by or f"{self.__class__.__module__}.{self.__class__.__name__}",
        )

    @abstractmethod
    def run(self, task_id: str) -> None:
        """Execute the agent's primary responsibility for a given task."""
