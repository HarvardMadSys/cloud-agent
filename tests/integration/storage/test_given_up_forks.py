"""When a Fork that was given up is failed, who may still claim it, and whose hosts are asked.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.session_forks import forked

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _given_up(store: Storage, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    operation, _job = await forked(store, monkeypatch, target_sorts_first=True)
    assert await store.session_fork.note_session_fork_failure(
        operation_id=operation["id"], coordinator_token="coordinator", error="no answer"
    )
    return operation


async def test_a_given_up_fork_is_not_failed_while_its_host_may_still_work_on_it(
    job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Fork with plugins may take 16 minutes on its host, and is claimed for longer."""
    operation, _job = await forked(job_store, monkeypatch, target_sorts_first=True)
    pool = job_store.session_fork._pool  # type: ignore[attr-defined]
    claimed_until = await pool.fetchval(
        "SELECT coordinator_lease_expires_at FROM agent_session_forks"
    )

    for error in ("no answer", "again"):
        assert await job_store.session_fork.note_session_fork_failure(
            operation_id=operation["id"], coordinator_token="coordinator", error=error
        )
        assert await pool.fetchval("SELECT end_due_at FROM agent_session_forks") == claimed_until, (
            "a second failure does not move it"
        )


async def test_only_a_request_to_end_a_given_up_fork_can_claim_it(
    job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """One that read the Fork before it was given up may come to claim it late."""
    operation = await _given_up(job_store, monkeypatch)
    pool = job_store.session_fork._pool  # type: ignore[attr-defined]
    await pool.execute("UPDATE agent_session_forks SET coordinator_lease_expires_at = NOW()")
    claim = {"operation_id": operation["id"], "coordinator_token": "late", "lease_seconds": 50}

    assert not await job_store.session_fork.claim_session_fork_materialization(**claim)
    assert await job_store.session_fork.claim_session_fork_materialization(**claim, ending=True)


@pytest.mark.parametrize(
    ("status", "asked"),
    [("online", True), ("draining", True), ("offline", False), ("disabled", False)],
)
async def test_only_hosts_that_are_there_are_asked_to_end_a_fork(
    job_store: Storage, monkeypatch: pytest.MonkeyPatch, status: str, asked: bool
) -> None:
    operation = await _given_up(job_store, monkeypatch)
    pool = job_store.session_fork._pool  # type: ignore[attr-defined]
    await pool.execute("UPDATE agent_session_forks SET coordinator_lease_expires_at = NOW()")
    await pool.execute("UPDATE agent_runner_hosts SET status = $1", status)

    given_up = await job_store.session_fork.given_up_session_forks()

    assert [fork["id"] for fork in given_up] == ([operation["id"]] if asked else [])
