"""
schemas/task.py
---------------
Pydantic v2 data models for tasks and the task queue.

WHY THIS EXISTS:
  Every unit of work the harness performs is represented as a Task.
  The Planner Agent creates tasks, the Code/Test/Reviewer agents update them,
  and the Orchestrator reads them to decide what runs next.
  Having a strict schema means any malformed state is caught at the boundary,
  not mid-pipeline.

HOW IT IS USED:
  - orchestrator/task_queue.py   → loads/saves TaskQueue to state/task_queue.json
  - agents/planner_agent.py      → creates Task objects and writes them to the queue
  - agents/code_agent.py         → reads Task, updates status to CODE_COMPLETE or ESCALATED
  - agents/test_agent.py         → updates status to TESTS_PASSED; appends to failure_log
  - agents/reviewer_agent.py     → writes review_notes dict onto the Task
  - agents/human_gate.py         → reads review_notes, sets APPROVED or back to PENDING
  - guardrails/failure_tracker.py → increments attempts, sets ESCALATED at max_attempts
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field, PrivateAttr, model_validator


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _default_max_attempts() -> int:
    """Default attempt limit; override with HARNESS_MAX_ATTEMPTS."""
    try:
        return max(1, int(os.environ.get("HARNESS_MAX_ATTEMPTS", "3")))
    except ValueError:
        return 3


class TaskStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in-progress"
    CODE_COMPLETE = "code-complete"
    TESTS_PASSED = "tests-passed"
    REVIEW_PASSED = "review-passed"
    APPROVED = "approved"
    DONE = "done"
    FAILED = "failed"
    ESCALATED = "escalated"


class Task(BaseModel):
    task_id: str
    milestone: str
    title: str
    description: str
    acceptance_criteria: list[str]
    dependencies: list[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING
    assigned_agent: str = "code-agent-v1"
    attempts: int = 0
    max_attempts: int = Field(default_factory=_default_max_attempts)
    # Attempt budgets persisted across human rounds (all default 0 so old JSON loads).
    test_attempts: int = 0
    review_attempts: int = 0
    failure_log: list[str] = Field(default_factory=list)
    review_notes: dict[str, Any] | None = None
    # Raw tail of the Test Agent's pytest output, handed to the Reviewer and human gate.
    test_output: str | None = None
    human_notes: str | None = None
    pr_approved: bool = False
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    completed_at: datetime | None = None
    # Snapshot of the persisted fields when loaded; lets update_task merge only what changed.
    _base: dict[str, Any] | None = PrivateAttr(default=None)

    @model_validator(mode="before")
    @classmethod
    def _migrate_test_output(cls, data: Any) -> Any:
        """Old queues kept test output in review_notes['test_output']; move it."""
        if isinstance(data, dict) and data.get("test_output") is None:
            notes = data.get("review_notes")
            if isinstance(notes, dict) and "test_output" in notes:
                notes = dict(notes)
                data = {**data, "test_output": notes.pop("test_output"), "review_notes": notes}
        return data


class TaskQueue(BaseModel):
    """
    The full in-memory representation of state/task_queue.json.
    TaskQueueManager serializes/deserializes this to disk after every mutation.
    """
    session_id: str
    generated_at: datetime = Field(default_factory=_utcnow)
    tasks: list[Task] = Field(default_factory=list)
