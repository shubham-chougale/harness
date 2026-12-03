from __future__ import annotations

import json
from pathlib import Path

from schemas.agent import AgentIdentity, RBACConfig

_RBAC_CONFIG_PATH = Path(__file__).parent / "rbac_config.json"


_cache: dict[Path, RBACConfig] = {}


def reload_rbac_config() -> RBACConfig:
    """Drop the cached config and re-read it from disk (use in tests / after edits)."""
    _cache.clear()
    return load_rbac_config()


def load_rbac_config() -> RBACConfig:
    """Return the RBAC config, cached per config path after the first disk read."""
    cached = _cache.get(_RBAC_CONFIG_PATH)
    if cached is not None:
        return cached
    with _RBAC_CONFIG_PATH.open(encoding="utf-8") as f:
        data = json.load(f)
    # Inject agent_id from dict key since JSON doesn't store it inline
    for agent_id, agent_data in data["agents"].items():
        agent_data["agent_id"] = agent_id
    config = RBACConfig.model_validate(data)
    _cache[_RBAC_CONFIG_PATH] = config
    return config


def get_agent_identity(agent_id: str) -> AgentIdentity:
    config = load_rbac_config()
    if agent_id not in config.agents:
        raise ValueError(f"Unknown agent_id: {agent_id}")
    return config.agents[agent_id]


def validate_rbac_config(required_agents: set[str]) -> list[str]:
    """Return a list of problems with the RBAC config; empty means valid."""
    errors: list[str] = []
    config = load_rbac_config()
    for agent_id in sorted(required_agents - set(config.agents)):
        errors.append(f"missing agent entry: {agent_id}")
    for agent_id, identity in config.agents.items():
        if not identity.permitted_actions:
            errors.append(f"{agent_id}: permitted_actions is empty")
        overlap = set(identity.permitted_actions) & set(identity.forbidden_actions)
        if overlap:
            errors.append(f"{agent_id}: both permitted and forbidden: {sorted(overlap)}")
    return errors
