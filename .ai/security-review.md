# Security Review — Code Review Findings

**Review date:** 2026-06-26  
**Review scope:** Plan 001 (Scope Enforcer Wiring) implementation + code review  
**Review effort:** Maximum effort (10-angle analysis + 1-vote verification + sweep)

---

## Critical Findings (P0 — Ship Blockers)

### 1. Path Boundary Vulnerability: Prefix Confusion Attack

**File:** `guardrails/scope_enforcer.py` (lines 17-18)  
**Severity:** CRITICAL  
**Status:** NOT FIXED

**The bug:**
```python
if not str(resolved_target).startswith(str(resolved_boundary)):
    raise ScopeViolation(...)
```

This string prefix check is vulnerable to sibling directory escape:
- Boundary: `poc/project` → resolves to `/full/path/to/poc/project`
- Attack: `poc/project2/src/main.py` → resolves to `/full/path/to/poc/project2/src/main.py`
- Check: `/full/path/to/poc/project2/src/main.py`.startswith(`/full/path/to/poc/project`) **→ TRUE** ✅ (WRONG!)

An attacker writes files to `poc/project2/` directory, bypassing the boundary.

**Attack vectors:**
```python
# Model hallucinates sibling directory
{"path": "poc/project2/secrets.py", "content": "..."}  # ✅ Accepted (WRONG!)
{"path": "../project2/config.json", "content": "..."}  # ✅ Accepted (WRONG!)
```

**Fix:**
Replace string prefix with proper Path boundary check:
```python
def enforce_write_scope(agent_id: str, target_path: str | Path, allowed_dir: str) -> None:
    resolved_target = (_PROJECT_ROOT / target_path).resolve()
    resolved_boundary = (_PROJECT_ROOT / allowed_dir).resolve()
    
    # Use Path.relative_to() which raises ValueError if target is outside boundary
    try:
        resolved_target.relative_to(resolved_boundary)
    except ValueError:
        raise ScopeViolation(
            f"Agent '{agent_id}' cannot write to '{target_path}' — "
            f"outside allowed scope '{allowed_dir}'"
        )
```

**Test case needed:**
```python
def test_sibling_directory_escape_blocked(self) -> None:
    with pytest.raises(ScopeViolation):
        enforce_write_scope("code-agent-v1", "poc/project2/secrets.py", "poc/project")
```

---

## High-Severity Findings (P1 — Must Fix Before Phase 6)

### 2. CodeAgent: Unhandled KeyError on Malformed JSON

**File:** `agents/code_agent.py` (line 79)  
**Severity:** HIGH  
**Status:** NOT FIXED

**The bug:**
```python
parsed = json.loads(raw)  # Passes if valid JSON
# ... JSON parse error handled ...
self._write_files(parsed["files"], task_id)  # ← KeyError if "files" key missing
```

If LLM returns valid JSON but wrong schema:
```json
{
  "tasks": [{"task_id": "task_001", ...}]
}
```

Result: `parsed["files"]` raises `KeyError`, task crashes immediately with no retry.

**Attack/failure vectors:**
- Model hallucination: returns wrong JSON schema
- Model confusion: misunderstands the output format
- Result: Task dies, no error_feedback loop, no retry

**Fix:**
```python
try:
    parsed = json.loads(raw)
except json.JSONDecodeError as exc:
    # existing code
    ...

# Validate schema
if "files" not in parsed or not isinstance(parsed["files"], list):
    failure = f"Attempt {attempt}: invalid JSON schema — missing/non-list 'files' key"
    task.failure_log.append(failure)
    # retry or escalate logic
    ...

self._write_files(parsed["files"], task_id)
```

---

### 3. TestAgent: Unhandled KeyError on Malformed JSON

**File:** `agents/test_agent.py` (line 61)  
**Severity:** HIGH  
**Status:** NOT FIXED

