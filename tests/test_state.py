from __future__ import annotations

from pathlib import Path

import pytest

from orchestrator.session_manager import SessionManager
from orchestrator.task_queue import TaskQueueManager
from schemas.session import MilestoneStatus
from schemas.task import Task, TaskQueue, TaskStatus


class TestTaskQueueManager:
    def test_save_and_load_roundtrip(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        queue = TaskQueue(session_id="sess_001")
        manager.save(queue)
        loaded = manager.load()
        assert loaded.session_id == "sess_001"
        assert loaded.tasks == []

    def test_load_raises_when_file_missing(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "missing.json")
        with pytest.raises(FileNotFoundError):
            manager.load()

    def test_update_task_persists(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        task = Task(
            task_id="task_001",
            milestone="milestone_1",
            title="Test task",
            description="desc",
            acceptance_criteria=["ac1"],
        )
        queue = TaskQueue(session_id="sess_001", tasks=[task])
        manager.save(queue)

        task.status = TaskStatus.CODE_COMPLETE
        manager.update_task(task)

        loaded = manager.load()
        assert loaded.tasks[0].status == TaskStatus.CODE_COMPLETE

    def test_next_pending_task_respects_dependencies(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        t1 = Task(task_id="task_001", milestone="m1", title="T1",
                  description="d", acceptance_criteria=["a"])
        t2 = Task(task_id="task_002", milestone="m1", title="T2",
                  description="d", acceptance_criteria=["a"],
                  dependencies=["task_001"])
        queue = TaskQueue(session_id="s", tasks=[t1, t2])
        manager.save(queue)

        # t2 depends on t1 which is still PENDING — only t1 should be returned
        next_task = manager.next_pending_task()
        assert next_task is not None
        assert next_task.task_id == "task_001"

    def test_next_pending_task_returns_none_when_all_done(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        t1 = Task(task_id="task_001", milestone="m1", title="T1",
                  description="d", acceptance_criteria=["a"],
                  status=TaskStatus.DONE)
        queue = TaskQueue(session_id="s", tasks=[t1])
        manager.save(queue)
        assert manager.next_pending_task() is None

    def test_is_milestone_complete_true(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        t1 = Task(task_id="task_001", milestone="m1", title="T1",
                  description="d", acceptance_criteria=["a"],
                  status=TaskStatus.DONE)
        queue = TaskQueue(session_id="s", tasks=[t1])
        manager.save(queue)
        assert manager.is_milestone_complete("m1") is True

    def test_is_milestone_complete_false_when_pending(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        t1 = Task(task_id="task_001", milestone="m1", title="T1",
                  description="d", acceptance_criteria=["a"])
        queue = TaskQueue(session_id="s", tasks=[t1])
        manager.save(queue)
        assert manager.is_milestone_complete("m1") is False

    def test_all_milestones_returns_ordered_unique(self, tmp_path: Path) -> None:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        tasks = [
            Task(task_id="task_001", milestone="milestone_1", title="T1",
                 description="d", acceptance_criteria=["a"]),
            Task(task_id="task_002", milestone="milestone_1", title="T2",
                 description="d", acceptance_criteria=["a"]),
            Task(task_id="task_003", milestone="milestone_2", title="T3",
                 description="d", acceptance_criteria=["a"]),
        ]
        queue = TaskQueue(session_id="s", tasks=tasks)
        manager.save(queue)
        assert manager.all_milestones() == ["milestone_1", "milestone_2"]


class TestSessionManager:
    def test_create_new_session(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        session = manager.create_new("Test Project", ["milestone_1", "milestone_2"])
        assert session.project_name == "Test Project"
        assert session.current_milestone == "milestone_1"
        assert "milestone_1" in session.milestones
        assert "milestone_2" in session.milestones

    def test_exists_returns_false_when_missing(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        assert manager.exists() is False

    def test_exists_returns_true_after_create(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        manager.create_new("P", ["m1"])
        assert manager.exists() is True

    def test_load_raises_when_missing(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        with pytest.raises(FileNotFoundError):
            manager.load()

    def test_set_milestone_status(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        session = manager.create_new("P", ["m1"])
        manager.set_milestone_status(session, "m1", MilestoneStatus.COMPLETE)
        loaded = manager.load()
        assert loaded.milestones["m1"].status == MilestoneStatus.COMPLETE
        assert loaded.milestones["m1"].approved_at is not None

    def test_advance_milestone_moves_to_next(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        session = manager.create_new("P", ["m1", "m2"])
        advanced = manager.advance_milestone(session, ["m1", "m2"])
        assert advanced is True
        loaded = manager.load()
        assert loaded.current_milestone == "m2"

    def test_advance_milestone_marks_completed_at_end(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        session = manager.create_new("P", ["m1"])
        session.current_milestone = "m1"
        advanced = manager.advance_milestone(session, ["m1"])
        assert advanced is False
        loaded = manager.load()
        assert loaded.status.value == "completed"

    def test_set_resume_pointer(self, tmp_path: Path) -> None:
        manager = SessionManager(session_path=tmp_path / "session.json")
        session = manager.create_new("P", ["m1"])
        manager.set_resume_pointer(session, "task_005")
        loaded = manager.load()
        assert loaded.resume_from_task == "task_005"
