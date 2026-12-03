from __future__ import annotations

from abc import ABC, abstractmethod
from typing import ClassVar

from agents.errors import ErrorCategory, HarnessError
from governance.audit import log_escalation, log_event, sha256_hex
from governance.identity import get_agent_identity
from governance.rbac import check_action
from orchestrator.task_queue import TaskQueueManager
from schemas.agent import AgentIdentity
from schemas.audit import ActionType, Outcome
from schemas.task import Task, TaskStatus
from tools.anthropic_client import last_usage, reset_usage
from tools.config import harness_model


class BaseAgent(ABC):
    # Task statuses this agent may start from (gap 1.7). Empty = no task (planner).
    allowed_statuses: ClassVar[frozenset[TaskStatus]] = frozenset()

    def __init__(self, agent_id: str, session_id: str) -> None:
        self.agent_id = agent_id
        self.session_id = session_id
        self.identity: AgentIdentity = get_agent_identity(agent_id)
        self._task_id: str | None = None  # set by load_task; tags LLM-call audit events

    def check_permission(
        self, action: str, target: str | None = None, task_id: str | None = None
    ) -> None:
        """RBAC check; a denial is audited with this agent's session and task context."""
        check_action(
            self.agent_id, action, target, session_id=self.session_id, task_id=task_id
        )

    def escalate(self, task_id: str, detail: str) -> None:
        """Audit that this agent escalated a task to a human (ActionType.ESCALATION)."""
        log_escalation(
            session_id=self.session_id,
            agent_id=self.agent_id,
            task_id=task_id,
            detail=detail[:500],
        )

    @staticmethod
    def begin_llm_call() -> None:
        """Call just before call_model so stale token counts are never reused."""
        reset_usage()

    def audit_llm_call(
        self,
        system_prompt: str,
        message: str,
        response: str,
        *,
        task_id: str | None = None,
    ) -> None:
        """Audit one LLM call: model, token counts (if the CLI reported them), sha256 hashes."""
        usage = last_usage()
        log_event(
            session_id=self.session_id,
            agent_id=self.agent_id,
            action_type=ActionType.LLM_CALL,
            resource="claude-cli",
            outcome=Outcome.SUCCESS,
            task_id=task_id,
            triggered_by=f"{self.__class__.__module__}.{self.__class__.__name__}",
            model=(usage.model if usage else None) or harness_model(),
            input_tokens=usage.input_tokens if usage else None,
            output_tokens=usage.output_tokens if usage else None,
            prompt_sha256=sha256_hex(system_prompt + "\n\n" + message),
            response_sha256=sha256_hex(response),
        )

    def load_task(self, queue_manager: TaskQueueManager, task_id: str) -> Task:
        """Load a task and enforce the incoming-status precondition."""
        self._task_id = task_id
        queue = queue_manager.load()
        task = next((t for t in queue.tasks if t.task_id == task_id), None)
        if task is None:
            raise HarnessError(ErrorCategory.NOT_FOUND, False, f"Task not found: {task_id}")
        if self.allowed_statuses and task.status not in self.allowed_statuses:
            allowed = sorted(s.value for s in self.allowed_statuses)
            raise HarnessError(
                ErrorCategory.PRECONDITION,
                False,
                f"{self.agent_id} cannot run on task {task_id} in status "
                f"'{task.status.value}'; expected one of {allowed}",
            )
        return task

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
