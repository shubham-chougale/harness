"""Regression tests for the independent-review defects (D1, D3-D10, 4.6)."""

from __future__ import annotations

import ast
import json
import os
import sys
import threading
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from guardrails.scope_enforcer import ScopeViolation
from orchestrator.pipeline import Pipeline
from orchestrator.session_manager import SessionManager
from orchestrator.task_queue import TaskQueueManager, resume_step
from schemas.session import SessionStatus
from schemas.task import Task, TaskQueue, TaskStatus

_ROOT = Path(__file__).parent.parent


def _task(tid: str = "task_001", status: TaskStatus = TaskStatus.PENDING, **kw: object) -> Task:
    return Task(
        task_id=tid, milestone="m1", title="T", description="Describe the task",
        acceptance_criteria=["a"], status=status, **kw,  # type: ignore[arg-type]
    )


def _queue(tmp_path: Path, tasks: list[Task]) -> TaskQueueManager:
    manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
    manager.save(TaskQueue(session_id="s", tasks=tasks))
    return manager


# --------------------------------------------------------------------- D1
class TestFileWriterScope:
    @pytest.mark.parametrize(
        "bad",
        [
            "/x", "C:\\x", "C:x", "\\\\host\\share\\x", "../x", "sub/../../x",
            "sub\\..\\..\\x", "",
        ],
    )
    def test_escaping_paths_rejected_and_not_written(self, tmp_path: Path, bad: str) -> None:
        from tools.file_writer import write_files_with_scope

        project = tmp_path / "proj"
        project.mkdir()
        events: list[object] = []
        with pytest.raises(ScopeViolation):
            write_files_with_scope(
                "code-agent-v1", [{"path": bad, "content": "x"}], "t",
                str(project), project, lambda *a, **k: events.append(a),
            )
        assert [p.name for p in tmp_path.iterdir()] == ["proj"]
        assert list(project.iterdir()) == []
        assert len(events) == 1  # the failure was audited

    def test_valid_nested_path_written_to_checked_target(self, tmp_path: Path) -> None:
        from tools.file_writer import write_files_with_scope

        project = tmp_path / "proj"
        project.mkdir()
        write_files_with_scope(
            "code-agent-v1", [{"path": "src/a/b.py", "content": "ok"}], "t",
            str(project), project, lambda *a, **k: None,
        )
        assert (project / "src" / "a" / "b.py").read_text() == "ok"

    @pytest.mark.parametrize(
        "path",
        ["CON", "con.txt", "src/NUL.py", "aux/x.py", "src/Com1.log", "lpt9", "a/PRN.tar.gz",
         "src/COM9.py", "nul "],
    )
    def test_reserved_device_names_rejected(self, tmp_path: Path, path: str) -> None:
        from tools.file_writer import write_files_with_scope

        project = tmp_path / "proj"
        project.mkdir()
        events: list[object] = []
        with pytest.raises(ScopeViolation):
            write_files_with_scope(
                "code-agent-v1", [{"path": path, "content": "x"}], "t",
                str(project), project, lambda *a, **k: events.append(a),
            )
        assert list(project.iterdir()) == []
        assert len(events) == 1

    @pytest.mark.parametrize(
        "path", ["console.py", "src/communication.py", "com10.py", "auxiliary/a.py"]
    )
    def test_similar_non_reserved_names_allowed(self, tmp_path: Path, path: str) -> None:
        from tools.file_writer import write_files_with_scope

        project = tmp_path / "proj"
        project.mkdir()
        write_files_with_scope(
            "code-agent-v1", [{"path": path, "content": "ok"}], "t",
            str(project), project, lambda *a, **k: None,
        )
        assert (project / path).read_text() == "ok"

    def test_path_outside_narrower_boundary_rejected(self, tmp_path: Path) -> None:
        from tools.file_writer import write_files_with_scope

        project = tmp_path / "proj"
        project.mkdir()
        with pytest.raises(ScopeViolation):
            write_files_with_scope(
                "test-agent-v1", [{"path": "src/a.py", "content": "x"}], "t",
                str(project / "tests"), project, lambda *a, **k: None,
            )


