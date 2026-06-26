from __future__ import annotations

from pathlib import Path

from governance.audit import log_event
from schemas.audit import ActionType, Outcome

_PROJECT_ROOT = Path(__file__).parent.parent


def _resolve(path: str | Path) -> Path:
    return (_PROJECT_ROOT / path).resolve()


def read_file(
    agent_id: str,
    session_id: str,
    path: str | Path,
    *,
    task_id: str | None = None,
) -> str:
    resolved = _resolve(path)
    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.FILE_READ,
        resource=str(path),
        outcome=Outcome.PENDING,
        task_id=task_id,
        triggered_by="tools.filesystem.read_file",
    )
    content = resolved.read_text(encoding="utf-8")
    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.FILE_READ,
        resource=str(path),
        outcome=Outcome.SUCCESS,
        task_id=task_id,
        triggered_by="tools.filesystem.read_file",
    )
    return content


def write_file(
    agent_id: str,
    session_id: str,
    path: str | Path,
    content: str,
    *,
    task_id: str | None = None,
    allowed_dir: str = "poc/project/",
) -> None:
    resolved = _resolve(path)
    boundary = _resolve(allowed_dir)

    # Scope enforcement: agents can only write inside their allowed directory
    if not str(resolved).startswith(str(boundary)):
        log_event(
            session_id=session_id,
            agent_id=agent_id,
            action_type=ActionType.FILE_WRITE,
            resource=str(path),
            outcome=Outcome.DENIED,
            task_id=task_id,
            detail=f"Write outside allowed_dir '{allowed_dir}' blocked",
            triggered_by="tools.filesystem.write_file",
        )
        raise PermissionError(
            f"Agent '{agent_id}' attempted to write outside '{allowed_dir}': {path}"
        )

    resolved.parent.mkdir(parents=True, exist_ok=True)
    resolved.write_text(content, encoding="utf-8")
    log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.FILE_WRITE,
        resource=str(path),
        outcome=Outcome.SUCCESS,
        task_id=task_id,
        triggered_by="tools.filesystem.write_file",
    )


def list_files(directory: str | Path) -> list[Path]:
    resolved = _resolve(directory)
    if not resolved.exists():
        return []
    return sorted(resolved.rglob("*"))
