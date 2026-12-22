"""Whether this control plane can do its work now.

Its database answers, its essential loops run, and what it needs to hand a
turn to a host is configured.

Anybody who reaches the API may ask, as often as they like, so asking costs at
most one database statement a second however many ask, and the answer names a
check and nothing more. The log says which loops were down.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    import asyncpg

    from cloud_agent.bootstrap.background_loops import BackgroundLoops

logger = get_logger("cloud_agent.app")

#: How long the database may take, waiting for a pooled connection included.
DATABASE_TIMEOUT_S = 2.0
#: How long one answer of the database serves everybody who asks.
DATABASE_ANSWER_TTL_S = 1.0

#: The loops without which the control plane goes wrong within minutes although
#: every request still answers, because nothing else does their work:
#:
#: * ``reaper_task`` ends the attempts and residencies of hosts that went away.
#:   Without it their turns stay "running" and are never retried.
#: * ``settings_task`` is the only way a saved setting reaches this process, a
#:   replaced credential or a closed sign-up included.
#: * ``account_access_task`` retries stopping the work of an owner whose access
#:   ended until every host has confirmed it.
#:
#: The others are left out on purpose. Some only back up what requests do
#: themselves (queues, goals, follow-ups); the notification listener only makes
#: waits shorter, and every wait also ends on its own clock; the rest can be
#: late by hours (retention, catalog, mail) or serve part of a deployment
#: (compute). Their crash is alerted all the same.
ESSENTIAL_LOOPS = frozenset({"reaper_task", "settings_task", "account_access_task"})

DATABASE = "database"
BACKGROUND_LOOPS = "background_loops"
#: The sandbox manager credential or the host and worker signing key is empty,
#: so every claim is refused and no turn can start. A deployment rolled out
#: without ``deploy.sh``, whose readiness command refuses this, ran no turn for
#: 57 hours with nothing failing here (#1532).
EXECUTION = "execution"


def unconfigured_execution() -> list[str]:
    """Name what is missing for any turn to start; empty when nothing is."""
    from cloud_agent.deployment.operational_health import execution_configuration

    return sorted(
        name
        for name, count in execution_configuration().items()
        if count and name.endswith("_missing")
    )


async def ask_database(pool: asyncpg.Pool) -> None:
    """Run the smallest statement over the pool every request uses."""
    # The release waits at most this long too: asyncpg takes the acquire's timeout.
    async with pool.acquire(timeout=DATABASE_TIMEOUT_S) as connection:
        await connection.fetchval("SELECT 1", timeout=DATABASE_TIMEOUT_S)


class Readiness:
    """The checks behind ``GET /readyz``."""

    def __init__(
        self,
        ask: Callable[[], Awaitable[None]],
        loops: BackgroundLoops,
        *,
        unconfigured: Callable[[], Collection[str]] = unconfigured_execution,
        timeout_seconds: float = DATABASE_TIMEOUT_S,
        ttl_seconds: float = DATABASE_ANSWER_TTL_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Check what ``ask`` reaches, by its returning in time, ``loops`` and ``unconfigured``."""
        self._ask = ask
        self._loops = loops
        self._unconfigured = unconfigured
        self._timeout = timeout_seconds
        self._ttl = ttl_seconds
        self._clock = clock
        self._probe: asyncio.Task[bool] | None = None
        self._probe_started = 0.0
        self._probe_ended = 0.0
        self._reported: tuple[str, ...] = ()

    async def failed_checks(self) -> tuple[str, ...]:
        """The checks that fail now; empty when the control plane is ready."""
        answers = await self._database_answers()
        # A loop that crashes on every pass is alive while it sleeps before the
        # next one. Counting it as running then would flip the answer each time.
        running = {state.name for state in self._loops.states() if state.working}
        stopped = sorted(ESSENTIAL_LOOPS - running)
        unconfigured = sorted(self._unconfigured())
        failed = (
            *(() if answers else (DATABASE,)),
            *((BACKGROUND_LOOPS,) if stopped else ()),
            *((EXECUTION,) if unconfigured else ()),
        )
        if failed != self._reported:
            self._reported = failed
            if failed:
                logger.warning(
                    "control plane is not ready",
                    extra={
                        "event": "agent_not_ready",
                        "failed": list(failed),
                        "stopped_loops": stopped,
                        "unconfigured": unconfigured,
                    },
                )
            else:
                logger.info("control plane is ready again", extra={"event": "agent_ready"})
        return failed

    async def _database_answers(self) -> bool:
        """Share one question among everybody who asks, and never wait past its deadline.

        The question is a task of its own. Cancelling it can take longer than
        the deadline, when the connection it holds has stopped answering, and
        the caller does not wait for that. Until it has ended no other is
        started, so an unanswering database holds one connection at most.
        """
        probe = self._probe
        if probe is None or (probe.done() and self._clock() - self._probe_ended >= self._ttl):
            self._probe_started = self._clock()
            probe = self._probe = asyncio.create_task(self._question())
        if not probe.done():
            left = self._probe_started + self._timeout - self._clock()
            await asyncio.wait({probe}, timeout=max(0.0, left))
        if not probe.done():
            if not probe.cancelling():
                probe.cancel()
            return False
        return not probe.cancelled() and probe.result()

    async def _question(self) -> bool:
        try:
            await self._ask()
        except Exception as exc:
            logger.debug("readiness database check failed (%s)", type(exc).__name__)
            return False
        finally:
            self._probe_ended = self._clock()
        return True


__all__ = [
    "BACKGROUND_LOOPS",
    "DATABASE",
    "DATABASE_ANSWER_TTL_S",
    "DATABASE_TIMEOUT_S",
    "ESSENTIAL_LOOPS",
    "EXECUTION",
    "Readiness",
    "ask_database",
    "unconfigured_execution",
]
