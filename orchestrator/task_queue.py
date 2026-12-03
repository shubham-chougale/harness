from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from orchestrator.state_io import atomic_write_text, file_lock
from schemas.task import Task, TaskQueue, TaskStatus

_QUEUE_PATH = Path(__file__).parent.parent / "state" / "task_queue.json"

ACTIONABLE_STATUSES = (
    TaskStatus.PENDING,
    TaskStatus.IN_PROGRESS,
    TaskStatus.CODE_COMPLETE,
    TaskStatus.TESTS_PASSED,
    TaskStatus.REVIEW_PASSED,
)

_RESUME_STEPS: dict[TaskStatus, str] = {
    TaskStatus.PENDING: "code",
    TaskStatus.IN_PROGRESS: "code",  # interrupted mid-coding: redo coding
    TaskStatus.CODE_COMPLETE: "test",
    TaskStatus.TESTS_PASSED: "review",
    TaskStatus.REVIEW_PASSED: "human_gate",
}


def resume_step(task: Task) -> str | None:
    """Pipeline step a task re-enters on resume, by status.

    pending / in-progress -> "code"; code-complete -> "test";
    tests-passed -> "review"; review-passed -> "human_gate";
    done / approved / failed / escalated -> None (never re-entered: APPROVED counts
    as complete for dependencies and milestones; escalated and failed tasks need a
    human decision, never auto-resumed).
    """
    return _RESUME_STEPS.get(task.status)


def _attempt_field(kind: str) -> str:
    if kind not in ("test", "review"):
        raise ValueError(f"Unknown attempt kind: {kind!r}")
    return f"{kind}_attempts"


class TaskQueueManager:
    def __init__(self, queue_path: Path = _QUEUE_PATH) -> None:
        self.queue_path = queue_path

    def load(self) -> TaskQueue:
        if not self.queue_path.exists():
            raise FileNotFoundError(f"task_queue.json not found at {self.queue_path}")
        with self.queue_path.open() as f:
            queue = TaskQueue.model_validate(json.load(f))
        for task in queue.tasks:
            task._base = task.model_dump()
        return queue

    def save(self, queue: TaskQueue) -> None:
        with file_lock(self.queue_path):
            self._write(queue)

    def _write(self, queue: TaskQueue) -> None:
        text = json.dumps(queue.model_dump(mode="json"), indent=2, default=str)
        atomic_write_text(self.queue_path, text)

    def update_task(self, task: Task) -> None:
        """Persist `task` under one lock without clobbering concurrent changes.

        A task obtained from load() remembers the values it was loaded with. Only the
        fields the caller changed since then are applied onto the on-disk task, so a
        concurrent writer's changes to *other* fields survive. If both sides changed
        the same field the caller wins (last writer wins per field). A task built
        directly (never loaded) replaces the stored task wholesale. The caller's
        object is refreshed with the merged result.
        """
        with file_lock(self.queue_path):
            queue = self.load()
            now = datetime.now(UTC)
            for i, stored in enumerate(queue.tasks):
                if stored.task_id != task.task_id:
                    continue
                merged = self._merge(stored, task, now)
                queue.tasks[i] = merged
                self._refresh(task, merged)
                break
            self._write(queue)

    @staticmethod
    def _merge(stored: Task, task: Task, now: datetime) -> Task:
        base = task._base
        if base is None:
            task.updated_at = now
            return task.model_copy(deep=True)
        current = task.model_dump()
        changes = {k: getattr(task, k) for k, v in current.items() if base.get(k) != v}
        changes["updated_at"] = now
        return stored.model_copy(update=changes, deep=True)

    @staticmethod
    def _refresh(task: Task, merged: Task) -> None:
        for name in Task.model_fields:
            setattr(task, name, getattr(merged, name))
        task._base = task.model_dump()

    def increment_attempts(self, task: Task, kind: str = "test") -> int:
        """Increment and persist `test_attempts` or `review_attempts`; returns new value."""
        field = _attempt_field(kind)
        setattr(task, field, getattr(task, field) + 1)
        self.update_task(task)
        return int(getattr(task, field))

    def reset_attempts(self, task: Task, kind: str | None = None) -> None:
        """Reset one attempt budget (kind) or both (None), e.g. after a human round."""
        for k in (kind,) if kind else ("test", "review"):
            setattr(task, _attempt_field(k), 0)
        self.update_task(task)

    def _done_ids(self, queue: TaskQueue) -> set[str]:
        return {
            t.task_id
            for t in queue.tasks
            if t.status in (TaskStatus.DONE, TaskStatus.APPROVED)
        }

    def next_pending_task(self, milestone: str | None = None) -> Task | None:
        queue = self.load()
        done_ids = self._done_ids(queue)
        for task in queue.tasks:
            if milestone and task.milestone != milestone:
                continue
            if task.status != TaskStatus.PENDING:
                continue
            if all(dep in done_ids for dep in task.dependencies):
                return task
        return None

    def resume_candidates(self, milestone: str | None = None) -> list[Task]:
        """Actionable tasks (PENDING or in-flight) whose dependencies are satisfied."""
        queue = self.load()
        done_ids = self._done_ids(queue)
        return [
            t
            for t in queue.tasks
            if t.status in ACTIONABLE_STATUSES
            and (not milestone or t.milestone == milestone)
            and all(dep in done_ids for dep in t.dependencies)
        ]

    def next_actionable_task(
        self, milestone: str | None = None, resume_from: str | None = None
    ) -> Task | None:
        """Next task when resuming: resume_from first, then in-flight, then PENDING.

        Pass the session's `resume_from_task` as `resume_from` to honour it.
        Use `resume_step(task)` to learn which step to re-enter.
        """
        candidates = self.resume_candidates(milestone)
        for t in candidates:
            if resume_from and t.task_id == resume_from:
                return t
        for t in candidates:
            if t.status != TaskStatus.PENDING:
                return t
        return candidates[0] if candidates else None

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
