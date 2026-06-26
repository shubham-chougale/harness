from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from pathlib import Path

from schemas.session import MilestoneState, MilestoneStatus, Session, SessionStatus

_SESSION_PATH = Path(__file__).parent.parent / "state" / "session.json"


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
        with self.session_path.open("w") as f:
            json.dump(session.model_dump(mode="json"), f, indent=2, default=str)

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
        self, session: Session, milestone: str, status: MilestoneStatus
    ) -> None:
        if milestone in session.milestones:
            session.milestones[milestone].status = status
            if status == MilestoneStatus.COMPLETE:
                session.milestones[milestone].approved_at = datetime.now(UTC)
                session.milestones[milestone].approved_by = "human-gate"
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

    def mark_stopped(self, session: Session) -> None:
        session.status = SessionStatus.PAUSED
        self.save(session)