Same as #2, but in TestAgent. No retry loop in TestAgent.run(), so KeyError immediately raises `RuntimeError` to pipeline.

**Fix:** Add schema validation before accessing `parsed["files"]`.

---

## Medium-Severity Findings (P2 — Fix Before Full Deployment)

### 4. CodeAgent: Unhandled KeyError on Missing File Fields

**File:** `agents/code_agent.py` (lines 140-141)  
**Severity:** MEDIUM  
**Status:** NOT FIXED

**The bug:**
```python
def _write_files(self, files: list[dict[str, str]], task_id: str) -> None:
    for file_spec in files:
        full_path = f"poc/project/{file_spec['path']}"  # ← KeyError if 'path' missing
        # ... scope check ...
        target.write_text(file_spec['content'], encoding="utf-8")  # ← KeyError if 'content' missing
```

LLM may output:
```json
{
  "files": [
    {"path": "src/main.py"},  // ← Missing 'content'
    {"content": "..."},       // ← Missing 'path'
    {"path": "src/config.json", "content": "...", "extra": "field"}  // ← Extra fields OK
  ]
}
```

Result: KeyError on line 140 or 141, task crashes.

**Fix:**
```python
for file_spec in files:
    if not isinstance(file_spec, dict) or "path" not in file_spec or "content" not in file_spec:
        failure = f"Attempt {attempt}: invalid file spec — missing 'path' or 'content'"
        task.failure_log.append(failure)
        # retry or escalate
        continue
    
    path = file_spec["path"]
    content = file_spec["content"]
    # ... rest of logic
```

---

### 5. TestAgent: Unhandled KeyError on Missing File Fields

**File:** `agents/test_agent.py` (lines 110-111)  
**Severity:** MEDIUM  
**Status:** NOT FIXED

Same pattern as #4, but in TestAgent._write_test_files().

---

### 6. Exception Handling Asymmetry

**File:** `agents/code_agent.py` (lines 78-103) vs `agents/test_agent.py` (lines 60-82)  
**Severity:** MEDIUM  
**Status:** NOT FIXED

**The asymmetry:**
- **CodeAgent**: Catches `ScopeViolation` in run() → retries up to max_attempts → escalates if exhausted
- **TestAgent**: Catches `ScopeViolation` in run() → immediately raises `RuntimeError` → no retry

Same error type, different handling. Inconsistency makes behavior unpredictable.

**Fix:** TestAgent should also retry on ScopeViolation (wrap in try/except like CodeAgent does).

---

### 7. RuntimeError Ambiguity in TestAgent

**File:** `agents/test_agent.py` (lines 60-82)  
**Severity:** MEDIUM  
**Status:** NOT FIXED

**The bug:**
```python
# Line 68-72: JSON parse error wrapped as RuntimeError
except json.JSONDecodeError as exc:
    raise RuntimeError(failure) from exc

# Line 79-82: ScopeViolation wrapped as RuntimeError
except ScopeViolation as exc:
    raise RuntimeError(failure) from exc

# Pipeline (orchestrator/pipeline.py line 106):
except RuntimeError:
    log.warning("pipeline.test_failed", task_id=task.task_id)
    continue  # ← All RuntimeErrors treated identically
```

Pipeline cannot distinguish:
- JSON was malformed (model bug)
- Path traversal blocked (security event)
- Pytest actually failed (code bug)

All look the same: `RuntimeError` from TestAgent.

**Fix:** Use distinct exception types or include error type in detail field for audit trail:
```python
except json.JSONDecodeError as exc:
    self.audit(..., detail=f"JSON_PARSE_ERROR: {exc}")
    raise RuntimeError(f"JSON_PARSE_ERROR: {failure}") from exc

except ScopeViolation as exc:
    self.audit(..., detail=f"SCOPE_VIOLATION: {exc}")
    raise RuntimeError(f"SCOPE_VIOLATION: {failure}") from exc
```

---

### 8. Missing Test Coverage: Sibling Directory Attack

