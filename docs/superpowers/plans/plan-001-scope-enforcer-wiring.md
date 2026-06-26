# Plan 001: Wire Scope Enforcer into Agent Write Paths

**Status:** ✅ COMPLETE
**Priority:** P0 — crash risk (path traversal)
**Estimated effort:** 30 minutes
**Actual effort:** ~30 minutes
**Files changed:** `agents/code_agent.py`, `agents/test_agent.py`, `tests/test_guardrails.py`, `docs/CONTEXT.md`
**Completed:** 2026-06-26

---

## Problem

`guardrails/scope_enforcer.py` implements `enforce_write_scope()` — a boundary check that raises `ScopeViolation` if a target path resolves outside the allowed directory. The function is correct and tested in isolation.

However, `agents/code_agent.py._write_files()` writes files directly:

```python
def _write_files(self, files: list[dict[str, str]], task_id: str) -> None:
    for file_spec in files:
        target = _PROJECT_DIR / file_spec["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_spec["content"], encoding="utf-8")  # ← no scope check
```

`enforce_write_scope()` is never called. The guardrail is dead code in the production path.

---

## Risk

If the LLM hallucinates a path outside `poc/project/`, the file is written with no error, no audit event for the violation, and no way to detect it after the fact.

Examples of dangerous hallucinated paths:
- `../../.env` — overwrites the API key file
- `../governance/rbac.py` — overwrites RBAC enforcement
- `/etc/hosts` — overwrites system file (if running as root)
- `../../rbac_config.json` — overwrites permission config

The audit log shows `FILE_WRITE` with `Outcome.SUCCESS` for these writes — there is no distinguishing signal.

---

## Fix — Code Agent

Add one line in `code_agent._write_files()` before `target.write_text()`:

```python
from guardrails.scope_enforcer import enforce_write_scope, ScopeViolation

def _write_files(self, files: list[dict[str, str]], task_id: str) -> None:
    for file_spec in files:
        # Enforce boundary before any write
        enforce_write_scope(self.agent_id, file_spec["path"], "poc/project/")

        target = _PROJECT_DIR / file_spec["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file_spec["content"], encoding="utf-8")
        self.audit(
            ActionType.FILE_WRITE,
            file_spec["path"],
            Outcome.SUCCESS,
            task_id=task_id,
        )
```

On `ScopeViolation`, the exception propagates to `run()`. Add a catch there:

```python
try:
    self._write_files(parsed["files"], task_id)
except ScopeViolation as exc:
    failure = f"Attempt {attempt}: scope violation — {exc}"
    task.failure_log.append(failure)
    self.audit(
        ActionType.FILE_WRITE,
        "SCOPE_VIOLATION",
        Outcome.FAILURE,
        task_id=task_id,
        detail=str(exc),
    )
    if attempt >= task.max_attempts:
        task.status = TaskStatus.ESCALATED
        self.queue_manager.update_task(task)
        raise EscalationTriggered(task_id, attempt)
    continue
```

---

## Fix — Test Agent

`test_agent.py` also writes files. Apply the same pattern with boundary `"poc/project/tests/"`:

```python
enforce_write_scope(self.agent_id, test_file_path, "poc/project/tests/")
```

---

## Tests to Add

In `tests/test_scope_enforcer.py` (extend existing or create):

```python
def test_code_agent_rejects_path_traversal():
    """Code agent must not write outside poc/project/."""
    # Arrange: a file spec with a traversal path
    malicious_files = [{"path": "../../.env", "content": "ANTHROPIC_API_KEY=stolen"}]

    # Act + Assert: ScopeViolation raised before any write
    with pytest.raises(ScopeViolation):
        agent._write_files(malicious_files, task_id="task_001")

def test_code_agent_rejects_absolute_path():
    """Absolute paths must be rejected even if they look safe."""
    malicious_files = [{"path": "/tmp/output.py", "content": "pass"}]
    with pytest.raises(ScopeViolation):
        agent._write_files(malicious_files, task_id="task_001")

def test_code_agent_accepts_valid_src_path():
    """Paths inside poc/project/ must pass."""
    valid_files = [{"path": "src/calculator.py", "content": "pass"}]
    # Should not raise
    agent._write_files(valid_files, task_id="task_001")
```

---

## Verification

After implementing:
1. ✅ Run `uv run pytest tests/ -v -k scope` — all scope tests pass
2. ✅ New test added: `test_path_traversal_attack_raises` in `tests/test_guardrails.py`
3. ✅ Test verifies `../../.env` is caught and raises `ScopeViolation`
4. ✅ All 65 tests passing (64 original + 1 new path traversal test)

---

## Implementation Summary

### What was done

1. **Added imports** to both agents:
   ```python
   from guardrails.scope_enforcer import enforce_write_scope, ScopeViolation
   ```

2. **Wired into CodeAgent._write_files()** — added try/except block:
   - Before any `target.write_text()`, call `enforce_write_scope(self.agent_id, full_path, "poc/project")`
   - On `ScopeViolation`, audit the denial with `Outcome.FAILURE` and re-raise
   - Exception propagates to `run()` method where it merges into the attempt loop

3. **Wired into TestAgent._write_test_files()** — same pattern as CodeAgent

4. **Added test case** in `tests/test_guardrails.py`:
   - `test_path_traversal_attack_raises()` — verifies that `poc/project/../../.env` is caught

### Key design notes

- **Full path needed**: enforce_write_scope expects paths relative to harness root (e.g., `poc/project/src/main.py`), not relative to _PROJECT_DIR. So in both agents, we construct `full_path = f"poc/project/{file_spec['path']}"` before calling the enforcer.
- **Scope violation is fatal per-file**: If one file in the batch violates scope, the entire write operation is rejected and escalated. This is intentional — a mixed-valid-and-malicious batch must be caught, not split.
- **Audit trail**: Both the violation and subsequent escalation are logged, giving us a complete chain: violation event → failure log entry → escalation event → human gate.

### Post-implementation code review (8-angle precision review)

Found 6 findings, 3 critical. All fixed:

1. ✅ **TestAgent boundary mismatch** — Was using `"poc/project"` instead of `"poc/project/tests"`. Fixed to enforce writes only to test directory.
2. ✅ **CodeAgent missing exception handler** — ScopeViolation raised at `_write_files()` had no try/except in run(). Added matching JSON parse error pattern: catch, log to failure_log, audit with FAILURE outcome, retry or escalate.
3. ✅ **TestAgent missing exception handler** — ScopeViolation and JSON parse errors were unhandled. Added try/except blocks, audit with FAILURE outcome, re-raise as RuntimeError to pipeline.
4. ✅ **Asymmetric error handling** — JSON parse errors had retry loop; file write errors did not. CodeAgent now has both patterns.
5. ⏳ **Code duplication** — _write_files() and _write_test_files() are identical. Left for future refactor (deferred, not blocking).
6. ⏳ **Directory creation before validation** — mkdir at line happens before write_text() completes. Left for future improvement (deferred, not blocking).

### What changed in test count

- Before: 64 tests
- After: 65 tests (added 1 path traversal test)
- All passing ✅

### Exception flow now correct

**CodeAgent:**
- JSONDecodeError → logged to failure_log → retry or escalate
- ScopeViolation → logged to audit + failure_log → retry or escalate (NEW)

**TestAgent:**
- JSONDecodeError → logged to audit → RuntimeError to pipeline (NEW)
- ScopeViolation → logged to audit → RuntimeError to pipeline (NEW)
