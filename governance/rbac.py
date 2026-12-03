from __future__ import annotations

import os
import shlex
from pathlib import Path

from governance.audit import log_event
from governance.identity import get_agent_identity
from guardrails.delete_guard import is_delete_action, is_delete_command
from schemas.audit import ActionType, Outcome

_PROJECT_ROOT = Path(__file__).parent.parent
_PROJECT_DIR = _PROJECT_ROOT / "poc" / "project"
_SHELL_METACHARS = (";", "&", "|", "`", "$", ">", "<", "\n", "\r")


class RBACViolation(Exception):
    pass


def _touches_project_dir(target: str) -> bool:
    resolved = (_PROJECT_ROOT / target).resolve()
    return resolved == _PROJECT_DIR.resolve() or resolved.is_relative_to(_PROJECT_DIR.resolve())


def _denial_reason(agent_id: str, action: str, target: str | None) -> str | None:
    """Return why the action is denied, or None if allowed."""
    identity = get_agent_identity(agent_id)
    if is_delete_action(action):
        return f"Delete action '{action}' is never permitted"
    if "ALL" not in identity.permitted_actions:
        if action in identity.forbidden_actions:
            return f"Agent '{agent_id}' is forbidden from action '{action}'"
        if action not in identity.permitted_actions:
            return f"Agent '{agent_id}' has no permission for action '{action}'"
    if target is not None and not identity.project_directory_access:
        if _touches_project_dir(target):
            return f"Agent '{agent_id}' has no project directory access: '{target}'"
    return None


def check_permission(
    agent_id: str,
    action: str,
    target: str | None = None,
    *,
    session_id: str = "unknown",
    task_id: str | None = None,
    audit: bool = True,
) -> None:
    """Raises RBACViolation if the agent may not perform action (optionally on target).

    Every denial writes an RBAC_DENIED audit event unless audit=False (for callers,
    like guardrails.action_validator, that audit the denial themselves).
    Delete-type actions are denied for every agent, including human-gate.
    """
    reason = _denial_reason(agent_id, action, target)
    if reason is None:
        return
    if audit:
        log_event(
            session_id=session_id,
            agent_id=agent_id,
            action_type=ActionType.RBAC_DENIED,
            resource=target or action,
            outcome=Outcome.DENIED,
            task_id=task_id,
            detail=f"{action}: {reason}",
            triggered_by="governance.rbac.check_permission",
        )
    raise RBACViolation(reason)


def check_action(
    agent_id: str,
    action_type: str,
    target: str | None = None,
    *,
    session_id: str = "unknown",
    task_id: str | None = None,
) -> None:
    """Per-action check agents call before each action. Audits denials; raises RBACViolation."""
    check_permission(agent_id, action_type, target, session_id=session_id, task_id=task_id)


def parse_shell_command(command: str) -> list[str] | None:
    """Tokenise a command into an argv list, or None if it is unsafe or unparseable.

    Shell metacharacters are rejected outright: commands are run without a shell,
    so chaining, redirection and substitution are never legitimate.
    """
    if any(ch in command for ch in _SHELL_METACHARS):
        return None
    try:
        tokens = shlex.split(command, posix=os.name != "nt")
    except ValueError:
        return None
    if os.name == "nt":
        tokens = [t[1:-1] if len(t) > 1 and t[0] == t[-1] and t[0] in "\"'" else t for t in tokens]
    return tokens or None


def is_shell_permitted(agent_id: str, command: str) -> bool:
    """True if the command's tokens start with a whitelisted argv prefix (exact token match)."""
    identity = get_agent_identity(agent_id)
    tokens = parse_shell_command(command)
    if tokens is None or is_delete_command(tokens):
        return False
    if "ALL" in identity.shell_whitelist:
        return True
    for allowed in identity.shell_whitelist:
        prefix = shlex.split(allowed)
        if prefix and tokens[: len(prefix)] == prefix:
            return True
    return False
