from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from agents.code_agent import CodeAgent
from agents.planner_agent import PlannerAgent
from agents.reviewer_agent import ReviewerAgent
from orchestrator.task_queue import TaskQueueManager
from schemas.task import Task, TaskQueue, TaskStatus


def _make_queue(tmp_path: Path, tasks: list[Task] | None = None) -> TaskQueueManager:
    manager = TaskQueueManager(queue_path=tmp_path / "task_queue.json")
    manager.save(TaskQueue(session_id="sess_test", tasks=tasks or []))
    return manager


def _pending_task(task_id: str = "task_001") -> Task:
    return Task(
        task_id=task_id,
        milestone="milestone_1",
        title="Create main.py",
        description="Create a FastAPI app entry point.",
        acceptance_criteria=["src/main.py exists", "health endpoint returns 200"],
        status=TaskStatus.PENDING,
    )


# Patch target for audit: all agents call governance.audit.log_event via self.audit()
_AUDIT_PATCH = "governance.audit._save_log"


class TestPlannerAgent:
    def test_planner_writes_tasks_to_queue(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path)
        planner = PlannerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "tasks": [
                {
                    "task_id": "task_001",
                    "milestone": "milestone_1",
                    "title": "Repo setup",
                    "description": "Initialize project structure",
                    "acceptance_criteria": ["pyproject.toml exists"],
                    "dependencies": [],
                },
                {
                    "task_id": "task_002",
                    "milestone": "milestone_1",
                    "title": "README",
                    "description": "Create README.md",
                    "acceptance_criteria": ["README.md exists"],
                    "dependencies": ["task_001"],
                },
            ]
        })

        ctx = {"spec": "spec text", "agents_md": "ctx"}
        with patch("agents.planner_agent.call_model", return_value=model_response), \
             patch("agents.planner_agent.load_context", return_value=ctx), \
             patch(_AUDIT_PATCH):
            planner.run()

        queue = manager.load()
        assert len(queue.tasks) == 2
        assert queue.tasks[0].task_id == "task_001"
        assert queue.tasks[1].dependencies == ["task_001"]

    def test_planner_requires_file_read_spec_permission(self) -> None:
        from governance.rbac import check_permission
        check_permission("planner-agent-v1", "FILE_READ_SPEC")

    def test_planner_cannot_write_source(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("planner-agent-v1", "FILE_WRITE_SOURCE")


class TestCodeAgent:
    def test_code_agent_sets_code_complete_on_success(self, tmp_path: Path) -> None:
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "src/main.py", "content": "# main\napp = None\n"}]
        })

        with patch("agents.code_agent.call_model", return_value=model_response), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.code_agent.run_command", return_value=(0, "", "")), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.CODE_COMPLETE

    def test_code_agent_escalates_after_max_attempts(self, tmp_path: Path) -> None:
        from guardrails.failure_tracker import EscalationTriggered
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        with patch("agents.code_agent.call_model", return_value="not json at all"), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            with pytest.raises(EscalationTriggered):
                agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.ESCALATED

    def test_code_agent_retries_on_lint_failure_then_succeeds(self, tmp_path: Path) -> None:
        task = _pending_task()
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "src/main.py", "content": "app = None\n"}]
        })

        # First shell call fails lint, second succeeds
        with patch("agents.code_agent.call_model", return_value=model_response), \
             patch("agents.code_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.code_agent.run_command", side_effect=[
                 (1, "", "E501 line too long"),  # lint fail attempt 1
                 (1, "", "error: type mismatch"),  # type fail attempt 1
                 (0, "", ""),  # lint pass attempt 2
                 (0, "", ""),  # type pass attempt 2
             ]), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.CODE_COMPLETE

    def test_code_agent_cannot_write_tests(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("code-agent-v1", "FILE_WRITE_TESTS")


class TestTestAgent:
    def test_test_agent_marks_tests_passed_on_success(self, tmp_path: Path) -> None:
        from agents.test_agent import TestAgent as HarnessTestAgent
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.CODE_COMPLETE,
        )
        manager = _make_queue(tmp_path, [task])
        agent = HarnessTestAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "tests/test_main.py", "content": "def test_ok(): pass\n"}]
        })

        with patch("agents.test_agent.call_model", return_value=model_response), \
             patch("agents.test_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.test_agent.run_command", return_value=(0, "1 passed", "")), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.TESTS_PASSED

    def test_test_agent_raises_on_pytest_failure(self, tmp_path: Path) -> None:
        from agents.test_agent import TestAgent as HarnessTestAgent
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.CODE_COMPLETE,
        )
        manager = _make_queue(tmp_path, [task])
        agent = HarnessTestAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "files": [{"path": "tests/test_main.py", "content": "def test_fail(): assert False\n"}]
        })

        with patch("agents.test_agent.call_model", return_value=model_response), \
             patch("agents.test_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch("agents.test_agent.run_command", return_value=(1, "", "AssertionError")), \
             patch(_AUDIT_PATCH):
            with pytest.raises(RuntimeError, match="Tests failed"):
                agent.run("task_001")

    def test_pytest_runs_in_project_dir_with_spaces(self, tmp_path: Path) -> None:
        """The project dir contains spaces ("personal projects"): real pytest must still run."""
        import shutil

        if shutil.which("pytest") is None:
            pytest.skip("pytest executable not on PATH")
        from agents.test_agent import TestAgent as HarnessTestAgent

        project = tmp_path / "personal projects" / "poc project"
        project.mkdir(parents=True)
        task = Task(
            task_id="task_001", milestone="m1", title="T", description="d",
            acceptance_criteria=["a"], status=TaskStatus.CODE_COMPLETE,
        )
        manager = _make_queue(tmp_path, [task])
        agent = HarnessTestAgent(session_id="sess_test", queue_manager=manager)
        resp = json.dumps({"files": [
            {"path": "tests/test_spaces.py", "content": "def test_ok():\n    assert 1 + 1 == 2\n"}
        ]})
        with patch("agents.test_agent._PROJECT_DIR", project), \
             patch("agents.test_agent.call_model", return_value=resp), \
             patch("agents.test_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")
        saved = manager.load().tasks[0]
        assert saved.status == TaskStatus.TESTS_PASSED
        assert saved.test_output is not None and "1 passed" in saved.test_output

    def test_test_agent_cannot_modify_source(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("test-agent-v1", "FILE_WRITE_SOURCE")


class TestReviewerAgent:
    def test_reviewer_sets_review_passed(self, tmp_path: Path) -> None:
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.TESTS_PASSED,
        )
        manager = _make_queue(tmp_path, [task])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "passed": True,
            "issues": [],
            "recommendations": ["Add type hints"],
        })

        with patch("agents.reviewer_agent.call_model", return_value=model_response), \
             patch("agents.reviewer_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.REVIEW_PASSED
        notes = queue.tasks[0].review_notes
        assert notes is not None
        assert notes["passed"] is True

    def test_reviewer_sets_pending_on_critical_issue(self, tmp_path: Path) -> None:
        task = Task(
            task_id="task_001", milestone="m1", title="T",
            description="d", acceptance_criteria=["a"],
            status=TaskStatus.TESTS_PASSED,
        )
        manager = _make_queue(tmp_path, [task])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)

        model_response = json.dumps({
            "passed": False,
            "issues": [{"severity": "critical", "location": "src/main.py:10",
                         "description": "Hardcoded secret"}],
            "recommendations": [],
        })

        with patch("agents.reviewer_agent.call_model", return_value=model_response), \
             patch("agents.reviewer_agent.load_context", return_value={"agents_md": "ctx"}), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")

        queue = manager.load()
        assert queue.tasks[0].status == TaskStatus.PENDING

    def test_reviewer_cannot_run_shell(self) -> None:
        from governance.rbac import RBACViolation, check_permission
        with pytest.raises(RBACViolation):
            check_permission("reviewer-agent-v1", "SHELL_EXEC")


