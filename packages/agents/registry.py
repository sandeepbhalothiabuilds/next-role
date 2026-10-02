from __future__ import annotations

from typing import Any


class AgentRegistry:
    """Explicit allowlist for workflow agents.

    Registration is code-owned: remote configuration may enable or disable a
    registered agent, but it cannot provide executable agent code.
    """

    def __init__(self) -> None:
        self._agents: dict[str, Any] = {}

    def register(self, agent: Any) -> Any:
        name = getattr(agent, "name", None)
        if not isinstance(name, str) or not name:
            raise ValueError("An agent must expose a non-empty name")
        if name in self._agents:
            raise ValueError(f"Agent already registered: {name}")
        self._agents[name] = agent
        return agent

    def get(self, name: str) -> Any:
        try:
            return self._agents[name]
        except KeyError as exc:
            raise KeyError(f"Unknown agent: {name}") from exc

    def names(self) -> tuple[str, ...]:
        return tuple(self._agents)
