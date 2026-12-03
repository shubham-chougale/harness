from __future__ import annotations

from governance.audit import log_event
from governance.rbac import RBACViolation, check_permission
from schemas.audit import ActionType, Outcome


class ValidationError(Exception):
    pass


def validate_action(
    agent_id: str,
    session_id: str,
    action: str,
    resource: str,
    *,
    task_id: str | None = None,
    target: str | None = None,
) -> None:
    """
    Validates that an agent is permitted to perform an action before execution.
    Logs the denial to audit log on failure (exactly one RBAC_DENIED event).
    Raises ValidationError wrapping the RBACViolation on denial.
    """
    try:
        check_permission(agent_id, action, target, audit=False)
    except RBACViolation as exc:
        log_event(
            session_id=session_id,
            agent_id=agent_id,
            action_type=ActionType.RBAC_DENIED,
            resource=resource,
            outcome=Outcome.DENIED,
            task_id=task_id,
            detail=str(exc),
            triggered_by="guardrails.action_validator.validate_action",
        )
        raise ValidationError(str(exc)) from exc