# ---------------------------------------------------------------------------
# Gap-analysis hardening tests
# ---------------------------------------------------------------------------
from agents.errors import ErrorCategory, HarnessError  # noqa: E402
from agents.retry import call_with_retry, parse_model  # noqa: E402
from agents.snapshot import build_snapshot  # noqa: E402
from agents.test_agent import TestAgent as _TestAgent  # noqa: E402
from schemas.outputs import CoderOutput, PlannerOutput, ReviewerOutput  # noqa: E402

_CTX = {"agents_md": "ctx", "spec": "s"}


def _plan(tasks: list[dict[str, object]]) -> str:
    base = {"milestone": "milestone_1", "title": "t", "description": "d",
            "acceptance_criteria": ["a"], "dependencies": []}
    return json.dumps({"tasks": [{**base, **t} for t in tasks]})


class TestOutputModels:
    def test_coder_output_rejects_missing_files(self) -> None:
        with pytest.raises(HarnessError) as ei:
            parse_model('{"files": []}', CoderOutput)
        assert ei.value.category == ErrorCategory.MODEL_OUTPUT

    def test_planner_rejects_unknown_dependency(self) -> None:
        with pytest.raises(HarnessError, match="unknown task ids"):
            parse_model(_plan([{"task_id": "task_001", "dependencies": ["task_009"]}]),
                        PlannerOutput)

    def test_planner_rejects_cycle(self) -> None:
        raw = _plan([{"task_id": "task_001", "dependencies": ["task_002"]},
                     {"task_id": "task_002", "dependencies": ["task_001"]}])
        with pytest.raises(HarnessError, match="cycle"):
            parse_model(raw, PlannerOutput)

    def test_planner_rejects_id_gap(self) -> None:
        with pytest.raises(HarnessError, match="sequential"):
            parse_model(_plan([{"task_id": "task_002"}]), PlannerOutput)

    def test_reviewer_passed_with_critical_is_invalid(self) -> None:
        raw = json.dumps({"passed": True, "issues": [
            {"severity": "critical", "location": "x", "description": "bad"}]})
        with pytest.raises(HarnessError):
            parse_model(raw, ReviewerOutput)


