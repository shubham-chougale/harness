from __future__ import annotations

import subprocess

from governance.audit import log_event
from governance.rbac import is_shell_permitted, parse_shell_command
from schemas.audit import ActionType, Outcome


class ShellCommandBlocked(Exception):
    pass


def _audit(
    session_id: str,
    agent_id: str,
    command: str,
    outcome: Outcome,
    task_id: str | None,
    detail: str = "",
) -> None:
    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.SHELL_EXEC,
        resource=command,
        outcome=outcome,
        task_id=task_id,
        detail=detail,
        triggered_by="tools.shell.run_command",
    )


def _execute(argv: list[str], cwd: str | None, timeout: int) -> subprocess.CompletedProcess[str]:
    # Run as an argv list, never through a shell: metacharacters were already rejected.
    try:
        return subprocess.run(
            argv, shell=False, capture_output=True, text=True, cwd=cwd, timeout=timeout
        )
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(argv, 127, "", str(exc))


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
    Runs a whitelisted command (argv exec, no shell). Returns (returncode, stdout, stderr).
    Raises ShellCommandBlocked if the command is not on the agent's whitelist.
    """
    if not is_shell_permitted(agent_id, command):
        _audit(
            session_id, agent_id, command, Outcome.DENIED, task_id,
            "Command not in shell whitelist",
        )
        raise ShellCommandBlocked(f"Agent '{agent_id}' is not permitted to run: {command}")

    _audit(session_id, agent_id, command, Outcome.PENDING, task_id)
    result = _execute(parse_shell_command(command) or [], cwd, timeout)
    outcome = Outcome.SUCCESS if result.returncode == 0 else Outcome.FAILURE
    _audit(session_id, agent_id, command, outcome, task_id, f"exit={result.returncode}")
    return result.returncode, result.stdout, result.stderr
