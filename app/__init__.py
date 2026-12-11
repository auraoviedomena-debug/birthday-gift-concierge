"""GiftScout: Synthetic Birthday Gift Concierge built with Google ADK."""

from __future__ import annotations

__all__ = ["app", "root_agent"]


def __getattr__(name: str):
    """Lazily expose `root_agent` and `app` so lightweight tooling can import submodules."""
    if name in ("app", "root_agent"):
        from . import agent as agent_module

        return getattr(agent_module, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
