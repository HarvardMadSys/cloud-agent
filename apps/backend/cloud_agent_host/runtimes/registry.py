"""The agent CLIs this host runs, as the packages beside this module list them.

A package lists its CLIs in ``CLIS`` of its ``cli`` module, one :class:`AgentCli` for
each. Nothing else on the host names them to find them.
"""

from __future__ import annotations

import functools
import pkgutil
from dataclasses import dataclass
from importlib import import_module
from importlib.util import find_spec
from typing import TYPE_CHECKING

from .base import AgentRuntime  # noqa: TC001 — Public factory annotation introspection.

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.drivers import SessionType

    from .member_launch import MemberLaunch


@dataclass(frozen=True)
class AgentCli:
    """One CLI as the host runs it. What the control plane needs too is in its catalog entry."""

    adapter: type[AgentRuntime]
    #: The session class that speaks its live protocol.
    session: SessionType
    #: Its own steps in a member's launch.
    launch: MemberLaunch
    #: Whether a message reaches its running turn.
    mid_turn: bool = False
    #: Where it keeps its notes in the sandbox, if its catalog entry says that it keeps some.
    notes_dir: str = ""


@functools.cache
def agent_clis() -> Mapping[str, AgentCli]:
    """Every CLI this host can run, by its id.

    Read at the first call, since the ``cli`` modules import the sessions, which build on
    :mod:`cloud_agent_host.drivers`, and that imports this package. A package without a ``cli``
    module and an id that two packages have are mistakes, and raise.
    """
    found: dict[str, AgentCli] = {}
    packages: dict[str, str] = {}
    for module in pkgutil.iter_modules(import_module(__package__).__path__):
        if not module.ispkg:
            continue
        package = f"{__package__}.{module.name}"
        if find_spec(f"{package}.cli") is None:
            raise ImportError(
                f"{package} has no cli module. Each package there is for agent CLIs and lists "
                "them in cli.CLIS. Code that CLIs share goes in a module beside the packages."
            )
        for entry in import_module(f"{package}.cli").CLIS:
            name = entry.adapter.name
            if name in found:
                raise ValueError(f"{packages[name]} and {package} both list the agent CLI {name!r}")
            found[name], packages[name] = entry, package
    return found


def registered_runtimes() -> list[str]:
    """Runtime ids this host can run."""
    return sorted(agent_clis())


def get_runtime(name: str) -> AgentRuntime:
    """A new adapter for one job; an unknown id raises ``KeyError``."""
    runtime = agent_clis().get(name)
    if runtime is None:
        raise KeyError(f"Unknown agent runtime {name!r}. Known: {', '.join(registered_runtimes())}")
    return runtime.adapter()


def meters_direct_plan(runtime_id: str, base_url: str) -> bool:
    """Whether a direct plan's CLI runs behind its member's request meter.

    An id that no CLI has is metered too.
    """
    runtime = agent_clis().get(runtime_id)
    return runtime is None or not runtime.adapter.first_party(base_url)