class TestRetryHelper:
    def test_feeds_specific_error_back_then_succeeds(self) -> None:
        prompts: list[str] = []
        replies = iter(["not json", '{"files": [{"path": "a.py", "content": ""}]}'])

        def call(msg: str) -> str:
            prompts.append(msg)
            return next(replies)

        out = call_with_retry(call, "base", CoderOutput, max_attempts=3)
        assert out.files[0].path == "a.py"
        assert "<error_feedback>" not in prompts[0]
        assert "<error_feedback>" in prompts[1] and "JSON parse error" in prompts[1]

    def test_exhaustion_raises_non_retryable_structured_error(self) -> None:
        with pytest.raises(HarnessError) as ei:
            call_with_retry(lambda m: "garbage", "base", CoderOutput, max_attempts=2)
        assert ei.value.retryable is False
        assert ei.value.category == ErrorCategory.MODEL_OUTPUT


class TestPlannerRobustness:
    def test_malformed_output_raises_harness_error_not_json_error(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path)
        planner = PlannerAgent(session_id="sess_test", queue_manager=manager)
        with patch("agents.planner_agent.call_model", return_value="oops"), \
             patch("agents.planner_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH):
            with pytest.raises(HarnessError) as ei:
                planner.run()
        assert ei.value.retryable is False

    def test_planner_retries_with_feedback(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path)
        planner = PlannerAgent(session_id="sess_test", queue_manager=manager)
        seen: list[str] = []
        replies = iter(["oops", _plan([{"task_id": "task_001"}])])

        def fake(**kw: str) -> str:
            seen.append(kw["user_message"])
            return next(replies)

        with patch("agents.planner_agent.call_model", side_effect=fake), \
             patch("agents.planner_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH):
            planner.run()
        assert "<error_feedback>" in seen[1]
        assert len(manager.load().tasks) == 1

    def test_milestone_not_in_spec_is_rejected(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path)
        planner = PlannerAgent(session_id="sess_test", queue_manager=manager)
        raw = _plan([{"task_id": "task_001", "milestone": "milestone_99"}])
        with patch("agents.planner_agent.call_model", return_value=raw), \
             patch("agents.planner_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH):
            with pytest.raises(HarnessError, match="milestones not in the spec"):
                planner.run()


class TestPreconditions:
    def test_code_agent_rejects_done_task(self, tmp_path: Path) -> None:
        task = _pending_task()
        task.status = TaskStatus.DONE
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)
        with patch(_AUDIT_PATCH), pytest.raises(HarnessError) as ei:
            agent.run("task_001")
        assert ei.value.category == ErrorCategory.PRECONDITION

    def test_reviewer_rejects_task_without_passing_tests(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path, [_pending_task()])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)
        with patch(_AUDIT_PATCH), pytest.raises(HarnessError) as ei:
            agent.run("task_001")
        assert ei.value.category == ErrorCategory.PRECONDITION


class TestCodePromptReentry:
    def test_human_notes_and_prior_failures_in_prompt(self, tmp_path: Path) -> None:
        task = _pending_task()
        task.human_notes = "use FastAPI lifespan"
        task.failure_log = ["pytest failed: boom"]
        manager = _make_queue(tmp_path, [task])
        agent = CodeAgent(session_id="sess_test", queue_manager=manager)
        resp = json.dumps({"files": [{"path": "src/main.py", "content": "x = 1\n"}]})
        with patch("agents.code_agent.call_model", return_value=resp) as cm, \
             patch("agents.code_agent.load_context", return_value=_CTX), \
             patch("agents.code_agent.run_command", return_value=(0, "", "")), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")
        msg = cm.call_args.kwargs["user_message"]
        assert "<human_notes>\nuse FastAPI lifespan" in msg
        assert "pytest failed: boom" in msg


class TestTestAgentBudget:
    def _run(self, tmp_path: Path, test_attempts: int) -> tuple[TaskQueueManager, HarnessError]:
        task = Task(task_id="task_001", milestone="m1", title="T", description="d",
                    acceptance_criteria=["a"], status=TaskStatus.CODE_COMPLETE,
                    test_attempts=test_attempts)
        manager = _make_queue(tmp_path, [task])
        agent = _TestAgent(session_id="sess_test", queue_manager=manager)
        files = [{"path": "tests/test_x.py", "content": "def test_a(): pass\n"}]
        resp = json.dumps({"files": files})
        with patch("agents.test_agent.call_model", return_value=resp), \
             patch("agents.test_agent.load_context", return_value=_CTX), \
             patch("agents.test_agent.run_command", return_value=(1, "", "fail")), \
             patch(_AUDIT_PATCH), pytest.raises(HarnessError) as ei:
            agent.run("task_001")
        return manager, ei.value

    def test_failure_with_budget_is_retryable_and_pending(self, tmp_path: Path) -> None:
        manager, err = self._run(tmp_path, 0)
        assert err.retryable is True
        t = manager.load().tasks[0]
        assert t.status == TaskStatus.PENDING and t.test_attempts == 1

    def test_exhausted_budget_escalates(self, tmp_path: Path) -> None:
        manager, err = self._run(tmp_path, 2)
        assert err.retryable is False
        assert manager.load().tasks[0].status == TaskStatus.ESCALATED

    def test_timeout_becomes_harness_error(self, tmp_path: Path) -> None:
        import subprocess
        task = Task(task_id="task_001", milestone="m1", title="T", description="d",
                    acceptance_criteria=["a"], status=TaskStatus.CODE_COMPLETE)
        manager = _make_queue(tmp_path, [task])
        agent = _TestAgent(session_id="sess_test", queue_manager=manager)
        resp = json.dumps({"files": [{"path": "tests/test_x.py", "content": "x\n"}]})
        with patch("agents.test_agent.call_model", return_value=resp), \
             patch("agents.test_agent.load_context", return_value=_CTX), \
             patch("agents.test_agent.run_command",
                   side_effect=subprocess.TimeoutExpired("pytest", 1)), \
             patch(_AUDIT_PATCH), pytest.raises(HarnessError, match="timed out"):
            agent.run("task_001")


class TestReviewerBudgetAndContext:
    def _task(self, review_attempts: int) -> Task:
        return Task(task_id="task_001", milestone="m1", title="T", description="DESC-XYZ",
                    acceptance_criteria=["a"], status=TaskStatus.TESTS_PASSED,
                    review_attempts=review_attempts,
                    test_output="3 passed TESTOUT")

    def _fail_resp(self) -> str:
        return json.dumps({"passed": False, "issues": [
            {"severity": "critical", "location": "a:1", "description": "bad"}]})

    def test_prompt_has_description_and_test_output(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path, [self._task(0)])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)
        with patch("agents.reviewer_agent.call_model", return_value=self._fail_resp()) as cm, \
             patch("agents.reviewer_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH):
            agent.run("task_001")
        msg = cm.call_args.kwargs["user_message"]
        assert "DESC-XYZ" in msg and "TESTOUT" in msg
        t = manager.load().tasks[0]
        assert t.review_attempts == 1 and t.status == TaskStatus.PENDING

    def test_exhausted_review_budget_escalates(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path, [self._task(2)])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)
        with patch("agents.reviewer_agent.call_model", return_value=self._fail_resp()), \
             patch("agents.reviewer_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH), pytest.raises(HarnessError) as ei:
            agent.run("task_001")
        assert ei.value.category == ErrorCategory.REVIEW_FAILURE
        assert manager.load().tasks[0].status == TaskStatus.ESCALATED

    def test_malformed_review_raises_structured_error(self, tmp_path: Path) -> None:
        manager = _make_queue(tmp_path, [self._task(0)])
        agent = ReviewerAgent(session_id="sess_test", queue_manager=manager)
        with patch("agents.reviewer_agent.call_model", return_value="not json"), \
             patch("agents.reviewer_agent.load_context", return_value=_CTX), \
             patch(_AUDIT_PATCH), pytest.raises(HarnessError):
            agent.run("task_001")


class TestSnapshot:
    def test_caps_per_file_and_total(self, tmp_path: Path) -> None:
        (tmp_path / "a.py").write_text("x" * 500)
        (tmp_path / "b.py").write_text("y" * 100)
        (tmp_path / "c.py").write_text("z" * 100)
        text, stats = build_snapshot(tmp_path, include_tests=True, empty_text="-",
                                     max_file_bytes=200, max_total_bytes=350)
        assert stats.truncated == ["a.py"]
        assert stats.included == ["a.py", "b.py"] and stats.omitted == ["c.py"]
        assert "omitted for size: c.py" in text


class TestClientConfig:
    def test_command_has_schema_turns_and_env_model(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from tools.anthropic_client import _build_command
        from tools.config import harness_model
        monkeypatch.setenv("HARNESS_MODEL", "my-model")
        cmd = _build_command("p.txt", harness_model(), {"type": "object"}, 4)
        assert cmd[cmd.index("--model") + 1] == "my-model"
        assert cmd[cmd.index("--max-turns") + 1] == "4"
        assert cmd[cmd.index("--json-schema") + 1] == '{"type": "object"}'

    def test_structured_output_preferred(self) -> None:
        from tools.anthropic_client import _result_text
        out = json.dumps([{"type": "system"},
                          {"type": "result", "result": "x", "structured_output": {"a": 1}}])
        assert json.loads(_result_text(out)) == {"a": 1}

    def test_max_attempts_env(self, monkeypatch: pytest.MonkeyPatch) -> None:
        from tools.config import harness_max_attempts
        monkeypatch.setenv("HARNESS_MAX_ATTEMPTS", "5")
        assert harness_max_attempts() == 5
        monkeypatch.setenv("HARNESS_MAX_ATTEMPTS", "zero")
        assert harness_max_attempts() == 3


class TestHumanGateOverride:
    def _gate(
        self, tmp_path: Path, notes: dict[str, object] | None
    ) -> tuple[object, TaskQueueManager]:
        from agents.human_gate import HumanGate
        task = Task(task_id="task_001", milestone="m1", title="T", description="d",
                    acceptance_criteria=["a"], status=TaskStatus.PENDING, review_notes=notes)
        manager = _make_queue(tmp_path, [task])
        return HumanGate("sess_test", manager), manager

    def test_failed_review_blocks_approve_without_reason(self, tmp_path: Path) -> None:
        gate, manager = self._gate(tmp_path, {"passed": False})
        inputs = iter(["APPROVE", "", "STOP"])  # approve, blank reason, then stop
        with patch("builtins.input", side_effect=lambda *_: next(inputs)), \
             patch("agents.human_gate._project_diff", return_value=""), \
             patch(_AUDIT_PATCH):
            decision = gate.pr_review("task_001")  # type: ignore[attr-defined]
        assert decision.value == "STOP"
        assert manager.load().tasks[0].pr_approved is False

    def test_override_with_reason_allows_approve(self, tmp_path: Path) -> None:
        gate, manager = self._gate(tmp_path, {"passed": False})
        inputs = iter(["APPROVE", "known false positive"])
        with patch("builtins.input", side_effect=lambda *_: next(inputs)), \
             patch("agents.human_gate._project_diff", return_value=""), \
             patch(_AUDIT_PATCH):
            gate.pr_review("task_001")  # type: ignore[attr-defined]
        t = manager.load().tasks[0]
        assert t.pr_approved and t.review_notes["override_reason"] == "known false positive"  # type: ignore[index]

    def test_passed_review_approves_without_prompt(self, tmp_path: Path) -> None:
        gate, manager = self._gate(tmp_path, {"passed": True})
        with patch("builtins.input", side_effect=["APPROVE"]), \
             patch("agents.human_gate._project_diff", return_value=""), \
             patch(_AUDIT_PATCH):
            gate.pr_review("task_001")  # type: ignore[attr-defined]
        assert manager.load().tasks[0].pr_approved
