"""Whether this control plane can do its work now.

Its database answers, its essential loops do their work, and what it needs to
hand a turn to a host is configured.

Anybody may ask as often as they like, at the cost of one database statement a
second. The answer names a check and nothing more; the log says which loops.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Final

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Collection

    import asyncpg

    from cloud_agent.bootstrap.background_loops import BackgroundLoops
    from cloud_agent.workers.process_services import ReadinessCheck

logger = get_logger("cloud_agent.app")

DATABASE_TIMEOUT_S = 2.0
#: How long one answer of the database serves everybody who asks.
DATABASE_ANSWER_TTL_S = 1.0

#: Without these the control plane goes wrong within minutes though every request
#: still answers: lost hosts' turns stay "running"; saved settings, a replaced
#: credential or a closed sign-up included, do not reach this process; ended
#: access is not enforced on every host.
#:
#: Each with the seconds it may run without a successful pass: many times its interval, and longer
#: than a round in which every pass takes all the time it is given, so that a slow database alone
#: fails nothing here.
LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S = {
    "reaper_task": 600.0,
    "settings_task": 300.0,
    "account_access_task": 600.0,
}
ESSENTIAL_LOOPS = frozenset(LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S)

DATABASE: Final = "database"
BACKGROUND_LOOPS: Final = "background_loops"
#: The host and worker signing key is empty, so every claim is refused and no turn
#: can start. A deployment rolled out without ``deploy.sh``, whose readiness command
#: refuses this, ran no turn for 57 hours with nothing failing here (#1532).
EXECUTION: Final = "execution"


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

    async def failed_checks(self) -> tuple[ReadinessCheck, ...]:
        """The checks that fail now; empty when the control plane is ready."""
        answers = await self._database_answers()
        # Not merely alive: a loop that crashes on every pass is, between passes, and so is one
        # that logs its failure and goes on.
        running = {state.name: state for state in self._loops.states() if state.working}
        stopped = sorted(ESSENTIAL_LOOPS - running.keys())
        failing = sorted(
            name
            for name, longest in LONGEST_WITHOUT_A_SUCCESSFUL_PASS_S.items()
            if name in running and running[name].since_success_s > longest
        )
        unconfigured = sorted(self._unconfigured())
        failed: tuple[ReadinessCheck, ...] = (
            *(() if answers else (DATABASE,)),
            *((BACKGROUND_LOOPS,) if stopped or failing else ()),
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
                        "failing_loops": failing,
                        "unconfigured": unconfigured,
                    },
                )
            else:
                logger.info("control plane is ready again", extra={"event": "agent_ready"})
        return failed

    async def _database_answers(self) -> bool:
        """Share one question among everybody who asks, and never wait past its deadline.

        Cancelling an overdue question can take longer than the deadline. No other
        starts until it has ended, so a stuck database holds one connection.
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
