"""The driver that opens a CLI's live session, and the CLI's launch steps.

Not part of the API of :mod:`cloud_agent_host.runtimes`: the sessions build on
:mod:`cloud_agent_host.drivers`, which imports that API.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.drivers import DialectRuntime, LiveDriver
from cloud_agent_host.runtimes import get_runtime
from cloud_agent_host.runtimes.registry import agent_clis

if TYPE_CHECKING:
    from cloud_agent_host.runtimes import AgentRuntime
    from cloud_agent_host.runtimes.member_launch import MemberLaunch

#: Read with this module, so that a package that cannot be imported stops the process at its
#: start and not at a turn.
_CLIS = agent_clis()


def member_launch(runtime_id: str) -> MemberLaunch:
    """A registered CLI's own launch steps. Raises ``KeyError`` for any other id."""
    return _CLIS[runtime_id].launch


def get_driver(runtime_id: str) -> LiveDriver[DialectRuntime]:
    """Resolve a registry id to its driver. Raises ``KeyError`` like get_runtime."""
    return driver_for(get_runtime(runtime_id))


def driver_for(runtime: AgentRuntime) -> LiveDriver[DialectRuntime]:
    """A new driver for a dialect adapter, which carries one session's state."""
    entry = _CLIS[runtime.name]
    return LiveDriver(runtime, session_type=entry.session, mid_turn=entry.mid_turn)
