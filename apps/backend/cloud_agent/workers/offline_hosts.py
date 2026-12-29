"""Tells the operator's webhook which hosts went offline, beside the reaper that finds them."""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

from cloud_agent.application.detached_work import start_detached
from cloud_agent.deployment.operational_health import deliver_event
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import number_setting

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable

    from cloud_agent.ports import HostPoolRepository

logger = get_logger("cloud_agent.app")

HOST_OFFLINE_EVENT = "host_offline"


class OfflineHostAlerts:
    """The hosts that went offline and are not reported yet, kept from one reaper pass to the next.

    A host is reported once for each time it goes offline, and only if it still is at the next
    pass: after a pause of the control plane, hosts that waited for it look silent for a moment.
    What waits here ends with the process.
    """

    def __init__(
        self, store: HostPoolRepository, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        """Report nothing yet."""
        self._store = store
        self._clock = clock
        self._waiting: set[str] = set()
        #: When each host was last reported.
        self._reported: dict[str, float] = {}
        self._reporting: asyncio.Task[None] | None = None

    def pass_ended(self, went_offline: Iterable[str]) -> None:
        """Take in what this pass found, and start to report what earlier ones did.

        The reports are a task of their own, one at a time, so the reaper never waits for them.
        """
        if self._waiting and (self._reporting is None or self._reporting.done()):
            due, self._waiting = self._waiting, set()
            self._reporting = start_detached(self._report(due))
        self._waiting.update(went_offline)

    async def _report(self, due: set[str]) -> None:
        try:
            offline = await self._store.offline_hosts(hosts=due)
        except Exception:
            self._waiting |= due
            logger.warning("Offline hosts could not be read for their alert", exc_info=True)
            return
        # A plan and the interval may both end while the host stays offline.
        later = {
            host for host, planned in offline.items() if planned or self._reported_lately(host)
        }
        self._waiting |= later
        # Side by side, so a receiver that does not answer takes the time of one delivery.
        await asyncio.gather(*(self._deliver(host) for host in sorted(offline.keys() - later)))

    def _reported_lately(self, host: str) -> bool:
        at = self._reported.get(host)
        return at is not None and self._clock() - at < number_setting("queue_alert_cooldown_s")

    async def _deliver(self, host: str) -> None:
        try:
            await deliver_event(HOST_OFFLINE_EVENT, {"host": host})
        except Exception as exc:
            # Webhook URLs often contain credentials: never log the client's message or traceback.
            logger.warning("operational alert delivery failed (%s)", type(exc).__name__)
            self._waiting.add(host)
            return
        self._reported[host] = self._clock()
