from __future__ import annotations

from governance.identity import get_agent_identity


class RBACViolation(Exception):
    pass


def check_permission(agent_id: str, action: str) -> None:
    """Raises RBACViolation if the agent is not permitted to perform action."""
    identity = get_agent_identity(agent_id)

    if "ALL" in identity.permitted_actions:
        return

    if action in identity.forbidden_actions:
        raise RBACViolation(
            f"Agent '{agent_id}' is forbidden from action '{action}'"
        )

    if action not in identity.permitted_actions:
        raise RBACViolation(
            f"Agent '{agent_id}' has no permission for action '{action}'"
        )


def is_shell_permitted(agent_id: str, command: str) -> bool:
    """Returns True if the given shell command prefix is in the agent's whitelist."""
    identity = get_agent_identity(agent_id)
    if "ALL" in identity.shell_whitelist:
        return True
    return any(command.startswith(allowed) for allowed in identity.shell_whitelist)
