from __future__ import annotations

from pathlib import Path

_PROJECT_ROOT = Path(__file__).parent.parent


class ScopeViolation(Exception):
    pass


def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None:
    """Raises ScopeViolation if target_path is outside allowed_dir."""
    resolved_target = (_PROJECT_ROOT / target_path).resolve()
    resolved_boundary = (_PROJECT_ROOT / allowed_dir).resolve()

    if not str(resolved_target).startswith(str(resolved_boundary)):
        raise ScopeViolation(
            f"Agent '{agent_id}' cannot write to '{target_path}' — "
            f"outside allowed scope '{allowed_dir}'"
        )


def enforce_read_scope(agent_id: str, target_path: str | Path, allowed_dirs: list[str]) -> None:
    """Raises ScopeViolation if target_path is outside all allowed_dirs."""
    resolved_target = (_PROJECT_ROOT / target_path).resolve()
    for allowed_dir in allowed_dirs:
        resolved_boundary = (_PROJECT_ROOT / allowed_dir).resolve()
        if str(resolved_target).startswith(str(resolved_boundary)):
            return
    raise ScopeViolation(
        f"Agent '{agent_id}' cannot read '{target_path}' — outside all allowed scopes"
    )
