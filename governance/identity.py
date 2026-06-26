from __future__ import annotations

import json
from pathlib import Path

from schemas.agent import AgentIdentity, RBACConfig

_RBAC_CONFIG_PATH = Path(__file__).parent / "rbac_config.json"


def load_rbac_config() -> RBACConfig:
    with _RBAC_CONFIG_PATH.open() as f:
        data = json.load(f)
    # Inject agent_id from dict key since JSON doesn't store it inline
    for agent_id, agent_data in data["agents"].items():
        agent_data["agent_id"] = agent_id
    return RBACConfig.model_validate(data)


def get_agent_identity(agent_id: str) -> AgentIdentity:
    config = load_rbac_config()
    if agent_id not in config.agents:
        raise ValueError(f"Unknown agent_id: {agent_id}")
    return config.agents[agent_id]
