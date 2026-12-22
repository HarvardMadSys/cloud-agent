"""Host adapter registry and instance creation for each supported CLI."""

from __future__ import annotations

from .acp.adapter import AntigravityRuntime, GrokRuntime, MuseRuntime
from .base import AgentRuntime  # noqa: TC001 — Public factory annotation introspection.
from .claude.adapter import ClaudeCodeRuntime
from .codex.adapter import CodexRuntime
from .http_bridge.adapter import KiloRuntime, OpencodeRuntime
from .pi.adapter import PiRuntime

_REGISTRY: dict[str, type[AgentRuntime]] = {
    runtime.name: runtime
    for runtime in (
        ClaudeCodeRuntime,
        CodexRuntime,
        PiRuntime,
        OpencodeRuntime,
        KiloRuntime,
        GrokRuntime,
        MuseRuntime,
        AntigravityRuntime,
    )
}


def registered_runtimes() -> list[str]:
    """Runtime ids this host can run."""
    return sorted(_REGISTRY)


def get_runtime(name: str) -> AgentRuntime:
    """A new adapter for one job; an unknown id raises ``KeyError``."""
    runtime_cls = _REGISTRY.get(name)
    if runtime_cls is None:
        raise KeyError(f"Unknown agent runtime {name!r}. Known: {', '.join(sorted(_REGISTRY))}")
    return runtime_cls()
