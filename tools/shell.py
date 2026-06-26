from __future__ import annotations

import subprocess

from governance.audit import log_event
from governance.rbac import is_shell_permitted
from schemas.audit import ActionType, Outcome


class ShellCommandBlocked(Exception):
    pass


def run_command(
    agent_id: str,
    session_id: str,
    command: str,
    *,
    cwd: str | None = None,
    task_id: str | None = None,
    timeout: int = 120,
) -> tuple[int, str, str]:
    """
    Runs a whitelisted shell command. Returns (returncode, stdout, stderr).
    Raises ShellCommandBlocked if the command is not on the agent's whitelist.
    """
    if not is_shell_permitted(agent_id, command):
        log_event(
            session_id=session_id,
            agent_id=agent_id,
            action_type=ActionType.SHELL_EXEC,
            resource=command,
            outcome=Outcome.DENIED,
            task_id=task_id,
            detail="Command not in shell whitelist",
            triggered_by="tools.shell.run_command",
        )
        raise ShellCommandBlocked(
            f"Agent '{agent_id}' is not permitted to run: {command}"
        )

    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.SHELL_EXEC,
        resource=command,
        outcome=Outcome.PENDING,
        task_id=task_id,
        triggered_by="tools.shell.run_command",
    )

    result = subprocess.run(
        command,
        shell=True,
        capture_output=True,
        text=True,
        cwd=cwd,
        timeout=timeout,
    )

    outcome = Outcome.SUCCESS if result.returncode == 0 else Outcome.FAILURE
    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.SHELL_EXEC,
        resource=command,
        outcome=outcome,
        task_id=task_id,
        detail=f"exit={result.returncode}",
        triggered_by="tools.shell.run_command",
    )

    return result.returncode, result.stdout, result.stderr
