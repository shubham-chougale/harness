from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from governance.rbac import RBACViolation, check_permission, is_shell_permitted


class TestRBAC:
    def test_planner_permitted_read_spec(self) -> None:
        check_permission("planner-agent-v1", "FILE_READ_SPEC")

    def test_planner_forbidden_shell(self) -> None:
        with pytest.raises(RBACViolation):
            check_permission("planner-agent-v1", "SHELL_EXEC")

    def test_planner_forbidden_write_source(self) -> None:
        with pytest.raises(RBACViolation):
            check_permission("planner-agent-v1", "FILE_WRITE_SOURCE")

    def test_code_agent_permitted_write_source(self) -> None:
        check_permission("code-agent-v1", "FILE_WRITE_SOURCE")

    def test_code_agent_forbidden_write_tests(self) -> None:
        with pytest.raises(RBACViolation):
            check_permission("code-agent-v1", "FILE_WRITE_TESTS")

    def test_test_agent_permitted_pytest(self) -> None:
        check_permission("test-agent-v1", "SHELL_EXEC_PYTEST")

    def test_test_agent_forbidden_write_source(self) -> None:
        with pytest.raises(RBACViolation):
            check_permission("test-agent-v1", "FILE_WRITE_SOURCE")

    def test_reviewer_forbidden_shell_exec(self) -> None:
        with pytest.raises(RBACViolation):
            check_permission("reviewer-agent-v1", "SHELL_EXEC")

    def test_human_gate_has_all_permissions(self) -> None:
        check_permission("human-gate", "FILE_DELETE")
        check_permission("human-gate", "SHELL_EXEC")

    def test_unknown_agent_raises(self) -> None:
        with pytest.raises(ValueError, match="Unknown agent_id"):
            check_permission("ghost-agent", "FILE_READ")

    def test_shell_whitelist_code_agent(self) -> None:
        assert is_shell_permitted("code-agent-v1", "ruff check src/") is True
        assert is_shell_permitted("code-agent-v1", "pytest") is False

    def test_shell_whitelist_test_agent(self) -> None:
        assert is_shell_permitted("test-agent-v1", "pytest tests/") is True
        assert is_shell_permitted("test-agent-v1", "ruff check") is False

    def test_shell_whitelist_planner_empty(self) -> None:
        assert is_shell_permitted("planner-agent-v1", "anything") is False

    def test_human_gate_all_shell(self) -> None:
        assert is_shell_permitted("human-gate", "rm -rf /") is True


class TestAuditLogger:
    def test_log_event_creates_file(self, tmp_path: Path) -> None:
        from governance import audit as audit_mod
        from schemas.audit import ActionType, Outcome

        log_path = tmp_path / "audit_log.json"
        with patch.object(audit_mod, "_AUDIT_LOG_PATH", log_path):
            audit_mod.log_event(
                session_id="sess_test",
                agent_id="code-agent-v1",
                action_type=ActionType.FILE_WRITE,
                resource="poc/project/src/main.py",
                outcome=Outcome.SUCCESS,
                task_id="task_001",
                detail="wrote main.py",
                triggered_by="agents.code_agent",
            )

        assert log_path.exists()
        data = json.loads(log_path.read_text())
        assert data["log_version"] == "1.0.0"
        assert len(data["events"]) == 1
        assert data["events"][0]["agent_id"] == "code-agent-v1"
        assert data["events"][0]["outcome"] == "SUCCESS"

    def test_log_event_is_append_only(self, tmp_path: Path) -> None:
        from governance import audit as audit_mod
        from schemas.audit import ActionType, Outcome

        log_path = tmp_path / "audit_log.json"
        with patch.object(audit_mod, "_AUDIT_LOG_PATH", log_path):
            audit_mod.log_event(
                session_id="sess_test",
                agent_id="planner-agent-v1",
                action_type=ActionType.FILE_READ,
                resource="poc/spec.md",
                outcome=Outcome.SUCCESS,
            )
            audit_mod.log_event(
                session_id="sess_test",
                agent_id="code-agent-v1",
                action_type=ActionType.FILE_WRITE,
                resource="poc/project/src/main.py",
                outcome=Outcome.SUCCESS,
            )

        data = json.loads(log_path.read_text())
        assert len(data["events"]) == 2

    def test_log_event_returns_audit_event(self, tmp_path: Path) -> None:
        from governance import audit as audit_mod
        from schemas.audit import ActionType, Outcome

        log_path = tmp_path / "audit_log.json"
        with patch.object(audit_mod, "_AUDIT_LOG_PATH", log_path):
            event = audit_mod.log_event(
                session_id="sess_x",
                agent_id="reviewer-agent-v1",
                action_type=ActionType.FILE_READ,
                resource="state/task_queue.json",
                outcome=Outcome.SUCCESS,
            )

        assert event.event_id.startswith("evt_")
        assert event.agent_id == "reviewer-agent-v1"


def test_validate_rbac_config_reports_missing_agent() -> None:
    from governance.identity import validate_rbac_config

    assert validate_rbac_config({"code-agent-v1"}) == []
    assert validate_rbac_config({"ghost-agent"}) == ["missing agent entry: ghost-agent"]
