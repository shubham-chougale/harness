from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import PurePath


class DeleteForbidden(Exception):
    """Raised when an action or command would delete something. Nothing may delete."""


_DELETE_WORDS = re.compile(r"(DELETE|REMOVE|UNLINK|RMDIR|ERASE)", re.IGNORECASE)
_DELETE_PROGRAMS = {
    "rm", "del", "erase", "rmdir", "rd", "unlink", "shred", "remove-item", "ri",
}
_DELETE_FLAGS = {"-delete", "--delete"}


def is_delete_action(action: str) -> bool:
    """True if an RBAC/audit action name denotes deletion (e.g. FILE_DELETE)."""
    return bool(_DELETE_WORDS.search(action))


def is_delete_command(argv: Sequence[str]) -> bool:
    """True if a tokenised shell command would delete files."""
    if not argv:
        return False
    program = PurePath(argv[0].replace("\\", "/")).stem.lower()
    if program in _DELETE_PROGRAMS:
        return True
    if program == "git" and len(argv) > 1 and argv[1] in {"clean", "rm"}:
        return True
    return any(token in _DELETE_FLAGS for token in argv[1:])


def assert_not_delete_action(action: str) -> None:
    """Raises DeleteForbidden if action is a delete-type action."""
    if is_delete_action(action):
        raise DeleteForbidden(f"Delete actions are never permitted: '{action}'")


def assert_file_spec_not_delete(file_spec: dict[str, str]) -> None:
    """Raises DeleteForbidden if a file spec asks for removal rather than a write."""
    for key, value in file_spec.items():
        if key.lower() in {"delete", "remove", "unlink"}:
            raise DeleteForbidden(f"File spec requests deletion via key '{key}'")
        if key.lower() == "action" and is_delete_action(str(value)):
            raise DeleteForbidden(f"File spec requests deletion: action='{value}'")
