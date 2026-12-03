from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from guardrails.action_validator import validate_action
from guardrails.delete_guard import assert_file_spec_not_delete
from guardrails.scope_enforcer import ScopeViolation, enforce_write_scope
from schemas.audit import ActionType, Outcome


def parse_and_validate_model_json(
    raw: str, attempt: int | None = None
) -> tuple[bool, str, dict[str, Any]]:
    """DEPRECATED: unused; agents parse model output with agents.retry.parse_model.

    Retained only for backwards compatibility (the harness never deletes files).
    Parse JSON from model output and validate 'files' schema.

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
    *,
    rbac_action: str | None = None,
    session_id: str = "unknown",
) -> None:
    """Write files to disk after validating scope and file specs.

    Args:
        agent_id: Agent identifier for audit trail
        files: List of file specs with 'path' and 'content' keys
        task_id: Task identifier for audit trail
        boundary: Allowed directory boundary (e.g., 'poc/project/src')
        project_dir: Project root directory path
        audit_fn: Callable for audit logging (ActionType, resource, Outcome, task_id)
        rbac_action: Optional RBAC action (e.g. 'FILE_WRITE_SOURCE'); when given, each
            write is validated via guardrails.action_validator (denials are audited)
        session_id: Session id used for the denial audit event

    Raises:
        ValueError: If file spec is missing 'path' or 'content'
        ScopeViolation: If write would bypass boundary
        DeleteForbidden: If a file spec requests deletion (nothing may be deleted)
        ValidationError: If rbac_action is given and the agent is not permitted
    """
    for file_spec in files:
        _write_one(
            agent_id, file_spec, task_id, boundary, project_dir, audit_fn,
            rbac_action, session_id,
        )


_RESERVED_NAME = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])", re.IGNORECASE)


def _has_reserved_name(parts: list[str]) -> bool:
    """True if any segment is a Windows device name (with or without extension)."""
    for part in parts:
        stem = part.split(".", 1)[0].rstrip(" ")
        if _RESERVED_NAME.fullmatch(stem):
            return True
    return False


def _checked_target(agent_id: str, path: str, boundary: str, project_dir: Path) -> Path:
    """Build the single write target and prove it lies inside `boundary`.

    Absolute, drive-letter, UNC and rooted paths and any '..' segment are rejected
    outright (they would replace or escape `project_dir`); the resolved target
    (symlinks followed) is then checked against the boundary. The caller must write
    to exactly the returned path.
    """
    parts = path.replace("\\", "/").split("/")
    anchored = (
        not path
        or path.startswith(("/", "\\"))
        or bool(PureWindowsPath(path).anchor)
        or bool(PurePosixPath(path).anchor)
        or ":" in parts[0]
    )
    if _has_reserved_name(parts):
        raise ScopeViolation(
            f"Agent '{agent_id}' cannot write to '{path}' — reserved device name"
        )
    if anchored or ".." in parts:
        raise ScopeViolation(
            f"Agent '{agent_id}' cannot write to '{path}' — absolute or traversing path"
        )
    target = (project_dir / path).resolve()
    enforce_write_scope(agent_id, target, boundary)
    return target


def _write_one(
    agent_id: str,
    file_spec: dict[str, str],
    task_id: str,
    boundary: str,
    project_dir: Path,
    audit_fn: Callable[..., None],
    rbac_action: str | None,
    session_id: str,
) -> None:
    if not isinstance(file_spec, dict) or "path" not in file_spec or "content" not in file_spec:
        raise ValueError(f"Invalid file spec: missing 'path' or 'content' key in {file_spec}")

    assert_file_spec_not_delete(file_spec)
    path = file_spec["path"]
    full_path = f"poc/project/{path}"
    if rbac_action is not None:
        validate_action(
            agent_id, session_id, rbac_action, full_path, task_id=task_id, target=full_path
        )

    try:
        target = _checked_target(agent_id, path, boundary, project_dir)
    except ScopeViolation:
        audit_fn(ActionType.FILE_WRITE, path, Outcome.FAILURE, task_id=task_id)
        raise

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(file_spec["content"], encoding="utf-8")
    audit_fn(ActionType.FILE_WRITE, path, Outcome.SUCCESS, task_id=task_id)
