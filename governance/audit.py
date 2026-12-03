from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from schemas.audit import ActionType, AuditEvent, AuditLog, Outcome

_DEFAULT_AUDIT_LOG_PATH = Path(__file__).parent.parent / "state" / "audit_log.json"
_AUDIT_LOG_PATH = _DEFAULT_AUDIT_LOG_PATH
GENESIS_HASH = "0" * 64
_LOCK_TIMEOUT_S = 30.0


def _log_path() -> Path:
    # A patched _AUDIT_LOG_PATH wins, then HARNESS_AUDIT_LOG, then the default.
    if _AUDIT_LOG_PATH != _DEFAULT_AUDIT_LOG_PATH:
        return _AUDIT_LOG_PATH
    override = os.environ.get("HARNESS_AUDIT_LOG")
    return Path(override) if override else _AUDIT_LOG_PATH


def sha256_hex(text: str) -> str:
    """Hex SHA-256 of text; use for prompt_sha256 / response_sha256."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def compute_event_hash(event: AuditEvent) -> str:
    """SHA-256 over the canonical JSON of the event, excluding its own hash field."""
    payload = event.model_dump(mode="json", exclude={"hash"})
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _try_lock(handle: Any) -> bool:
    try:
        if sys.platform == "win32":
            import msvcrt

            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    return True


def _unlock(handle: Any) -> None:
    if sys.platform == "win32":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextmanager
def _file_lock(path: Path) -> Iterator[None]:
    """Exclusive inter-process lock on '<path>.lock' using OS advisory locks (stdlib only)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(path.name + ".lock")
    with lock_path.open("a+") as handle:
        deadline = time.monotonic() + _LOCK_TIMEOUT_S
        while not _try_lock(handle):
            if time.monotonic() > deadline:
                raise TimeoutError(f"Could not lock audit log: {lock_path}")
            time.sleep(0.02)
        try:
            yield
        finally:
            _unlock(handle)


def _load_log() -> AuditLog:
    path = _log_path()
    if not path.exists():
        return AuditLog()
    with path.open(encoding="utf-8") as f:
        return AuditLog.model_validate(json.load(f))


def _atomic_write(path: Path, text: str) -> None:
    """Atomic write: temp file in the same directory, fsync, then os.replace."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)  # only our own temp file, never the log
        raise


def _head_path(path: Path) -> Path:
    return path.with_name(path.name + ".head")


def _save_log(log: AuditLog) -> None:
    path = _log_path()
    _atomic_write(path, json.dumps(log.model_dump(mode="json"), indent=2, default=str))


def _write_head(head: str) -> None:
    """Record the newest chain hash in the '<log>.head' sidecar (atomic)."""
    _atomic_write(_head_path(_log_path()), head + "\n")


def _read_head() -> str | None:
    try:
        return _head_path(_log_path()).read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None


def _last_hash(log: AuditLog) -> str:
    for event in reversed(log.events):
        if event.hash is not None:
            return event.hash
    return GENESIS_HASH


def log_event(
    *,
    session_id: str,
    agent_id: str,
    action_type: ActionType,
    resource: str,
    outcome: Outcome,
    task_id: str | None = None,
    milestone: str | None = None,
    detail: str = "",
    triggered_by: str = "",
    model: str | None = None,
    input_tokens: int | None = None,
    output_tokens: int | None = None,
    prompt_sha256: str | None = None,
    response_sha256: str | None = None,
) -> AuditEvent:
    """Append a hash-chained event to the audit log (locked, atomic write)."""
    now = datetime.now(UTC)
    with _file_lock(_log_path()):
        log = _load_log()
        seq = len(log.events) + 1
        event = AuditEvent(
            event_id=f"evt_{now.strftime('%Y%m%d')}_{seq:06d}_{uuid.uuid4().hex[:6]}",
            timestamp=now,
            session_id=session_id,
            agent_id=agent_id,
            action_type=action_type,
            resource=resource,
            task_id=task_id,
            milestone=milestone,
            outcome=outcome,
            detail=detail,
            triggered_by=triggered_by,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            prompt_sha256=prompt_sha256,
            response_sha256=response_sha256,
            prev_hash=_last_hash(log),
        )
        event.hash = compute_event_hash(event)
        log.events.append(event)
        _save_log(log)
        _write_head(event.hash)
    return event


def log_escalation(
    *,
    session_id: str,
    agent_id: str,
    task_id: str,
    detail: str = "",
    milestone: str | None = None,
    resource: str | None = None,
) -> AuditEvent:
    """Record that a task was escalated to a human (ActionType.ESCALATION)."""
    return log_event(
        session_id=session_id,
        agent_id=agent_id,
        action_type=ActionType.ESCALATION,
        resource=resource or task_id,
        outcome=Outcome.FAILURE,
        task_id=task_id,
        milestone=milestone,
        detail=detail,
        triggered_by="governance.audit.log_escalation",
    )


def verify_chain(log: AuditLog | None = None, *, check_head: bool | None = None) -> list[str]:
    """Verify the hash chain. Returns a list of problems; empty means intact.

    Legacy events (hash None) are tolerated only before the first chained event.
    When the log is loaded from disk (log is None, or check_head=True) the newest
    hash is also compared with the '<log>.head' sidecar, which detects truncation
    of the tail of the log. A chained log whose sidecar is missing is reported
    ("head sidecar missing"), since deleting the sidecar would otherwise hide
    truncation; an empty/new log or check_head=False is not. A crash between
    writing the log and the sidecar is reported as a head mismatch.

    Limitation: the chain and sidecar are unkeyed. Deleting the sidecar and
    truncating the log together is caught only by the missing-sidecar check; an
    attacker who also rewrites/recomputes the hashes and the sidecar is not
    detected. Anchor the head hash externally (CI artifact, append-only store).
    """
    events = (log or _load_log()).events
    errors: list[str] = []
    expected_prev = GENESIS_HASH
    chained = False
    for index, event in enumerate(events):
        if event.hash is None:
            if chained:
                errors.append(f"event {index} ({event.event_id}): unhashed after chain start")
            continue
        chained = True
        if event.prev_hash != expected_prev:
            errors.append(f"event {index} ({event.event_id}): prev_hash mismatch")
        if compute_event_hash(event) != event.hash:
            errors.append(f"event {index} ({event.event_id}): hash mismatch (tampered)")
        expected_prev = event.hash
    if check_head if check_head is not None else log is None:
        head = _read_head()
        if head is None:
            if chained:
                errors.append("head sidecar missing: cannot detect truncation (see <log>.head)")
        elif head != expected_prev:
            errors.append("head mismatch: log tail truncated or altered (see <log>.head)")
    return errors


def print_log() -> None:
    """Write one line per audit event to stdout (no print, no logging config needed)."""
    for event in _load_log().events:
        sys.stdout.write(
            f"[{event.timestamp}] {event.agent_id} | {event.action_type.value} | "
            f"{event.resource} | {event.outcome.value}\n"
        )


def main() -> int:
    """CLI entry for `make audit`: print the log, then the chain verdict."""
    print_log()
    errors = verify_chain()
    for err in errors:
        sys.stdout.write(f"CHAIN PROBLEM: {err}\n")
    sys.stdout.write("audit chain: " + ("OK" if not errors else "BROKEN") + "\n")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
