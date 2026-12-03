"""PreToolUse hook: protect the audit log and (for harness agents) confine writes.

Reads the Claude Code hook event as JSON on stdin. Exit code 2 blocks the tool call
and feeds stderr back to the model. Exit code 0 allows it.

Rules:
  * Any write to state/audit_log.json is ALWAYS denied (case-insensitive, normalised
    paths, redirects, cp/mv/install, and any command naming it together with an
    interpreter or write verb such as python, tee, dd, sed -i, rm).
  * When HARNESS_AGENT_ID is set, writes outside poc/project/ are denied too.
    Ordinary developer sessions (variable unset) may edit the rest of the repo.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import sys
from pathlib import Path

AUDIT_LOG = "state/audit_log.json"
ALLOWED_DIR = "poc/project"
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
_PATH_KEYS = ("file_path", "notebook_path", "path")
_MENTION = re.compile(r"audit_log\.json", re.IGNORECASE)
# Redirects: >, >>, >|, 2>, &> with or without whitespace; never the fd-dup form (>&2).
_REDIRECT = re.compile(r"(?:\d*|&)>>?\|?\s*(?!&)(\"[^\"]*\"|'[^']*'|[^\s;&|<>]+)")
_NOT_PRECEDED = r"(?<![\w.-])"
_WRITE_VERBS = re.compile(
    _NOT_PRECEDED
    + r"(tee|dd|truncate|cp|mv|rm|install|ln|rsync|set-content|out-file|add-content|"
    r"clear-content|remove-item|copy-item|move-item|new-item|writeall\w*|"
    r"copy|xcopy|robocopy|del|erase|move|rename|ren|"
    r"git(?:\s+-\S+)*\s+(?:checkout|restore|rm|stash|reset|clean)|"
    r"find\b[^;&|]*?\s-(?:delete|exec|execdir|fprint\w*)|"
    r"sed\b[^;&|]*?\s(?:-[a-zA-Z]*i|--in-place))"
    r"(?![\w-])",
    re.IGNORECASE,
)
_INTERPRETERS = re.compile(
    _NOT_PRECEDED
    + r"(python[\d.]*|py|node|nodejs|deno|bun|perl|ruby|php|powershell|pwsh|cmd|bash|sh)"
    r"(?:\.exe)?(?![\w-])",
    re.IGNORECASE,
)
_READ_ONLY_PY = re.compile(r"-m\s+json\.tool\b")
_PYTEST_FILTER = re.compile(
    r"(pytest\b[^;&|\n]*?)\s-[km]\s*(?:\"[^\"]*\"|'[^']*'|\S+)", re.IGNORECASE
)
_STATE_MENTION = re.compile(r"audit_|\bstate\b", re.IGNORECASE)
_OBFUSCATED = re.compile(r"[*?\[\]$`]|[\"']")
_SEGMENT_SPLIT = re.compile(r"&&|\|\||[;|\n]")


def _project_root() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd()).resolve()


def _is_abs(p: str) -> bool:
    return p.startswith("/") or re.match(r"[A-Za-z]:/", p) is not None


def _rel(path_str: str, root: Path) -> str:
    """Normalised forward-slash path relative to root (absolute if outside).

    Separators are unified, ``..`` resolved, NTFS trailing dots/spaces and ``::$DATA``
    stripped. Case is preserved; callers compare case-insensitively.
    """
    norm = path_str.replace("\\", "/")
    norm = re.sub(r"^//[?.]/(?:UNC/)?", "", norm)  # Win32 device prefixes
    norm = re.sub(r"::\$\w+$", "", norm)
    root_posix = root.as_posix().rstrip("/")
    if not _is_abs(norm):
        norm = root_posix + "/" + norm
    norm = posixpath.normpath(norm).rstrip(". ")
    if norm.lower().startswith(root_posix.lower() + "/"):
        return norm[len(root_posix) + 1 :]
    return norm


def _inside_allowed(rel: str) -> bool:
    low = rel.lower()
    return low == ALLOWED_DIR or low.startswith(ALLOWED_DIR + "/")


def _is_audit(rel: str) -> bool:
    return rel.lower() == AUDIT_LOG


def _check_write_path(path_str: str, root: Path, agent_id: str | None) -> str | None:
    rel = _rel(path_str, root)
    if _is_audit(rel):
        return f"Blocked: {AUDIT_LOG} is immutable and must never be modified."
    if agent_id and not _inside_allowed(rel):
        return f"Blocked: agent {agent_id} may only write under {ALLOWED_DIR}/ (got {rel})."
    return None


def _tokens(segment: str) -> list[str]:
    try:
        return shlex.split(segment, posix=True)
    except ValueError:
        return segment.split()


def _segment_targets(segment: str) -> list[str]:
    """Files a single simple command writes to (cp/mv/install dest, tee, rm args)."""
    toks = _tokens(segment)
    while toks and re.fullmatch(r"\w+=\S*", toks[0]):
        toks = toks[1:]
    if not toks:
        return []
    verb = posixpath.basename(toks[0]).lower().removesuffix(".exe")
    args = toks[1:]
    if verb in {"cp", "mv", "install", "ln", "rsync"}:
        for i, a in enumerate(args):
            if a in ("-t", "--target-directory") and i + 1 < len(args):
                return [args[i + 1]]
            if a.startswith("--target-directory="):
                return [a.split("=", 1)[1]]
        files = [a for a in args if not a.startswith("-")]
        return files[-1:]
    if verb in {"copy", "xcopy", "move", "ren", "rename"}:
        files = [a for a in args if not a.startswith(("-", "/"))]
        return files[-1:]
    if verb in {"tee", "rm", "touch", "truncate", "del", "erase"}:
        return [a for a in args if not a.startswith("-")]
    return []


def _write_targets(command: str) -> list[str]:
    targets = [re.sub(r"[\"']", "", m) for m in _REDIRECT.findall(command)]
    for segment in _SEGMENT_SPLIT.split(command):
        targets.extend(_segment_targets(segment))
    return targets


def _strip_pytest_filters(norm: str) -> str:
    """Drop -k/-m expression values after 'pytest' (they are test names, not paths)."""
    prev = None
    while prev != norm:
        prev = norm
        norm = _PYTEST_FILTER.sub(r" ", norm)
    return norm


def _obfuscated_state_write(norm: str) -> bool:
    """A write verb plus state/audit mention plus glob, variable or quote-split tokens."""
    if not (_STATE_MENTION.search(norm) and _WRITE_VERBS.search(norm)):
        return False
    for token in norm.split():
        if _OBFUSCATED.search(token.strip("\"'")):
            return True
    return False


def _mentions_audit_write(norm: str) -> bool:
    """True when the command names the audit log and could write it."""
    norm = _strip_pytest_filters(norm)
    if _obfuscated_state_write(norm):
        return True
    if not _MENTION.search(norm):
        return False
    if _WRITE_VERBS.search(norm):
        return True
    return bool(_INTERPRETERS.search(norm) and not _READ_ONLY_PY.search(norm))


def _check_bash(command: str, root: Path, agent_id: str | None) -> str | None:
    norm = command.replace("\\", "/")
    targets = _write_targets(norm)
    audit_msg = f"Blocked: shell command appears to modify {AUDIT_LOG}."
    for target in targets:
        base = target.rstrip(". ").lower().rsplit("/", 1)[-1]
        if _is_audit(_rel(target, root)) or base == "audit_log.json":
            return audit_msg
    if _mentions_audit_write(norm):
        return audit_msg
    if not agent_id:
        return None
    for target in targets:
        if target.startswith("/dev/") or target.startswith("&"):
            continue
        if not _inside_allowed(_rel(target, root)):
            return f"Blocked: agent {agent_id} may only write under {ALLOWED_DIR}/ (got {target})."
    return None


def evaluate(event: dict[str, object], env: dict[str, str]) -> str | None:
    """Return a denial message, or None to allow."""
    tool = str(event.get("tool_name", ""))
    tool_input = event.get("tool_input") or {}
    if not isinstance(tool_input, dict):
        return None
    root = _project_root()
    agent_id = env.get("HARNESS_AGENT_ID") or None
    if tool in WRITE_TOOLS:
        path = next((tool_input[k] for k in _PATH_KEYS if tool_input.get(k)), None)
        if isinstance(path, str):
            return _check_write_path(path, root, agent_id)
    elif tool == "Bash":
        command = tool_input.get("command")
        if isinstance(command, str):
            return _check_bash(command, root, agent_id)
    return None


def main() -> int:
    try:
        event = json.load(sys.stdin)
    except ValueError:
        return 0  # not a parseable event; do not block
    if not isinstance(event, dict):
        return 0
    message = evaluate(event, dict(os.environ))
    if message:
        sys.stderr.write(message + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
