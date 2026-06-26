from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from schemas.task import Task, TaskQueue, TaskStatus

_QUEUE_PATH = Path(__file__).parent.parent / "state" / "task_queue.json"


class TaskQueueManager:
    def __init__(self, queue_path: Path = _QUEUE_PATH) -> None:
        self.queue_path = queue_path

    def load(self) -> TaskQueue:
        if not self.queue_path.exists():
            raise FileNotFoundError(f"task_queue.json not found at {self.queue_path}")
        with self.queue_path.open() as f:
            return TaskQueue.model_validate(json.load(f))

    def save(self, queue: TaskQueue) -> None:
        self.queue_path.parent.mkdir(parents=True, exist_ok=True)
        with self.queue_path.open("w") as f:
            json.dump(queue.model_dump(mode="json"), f, indent=2, default=str)

    def update_task(self, task: Task) -> None:
        queue = self.load()
        task.updated_at = datetime.now(UTC
        )
        for i, t in enumerate(queue.tasks):
            if t.task_id == task.task_id:
                queue.tasks[i] = task
                break
        self.save(queue)

    def next_pending_task(self, milestone: str | None = None) -> Task | None:
        queue = self.load()
        done_ids = {
            t.task_id
            for t in queue.tasks
            if t.status in (TaskStatus.DONE, TaskStatus.APPROVED)
        }
        for task in queue.tasks:
            if milestone and task.milestone != milestone:
                continue
            if task.status != TaskStatus.PENDING:
                continue
            if all(dep in done_ids for dep in task.dependencies):
                return task
        return None

    def milestone_tasks(self, milestone: str) -> list[Task]:
        queue = self.load()
        return [t for t in queue.tasks if t.milestone == milestone]

    def is_milestone_complete(self, milestone: str) -> bool:
        tasks = self.milestone_tasks(milestone)
        return bool(tasks) and all(
            t.status in (TaskStatus.DONE, TaskStatus.APPROVED) for t in tasks
        )

    def all_milestones(self) -> list[str]:
        queue = self.load()
        seen: list[str] = []
        for t in queue.tasks:
            if t.milestone not in seen:
                seen.append(t.milestone)
        return seen
