from __future__ import annotations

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