# --------------------------------------------------------------------- D3 / D7
def _log_n(n: int) -> None:
    from governance import audit
    from schemas.audit import ActionType, Outcome

    for i in range(n):
        audit.log_event(
            session_id="s", agent_id="code-agent-v1", action_type=ActionType.FILE_WRITE,
            resource=f"f{i}", outcome=Outcome.SUCCESS,
        )


class TestAuditCliAndHead:
    def test_module_main_prints_via_stdout(self, capsys: pytest.CaptureFixture[str]) -> None:
        from governance import audit

        _log_n(2)
        assert audit.main() == 0
        out = capsys.readouterr().out
        assert out.count("code-agent-v1") == 2 and "audit chain: OK" in out

    def test_head_sidecar_written_and_matches(self) -> None:
        from governance import audit

        _log_n(2)
        head = audit._head_path(audit._log_path()).read_text().strip()
        assert head == audit._load_log().events[-1].hash
        assert audit.verify_chain() == []

    def test_tail_truncation_detected(self, capsys: pytest.CaptureFixture[str]) -> None:
        from governance import audit

        _log_n(3)
        path = audit._log_path()
        data = json.loads(path.read_text())
        data["events"] = data["events"][:2]  # chain still internally valid
        path.write_text(json.dumps(data))
        problems = audit.verify_chain()
        assert any("head mismatch" in p for p in problems)
        assert audit.main() == 1
        assert "BROKEN" in capsys.readouterr().out

    def test_missing_head_sidecar_reported(self) -> None:
        from governance import audit

        _log_n(2)
        audit._head_path(audit._log_path()).unlink()  # test-owned temp sidecar
        assert any("head sidecar missing" in p for p in audit.verify_chain())
        assert audit.verify_chain(check_head=False) == []

    def test_missing_head_ok_for_empty_or_new_log(self) -> None:
        from governance import audit

        assert audit.verify_chain() == []  # no log at all

    def test_explicit_log_skips_head_check(self) -> None:
        from governance import audit

        _log_n(2)
        log = audit._load_log()
        log.events = log.events[:1]
        assert audit.verify_chain(log) == []


# --------------------------------------------------------------------- D6
class TestMainMarksFailed:
    def test_pipeline_exception_marks_session_failed(self, tmp_path: Path) -> None:
        from orchestrator import main as main_mod

        session_mgr = SessionManager(session_path=tmp_path / "session.json")
        session_mgr.create_new("P", ["m1"])
        queue_mgr = _queue(tmp_path, [])
        with patch.object(sys, "argv", ["main"]), \
             patch.object(main_mod, "validate_rbac_config", return_value=[]), \
             patch.object(main_mod, "SessionManager", return_value=session_mgr), \
             patch.object(main_mod, "TaskQueueManager", return_value=queue_mgr), \
             patch.object(Pipeline, "run", side_effect=RuntimeError("boom")), \
             pytest.raises(RuntimeError):
            main_mod.main()
        session = session_mgr.load()
        assert session.status == SessionStatus.FAILED
        assert "boom" in (session.error_detail or "")


# --------------------------------------------------------------------- 4.6
class TestReviewerPrompt:
    def test_prompt_contains_test_output_and_description(self, tmp_path: Path) -> None:
        from agents.reviewer_agent import ReviewerAgent

        task = _task(status=TaskStatus.TESTS_PASSED, test_output="UNIQUE-PYTEST-TAIL 3 passed")
        manager = _queue(tmp_path, [task])
        seen: list[str] = []

        def fake_call(**kwargs: object) -> str:
            seen.append(str(kwargs["user_message"]))
            return json.dumps({"passed": True, "issues": [], "recommendations": []})

        with patch("agents.reviewer_agent.call_model", side_effect=fake_call), \
             patch("agents.reviewer_agent.load_context", return_value={"agents_md": "ctx"}):
            ReviewerAgent("sess", manager).run("task_001")
        prompt = seen[0]
        assert "<test_output>\nUNIQUE-PYTEST-TAIL 3 passed\n</test_output>" in prompt
        assert "<description>\nDescribe the task\n</description>" in prompt


