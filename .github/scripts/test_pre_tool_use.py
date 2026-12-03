"""Subprocess tests for .claude/hooks/pre_tool_use.py (run: pytest .github/scripts)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / ".claude" / "hooks" / "pre_tool_use.py"


def run_hook(
    event: dict[str, object], agent_id: str | None = None
) -> subprocess.CompletedProcess[str]:
    env = {k: v for k, v in os.environ.items() if k != "HARNESS_AGENT_ID"}
    env["CLAUDE_PROJECT_DIR"] = str(ROOT)
    if agent_id:
        env["HARNESS_AGENT_ID"] = agent_id
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event),
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )


def write(path: str, tool: str = "Write") -> dict[str, object]:
    return {"tool_name": tool, "tool_input": {"file_path": path}}


def bash(command: str) -> dict[str, object]:
    return {"tool_name": "Bash", "tool_input": {"command": command}}


@pytest.mark.parametrize("tool", ["Write", "Edit", "MultiEdit"])
def test_audit_log_always_denied(tool: str) -> None:
    r = run_hook(write("state/audit_log.json", tool))
    assert r.returncode == 2
    assert "audit_log" in r.stderr


def test_audit_log_absolute_and_dotdot_denied() -> None:
    assert run_hook(write(str(ROOT / "state" / "audit_log.json"))).returncode == 2
    assert run_hook(write("poc/project/../../state/audit_log.json")).returncode == 2


def test_audit_log_denied_for_agent_too() -> None:
    assert run_hook(write("state/audit_log.json"), "code-agent-v1").returncode == 2


def test_developer_session_can_edit_repo() -> None:
    assert run_hook(write("README.md")).returncode == 0


def test_agent_blocked_outside_project_dir() -> None:
    r = run_hook(write("README.md"), "code-agent-v1")
    assert r.returncode == 2
    assert "poc/project" in r.stderr


def test_agent_blocked_on_prefix_sibling() -> None:
    assert run_hook(write("poc/project2/x.py"), "code-agent-v1").returncode == 2


def test_agent_allowed_inside_project_dir() -> None:
    assert run_hook(write("poc/project/app/main.py"), "code-agent-v1").returncode == 0


def test_bash_redirect_to_audit_log_denied() -> None:
    assert run_hook(bash("echo x > state/audit_log.json")).returncode == 2


def test_bash_read_of_audit_log_allowed() -> None:
    assert run_hook(bash("cat state/audit_log.json")).returncode == 0


def test_bash_agent_write_outside_denied_inside_allowed() -> None:
    assert run_hook(bash("echo hi > README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("echo hi > poc/project/a.txt"), "code-agent-v1").returncode == 0


def test_garbage_input_does_not_block() -> None:
    r = subprocess.run(
        [sys.executable, str(HOOK)], input="not json", capture_output=True, text=True, check=False
    )
    assert r.returncode == 0


@pytest.mark.parametrize(
    "command",
    [
        "git status --short state/audit_log.json",
        "grep -n audit_log.json README.md",
        'echo "never edit state/audit_log.json" > notes.txt',
        "python -m json.tool state/audit_log.json",
        "git check-ignore -v state/audit_log.json",
        "sed -n 1,20p state/audit_log.json",
        "ls -l state/ && wc -c state/audit_log.json",
    ],
)
def test_bash_merely_mentioning_audit_log_is_allowed(command: str) -> None:
    assert run_hook(bash(command)).returncode == 0


@pytest.mark.parametrize(
    "command",
    [
        "cp x state/audit_log.json",
        "mv x state/audit_log.json",
        "cp -f x state/audit_log.json",
        "cp -t state x state/audit_log.json",
        "install -m 644 x state/audit_log.json",
        "echo hi >state/audit_log.json",
        "echo hi >>state/audit_log.json",
        "echo hi >| state/audit_log.json",
        "echo hi 2>state/audit_log.json",
        "echo hi > State/Audit_Log.json",
        "echo hi > state/../state/audit_log.json",
        "echo hi > state\\audit_log.json",
        'python -c "open(\'state/audit_log.json\',\'w\').write(\'\')"',
        "node -e \"require('fs').writeFileSync('state/audit_log.json','')\"",
        "perl -e 'open F,\">state/audit_log.json\"'",
        'powershell -c "Set-Content state/audit_log.json x"',
        "echo x | tee state/audit_log.json",
        "dd if=/dev/null of=state/audit_log.json",
        "truncate -s 0 state/audit_log.json",
        "sed -i s/a/b/ state/audit_log.json",
        "rm state/audit_log.json",
        "cd state && echo x > audit_log.json",
    ],
)
def test_bash_audit_log_write_bypasses_denied(command: str) -> None:
    assert run_hook(bash(command)).returncode == 2, command


@pytest.mark.parametrize(
    "path",
    [
        "State/Audit_Log.json",
        "state/../state/audit_log.json",
        "state\\audit_log.json",
        "./state/./audit_log.json",
    ],
)
def test_write_tool_path_normalisation_denied(path: str) -> None:
    assert run_hook(write(path)).returncode == 2


def test_notebook_edit_audit_log_denied_and_agent_scoped() -> None:
    nb = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "state/audit_log.json"}}
    assert run_hook(nb).returncode == 2
    other = {"tool_name": "NotebookEdit", "tool_input": {"notebook_path": "a.ipynb"}}
    assert run_hook(other).returncode == 0
    assert run_hook(other, "code-agent-v1").returncode == 2


def test_agent_redirect_without_whitespace_and_append_denied() -> None:
    assert run_hook(bash("echo x>README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("echo x>>README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("echo x >| README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("echo x 2>README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("echo x>poc/project/a.txt"), "code-agent-v1").returncode == 0
    assert run_hook(bash("make 2>&1"), "code-agent-v1").returncode == 0


def test_agent_cp_mv_destination_scoped() -> None:
    assert run_hook(bash("cp a poc/project/b"), "code-agent-v1").returncode == 0
    assert run_hook(bash("cp a README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("mv a README.md"), "code-agent-v1").returncode == 2
    assert run_hook(bash("cp -t . a"), "code-agent-v1").returncode == 2


def test_developer_session_redirect_outside_allowed() -> None:
    assert run_hook(bash("echo x>README.md")).returncode == 0


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        "cat state/audit_log.json | wc -l",
        "head -5 state/audit_log.json",
        'echo "see state/audit_log.json"',
        "python -m json.tool state/audit_log.json",
    ],
)
def test_more_read_only_commands_allowed(command: str) -> None:
    assert run_hook(bash(command)).returncode == 0, command


_AL = "state/audit_log.json"


@pytest.mark.parametrize(
    "command",
    [
        f"echo x > '//?/{ROOT.as_posix()}/{_AL}'",
        f'echo x > "\\\\?\\{ROOT}\\state\\audit_log.json"',
        f"git checkout HEAD -- {_AL}",
        f"git restore {_AL}",
        f"git rm -f {_AL}",
        f"git stash push -- {_AL}",
        f"git reset HEAD~1 -- {_AL}",
        "git clean -fdx state/ audit_log.json",
        "find state -name audit_log.json -delete",
        "find state -name 'audit_log.json' -exec rm {} ;",
        "copy NUL state\\audit_log.json",
        "xcopy /Y other.json state\\audit_log.json",
        "del state\\audit_log.json",
        "erase state\\audit_log.json",
        "move other.json state\\audit_log.json",
        "ren state\\audit_log.json x.json",
        "rm state/audit_l*",
        "rm state/audit_log.j?on",
        "rm state/audit_log.[j]son",
        "rm state/audit_log$X.json",
        "rm state/aud''it_log.json",
        'rm state/aud""it_log.json',
        "echo x > state/aud''it_log.json",
        "cd state && rm aud*",
    ],
)
def test_more_audit_write_vectors_denied(command: str) -> None:
    assert run_hook(bash(command)).returncode == 2, command


@pytest.mark.parametrize(
    "path",
    [
        f"//?/{ROOT.as_posix()}/{_AL}",
        f"\\\\?\\{ROOT}\\state\\audit_log.json",
        f"//./{ROOT.as_posix()}/{_AL}",
    ],
)
def test_device_prefix_paths_denied_for_write_tool(path: str) -> None:
    assert run_hook(write(path)).returncode == 2


@pytest.mark.parametrize(
    "command",
    [
        "python -m pytest tests -k audit_log.json",
        "python -m pytest tests -k 'audit_log.json and x'",
        'uv run python -m pytest -q -m "audit_log.json"',
        "python -m pytest -kaudit_log.json",
        "git status",
        f"git log --oneline -- {_AL}",
        f"git diff {_AL}",
        "git commit -m 'fix audit_log.json docs'",
        f"cat {_AL} | wc -l",
        f"grep -n x {_AL}",
        f"python -m json.tool {_AL}",
        "make audit",
        "uv run ruff check .",
        "uv run mypy .",
        "rm build/*.pyc",
    ],
)
def test_reads_and_dev_commands_still_allowed(command: str) -> None:
    assert run_hook(bash(command)).returncode == 0, command


def test_pytest_k_allowance_does_not_mask_a_real_write() -> None:
    chained = f"python -m pytest -k audit_log.json; rm {_AL}"
    assert run_hook(bash(chained)).returncode == 2
    py = "python -m pytest -k x && python -c \"open('state/audit_log.json','w')\""
    assert run_hook(bash(py)).returncode == 2
