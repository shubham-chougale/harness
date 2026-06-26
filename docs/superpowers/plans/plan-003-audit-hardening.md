# Plan 003: Audit Log Immutability

**Status:** NOT DONE
**Priority:** P2 — SOC 2 compliance gap
**Estimated effort:** 2–3 hours
**Files changed:** `governance/audit.py`, `state/audit_log.json` → `state/audit_log.jsonl`

---

## Problem

`governance/audit.py` writes events using a load→append→save pattern:

```python
def log_event(...) -> None:
    existing = json.loads(path.read_text()) if path.exists() else []
    existing.append(event.model_dump())
    path.write_text(json.dumps(existing, indent=2))
```

This is not immutable in any meaningful sense:
1. **Rewritable** — any process with write access can overwrite the file with a modified history
2. **Not append-only** — the file is fully rewritten on every event (load + write)
3. **No integrity verification** — there is no way to detect after the fact if an entry was modified or deleted
4. **No file locking** — concurrent pipeline runs would interleave writes and corrupt the JSON array
5. **Crash-unsafe** — a crash between read and write loses the last event

---

## Approach A: Hash-Chained JSON Array (Minimal Change)

Keep the current `audit_log.json` format but add a `prev_hash` field to each entry containing `sha256` of the previous entry's JSON string.

```python
import hashlib, json

def compute_hash(entry: dict) -> str:
    serialized = json.dumps(entry, sort_keys=True)
    return hashlib.sha256(serialized.encode()).hexdigest()

# When appending:
prev_hash = compute_hash(existing[-1]) if existing else "genesis"
event_dict = event.model_dump()
event_dict["prev_hash"] = prev_hash
existing.append(event_dict)
```

To verify integrity: walk the log, recompute each `prev_hash`, and check it matches the previous entry's hash.

**Pros:** Minimal code change, backward-compatible format.
**Cons:** Still rewrites the full file on every append. Still has no file locking. Concurrent writes still corrupt.

---

## Approach B: JSONL Append-Only File (Recommended)

Switch to JSONL format: one JSON object per line, opened in append mode. The OS-level append is atomic for small writes on most filesystems.

```python
from pathlib import Path
import json, fcntl  # fcntl is Unix-only; use msvcrt.locking on Windows

AUDIT_LOG = Path("state/audit_log.jsonl")

def log_event(event: AuditEvent) -> None:
    line = json.dumps(event.model_dump(mode="json"), separators=(",", ":")) + "\n"
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(line)
```

Add hash-chaining: each entry's hash is computed from its own content (not the previous entry), and the previous entry's hash is stored in the new entry:

```python
def log_event(event: AuditEvent) -> None:
    event_dict = event.model_dump(mode="json")

    # Read last line to get prev_hash
    prev_hash = _read_last_hash()
    event_dict["prev_hash"] = prev_hash
    event_dict["self_hash"] = _compute_hash(event_dict)

    line = json.dumps(event_dict, separators=(",", ":")) + "\n"
    with AUDIT_LOG.open("a", encoding="utf-8") as f:
        f.write(line)

def _read_last_hash() -> str:
    if not AUDIT_LOG.exists():
        return "genesis"
    # Read only the last line — efficient for large logs
    last_line = ""
    with AUDIT_LOG.open("r", encoding="utf-8") as f:
        for last_line in f:
            pass
    if not last_line.strip():
        return "genesis"
    return json.loads(last_line).get("self_hash", "genesis")
```

**Pros:**
- Append-only at OS level — no full rewrite
- Each entry is self-contained — a partial write appends an incomplete line, easily detected
- JSONL is queryable with standard tools (`jq`, `grep`, pandas)
- Hash chain allows integrity verification without rewriting

**Cons:**
- `_read_last_hash()` reads the last line on every write (acceptable for POC volume)
- File locking still needed for concurrent writes (add `fcntl.flock` on Unix, or accept single-process constraint)

---

## Migration Plan

1. Write a migration script `scripts/migrate_audit_log.py`:
   - Load existing `state/audit_log.json` (JSON array)
   - For each entry, compute `self_hash` and `prev_hash`
   - Write to `state/audit_log.jsonl` in JSONL format
   - Rename `audit_log.json` to `audit_log.json.bak`

2. Update `governance/audit.py` to write JSONL

3. Update any code that reads the audit log (reviewer_agent reads it) to parse JSONL:
   ```python
   events = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
   ```

4. Add an integrity verification script `scripts/verify_audit_integrity.py`:
   - Walk `audit_log.jsonl`
   - Recompute each `self_hash`
   - Verify each `prev_hash` matches the previous entry's `self_hash`
   - Report any gaps or mismatches

5. Update tests that assert on `state/audit_log.json` format

---

## Verification

After implementing:
1. Run the pipeline for a short task
2. Inspect `state/audit_log.jsonl` — each line should be valid JSON with `self_hash` and `prev_hash`
3. Run `scripts/verify_audit_integrity.py` — should report 0 violations
4. Manually edit one line in `audit_log.jsonl` — integrity check should detect it
5. Confirm `ReviewerAgent` still reads the audit log correctly (JSONL format)
