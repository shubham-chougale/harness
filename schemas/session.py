"""
schemas/session.py
------------------
Pydantic v2 models for pipeline session state.

WHY THIS EXISTS:
  The harness must survive process restarts. Session state tracks exactly
  which milestone is active and which task to resume from, so `make resume`
  picks up precisely where work stopped — not from the beginning.

HOW IT IS USED:
  - orchestrator/session_manager.py  → serializes/deserializes Session to state/session.json
  - orchestrator/pipeline.py         → reads session to skip completed milestones,
                                       writes resume_from_task after each task completes
  - agents/human_gate.py             → marks session PAUSED when human chooses STOP
"""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


def _utcnow() -> datetime:
    return datetime.now(UTC)


class MilestoneStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in-progress"
    AWAITING_HUMAN = "awaiting-human"
    COMPLETE = "complete"


class MilestoneState(BaseModel):
    """Per-milestone approval state. Written when the Human Gate approves a milestone."""
    status: MilestoneStatus = MilestoneStatus.PENDING
    approved_at: datetime | None = None
    approved_by: str | None = None


class SessionStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    FAILED = "failed"  # fatal/unexpected error; see Session.error_detail
    ESCALATED = "escalated"  # a task exhausted attempts; needs a human


class Session(BaseModel):
    """
    Represents one end-to-end pipeline run for a project.
    Created fresh on `make run`, reloaded as-is on `make resume`.
    """
    session_id: str
    created_at: datetime = Field(default_factory=_utcnow)
    updated_at: datetime = Field(default_factory=_utcnow)
    project_name: str
    spec_file: str = "poc/spec.md"
    project_directory: str = "poc/project/"
    current_milestone: str = "milestone_1"
    resume_from_task: str | None = None
    status: SessionStatus = SessionStatus.ACTIVE
    milestones: dict[str, MilestoneState] = Field(default_factory=dict)
    error_detail: str | None = None