**File:** `tests/test_guardrails.py`  
**Severity:** MEDIUM  
**Status:** NOT FIXED

**Current test (line 29):**
```python
def test_path_traversal_attack_raises(self) -> None:
    with pytest.raises(ScopeViolation):
        enforce_write_scope("code-agent-v1", "poc/project/../../.env", "poc/project/")
```

This catches `..` traversal but **not sibling directory escape** (Critical Finding #1).

**Missing tests:**
```python
def test_sibling_directory_escape_blocked(self) -> None:
    """Prefix confusion: poc/project2 should not bypass poc/project boundary."""
    with pytest.raises(ScopeViolation):
        enforce_write_scope("code-agent-v1", "poc/project2/secrets.py", "poc/project")

def test_deeply_nested_sibling_blocked(self) -> None:
    with pytest.raises(ScopeViolation):
        enforce_write_scope("code-agent-v1", "poc/project_old/src/main.py", "poc/project")
```

---

## Low-Severity Findings (P3 — Nice to Fix)

### 9. Code Duplication: Identical _write_files Methods

**File:** `agents/code_agent.py` (lines 127-150) and `agents/test_agent.py` (lines 96-120)  
**Severity:** LOW  
**Status:** NOT FIXED

Both methods are identical except for the boundary argument. Changes must be applied twice.

**Fix:** Extract common logic:
```python
# In a shared module (e.g., agents/base_agent.py or tools/filesystem.py)
def write_files_with_scope(
    agent_id: str,
    files: list[dict[str, str]],
    task_id: str,
    boundary: str,
    audit_fn,
    project_dir: Path,
) -> None:
    for file_spec in files:
        full_path = f"{boundary}/{file_spec['path']}" if boundary != "poc/project" else f"poc/project/{file_spec['path']}"
        # ... shared logic ...
```

---

### 10. Error Handler Duplication: JSON Parse Error Handling

**File:** `agents/code_agent.py` (lines 67-76) and `agents/test_agent.py` (lines 60-70)  
**Severity:** LOW  
**Status:** NOT FIXED

Both agents duplicate JSON parse error handling. Extract to helper.

---

## Summary Table

| # | Severity | File | Line | Issue | Fix Status |
|---|----------|------|------|-------|-----------|
| 1 | CRITICAL | guardrails/scope_enforcer.py | 17-18 | Path prefix confusion → sibling escape | NOT FIXED |
| 2 | HIGH | agents/code_agent.py | 79 | KeyError on missing 'files' key | NOT FIXED |
| 3 | HIGH | agents/test_agent.py | 61 | KeyError on missing 'files' key | NOT FIXED |
| 4 | MEDIUM | agents/code_agent.py | 140-141 | KeyError on missing 'path'/'content' | NOT FIXED |
| 5 | MEDIUM | agents/test_agent.py | 110-111 | KeyError on missing 'path'/'content' | NOT FIXED |
| 6 | MEDIUM | code_agent.py + test_agent.py | 78-103, 60-82 | Exception handling asymmetry | NOT FIXED |
| 7 | MEDIUM | agents/test_agent.py | 60-82 | RuntimeError masks root cause | NOT FIXED |
| 8 | MEDIUM | tests/test_guardrails.py | — | Missing sibling directory test | NOT FIXED |
| 9 | LOW | code_agent.py + test_agent.py | 127-150, 96-120 | Code duplication | NOT FIXED |
| 10 | LOW | code_agent.py + test_agent.py | 67-76, 60-70 | Error handler duplication | NOT FIXED |

---

## Next Steps

1. **P0:** Fix scope_enforcer.py prefix confusion (use Path.relative_to)
2. **P1:** Add schema validation for `parsed['files']` and `file_spec` dicts
3. **P2:** Fix exception asymmetry between agents
4. **P3:** Add sibling directory test + refactor duplication

All findings logged for Plan 002 and future sessions.
