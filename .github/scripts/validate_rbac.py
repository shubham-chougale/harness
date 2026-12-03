"""Validate governance/rbac_config.json against the known agent registry.

Run: python .github/scripts/validate_rbac.py
Exit code 0 = valid. Exit code 1 = validation errors found.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).parent.parent.parent
RBAC_CONFIG = REPO_ROOT / "governance" / "rbac_config.json"

KNOWN_AGENTS = {
    "planner-agent-v1",
    "code-agent-v1",
    "test-agent-v1",
    "reviewer-agent-v1",
    "human-gate",
}

REQUIRED_KEYS = {"permitted_actions", "forbidden_actions", "shell_whitelist"}


def validate(config: dict[str, object]) -> list[str]:
    errors: list[str] = []

    registered = set(config.keys())

    missing = KNOWN_AGENTS - registered
    for agent_id in sorted(missing):
        errors.append(f"  MISSING agent entry: '{agent_id}'")

    unknown = registered - KNOWN_AGENTS
    for agent_id in sorted(unknown):
        errors.append(f"  UNKNOWN agent entry: '{agent_id}' — add to KNOWN_AGENTS if intentional")

    for agent_id, entry in config.items():
        if not isinstance(entry, dict):
            errors.append(f"  [{agent_id}] entry is not an object")
            continue

        for key in REQUIRED_KEYS:
            if key not in entry:
                errors.append(f"  [{agent_id}] missing required key: '{key}'")

        permitted = entry.get("permitted_actions")
        if not isinstance(permitted, list):
            errors.append(f"  [{agent_id}] 'permitted_actions' must be a list")
        elif len(permitted) == 0:
            errors.append(f"  [{agent_id}] 'permitted_actions' is empty — agent can do nothing")

        forbidden = entry.get("forbidden_actions")
        if not isinstance(forbidden, list):
            errors.append(f"  [{agent_id}] 'forbidden_actions' must be a list")

        shell_whitelist = entry.get("shell_whitelist")
        if not isinstance(shell_whitelist, list):
            errors.append(f"  [{agent_id}] 'shell_whitelist' must be a list")

        if isinstance(permitted, list) and isinstance(forbidden, list):
            overlap = set(permitted) & set(forbidden)
            if overlap:
                errors.append(
                    f"  [{agent_id}] actions appear in both permitted and forbidden: "
                    f"{sorted(overlap)}"
                )

    return errors


def main() -> int:
    if not RBAC_CONFIG.exists():
        print(f"ERROR: {RBAC_CONFIG} not found", file=sys.stderr)
        return 1

    try:
        config = json.loads(RBAC_CONFIG.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"ERROR: {RBAC_CONFIG} is not valid JSON: {exc}", file=sys.stderr)
        return 1

    agents = config.get("agents") if isinstance(config, dict) else None
    if not isinstance(agents, dict):
        print("ERROR: config must contain an 'agents' object", file=sys.stderr)
        return 1

    errors = validate(agents)

    if errors:
        print(f"RBAC validation FAILED — {len(errors)} error(s):")
        for err in errors:
            print(err)
        return 1

    agent_count = len(agents)
    print(f"RBAC validation OK — {agent_count} agents registered, all entries valid.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
