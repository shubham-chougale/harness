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


def _task(tid: str, status: TaskStatus = TaskStatus.PENDING, deps: list[str] | None = None) -> Task:
    return Task(task_id=tid, milestone="m1", title=tid, description="d",
                acceptance_criteria=["a"], status=status, dependencies=deps or [])


class TestAtomicAndLock:
    def test_atomic_write_failure_keeps_old_file(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import os

        from orchestrator.state_io import atomic_write_text

        target = tmp_path / "s.json"
        target.write_text("old")

        def boom(*_a: object, **_k: object) -> None:
            raise OSError("replace failed")

        monkeypatch.setattr(os, "replace", boom)
        with pytest.raises(OSError):
            atomic_write_text(target, "new")
        assert target.read_text() == "old"
        assert [p.name for p in tmp_path.iterdir()] == ["s.json"]

    def test_lock_timeout(self, tmp_path: Path) -> None:
        from orchestrator.state_io import StateLockTimeout, file_lock

        target = tmp_path / "s.json"
        with file_lock(target), pytest.raises(StateLockTimeout), file_lock(target, timeout=0.1):
            pass

    def test_stale_lock_is_broken(self, tmp_path: Path) -> None:
        import os
        import time

        from orchestrator.state_io import file_lock

        target = tmp_path / "s.json"
        lock = tmp_path / "s.json.lock"
        lock.write_text("999")
        old = time.time() - 1000
        os.utime(lock, (old, old))
        with file_lock(target, timeout=1, stale_after=30):
            pass
        assert not lock.exists()

    def test_save_is_lock_guarded(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import functools
        import time

        from orchestrator import state_io, task_queue

        path = tmp_path / "task_queue.json"
        manager = TaskQueueManager(queue_path=path)
        # Short timeout so a held lock fails fast instead of waiting the default 10s.
        monkeypatch.setattr(
            task_queue, "file_lock", functools.partial(state_io.file_lock, timeout=0.2)
        )
        with state_io.file_lock(path):  # another writer holds the lock
            start = time.monotonic()
            with pytest.raises(state_io.StateLockTimeout):
                manager.save(TaskQueue(session_id="s"))
            assert 0.15 <= time.monotonic() - start < 5
            assert not path.exists()  # blocked save wrote nothing
        manager.save(TaskQueue(session_id="s"))  # lock released: save succeeds
        assert path.exists()


class TestResume:
    def test_next_pending_ignores_in_flight(self, tmp_path: Path) -> None:
        m = TaskQueueManager(queue_path=tmp_path / "q.json")
        m.save(TaskQueue(session_id="s", tasks=[_task("t1", TaskStatus.CODE_COMPLETE)]))
        assert m.next_pending_task() is None

    def test_actionable_picks_in_flight_first(self, tmp_path: Path) -> None:
        m = TaskQueueManager(queue_path=tmp_path / "q.json")
        m.save(TaskQueue(session_id="s", tasks=[
            _task("t1", TaskStatus.DONE), _task("t2"),
            _task("t3", TaskStatus.TESTS_PASSED, ["t1"])]))
        got = m.next_actionable_task()
        assert got is not None and got.task_id == "t3"

    def test_resume_from_honoured(self, tmp_path: Path) -> None:
        m = TaskQueueManager(queue_path=tmp_path / "q.json")
        m.save(TaskQueue(session_id="s", tasks=[
            _task("t1", TaskStatus.CODE_COMPLETE), _task("t2", TaskStatus.REVIEW_PASSED)]))
        got = m.next_actionable_task(resume_from="t2")
        assert got is not None and got.task_id == "t2"

    def test_terminal_not_resumed_and_steps(self, tmp_path: Path) -> None:
        from orchestrator.task_queue import resume_step

        m = TaskQueueManager(queue_path=tmp_path / "q.json")
        m.save(TaskQueue(session_id="s", tasks=[_task("t1", TaskStatus.ESCALATED)]))
        assert m.next_actionable_task() is None
        assert resume_step(_task("x", TaskStatus.CODE_COMPLETE)) == "test"
        assert resume_step(_task("x", TaskStatus.REVIEW_PASSED)) == "human_gate"
        assert resume_step(_task("x", TaskStatus.FAILED)) is None


class TestAttemptsAndSession:
    def test_attempt_counters(self, tmp_path: Path) -> None:
        m = TaskQueueManager(queue_path=tmp_path / "q.json")
        t = _task("t1")
        m.save(TaskQueue(session_id="s", tasks=[t]))
        assert m.increment_attempts(t, "test") == 1
        assert m.increment_attempts(t, "review") == 1
        assert m.load().tasks[0].test_attempts == 1
        m.reset_attempts(t)
        assert m.load().tasks[0].review_attempts == 0
        with pytest.raises(ValueError):
            m.increment_attempts(t, "bogus")

    def test_max_attempts_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("HARNESS_MAX_ATTEMPTS", "5")
        assert _task("t").max_attempts == 5

    def test_approved_by_operator_default(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HARNESS_OPERATOR", "alice")
        m = SessionManager(session_path=tmp_path / "s.json")
        s = m.create_new("P", ["m1"])
        m.set_milestone_status(s, "m1", MilestoneStatus.COMPLETE)
        assert m.load().milestones["m1"].approved_by == "alice"
        m.set_milestone_status(s, "m1", MilestoneStatus.COMPLETE, approved_by="bob")
        assert m.load().milestones["m1"].approved_by == "bob"

    def test_failed_and_escalated_distinct(self, tmp_path: Path) -> None:
        m = SessionManager(session_path=tmp_path / "s.json")
        s = m.create_new("P", ["m1"])
        m.mark_failed(s, "ValueError: boom")
        loaded = m.load()
        assert loaded.status.value == "failed" and loaded.error_detail == "ValueError: boom"
        m.mark_escalated(s, "task_001")
        assert m.load().status.value == "escalated"


class TestResumeStepTestOutput:
    def test_test_output_field_and_legacy_migration(self) -> None:
        t = Task.model_validate({
            "task_id": "t", "milestone": "m", "title": "T", "description": "d",
            "acceptance_criteria": [], "review_notes": {"test_output": "old", "passed": True},
        })
        assert t.test_output == "old"
        assert t.review_notes == {"passed": True}
        assert _task("x").test_output is None
