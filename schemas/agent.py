"""
schemas/agent.py
----------------
Pydantic v2 models for agent identity and RBAC configuration.

WHY THIS EXISTS:
  Each of the 5 agents (planner, code, test, reviewer, human-gate) has a
  distinct identity with explicitly scoped permissions. These models are the
  in-memory representation of governance/rbac_config.json — they are loaded
  at runtime by the governance layer to enforce what each agent can and cannot do.

HOW IT IS USED:
  - governance/identity.py   → loads rbac_config.json into RBACConfig,
                               returns AgentIdentity by agent_id
  - governance/rbac.py       → calls get_agent_identity() to check permitted_actions
                               and shell_whitelist before any agent action executes
  - agents/base_agent.py     → stores self.identity: AgentIdentity on every agent
                               so each agent carries its own permission profile
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class AgentIdentity(BaseModel):
    """
    Runtime identity for one agent. Loaded from rbac_config.json.
    agent_id is injected from the dict key when loading (not stored in JSON).
    """
    agent_id: str = ""
    display_name: str
    permitted_actions: list[str]
    forbidden_actions: list[str]
    project_directory_access: bool
    shell_whitelist: list[str]


class RBACConfig(BaseModel):
    """Top-level container for all agent identities in rbac_config.json."""
    version: str
    agents: dict[str, AgentIdentity] = Field(default_factory=dict)
