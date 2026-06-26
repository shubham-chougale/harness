from __future__ import annotations

from pathlib import Path

_ROOT = Path(__file__).parent.parent
_SPEC_PATH = _ROOT / "poc" / "spec.md"
_AGENTS_MD_PATH = _ROOT / "AGENTS.md"
_CLAUDE_MD_PATH = _ROOT / "CLAUDE.md"


def load_context() -> dict[str, str]:
    """Load all runtime context files needed by agents at startup."""
    return {
        "spec": _read(_SPEC_PATH),
        "agents_md": _read(_AGENTS_MD_PATH),
        "claude_md": _read(_CLAUDE_MD_PATH) if _CLAUDE_MD_PATH.exists() else "",
    }


def _read(path: Path) -> str:
    if not path.exists():
        return f"(file not found: {path})"
    return path.read_text(encoding="utf-8")
