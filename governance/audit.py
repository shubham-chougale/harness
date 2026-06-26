from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from schemas.audit import ActionType, AuditEvent, AuditLog, Outcome

_AUDIT_LOG_PATH = Path(__file__).parent.parent / "state" / "audit_log.json"


def _load_log() -> AuditLog:
    if not _AUDIT_LOG_PATH.exists():
        return AuditLog()
    with _AUDIT_LOG_PATH.open() as f:
        return AuditLog.model_validate(json.load(f))


def _save_log(log: AuditLog) -> None:
    _AUDIT_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _AUDIT_LOG_PATH.open("w") as f:
        json.dump(log.model_dump(mode="json"), f, indent=2, default=str)


def log_event(
    *,
    session_id: str,
    agent_id: str,
    action_type: ActionType,
    resource: str,
    outcome: Outcome,
    task_id: str | None = None,
    milestone: str | None = None,
    detail: str = "",
    triggered_by: str = "",
) -> AuditEvent:
    now = datetime.now(UTC)
    date_str = now.strftime("%Y%m%d")
    log = _load_log()
    seq = len(log.events) + 1
    event = AuditEvent(
        event_id=f"evt_{date_str}_{seq:06d}_{uuid.uuid4().hex[:6]}",
        timestamp=now,
        session_id=session_id,
        agent_id=agent_id,
        action_type=action_type,
        resource=resource,
        task_id=task_id,
        milestone=milestone,
        outcome=outcome,
        detail=detail,
        triggered_by=triggered_by,
    )
    log.events.append(event)
    _save_log(log)
    return event


def print_log() -> None:
    log = _load_log()
    for event in log.events:
        ts = event.timestamp
        aid = event.agent_id
        at = event.action_type.value
        print(f"[{ts}] {aid} | {at} | {event.resource} | {event.outcome.value}")
