"""The capacity retention loop: bounded passes, and failures that stay local.

The points themselves are no longer written here — the heartbeat that accepts
an observation keeps it, which is what closed the gaps this loop used to leave
in the chart. What is pinned here is the rest: a pass removes bounded batches
until nothing expired is left or its deadline comes, and a pass that raises
must not end the task, because a task that ended would stop bounding a table
that gains a row per host per minute, and nothing would say so until the disk
did.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import pytest
from tests.support.storage import AllCapabilities

from cloud_agent.workers.capacity_history import _prune, prune_host_capacity_history


class FakeStore(AllCapabilities):
    """A capacity store that records its prunes and can be told to fail."""

    def __init__(self, *, error: Exception | None = None, removed: int = 0) -> None:
        """Start empty, failing with ``error`` when one is given."""
        self.pruned: list[tuple[float, int]] = []
        self.error = error
        self.removed = removed

    async def prune_capacity_history(
        self, *, older_than_seconds: float = 86400.0, limit: int = 2000
    ) -> int:
        """Record the call, then answer however this fake was configured."""
        self.pruned.append((older_than_seconds, limit))
        if self.error is not None:
            raise self.error
        return self.removed


class HangingStore(AllCapabilities):
    """A capacity store whose delete never returns."""

    def __init__(self) -> None:
        """Count the calls that were started."""
        self.calls = 0

    async def prune_capacity_history(self, **_: Any) -> int:
        """Never answer, so the caller's timeout is the only way out."""
        self.calls += 1
        await asyncio.Event().wait()
        return 0


class BacklogStore(AllCapabilities):
    """Expired rows removed a batch at a time; one call can be told to fail or hang.

    Each call advances a fake clock by one second, so a pass's deadline is
    reached by a count of batches rather than by real time.
    """

    def __init__(self, rows: int, *, broken_call: int = 0, failure: str = "raise") -> None:
        """Hold ``rows`` expired rows; call number ``broken_call`` (from 1) fails."""
        self.rows = rows
        self.broken_call = broken_call
        self.failure = failure
        self.now = 0.0
        self.started: list[float] = []
        self.limits: list[int] = []

    def clock(self) -> float:
        """The fake time the pass reads."""
        return self.now

    async def prune_capacity_history(
        self, *, older_than_seconds: float = 86400.0, limit: int = 2000
    ) -> int:
        """Remove up to ``limit`` rows, one fake second per call."""
        self.started.append(self.now)
        self.limits.append(limit)
        self.now += 1.0
        if len(self.started) == self.broken_call:
            if self.failure == "hang":
                await asyncio.Event().wait()
            raise RuntimeError("lock conflict")
        batch = min(limit, self.rows)
        self.rows -= batch
        return batch


_LOGGER = "cloud_agent.workers.capacity_history"


def _pruned_rows(caplog: pytest.LogCaptureFixture) -> list[int | None]:
    return [
        getattr(record, "rows", None)
        for record in caplog.records
        if record.name == _LOGGER and record.getMessage() == "agent_host_capacity_history_pruned"
    ]


async def test_a_pass_deletes_bounded_batches_of_the_retention_window() -> None:
    store = FakeStore(removed=5)

    await _prune(store, limit=17, timeout_seconds=1.0)

    assert store.pruned == [(86400.0, 17)], "a short batch means nothing expired is left"


async def test_a_backlog_of_three_batches_drains_in_one_pass(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One batch a pass drained 2,000 rows a minute: less than 2,000 hosts write."""
    store = BacklogStore(rows=3 * 10)

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        await _prune(store, limit=10, timeout_seconds=1.0, clock=store.clock)

    assert store.rows == 0
    assert store.limits == [10, 10, 10, 10], "three full batches, then a short one ends it"
    assert _pruned_rows(caplog) == [30], "one line for the pass, with its total"


async def test_a_batch_that_removes_nothing_ends_the_pass_whatever_its_size() -> None:
    """An empty batch is never "full", or a zero batch size would spin until the deadline."""
    store = BacklogStore(rows=0)

    await _prune(store, limit=0, timeout_seconds=1.0, clock=store.clock)

    assert store.limits == [0]


async def test_a_pass_stops_at_its_deadline() -> None:
    """No batch starts unless its whole timeout fits before the deadline."""
    store = BacklogStore(rows=1_000_000)

    await _prune(store, limit=10, timeout_seconds=2.0, deadline_seconds=10.0, clock=store.clock)

    assert store.started == [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    assert store.rows == 1_000_000 - 9 * 10, "the rest is left for the next pass"


@pytest.mark.parametrize("failure", ["raise", "hang"])
async def test_a_failure_ends_the_pass_quietly_and_keeps_what_was_removed(
    caplog: pytest.LogCaptureFixture, failure: str
) -> None:
    store = BacklogStore(rows=10 * 10, broken_call=3, failure=failure)

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        await _prune(store, limit=10, timeout_seconds=0.05, clock=store.clock)

    assert len(store.started) == 3, "no batch after the one that failed"
    assert store.rows == 80
    warning = {
        "raise": "agent_host_capacity_history_prune_failed",
        "hang": "agent_host_capacity_history_prune_timeout",
    }[failure]
    warnings = [
        r.getMessage() for r in caplog.records if r.name == _LOGGER and r.levelno == logging.WARNING
    ]
    assert warnings == [warning]
    assert _pruned_rows(caplog) == [20]


async def test_a_failed_prune_is_contained_rather_than_raised() -> None:
    """A full disk or a lock conflict must not end the task that bounds growth."""
    store = FakeStore(error=RuntimeError("out of disk"))

    await _prune(store, limit=10, timeout_seconds=1.0)

    assert store.pruned == [(86400.0, 10)]


async def test_a_delete_that_hangs_is_given_up_on_rather_than_waited_out() -> None:
    store = HangingStore()

    await _prune(store, limit=10, timeout_seconds=0.01)

    assert store.calls == 1


async def test_the_loop_keeps_passes_apart_and_can_be_cancelled() -> None:
    store = FakeStore()
    task = asyncio.create_task(prune_host_capacity_history(store, interval_seconds=0.01))

    for _ in range(100):
        if store.pruned:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert store.pruned


async def test_a_failing_pass_does_not_end_the_loop() -> None:
    """The task dying would stop bounding the table with nothing to say so."""
    store = FakeStore(error=RuntimeError("first pass fails"))
    task = asyncio.create_task(prune_host_capacity_history(store, interval_seconds=0.01))

    for _ in range(200):
        if len(store.pruned) >= 2:
            break
        await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert len(store.pruned) >= 2


async def test_a_non_positive_interval_is_refused() -> None:
    with pytest.raises(ValueError):
        await prune_host_capacity_history(FakeStore(), interval_seconds=0)
