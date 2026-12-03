from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from governance.rbac import RBACViolation, check_action, check_permission, is_shell_permitted


@pytest.fixture(autouse=True)
def _isolated_audit_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Send all audit writes (incl. RBAC denials) to a temp file, never state/audit_log.json."""
    log_path = tmp_path / "isolated_audit.json"
    monkeypatch.setenv("HARNESS_AUDIT_LOG", str(log_path))
    return log_path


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
        check_permission("human-gate", "FILE_WRITE_SOURCE")
        check_permission("human-gate", "SHELL_EXEC")

    def test_delete_denied_even_for_human_gate(self) -> None:
        with pytest.raises(RBACViolation, match="never permitted"):
            check_permission("human-gate", "FILE_DELETE")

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
        assert is_shell_permitted("human-gate", "ruff check .") is True

    def test_delete_commands_blocked_even_for_human_gate(self) -> None:
        assert is_shell_permitted("human-gate", "rm -rf /") is False
        assert is_shell_permitted("human-gate", "git clean -fdx") is False

    @pytest.mark.parametrize(
        "command",
        [
            "ruff check . && evil",
            "ruff check . ; evil",
            "ruff check . | evil",
            "ruff check . & evil",
            "ruff check `evil`",
            "ruff check $(evil)",
            "ruff check . > out.txt",
            "ruff check . < in.txt",
            "ruff check .\nevil",
        ],
    )
    def test_shell_metacharacters_rejected(self, command: str) -> None:
        assert is_shell_permitted("code-agent-v1", command) is False

    def test_shell_prefix_requires_whole_token(self) -> None:
        assert is_shell_permitted("code-agent-v1", "ruff checkevil") is False
        assert is_shell_permitted("code-agent-v1", "mypyx src") is False
        assert is_shell_permitted("code-agent-v1", "mypy src/ --ignore-missing-imports") is True

    def test_unbalanced_quote_rejected(self) -> None:
        assert is_shell_permitted("code-agent-v1", "ruff check 'x") is False


class TestPerActionCheck:
    def test_check_action_permitted(self) -> None:
        check_action("code-agent-v1", "FILE_WRITE_SOURCE", "poc/project/src/a.py")

    def test_project_directory_access_false_denied(self) -> None:
        # planner has project_directory_access=false in rbac_config.json
        with pytest.raises(RBACViolation, match="project directory"):
            check_permission("planner-agent-v1", "FILE_READ_SPEC", "poc/project/src/a.py")

    def test_project_directory_access_false_ok_elsewhere(self) -> None:
        check_permission("planner-agent-v1", "FILE_READ_SPEC", "poc/spec.md")

    def test_denial_is_audited(self, _isolated_audit_log: Path) -> None:
        with pytest.raises(RBACViolation):
            check_action(
                "planner-agent-v1", "SHELL_EXEC", "ruff check .", session_id="s1", task_id="t1"
            )
        events = json.loads(_isolated_audit_log.read_text())["events"]
        assert len(events) == 1
        assert events[0]["action_type"] == "RBAC_DENIED"
        assert events[0]["outcome"] == "DENIED"
        assert events[0]["session_id"] == "s1"

    def test_permitted_is_not_audited(self, _isolated_audit_log: Path) -> None:
        check_action("code-agent-v1", "FILE_WRITE_SOURCE")
        assert not _isolated_audit_log.exists()

    def test_config_is_cached_and_reloadable(self) -> None:
        from governance import identity

        first = identity.load_rbac_config()
        assert identity.load_rbac_config() is first
        assert identity.reload_rbac_config() is not first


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


class TestAuditHardening:
    def _log_n(self, n: int) -> None:
        from governance import audit as audit_mod
        from schemas.audit import ActionType, Outcome

        for i in range(n):
            audit_mod.log_event(
                session_id="s",
                agent_id="code-agent-v1",
                action_type=ActionType.FILE_WRITE,
                resource=f"f{i}",
                outcome=Outcome.SUCCESS,
            )

    def test_chain_links_and_verifies(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod

        self._log_n(3)
        events = json.loads(_isolated_audit_log.read_text())["events"]
        assert events[0]["prev_hash"] == audit_mod.GENESIS_HASH
        assert events[1]["prev_hash"] == events[0]["hash"]
        assert audit_mod.verify_chain() == []

    def test_tampering_detected(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod

        self._log_n(3)
        data = json.loads(_isolated_audit_log.read_text())
        data["events"][1]["resource"] = "tampered"
        _isolated_audit_log.write_text(json.dumps(data))
        assert any("hash mismatch" in e for e in audit_mod.verify_chain())

    def test_deleted_event_detected(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod

        self._log_n(3)
        data = json.loads(_isolated_audit_log.read_text())
        del data["events"][1]
        _isolated_audit_log.write_text(json.dumps(data))
        assert any("prev_hash mismatch" in e for e in audit_mod.verify_chain())

    def test_legacy_events_tolerated_before_chain(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod

        legacy = {
            "event_id": "evt_old",
            "session_id": "s",
            "agent_id": "a",
            "action_type": "FILE_READ",
            "resource": "r",
            "outcome": "SUCCESS",
            "timestamp": "2026-06-26T05:38:25.467280Z",
        }
        _isolated_audit_log.write_text(json.dumps({"log_version": "1.0.0", "events": [legacy]}))
        self._log_n(2)
        assert audit_mod.verify_chain() == []

    def test_extra_fields_and_sha(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod
        from schemas.audit import ActionType, Outcome

        event = audit_mod.log_event(
            session_id="s",
            agent_id="code-agent-v1",
            action_type=ActionType.FILE_WRITE,
            resource="r",
            outcome=Outcome.SUCCESS,
            model="m",
            input_tokens=5,
            output_tokens=7,
            prompt_sha256=audit_mod.sha256_hex("p"),
            response_sha256=audit_mod.sha256_hex("r"),
        )
        stored = json.loads(_isolated_audit_log.read_text())["events"][0]
        assert stored["model"] == "m"
        assert (stored["input_tokens"], stored["output_tokens"]) == (5, 7)
        assert stored["prompt_sha256"] == event.prompt_sha256 != stored["response_sha256"]

    def test_write_is_atomic_no_temp_left(self, _isolated_audit_log: Path) -> None:
        self._log_n(2)
        leftovers = [p.name for p in _isolated_audit_log.parent.iterdir() if p.suffix == ".tmp"]
        assert leftovers == []

    def test_failed_write_keeps_old_log(self, _isolated_audit_log: Path) -> None:
        self._log_n(1)
        before = _isolated_audit_log.read_text()
        with patch("governance.audit.os.replace", side_effect=OSError("boom")):
            with pytest.raises(OSError):
                self._log_n(1)
        assert _isolated_audit_log.read_text() == before

    def test_concurrent_writers_keep_chain_valid(self, _isolated_audit_log: Path) -> None:
        from concurrent.futures import ThreadPoolExecutor

        from governance import audit as audit_mod

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _: self._log_n(3), range(4)))
        assert len(json.loads(_isolated_audit_log.read_text())["events"]) == 12
        assert audit_mod.verify_chain() == []

    def test_log_escalation(self, _isolated_audit_log: Path) -> None:
        from governance import audit as audit_mod

        event = audit_mod.log_escalation(session_id="s", agent_id="orchestrator", task_id="t1")
        assert event.action_type.value == "ESCALATION"
        assert event.task_id == "t1"

    def test_print_log_writes_to_stdout(
        self, _isolated_audit_log: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from governance import audit as audit_mod

        self._log_n(2)
        audit_mod.print_log()
        out = capsys.readouterr().out
        assert out.count("code-agent-v1") == 2

    def test_main_prints_events_and_chain_verdict(
        self, _isolated_audit_log: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        from governance import audit as audit_mod

        self._log_n(1)
        assert audit_mod.main() == 0
        out = capsys.readouterr().out
        assert "code-agent-v1" in out and "audit chain: OK" in out


class TestShellRunner:
    def test_runs_without_shell_and_blocks_chaining(self, _isolated_audit_log: Path) -> None:
        from tools.shell import ShellCommandBlocked, run_command

        with patch("tools.shell.subprocess.run") as mock_run:
            mock_run.return_value.returncode = 0
            mock_run.return_value.stdout = ""
            mock_run.return_value.stderr = ""
            run_command("code-agent-v1", "s", "ruff check .")
            args, kwargs = mock_run.call_args
            assert args[0] == ["ruff", "check", "."]
            assert kwargs["shell"] is False
            with pytest.raises(ShellCommandBlocked):
                run_command("code-agent-v1", "s", "ruff check . && evil")
            assert mock_run.call_count == 1
