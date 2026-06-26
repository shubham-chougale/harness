from __future__ import annotations

import re


def parse_project_name(spec_text: str) -> str:
    """Extract project name from first H1 heading in the spec."""
    match = re.search(r"^#\s+(.+)", spec_text, re.MULTILINE)
    if match:
        return match.group(1).strip()
    return "Unknown Project"


def parse_milestones(spec_text: str) -> list[str]:
    """
    Extract milestone IDs from spec headings.
    Looks for patterns like: ## Milestone 1, ## Milestone 2, etc.
    Returns list like: ["milestone_1", "milestone_2"]
    """
    milestones = []
    pattern = re.compile(r"##\s+Milestone\s+(\d+)", re.IGNORECASE)
    for match in pattern.finditer(spec_text):
        milestone_id = f"milestone_{match.group(1)}"
        if milestone_id not in milestones:
            milestones.append(milestone_id)
    return milestones if milestones else ["milestone_1", "milestone_2"]
