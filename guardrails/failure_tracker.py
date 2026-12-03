from __future__ import annotations

from governance.audit import log_escalation
from orchestrator.task_queue import TaskQueueManager
from schemas.task import TaskStatus


class EscalationTriggered(Exception):
    """Raised when a task has exhausted all retry attempts."""

    def __init__(self, task_id: str, attempts: int) -> None:
        self.task_id = task_id
        self.attempts = attempts
        super().__init__(f"Task '{task_id}' escalated after {attempts} attempts")


def record_failure(
    task_id: str,
    failure_detail: str,
    queue_manager: TaskQueueManager,
    max_attempts: int = 3,
) -> None:
    """
    Records a task failure. Escalates if attempt count reaches max_attempts.
    Raises EscalationTriggered when the limit is hit.

    Low-level primitive behind `report_task_failure`. NOTE: nothing in the pipeline
    calls this or `report_task_failure` today - agents keep per-stage budgets
    (`attempts`, `test_attempts`, `review_attempts`) on the Task and audit escalations
    via `BaseAgent.escalate` -> `governance.audit.log_escalation`. Kept as a public,
    tested API for callers that want a single generic `attempts` counter.
    """
    queue = queue_manager.load()
    task = next((t for t in queue.tasks if t.task_id == task_id), None)
    if task is None:
        raise ValueError(f"Task not found: {task_id}")

    task.attempts += 1
    task.failure_log.append(failure_detail)

    if task.attempts >= max_attempts:
        task.status = TaskStatus.ESCALATED
        queue_manager.save(queue)
        raise EscalationTriggered(task_id, task.attempts)

    task.status = TaskStatus.PENDING
    queue_manager.save(queue)


def report_task_failure(
    task_id: str,
    failure_detail: str,
    queue_manager: TaskQueueManager,
    *,
    agent_id: str,
    session_id: str,
    max_attempts: int = 3,
) -> None:
    """Public API: record a failure and audit an ESCALATION event if the limit is hit.

    Re-raises EscalationTriggered so the caller (agent/orchestrator) can stop.
    """
    try:
        record_failure(task_id, failure_detail, queue_manager, max_attempts)
    except EscalationTriggered as exc:
        log_escalation(
            session_id=session_id,
            agent_id=agent_id,
            task_id=task_id,
            detail=f"Escalated after {exc.attempts} attempts: {failure_detail}",
        )
        raise
