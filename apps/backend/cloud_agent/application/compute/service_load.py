"""How loaded the pool is, as one coarse level for the people about to start a task.

The level comes from the autoscaler's own look at the pool: the slots of the hosts that take
a new sandbox now, how many of them are free, and how many of those the new chats that
already wait will take.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent.application.running_turn_exceptions import running_turn_exceptions_may_exist
from cloud_agent.settings import integer_setting

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from cloud_agent.storage.assembly import Storage


logger = logging.getLogger("cloud_agent.application.service_load")

ServiceLoad = Literal["normal", "busy", "full"]

#: The share of slots taken from which a start may be slower: a host near its limit starts a
#: sandbox beside many running ones. Below it, hosts start one at their usual pace.
BUSY_FROM_SHARE = 0.8
#: The share the pool has to fall under before the level is ``normal`` again. The gap keeps one
#: task that ends and another that starts from moving the level each time.
NORMAL_UNDER_SHARE = 0.65
#: How long the pool has to measure lower before the level steps down. A slot freed between two
#: turns of one chat is taken again within seconds.
STEP_DOWN_AFTER_S = 90.0
#: How long one look answers every reader. It takes the locks the autoscaler's look takes.
SERVICE_LOAD_TTL_S = 30.0
#: How long a look may take before the answer is ``normal``.
READ_TIMEOUT_S = 10.0

_RANK: dict[ServiceLoad, int] = {"normal": 0, "busy": 1, "full": 2}


def measured_load(
    observation: Mapping[str, Any], *, current: ServiceLoad = "normal"
) -> ServiceLoad:
    """The level one observation of the pool gives, before any hold.

    ``full`` when the new chats that already wait take every free slot, so one more waits.
    ``busy`` from ``BUSY_FROM_SHARE`` of the slots taken, and while ``current`` is not
    ``normal``, down to ``NORMAL_UNDER_SHARE``.

    A pool with no host that takes a new sandbox has no load to measure: it is empty, or its
    hosts are away, and the queue status says so to the owner of a turn that waits.
    """
    slots = int(observation.get("fresh_effective_slots") or 0)
    if slots <= 0:
        return "normal"
    # Only the waiting work those slots can hold: a turn that no host here may run takes none.
    waiting = int(observation.get("placeable_new_group_jobs") or 0)
    spare = int(observation.get("fresh_effective_free_slots") or 0) - waiting
    if spare <= 0:
        return "full"
    taken = 1 - spare / slots
    threshold = BUSY_FROM_SHARE if current == "normal" else NORMAL_UNDER_SHARE
    return "busy" if taken >= threshold else "normal"


class ServiceLoadReader:
    """The pool's load level, measured at most once per TTL for every reader of this process.

    The level rises at once and steps down only after ``step_down_after_s`` of lower
    measurements. A look that fails answers ``normal``: nobody is told of load that was not
    measured.
    """

    def __init__(
        self,
        *,
        ttl_seconds: float = SERVICE_LOAD_TTL_S,
        step_down_after_s: float = STEP_DOWN_AFTER_S,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ttl = ttl_seconds
        self._step_down_after = step_down_after_s
        self._clock = clock
        self._lock = asyncio.Lock()
        self._level: ServiceLoad | None = None
        self._read_at = 0.0
        #: When a measurement last gave the level, or a higher one.
        self._confirmed_at = 0.0

    async def level(self, store: Storage | None) -> ServiceLoad:
        """The last level if it is younger than the TTL, otherwise a new one."""
        async with self._lock:
            if self._level is None or self._clock() - self._read_at >= self._ttl:
                self._level = await self._look(store)
                self._read_at = self._clock()
            return self._level

    async def _look(self, store: Storage | None) -> ServiceLoad:
        current: ServiceLoad = self._level or "normal"
        try:
            if store is None:
                return "normal"
            async with asyncio.timeout(READ_TIMEOUT_S):
                observation = await store.host_pool.autoscaling_observation(
                    expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
                    max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
                    running_turn_exceptions=running_turn_exceptions_may_exist(),
                )
            measured = measured_load(observation, current=current)
        except Exception:
            logger.warning("service_load_read_failed", exc_info=True)
            return "normal"
        now = self._clock()
        if _RANK[measured] >= _RANK[current]:
            self._confirmed_at = now
            return measured
        if now - self._confirmed_at < self._step_down_after:
            return current
        self._confirmed_at = now
        return measured
