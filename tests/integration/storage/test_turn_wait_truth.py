"""The cause an administrator reads, against what a claim by each server really does.

Each kind of turn waits beside two servers in every pair of states. While a server would be handed
the turn, no cause may be given. While none would, the cause has to be in the way: a server that it
is said of still gets nothing once all else is put right, and what is said of every server has to
hold for every one that could run the turn.

The claims are the real ones, each undone at once.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from itertools import product
from typing import TYPE_CHECKING

import pytest
from tests.support.agent_jobs import create_job, shared_claim_attestation
from tests.support.follow_ups import append_follow_up
from tests.support.sandbox_restores import (
    BASE,
    RESTORE_HOST,
    covered,
    enable_archives,
    enrol_host,
    settled_stopped_group,
)

from cloud_agent.domain.execution_profiles import KATA_RUNTIME
from cloud_agent.domain.turn_wait import TurnWait, why_turn_waits
from cloud_agent.storage.assembly import Storage
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from typing import Any

    from cloud_agent.domain.turn_wait import TurnWaitCause

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

A, B = "runner-a", "runner-b"
RELEASE = "test-deployment"
#: A minute, when the restore may be tried again and only the server it failed on leaves it to
#: another, and a day, when that is over too.
LATELY, LONG_AGO = 60, 86400

#: What each state is called, and how its server's row differs from that of a server that takes
#: every turn.
STATES: dict[str, tuple[TurnWaitCause | None, str]] = {
    "free": (None, ""),
    "offline": ("server_offline", "status = 'offline', last_heartbeat_at = NOW() - INTERVAL '5m'"),
    "silent": ("server_offline", "status = 'offline', last_heartbeat_at = NOW() - INTERVAL '1h'"),
    "without isolation": ("server_without_isolation", "sandbox_runtime = 'runc'"),
    "outdated": (
        "server_outdated",
        f"""capabilities = '["{SHARED_SANDBOX_CAPABILITY}", "shared-sandbox-deployment:old"]'""",
    ),
    "held": ("server_held", ""),
    "held for new sandboxes": ("server_held", ""),
    "draining": ("server_draining", "status = 'draining'"),
    "not ready": ("server_not_ready", "sandbox_archive_settings_applied_revision = 0"),
    "ends an environment run": ("server_not_ready", ""),
    "short of room": ("server_short_of_room", "new_sandbox_error = 'low'"),
    "full": ("server_full", "slots_used = 8"),
    "full with a sign-in": ("server_full", "slots_used = 7"),
    "full with an environment run": ("server_full", "slots_used = 7"),
}
#: The other server's: one of each that is told apart by how near it is to taking the turn.
STATES_OF_B = (
    "free",
    "offline",
    "without isolation",
    "outdated",
    "draining",
    "short of room",
    "full",
)

#: What a state has in other tables.
_BESIDE = {
    "held": "INSERT INTO agent_host_admission_holds (host, allocation_id, purpose, source_id, "
    "scope) VALUES ('{host}', 'one', 'retirement', '{host}', 'all_claims')",
    "held for new sandboxes": "INSERT INTO agent_host_admission_holds (host, allocation_id, "
    "purpose, source_id, scope) VALUES ('{host}', 'one', 'retirement', '{host}', 'new_groups')",
    "ends an environment run": "INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, "
    "binding_id, state, host, lease_expires_at) VALUES ('{host}', 'u', 'a/b', 'sha', 'binding', "
    "'failed', '{host}', NOW() - INTERVAL '1 day')",
    "full with a sign-in": "INSERT INTO agent_sign_in_slots (id, host, expires_at) "
    "VALUES ('{host}', '{host}', NOW() + INTERVAL '5 minutes')",
    "full with an environment run": "INSERT INTO agent_environment_runs (id, user_id, repo, "
    "base_sha, binding_id, state, host, lease_generation, lease_expires_at, started_at) VALUES "
    "('{host}', 'u', 'a/b', 'sha', 'binding', 'running', '{host}', 1, "
    "NOW() + INTERVAL '5 minutes', NOW())",
}


async def _new(pool: Any, store: Storage, **created: Any) -> dict[str, Any]:
    await enable_archives(store)
    await enrol_host(store, A, RESTORE_HOST)
    return await create_job(store, **created)


async def _isolated(pool: Any, store: Storage) -> dict[str, Any]:
    return await _new(pool, store, execution_profile="untrusted-kata-v1")


async def _pinned(pool: Any, store: Storage) -> dict[str, Any]:
    task = await _new(pool, store)
    await pool.execute(f"UPDATE agent_runner_policy SET active_host = '{A}' WHERE id")
    return task


async def _isolated_and_pinned(pool: Any, store: Storage) -> dict[str, Any]:
    task = await _isolated(pool, store)
    await pool.execute(f"UPDATE agent_runner_policy SET active_host = '{A}' WHERE id")
    return task


async def _next(pool: Any, job: dict[str, Any]) -> dict[str, Any]:
    message = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="go on"
    )
    assert message is not None
    return message


async def _later(pool: Any, store: Storage) -> dict[str, Any]:
    return await _next(pool, (await settled_stopped_group(pool, store))[0])


async def _later_with_a_checkpoint(pool: Any, store: Storage) -> dict[str, Any]:
    return await _next(pool, (await covered(pool, store))[0])


async def _cold(pool: Any, store: Storage, container: str = "NULL", failed: int = 0) -> Any:
    message = await _later_with_a_checkpoint(pool, store)
    await pool.execute(
        f"UPDATE agent_sandboxes SET state = 'cold', container_id = {container}, "
        f"restore_attempts = {failed}"
    )
    return message


async def _cold_beside_its_container(pool: Any, store: Storage) -> dict[str, Any]:
    return await _cold(pool, store, container="container_id")


async def _restore_failed(pool: Any, store: Storage) -> dict[str, Any]:
    return await _cold(pool, store, failed=1)


#: The kinds of turn, and how long ago the last restore of its sandbox failed, in seconds.
KINDS = {
    "a new task": (_new, LONG_AGO),
    "a new task in a virtual machine": (_isolated, LONG_AGO),
    "a new task while new tasks are pinned": (_pinned, LONG_AGO),
    "a pinned task in a virtual machine": (_isolated_and_pinned, LONG_AGO),
    "a later turn": (_later, LONG_AGO),
    "a later turn with a checkpoint": (_later_with_a_checkpoint, LONG_AGO),
    "a sandbox in its checkpoint": (_cold, LONG_AGO),
    "a sandbox that left its server": (_cold_beside_its_container, LONG_AGO),
    "a restore that failed just now": (_restore_failed, 5),
    "a restore that failed lately": (_restore_failed, LATELY),
}


class _OneConnection:
    """A pool of one connection, so that all a claim does can be undone."""

    def __init__(self, conn: Any) -> None:
        self._conn = conn

    @asynccontextmanager
    async def acquire(self) -> AsyncIterator[Any]:
        yield self._conn


class _Pair:
    """The turn beside the two servers, in the states they are put in."""

    def __init__(self, pool: Any, store: Storage, turn: dict[str, Any]) -> None:
        self._pool, self._store, self._turn = pool, store, turn
        self.isolated = turn["execution_profile"] == "untrusted-kata-v1"
        self._took: dict[tuple[str, str, int, str], bool] = {}
        self._now: tuple[str, str, int] | None = None

    async def _put(self, a: str, b: str, failed_s: int) -> None:
        if self._now == (a, b, failed_s):
            return
        self._now = (a, b, failed_s)
        async with self._pool.acquire() as conn, conn.transaction():
            # What these rows belong to is nothing to a claim.
            await conn.execute("SET LOCAL session_replication_role = replica")
            for table in (
                "agent_host_admission_holds",
                "agent_environment_runs",
                "agent_sign_in_slots",
            ):
                await conn.execute(f"DELETE FROM {table}")
            for host, state in ((A, a), (B, b)):
                await conn.execute(
                    "UPDATE agent_runner_hosts SET status = 'online', "
                    "last_heartbeat_at = NOW(), slots_used = 0, new_sandbox_error = NULL, "
                    "sandbox_archive_settings_applied_revision = 1, sandbox_runtime = $2, "
                    "capabilities = $3::jsonb WHERE host = $1",
                    host,
                    KATA_RUNTIME,
                    f'["{SHARED_SANDBOX_CAPABILITY}", "shared-sandbox-deployment:{RELEASE}"]',
                )
                if changed := STATES[state][1]:
                    await conn.execute(
                        f"UPDATE agent_runner_hosts SET {changed} WHERE host = $1", host
                    )
                if state in _BESIDE:
                    await conn.execute(_BESIDE[state].format(host=host))
            await conn.execute(
                "UPDATE agent_sandboxes SET last_activity_at = NOW() - make_interval(secs => $1)",
                failed_s,
            )

    async def cause(self, a: str, b: str, failed_s: int) -> TurnWait | None:
        """What the page says."""
        await self._put(a, b, failed_s)
        turn = await self._store.host_pool.waiting_turn(
            job_id=self._turn["id"], expected_deployment_sha=RELEASE, max_running_turns_per_user=0
        )
        assert turn is not None
        return why_turn_waits(turn)

    async def takes(self, host: str, a: str, b: str, failed_s: int) -> bool:
        """Whether a claim by ``host`` gets the turn."""
        asked = (host, a, b, failed_s)
        if asked not in self._took:
            await self._put(a, b, failed_s)
            self._took[asked] = await self._claim(host, a if host == A else b)
        return self._took[asked]

    async def _claim(self, host: str, state: str) -> bool:
        release = "old" if state == "outdated" else RELEASE
        kata = state != "without isolation"
        async with self._pool.acquire() as conn:
            undone = conn.transaction()
            await undone.start()
            try:
                claim = await Storage(_OneConnection(conn)).attempt_commands.claim_job(  # type: ignore[arg-type]
                    worker_id=host,
                    lease_ttl_seconds=60,
                    host=host,
                    host_credential_hash=f"{host}-hash",
                    expected_deployment_sha=RELEASE,
                    claim_attestation={
                        **shared_claim_attestation(),
                        "sandbox_image_digest": BASE,
                        "runner_capabilities": [
                            SHARED_SANDBOX_CAPABILITY,
                            f"shared-sandbox-deployment:{release}",
                        ],
                        "sandbox_archive_settings_applied_revision": 0
                        if state == "not ready"
                        else 1,
                        "sandbox_runtime": KATA_RUNTIME if kata else "runc",
                        "host_kernel": "6.8.0-host",
                        "guest_kernel": "6.1.0-kata" if kata else None,
                        "storage_low": state == "short of room",
                    },
                )
            finally:
                await undone.rollback()
        assert claim is None or claim["id"] == self._turn["id"]
        return claim is not None


async def _is_true(pair: _Pair, wait: TurnWait, a: str, b: str, failed_s: int) -> bool:
    """Whether ``wait`` names what is in the way, while neither server is handed the turn."""

    async def takes(host: str, state: str | None = None, failed: int = LONG_AGO) -> bool:
        """The claim of ``host``, put in another state, once no restore is too recent."""
        states = {A: a, B: b} | ({} if state is None else {host: state})
        return await pair.takes(host, states[A], states[B], failed)

    async def in_the_way(host: str) -> bool:
        """Whether it alone still keeps ``host`` from the turn."""
        if wait.cause == "restore_failed":
            return not await takes(host, "free", failed_s)
        return STATES[a if host == A else b][0] == wait.cause and not await takes(host)

    # Those that would be handed it with nothing in their way.
    could = [host for host in (A, B) if await takes(host, "free")]
    if wait.said_of == "only":
        return could == [wait.host] and await in_the_way(wait.host or "")
    if pair.isolated:
        # Others may run it, so a server that does not isolate it is not one that could.
        could = [h for h in could if (a if h == A else b) != "without isolation"]
        if wait.cause == "server_without_isolation":
            return not could
    kept = {host: await in_the_way(host) for host in could}
    if wait.said_of == "nearest":
        # The one that also leaves the restore to another is farther, whatever else keeps both.
        differ = not all(kept.values()) or failed_s != LONG_AGO
        return kept.get(wait.host or "", False) and differ
    return wait.host is None and bool(could) and all(kept.values())


@pytest.mark.parametrize("kind", list(KINDS))
async def test_the_cause_is_in_the_way_and_no_server_would_be_handed_the_turn(
    job_pool, job_store: Storage, kind: str
):
    make, failed_s = KINDS[kind]
    turn = await make(job_pool, job_store)
    await enrol_host(job_store, B, RESTORE_HOST)
    pair = _Pair(job_pool, job_store, turn)
    wrong = []
    for a, b in product(STATES, STATES_OF_B):
        wait = await pair.cause(a, b, failed_s)
        taken = [host for host in (A, B) if await pair.takes(host, a, b, failed_s)]
        assert wait is not None
        right = (
            wait.cause == "unknown"
            if taken
            else wait.cause != "unknown" and await _is_true(pair, wait, a, b, failed_s)
        )
        if not right:
            wrong.append(
                f"{a} | {b}: taken by {taken}, said {wait.cause} {wait.said_of} {wait.host}"
            )
    assert wrong == []
