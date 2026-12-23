"""A chunk writes a batch again group by group only when one of its rows was refused.

A heartbeat's chunk writes its running groups' terminal census, resource
samples and usage days as one statement per kind. When one group's row holds
a value the database refuses, or that asyncpg cannot encode, the batch is
written again a group at a time, so the row costs only its own group's
measurement. Any other failure, such as the connection going away or the
statement being cancelled, is no row's fault: it is raised and fails the
chunk's transaction, with nothing written group by group.
"""

from __future__ import annotations

import contextlib
import logging
from datetime import date
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest

from cloud_agent.storage._sql.sandbox_observations import (
    RECORD_RESOURCE_SAMPLES_SQL,
    RECORD_TERMINAL_COUNTS_SQL,
    RECORD_USAGE_DAYS_SQL,
)
from cloud_agent.storage.repositories.sandbox import observation_chunks

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

#: Each kind of batch, by the ``kind`` its retry is logged with.
BATCHES = {
    "terminal": RECORD_TERMINAL_COUNTS_SQL,
    "resource": RECORD_RESOURCE_SAMPLES_SQL,
    "usage_day": RECORD_USAGE_DAYS_SQL,
}

#: What a batch fails with because of a value in one of its rows.
ROW_REFUSALS = [
    asyncpg.CharacterNotInRepertoireError('invalid byte sequence for encoding "UTF8": 0x00'),
    asyncpg.ForeignKeyViolationError(
        'insert on table "agent_sandbox_usage_days" violates foreign key constraint'
    ),
    # What asyncpg raises for an argument it cannot encode, before it sends anything.
    asyncpg.DataError(
        "invalid input for query argument $2: [2147483648] (value out of int32 range)"
    ),
    # A group's usage share, computed before the batch, too large for a float.
    OverflowError("int too large to convert to float"),
]

#: What a batch fails with for any other reason.
OTHER_FAILURES = [
    asyncpg.ConnectionDoesNotExistError("connection was closed in the middle of operation"),
    TimeoutError(),
    asyncpg.QueryCanceledError("canceling statement due to statement timeout"),
    asyncpg.DeadlockDetectedError("deadlock detected"),
]

_LOGGER = "cloud_agent.storage.repositories.sandbox"


def _cases(errors: list[Any]) -> list[Any]:
    """Every error with one batch, and every other batch with the first error."""
    first, *others = sorted(BATCHES)
    return [
        pytest.param(batch, error, id=f"{type(error).__name__}-{batch}")
        for batch, error in [
            *((first, error) for error in errors),
            *((batch, errors[0]) for batch in others),
        ]
    ]


class _Connection:
    """Fails ``refused`` with ``error`` when it is sent for more than one group."""

    def __init__(self, refused: str, error: BaseException) -> None:
        self.refused = refused
        self.error = error
        self.sent: list[tuple[str, list[str]]] = []

    @contextlib.asynccontextmanager
    async def transaction(self) -> AsyncIterator[None]:
        yield

    async def execute(self, sql: str, sandbox_ids: list[str], *_arguments: Any) -> str:
        self._send(sql, sandbox_ids)
        return "INSERT 0 1"

    async def fetch(
        self, sql: str, sandbox_ids: list[str], *_arguments: Any
    ) -> list[dict[str, Any]]:
        self._send(sql, sandbox_ids)
        return []

    def _send(self, sql: str, sandbox_ids: list[str]) -> None:
        self.sent.append((sql, sandbox_ids))
        if sql == self.refused and len(sandbox_ids) > 1:
            raise self.error


def _fenced(sandbox_id: str) -> Any:
    """A running group the chunk admitted, with a census and a sample to store."""
    observation = {
        "terminal_count": 2,
        "resource_usage": {
            "sample_id": "sample-1",
            "sample_age_ms": 250.0,
            "cpu_cores": 0.5,
            "cpu_window_seconds": 15.0,
            "memory_bytes": 1 << 30,
        },
    }
    group = {"terminal_count": None, "terminal_count_observed_at": None}
    return observation_chunks._Fenced(0, observation, group, {}, sandbox_id, True)


async def _write(batch: str, conn: _Connection) -> None:
    """Write a ``batch`` of two groups."""
    fenced = [_fenced("asbx_one"), _fenced("asbx_two")]
    if batch == "terminal":
        await observation_chunks._record_terminal_counts(conn, fenced)
    elif batch == "resource":
        await observation_chunks._record_resource_samples(conn, fenced)
    else:
        row = ("user-1", date(2026, 12, 3), 15.0, 7.5, 15.0 * (1 << 30))
        await observation_chunks._record_usage_days(
            conn, [[(item.sandbox_id, *row)] for item in fenced]
        )


@pytest.mark.parametrize(("batch", "error"), _cases(ROW_REFUSALS))
async def test_a_batch_refused_for_a_row_is_written_again_group_by_group(
    batch: str, error: BaseException, caplog: pytest.LogCaptureFixture
) -> None:
    conn = _Connection(BATCHES[batch], error)

    with caplog.at_level(logging.WARNING, logger=_LOGGER):
        await _write(batch, conn)

    assert [sandbox_ids for _, sandbox_ids in conn.sent] == [
        ["asbx_one", "asbx_two"],
        ["asbx_one"],
        ["asbx_two"],
    ]
    [retried] = [
        record
        for record in caplog.records
        if record.getMessage() == "sandbox_observation_batch_retried"
    ]
    assert (vars(retried)["kind"], vars(retried)["rows"]) == (batch, 2)
    assert retried.exc_info is not None
    assert retried.exc_info[1] is error


@pytest.mark.parametrize(("batch", "error"), _cases(OTHER_FAILURES))
async def test_a_batch_that_fails_for_anything_else_fails_the_chunk(
    batch: str, error: BaseException, caplog: pytest.LogCaptureFixture
) -> None:
    conn = _Connection(BATCHES[batch], error)

    with caplog.at_level(logging.WARNING, logger=_LOGGER), pytest.raises(type(error)) as raised:
        await _write(batch, conn)

    assert raised.value is error
    assert conn.sent == [(BATCHES[batch], ["asbx_one", "asbx_two"])]
    assert caplog.records == []
