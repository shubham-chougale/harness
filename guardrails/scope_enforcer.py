from __future__ import annotations

from pathlib import Path

_PROJECT_ROOT = Path(__file__).parent.parent


class ScopeViolation(Exception):
    pass


def _has_traversal(path: str | Path) -> bool:
    return ".." in Path(path).parts or ".." in str(path).replace("\\", "/").split("/")


def _resolve(path: str | Path) -> Path:
    # resolve() follows symlinks, so a link pointing outside the boundary is caught.
    return (_PROJECT_ROOT / path).resolve()


def _is_within(target: Path, boundary: Path) -> bool:
    return target == boundary or target.is_relative_to(boundary)


def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None:
    """Raises ScopeViolation if target_path is outside allowed_dir."""
    if _has_traversal(target_path) or not _is_within(
        _resolve(target_path), _resolve(allowed_dir)
    ):
        raise ScopeViolation(
            f"Agent '{agent_id}' cannot write to '{target_path}' — "
            f"outside allowed scope '{allowed_dir}'"
        )


def enforce_read_scope(agent_id: str, target_path: str | Path, allowed_dirs: list[str]) -> None:
    """Raises ScopeViolation if target_path is outside all allowed_dirs."""
    if not _has_traversal(target_path):
        resolved_target = _resolve(target_path)
        if any(_is_within(resolved_target, _resolve(d)) for d in allowed_dirs):
            return
    raise ScopeViolation(
        f"Agent '{agent_id}' cannot read '{target_path}' — outside all allowed scopes"
    )
