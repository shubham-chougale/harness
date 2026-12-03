from __future__ import annotations

import getpass
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

from orchestrator.state_io import locked_atomic_write
from schemas.session import MilestoneState, MilestoneStatus, Session, SessionStatus

_SESSION_PATH = Path(__file__).parent.parent / "state" / "session.json"


def default_operator() -> str:
    """Real operator identity: HARNESS_OPERATOR env var, else the OS user."""
    return os.environ.get("HARNESS_OPERATOR") or getpass.getuser()


class SessionManager:
    def __init__(self, session_path: Path = _SESSION_PATH) -> None:
        self.session_path = session_path

    def exists(self) -> bool:
        return self.session_path.exists()

    def load(self) -> Session:
        if not self.exists():
            raise FileNotFoundError("No active session. Run without --resume to start fresh.")
        with self.session_path.open() as f:
            return Session.model_validate(json.load(f))

    def save(self, session: Session) -> None:
        session.updated_at = datetime.now(UTC)
        self.session_path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(session.model_dump(mode="json"), indent=2, default=str)
        locked_atomic_write(self.session_path, text)

    def create_new(self, project_name: str, milestones: list[str]) -> Session:
        now = datetime.now(UTC)
        date_str = now.strftime("%Y%m%d")
        session = Session(
            session_id=f"session_{date_str}_{uuid.uuid4().hex[:8]}",
            created_at=now,
            updated_at=now,
            project_name=project_name,
            current_milestone=milestones[0] if milestones else "milestone_1",
            milestones={m: MilestoneState() for m in milestones},
        )
        self.save(session)
        return session

    def set_milestone_status(
        self,
        session: Session,
        milestone: str,
        status: MilestoneStatus,
        approved_by: str | None = None,
    ) -> None:
        if milestone in session.milestones:
            session.milestones[milestone].status = status
            if status == MilestoneStatus.COMPLETE:
                session.milestones[milestone].approved_at = datetime.now(UTC)
                session.milestones[milestone].approved_by = approved_by or default_operator()
        self.save(session)

    def advance_milestone(self, session: Session, milestones: list[str]) -> bool:
        current_idx = (
            milestones.index(session.current_milestone)
            if session.current_milestone in milestones
            else -1
        )
        next_idx = current_idx + 1
        if next_idx < len(milestones):
            session.current_milestone = milestones[next_idx]
            self.save(session)
            return True
        session.status = SessionStatus.COMPLETED
        self.save(session)
        return False

    def set_resume_pointer(self, session: Session, task_id: str | None) -> None:
        session.resume_from_task = task_id
        self.save(session)

    def mark_active(self, session: Session) -> None:
        """Back to ACTIVE when a paused/escalated session is resumed."""
        session.status = SessionStatus.ACTIVE
        session.error_detail = None
        self.save(session)

    def mark_stopped(self, session: Session) -> None:
        session.status = SessionStatus.PAUSED
        self.save(session)

    def mark_failed(self, session: Session, error: str) -> None:
        """Fatal/unexpected error: status FAILED with the error recorded."""
        session.status = SessionStatus.FAILED
        session.error_detail = error
        self.save(session)

    def mark_escalated(self, session: Session, detail: str | None = None) -> None:
        """Normal escalation (attempts exhausted): distinct from FAILED."""
        session.status = SessionStatus.ESCALATED
        session.error_detail = detail
        self.save(session)