# --------------------------------------------------------------------- D5
class TestLocking:
    def test_two_threads_contend_without_lost_updates(self, tmp_path: Path) -> None:
        from orchestrator.state_io import file_lock

        target = tmp_path / "counter.json"
        target.write_text("0")

        def work() -> None:
            for _ in range(20):
                with file_lock(target, timeout=20):
                    n = int(target.read_text())
                    time.sleep(0.001)
                    target.write_text(str(n + 1))

        threads = [threading.Thread(target=work) for _ in range(2)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert target.read_text() == "40"

    def test_stale_break_leaves_lock_recreated_after_inspection(self, tmp_path: Path) -> None:
        from orchestrator import state_io

        lock = tmp_path / "s.json.lock"
        lock.write_text("old-token")
        old = time.time() - 1000
        os.utime(lock, (old, old))
        reads = iter(["old-token", "fresh-token"])  # content changed after inspection
        with patch.object(state_io, "_read_token", side_effect=lambda _p: next(reads)):
            state_io._break_if_stale(lock, 30)
        assert lock.exists()

    def test_stale_break_removes_unchanged_old_lock(self, tmp_path: Path) -> None:
        from orchestrator import state_io

        lock = tmp_path / "s.json.lock"
        lock.write_text("old-token")
        old = time.time() - 1000
        os.utime(lock, (old, old))
        state_io._break_if_stale(lock, 30)
        assert not lock.exists()

    def test_exit_does_not_remove_foreign_lock(self, tmp_path: Path) -> None:
        from orchestrator.state_io import file_lock

        target = tmp_path / "s.json"
        lock = tmp_path / "s.json.lock"
        with file_lock(target):
            lock.write_text("someone-else")  # our lock was (wrongly) broken and retaken
        assert lock.read_text() == "someone-else"

    def test_write_failure_closes_fd_and_removes_own_lock(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from orchestrator import state_io

        closed: list[int] = []
        real_close = os.close

        def tracking_close(fd: int) -> None:
            closed.append(fd)
            real_close(fd)

        monkeypatch.setattr(os, "close", tracking_close)

        def boom(*_a: object) -> int:
            raise OSError("disk full")

        monkeypatch.setattr(os, "write", boom)
        with pytest.raises(OSError), state_io.file_lock(tmp_path / "s.json"):
            pass
        assert len(closed) == 1
        assert not (tmp_path / "s.json.lock").exists()

    def test_stale_threshold_configurable_via_env(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        from orchestrator.state_io import file_lock

        lock = tmp_path / "s.json.lock"
        lock.write_text("x")
        aged = time.time() - 10
        os.utime(lock, (aged, aged))
        monkeypatch.setenv("HARNESS_LOCK_STALE_S", "1000")
        from orchestrator.state_io import StateLockTimeout

        with pytest.raises(StateLockTimeout), file_lock(tmp_path / "s.json", timeout=0.1):
            pass
        monkeypatch.setenv("HARNESS_LOCK_STALE_S", "5")
        with file_lock(tmp_path / "s.json", timeout=1):
            pass


class TestUpdateTaskMerge:
    def test_concurrent_changes_to_different_fields_both_survive(self, tmp_path: Path) -> None:
        manager = _queue(tmp_path, [_task(), _task("task_002")])
        a = manager.load().tasks[0]
        b = manager.load().tasks[0]
        a.status = TaskStatus.CODE_COMPLETE
        b.human_notes = "note"
        manager.update_task(a)
        manager.update_task(b)
        final = manager.load().tasks[0]
        assert final.status == TaskStatus.CODE_COMPLETE
        assert final.human_notes == "note"
        assert b.status == TaskStatus.CODE_COMPLETE  # caller object refreshed
        assert manager.load().tasks[1].status == TaskStatus.PENDING

    def test_unloaded_task_replaces_wholesale(self, tmp_path: Path) -> None:
        manager = _queue(tmp_path, [_task()])
        manager.update_task(_task(status=TaskStatus.DONE))
        assert manager.load().tasks[0].status == TaskStatus.DONE


# --------------------------------------------------------------------- D8 / D12 / D10
class TestPipelineEdges:
    def test_approved_is_not_resumable(self) -> None:
        assert resume_step(_task(status=TaskStatus.APPROVED)) is None

    def test_deadlocked_milestone_stops_session_escalated(self, tmp_path: Path) -> None:
        session_mgr = SessionManager(session_path=tmp_path / "session.json")
        session_mgr.create_new("P", ["m1"])
        queue_mgr = _queue(tmp_path, [_task(dependencies=["ghost"])])
        with patch("orchestrator.pipeline.HumanGate") as gate:
            Pipeline(session_mgr, queue_mgr).run(resume=True)
        session = session_mgr.load()
        assert session.status == SessionStatus.ESCALATED
        assert "deadlocked" in (session.error_detail or "")
        gate.return_value.milestone_review.assert_not_called()

    def test_stop_at_pr_review_keeps_review_passed(self, tmp_path: Path) -> None:
        from agents.human_gate import HumanDecision, HumanGate

        manager = _queue(tmp_path, [_task(status=TaskStatus.REVIEW_PASSED)])
        gate = HumanGate("s", manager)
        with patch.object(gate, "_prompt_decision", return_value=HumanDecision.STOP), \
             patch("agents.human_gate._project_diff", return_value=""):
            gate.pr_review("task_001")
        task = manager.load().tasks[0]
        assert task.status == TaskStatus.REVIEW_PASSED
        assert resume_step(task) == "human_gate"

    def test_stop_at_escalation_still_resets_to_pending(self, tmp_path: Path) -> None:
        from agents.human_gate import HumanDecision, HumanGate

        manager = _queue(tmp_path, [_task(status=TaskStatus.ESCALATED)])
        gate = HumanGate("s", manager)
        with patch.object(gate, "_prompt_decision", return_value=HumanDecision.STOP):
            gate.escalation_review("task_001")
        assert manager.load().tasks[0].status == TaskStatus.PENDING

    def test_stop_then_resume_returns_to_gate_without_recoding(self, tmp_path: Path) -> None:
        from agents.human_gate import HumanDecision

        session_mgr = SessionManager(session_path=tmp_path / "session.json")
        session_mgr.create_new("P", ["m1"])
        queue_mgr = _queue(tmp_path, [_task(status=TaskStatus.REVIEW_PASSED)])
        with patch("orchestrator.pipeline.CodeAgent") as code, \
             patch("orchestrator.pipeline.HumanGate") as gate:
            gate.return_value.pr_review = MagicMock(return_value=HumanDecision.STOP)
            Pipeline(session_mgr, queue_mgr).run(resume=True)
            assert session_mgr.load().status == SessionStatus.PAUSED
            code.return_value.run.assert_not_called()
        assert queue_mgr.load().tasks[0].status == TaskStatus.REVIEW_PASSED


# --------------------------------------------------------------------- D9
@pytest.mark.parametrize(
    ("module", "name"),
    [
        ("tools/file_writer.py", "write_files_with_scope"),
        ("tools/shell.py", "run_command"),
        ("agents/test_agent.py", "run"),
    ],
)
def test_functions_under_50_lines(module: str, name: str) -> None:
    tree = ast.parse((_ROOT / module).read_text(encoding="utf-8"))
    funcs = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == name]
    assert funcs
    for fn in funcs:
        assert (fn.end_lineno or 0) - fn.lineno + 1 < 50
