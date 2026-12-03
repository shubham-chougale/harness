"""Size-limited source snapshots for Test and Reviewer prompts (gap 5.3)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import structlog

log = structlog.get_logger()

MAX_FILE_BYTES = 20_000
MAX_TOTAL_BYTES = 100_000
_SKIP_DIRS = {"__pycache__", "node_modules", "venv", "site-packages"}


@dataclass
class SnapshotStats:
    included: list[str] = field(default_factory=list)
    truncated: list[str] = field(default_factory=list)
    omitted: list[str] = field(default_factory=list)

    def summary(self) -> str:
        return (
            f"included={len(self.included)} truncated={len(self.truncated)} "
            f"omitted={len(self.omitted)}"
        )


def _candidates(project_dir: Path, include_tests: bool) -> list[Path]:
    out = []
    for p in sorted(project_dir.rglob("*.py")):
        rel = p.relative_to(project_dir)
        if any(part.startswith(".") or part in _SKIP_DIRS for part in rel.parts):
            continue
        if not include_tests and "tests" in rel.parts:
            continue
        out.append(p)
    return out


def build_snapshot(
    project_dir: Path,
    *,
    include_tests: bool,
    empty_text: str,
    max_file_bytes: int = MAX_FILE_BYTES,
    max_total_bytes: int = MAX_TOTAL_BYTES,
) -> tuple[str, SnapshotStats]:
    """Concatenate .py files with per-file and total caps; log what was sent."""
    stats = SnapshotStats()
    if not project_dir.exists():
        return empty_text, stats
    parts: list[str] = []
    total = 0
    for p in _candidates(project_dir, include_tests):
        rel = p.relative_to(project_dir).as_posix()
        text = p.read_text(encoding="utf-8")
        if len(text) > max_file_bytes:
            text = text[:max_file_bytes] + f"\n... [truncated: file exceeds {max_file_bytes} bytes]"
            stats.truncated.append(rel)
        if total + len(text) > max_total_bytes:
            stats.omitted.append(rel)
            continue
        total += len(text)
        stats.included.append(rel)
        parts.append(f"=== {rel} ===\n{text}")
    if stats.omitted:
        parts.append(f"(omitted for size: {', '.join(stats.omitted)})")
    log.info(
        "snapshot.built",
        included=stats.included,
        truncated=stats.truncated,
        omitted=stats.omitted,
        bytes=total,
    )
    return ("\n\n".join(parts) if parts else empty_text), stats
