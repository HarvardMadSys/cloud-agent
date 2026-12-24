"""Use the model relay could not record when its answer ended: written later.

Only a write that certainly did not land is tried again. One whose outcome is
unknown may have been counted already, so it is reported instead of counted
twice. Per process: one that stops makes a last try for each record it holds
and reports what is left.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.operator_models import ChargeOutcomeUnknown

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator, Sequence
    from datetime import date

    from starlette.types import ASGIApp, Receive, Scope, Send

    from cloud_agent.domain.model_usage import TokenUsage
    from cloud_agent.ports import OperatorModelRepository

logger = get_logger("cloud_agent.model_relay")

#: Seconds before each further try; the last is repeated until the write lands.
RETRY_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0)
#: How long a stopping process gives the requests it cut to be recorded, then the records whose
#: requests are gone, then the last try of every charge still waiting; and after each of the three
#: the ones it cancels. The service's `stop_grace_period` in
#: deploy/control-plane/docker-compose.yml covers them.
CUT_REQUESTS_S = 5.0
LAST_TRY_S = 10.0
CANCEL_WAIT_S = 1.0


class _ChargeStorage(Protocol):
    operator_models: OperatorModelRepository


@dataclass(frozen=True)
class Charge:
    """One served request's tokens and cost, as they are added to its owner's use."""

    connection_id: str
    user_id: str
    model: str
    #: The UTC day its answer ended on, whenever it is written.
    day: date
    cost_microusd: int
    used: TokenUsage
    estimated: bool
    job_id: str | None = None

    def facts(self) -> dict[str, Any]:
        """What a log line says of it: who, which model, what it cost. Never content."""
        return {
            "job_id": self.job_id,
            "connection_id": self.connection_id,
            "user_id": self.user_id,
            "model": self.model,
            "day": self.day.isoformat(),
            "cost_microusd": self.cost_microusd,
            "input_tokens": self.used.prompt,
            "cache_read_tokens": self.used.cache_read,
            "cache_write_tokens": self.used.cache_write,
            "output_tokens": self.used.output,
            "estimated": self.estimated,
        }


async def write_charge(store: _ChargeStorage, charge: Charge) -> None:
    """Add ``charge`` to its owner's use on its day; raises when the write failed."""
    await store.operator_models.record_operator_request(
        connection_id=charge.connection_id,
        user_id=charge.user_id,
        model=charge.model,
        cost_microusd=charge.cost_microusd,
        input_tokens=charge.used.prompt,
        cache_read_tokens=charge.used.cache_read,
        cache_write_tokens=charge.used.cache_write,
        output_tokens=charge.used.output,
        estimated=charge.estimated,
        day=charge.day,
    )


def report(event: str, charge: Charge, *, error: bool = False) -> None:
    """One structured line about a charge."""
    log = logger.error if error else logger.info
    log(event, extra={"event": event, **charge.facts()})


async def end_tasks(tasks: Iterable[asyncio.Task[Any]], *, timeout: float) -> None:
    """Wait for ``tasks``, and cancel the ones still running after ``timeout``."""
    running = {task for task in tasks if not task.done()}
    if not running:
        return
    _done, left = await asyncio.wait(running, timeout=timeout)
    for task in left:
        task.cancel()
    if left:
        await asyncio.wait(left, timeout=CANCEL_WAIT_S)


def report_unfinished(writes: dict[asyncio.Task[None], Charge]) -> None:
    """Report and forget the ``writes`` a stopping process could not even cancel.

    A write to a database that does not answer ends only with its connection.
    """
    for write, charge in list(writes.items()):
        if not write.done():
            del writes[write]
            report("agent_model_relay_charge_unknown", charge, error=True)


class HoldRequests:
    """Middleware that keeps the task of every request being served in ``serving``.

    uvicorn cancels the requests still open after its graceful timeout and ends the application
    without waiting for them, and each is recorded only as it ends.
    """

    def __init__(self, app: ASGIApp, *, serving: set[asyncio.Task[Any]]) -> None:
        """Serve ``app``, holding each request's task in ``serving`` until it ends."""
        self._app = app
        self._serving = serving

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Serve one request, or pass anything else on."""
        task = asyncio.current_task()
        if scope["type"] != "http" or task is None:
            await self._app(scope, receive, send)
            return
        self._serving.add(task)
        try:
            await self._app(scope, receive, send)
        finally:
            self._serving.discard(task)


class PendingCharges:
    """Records not written yet, each written again until it lands."""

    def __init__(self, *, delays: Sequence[float] = RETRY_DELAYS) -> None:
        """Wait ``delays`` before each further try; the last repeats."""
        self._delays = tuple(delays) or (0.0,)
        self._tasks: dict[asyncio.Task[None], Charge] = {}
        self._closing = False

    @property
    def count(self) -> int:
        """How many charges are waiting to be written."""
        return len(self._tasks)

    def keep(self, store: _ChargeStorage, charge: Charge) -> None:
        """Write ``charge`` later."""
        task = asyncio.get_running_loop().create_task(self._write_later(store, charge))
        self._tasks[task] = charge
        task.add_done_callback(lambda done: self._tasks.pop(done, None))

    async def close(self, timeout: float = LAST_TRY_S) -> None:
        """Try every waiting charge once more now; report the ones that still fail."""
        if not self._tasks:
            return
        # A charge kept a moment ago may not have begun waiting yet; cancelled
        # before it starts, it would skip its last try.
        await asyncio.sleep(0)
        waiting = list(self._tasks)
        self._closing = True
        for task in waiting:
            task.cancel()
        try:
            await end_tasks(waiting, timeout=timeout)
            report_unfinished(self._tasks)
        finally:
            self._closing = False

    def _waits(self) -> Iterator[float]:
        yield from self._delays
        while True:
            yield self._delays[-1]

    async def _write_later(self, store: _ChargeStorage, charge: Charge) -> None:
        try:
            for delay in self._waits():
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    if not self._closing:
                        raise
                    # The process is stopping: one last try now.
                    if not await self._try(store, charge):
                        report("agent_model_relay_charge_lost", charge, error=True)
                    return
                if await self._try(store, charge):
                    return
        except asyncio.CancelledError:
            if asyncio.current_task() in self._tasks:
                report("agent_model_relay_charge_lost", charge, error=True)
            raise

    async def _try(self, store: _ChargeStorage, charge: Charge) -> bool:
        """Write ``charge`` once; whether there is nothing more to try."""
        try:
            await write_charge(store, charge)
        except ChargeOutcomeUnknown:
            report("agent_model_relay_charge_unknown", charge, error=True)
            return True
        except Exception:
            logger.warning(
                "agent_model_relay_charge_retry",
                extra={"event": "agent_model_relay_charge_retry", **charge.facts()},
                exc_info=True,
            )
            return False
        report("agent_model_relay_charged_late", charge)
        return True
