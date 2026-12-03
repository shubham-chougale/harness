from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum

from pydantic import BaseModel, Field


class ActionType(StrEnum):
    FILE_READ = "FILE_READ"
    FILE_WRITE = "FILE_WRITE"
    SHELL_EXEC = "SHELL_EXEC"
    RBAC_DENIED = "RBAC_DENIED"
    HUMAN_DECISION = "HUMAN_DECISION"
    ESCALATION = "ESCALATION"
    PIPELINE_START = "PIPELINE_START"
    PIPELINE_RESUME = "PIPELINE_RESUME"
    MILESTONE_COMPLETE = "MILESTONE_COMPLETE"
    LLM_CALL = "LLM_CALL"


class Outcome(StrEnum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"
    DENIED = "DENIED"
    PENDING = "PENDING"


class AuditEvent(BaseModel):
    event_id: str
    timestamp: datetime = Field(default_factory=lambda: datetime.now(UTC))
    session_id: str
    agent_id: str
    action_type: ActionType
    resource: str
    task_id: str | None = None
    milestone: str | None = None
    outcome: Outcome
    detail: str = ""
    triggered_by: str = ""
    # Optional LLM telemetry
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    prompt_sha256: str | None = None
    response_sha256: str | None = None
    # Tamper-evidence hash chain (None only for legacy events written before chaining)
    prev_hash: str | None = None
    hash: str | None = None


class AuditLog(BaseModel):
    log_version: str = "1.0.0"
    events: list[AuditEvent] = Field(default_factory=list)
