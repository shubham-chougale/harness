from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from guardrails.action_validator import ValidationError, validate_action
from guardrails.failure_tracker import EscalationTriggered, record_failure
from guardrails.scope_enforcer import ScopeViolation, enforce_read_scope, enforce_write_scope
from orchestrator.task_queue import TaskQueueManager
from schemas.task import Task, TaskQueue, TaskStatus


class TestScopeEnforcer:
    def test_write_inside_allowed_dir_passes(self) -> None:
        enforce_write_scope("code-agent-v1", "poc/project/src/main.py", "poc/project/")

    def test_write_outside_allowed_dir_raises(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_write_scope("code-agent-v1", "state/session.json", "poc/project/")

    def test_write_to_harness_root_raises(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_write_scope("code-agent-v1", "governance/rbac_config.json", "poc/project/")

    def test_path_traversal_attack_raises(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_write_scope("code-agent-v1", "poc/project/../../.env", "poc/project/")

    def test_read_inside_allowed_dir_passes(self) -> None:
        enforce_read_scope(
            "test-agent-v1",
            "poc/project/src/main.py",
            ["poc/project/", "state/"],
        )

    def test_read_outside_all_allowed_dirs_raises(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_read_scope(
                "test-agent-v1",
                "governance/rbac_config.json",
                ["poc/project/"],
            )


class TestActionValidator:
    def test_permitted_action_passes(self, tmp_path: Path) -> None:
        with patch("guardrails.action_validator.log_event"):
            validate_action(
                "code-agent-v1",
                "sess_001",
                "FILE_WRITE_SOURCE",
                "poc/project/src/main.py",
            )

    def test_forbidden_action_raises_validation_error(self, tmp_path: Path) -> None:
        with patch("guardrails.action_validator.log_event"):
            with pytest.raises(ValidationError):
                validate_action(
                    "code-agent-v1",
                    "sess_001",
                    "FILE_WRITE_TESTS",
                    "poc/project/tests/test_main.py",
                )

    def test_denied_action_is_logged(self) -> None:
        with patch("guardrails.action_validator.log_event") as mock_log:
            with pytest.raises(ValidationError):
                validate_action(
                    "planner-agent-v1",
                    "sess_001",
                    "SHELL_EXEC",
                    "ruff check .",
                )
            mock_log.assert_called_once()
            call_kwargs = mock_log.call_args.kwargs
            assert call_kwargs["outcome"].value == "DENIED"


class TestFailureTracker:
    def _make_manager(self, tmp_path: Path, attempts: int = 0) -> TaskQueueManager:
        manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
        task = Task(
            task_id="task_001",
            milestone="m1",
            title="T",
            description="d",
            acceptance_criteria=["a"],
            attempts=attempts,
        )
        manager.save(TaskQueue(session_id="s", tasks=[task]))
        return manager

    def test_first_failure_increments_attempts(self, tmp_path: Path) -> None:
        manager = self._make_manager(tmp_path)
        record_failure("task_001", "lint error", manager, max_attempts=3)
        queue = manager.load()
        assert queue.tasks[0].attempts == 1
        assert queue.tasks[0].status == TaskStatus.PENDING

    def test_failure_appends_to_failure_log(self, tmp_path: Path) -> None:
        manager = self._make_manager(tmp_path)
        record_failure("task_001", "mypy error on line 5", manager, max_attempts=3)
        queue = manager.load()
        assert "mypy error on line 5" in queue.tasks[0].failure_log

    def test_escalation_triggered_at_max_attempts(self, tmp_path: Path) -> None:
        manager = self._make_manager(tmp_path, attempts=2)
        with pytest.raises(EscalationTriggered) as exc_info:
            record_failure("task_001", "third failure", manager, max_attempts=3)
        assert exc_info.value.task_id == "task_001"
        assert exc_info.value.attempts == 3

    def test_escalated_status_written_on_escalation(self, tmp_path: Path) -> None:
        manager = self._make_manager(tmp_path, attempts=2)
        with pytest.raises(EscalationTriggered):
            record_failure("task_001", "final failure", manager, max_attempts=3)
        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.ESCALATED

    def test_unknown_task_raises_value_error(self, tmp_path: Path) -> None:
        manager = self._make_manager(tmp_path)
        with pytest.raises(ValueError, match="Task not found"):
            record_failure("task_999", "error", manager)


@pytest.fixture(autouse=True)
def _isolated_audit(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log_path = tmp_path / "isolated_audit.json"
    monkeypatch.setenv("HARNESS_AUDIT_LOG", str(log_path))
    return log_path


class TestScopeHardening:
    def test_sibling_prefix_dir_rejected(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_write_scope("a", "poc/project2/x.py", "poc/project")

    def test_sibling_prefix_read_rejected(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_read_scope("a", "poc/project2/x.py", ["poc/project"])

    def test_dotdot_rejected_even_if_inside(self) -> None:
        with pytest.raises(ScopeViolation):
            enforce_write_scope("a", "poc/project/src/../x.py", "poc/project")

    def test_symlink_escape_rejected(self, tmp_path: Path) -> None:
        from guardrails import scope_enforcer

        root = tmp_path / "root"
        (root / "inside").mkdir(parents=True)
        outside = tmp_path / "outside"
        outside.mkdir()
        link = root / "inside" / "link"
        try:
            link.symlink_to(outside, target_is_directory=True)
        except OSError:
            pytest.skip("symlinks not permitted on this platform")
        with patch.object(scope_enforcer, "_PROJECT_ROOT", root):
            with pytest.raises(ScopeViolation):
                enforce_write_scope("a", "inside/link/evil.py", "inside")


class TestDeleteGuard:
    def test_delete_actions_and_commands(self) -> None:
        from guardrails.delete_guard import (
            DeleteForbidden,
            assert_not_delete_action,
            is_delete_command,
        )

        with pytest.raises(DeleteForbidden):
            assert_not_delete_action("FILE_DELETE")
        assert is_delete_command(["rm", "-rf", "x"])
        assert is_delete_command(["git", "clean", "-fd"])
        assert not is_delete_command(["ruff", "check", "."])

    def test_file_writer_rejects_delete_spec(self, tmp_path: Path) -> None:
        from guardrails.delete_guard import DeleteForbidden
        from tools.file_writer import write_files_with_scope

        spec = [{"path": "src/a.py", "content": "x", "action": "delete"}]
        with pytest.raises(DeleteForbidden):
            write_files_with_scope(
                "code-agent-v1", spec, "t", "poc/project", tmp_path, lambda *a, **k: None
            )
        assert not (tmp_path / "src" / "a.py").exists()

    def test_file_writer_rbac_denial_audited(self, tmp_path: Path, _isolated_audit: Path) -> None:
        from tools.file_writer import write_files_with_scope

        spec = [{"path": "tests/t.py", "content": "x"}]
        with pytest.raises(ValidationError):
            write_files_with_scope(
                "code-agent-v1", spec, "t", "poc/project", tmp_path,
                lambda *a, **k: None, rbac_action="FILE_WRITE_TESTS", session_id="s",
            )
        assert "RBAC_DENIED" in _isolated_audit.read_text()
        assert not (tmp_path / "tests" / "t.py").exists()


class TestReportTaskFailure:
    def test_escalation_is_audited(self, tmp_path: Path, _isolated_audit: Path) -> None:
        from guardrails.failure_tracker import report_task_failure

        manager = TestFailureTracker()._make_manager(tmp_path, attempts=2)
        with pytest.raises(EscalationTriggered):
            report_task_failure(
                "task_001", "boom", manager, agent_id="orchestrator", session_id="s"
            )
        assert "ESCALATION" in _isolated_audit.read_text()

    def test_non_final_failure_not_escalated(self, tmp_path: Path, _isolated_audit: Path) -> None:
        from guardrails.failure_tracker import report_task_failure

        manager = TestFailureTracker()._make_manager(tmp_path)
        report_task_failure("task_001", "x", manager, agent_id="o", session_id="s")
        assert not _isolated_audit.exists()
