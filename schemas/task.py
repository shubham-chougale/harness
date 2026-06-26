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

from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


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
    max_attempts: int = 3
    failure_log: list[str] = Field(default_factory=list)
    review_notes: dict[str, Any] | None = None
    human_notes: str | None = None
    pr_approved: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)
    completed_at: datetime | None = None


class TaskQueue(BaseModel):
    """
    The full in-memory representation of state/task_queue.json.
    TaskQueueManager serializes/deserializes this to disk after every mutation.
    """
    session_id: str
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    tasks: list[Task] = Field(default_factory=list)
