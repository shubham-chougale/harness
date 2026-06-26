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
