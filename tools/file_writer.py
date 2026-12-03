from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from guardrails.scope_enforcer import ScopeViolation, enforce_write_scope
from schemas.audit import ActionType, Outcome


def parse_and_validate_model_json(
    raw: str, attempt: int | None = None
) -> tuple[bool, str, dict[str, Any]]:
    """Parse JSON from model output and validate 'files' schema.

    Args:
        raw: Raw JSON string from model
        attempt: Optional attempt number for error messages

    Returns:
        (ok, failure_msg, parsed): Tuple with success flag, error message, and parsed dict
    """
    prefix = f"Attempt {attempt}: " if attempt is not None else ""

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        return False, f"{prefix}JSON parse error — {exc}", {}

    if "files" not in parsed or not isinstance(parsed["files"], list):
        return False, f"{prefix}invalid JSON schema — missing or non-list 'files' key", {}

    return True, "", parsed


def write_files_with_scope(
    agent_id: str,
    files: list[dict[str, str]],
    task_id: str,
    boundary: str,
    project_dir: Path,
    audit_fn: Callable[..., None],
) -> None:
    """Write files to disk after validating scope and file specs.

    Args:
        agent_id: Agent identifier for audit trail
        files: List of file specs with 'path' and 'content' keys
        task_id: Task identifier for audit trail
        boundary: Allowed directory boundary (e.g., 'poc/project/src')
        project_dir: Project root directory path
        audit_fn: Callable for audit logging (ActionType, resource, Outcome, task_id)

    Raises:
        ValueError: If file spec is missing 'path' or 'content'
        ScopeViolation: If write would bypass boundary
    """
    for file_spec in files:
        if not isinstance(file_spec, dict) or "path" not in file_spec or "content" not in file_spec:
            raise ValueError(f"Invalid file spec: missing 'path' or 'content' key in {file_spec}")

        path = file_spec["path"]
        full_path = f"poc/project/{path}"

        try:
            enforce_write_scope(agent_id, full_path, boundary)
        except ScopeViolation:
            audit_fn(
                ActionType.FILE_WRITE,
                path,
                Outcome.FAILURE,
                task_id=task_id,
            )
            raise

        target = project_dir / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_spec["content"], encoding="utf-8")
        audit_fn(
            ActionType.FILE_WRITE,
            path,
            Outcome.SUCCESS,
            task_id=task_id,
        )
