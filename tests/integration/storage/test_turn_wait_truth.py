"""The cause an administrator reads, against what a claim by each server really does.

Each kind of turn waits beside two servers in every pair of states. While a server would be handed
the turn, no cause may be given. While none would, the claims say what is in the way of each: what
still keeps it from the turn once all else is put right. The cause has to be the one that keeps the
server longest, said of every server that could run the turn if it is the same for all, and else of
the one that is nearest to taking it.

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
from cloud_agent.domain.turn_wait import why_turn_waits
from cloud_agent.storage.assembly import Storage
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY

if TYPE_CHECKING:
    from collections.abc import AsyncIterator
    from typing import Any

    from cloud_agent.domain.turn_wait import TurnWait, TurnWaitCause

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

A, B = "runner-a", "runner-b"
RELEASE = "test-deployment"
#: How long ago a restore failed, in seconds: when none is due yet, when only the server it failed
#: on leaves the next one to another, and when that is over too.
JUST_NOW, LATELY, LONG_AGO = 5, 60, 86400

#: What each state is called, and how its server's row differs from that of a server that takes
#: every turn.
STATES: dict[str, tuple[TurnWaitCause | None, str]] = {
    "free": (None, ""),
    "removed": ("server_removed", "status = 'disabled'"),
    "offline": ("server_offline", "status = 'offline', last_heartbeat_at = NOW() - INTERVAL '5m'"),
    "silent": ("server_offline", "status = 'offline', last_heartbeat_at = NOW() - INTERVAL '1h'"),
    "without isolation": ("server_without_isolation", "sandbox_runtime = 'runc'"),
    "outdated": (
        "server_outdated",
        f"""capabilities = '["{SHARED_SANDBOX_CAPABILITY}", "shared-sandbox-deployment:old"]'""",
    ),
    "held": ("server_held", ""),
    "held for new sandboxes": ("server_held", ""),
    "near the end of its lease": ("server_held", "compute_node_id = host"),
    "failed at its provider": ("server_provider_not_ready", "compute_node_id = host"),
    "starting at its provider": ("server_provider_not_ready", "compute_node_id = host"),
    "never read at its provider": ("server_provider_not_read", "compute_node_id = host"),
    "read long ago": ("server_provider_not_read", "compute_node_id = host"),
    "refused by its provider": ("server_provider_not_read", "compute_node_id = host"),
    "read in part": ("server_provider_not_read", "compute_node_id = host"),
    "without a known end": ("server_provider_not_read", "compute_node_id = host"),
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
    "removed",
    "offline",
    "without isolation",
    "outdated",
    "never read at its provider",
    "draining",
    "short of room",
    "full",
)
#: What keeps a server from a turn, from what does so longest to what the next free place ends.
FARTHEST_FIRST: list[TurnWaitCause] = [
    "server_removed",
    "server_without_isolation",
    "server_offline",
    "server_outdated",
    "server_held",
    "server_provider_not_ready",
    "server_provider_not_read",
    "server_draining",
    "server_not_ready",
    "restore_failed",
    "server_short_of_room",
    "server_full",
]


def _at_its_provider(differs: str) -> str:
    """SQL: a cloud server that is ready and was just read, but for what ``differs``."""
    return (
        "INSERT INTO agent_compute_allocations (id, name, provider_id, mode, observed_state, "
        "observed_at, scope_complete, expiration_known, expires_at) VALUES ('{host}', '{host}', "
        "'cloudlab', 'attach', 'ready', NOW(), TRUE, TRUE, NOW() + INTERVAL '1 day'); "
        "INSERT INTO agent_compute_nodes (id, allocation_id, provider_node_id, instance_identity, "
        "name) VALUES ('{host}', '{host}', '{host}', '{host}', '{host}'); "
        f"UPDATE agent_compute_allocations SET {differs} WHERE id = '{{host}}'"
    )


#: What a state has in other tables.
_BESIDE = {
    "held": "INSERT INTO agent_host_admission_holds (host, allocation_id, purpose, source_id, "
    "scope) VALUES ('{host}', 'one', 'retirement', '{host}', 'all_claims')",
    "held for new sandboxes": "INSERT INTO agent_host_admission_holds (host, allocation_id, "
    "purpose, source_id, scope) VALUES ('{host}', 'one', 'retirement', '{host}', 'new_groups')",
    "near the end of its lease": _at_its_provider("expires_at = NOW() + INTERVAL '10 minutes'"),
    "failed at its provider": _at_its_provider("observed_state = 'failed'"),
    "starting at its provider": _at_its_provider("observed_state = 'pending'"),
    "never read at its provider": _at_its_provider("observed_at = NULL"),
    "read long ago": _at_its_provider("observed_at = NOW() - INTERVAL '10 minutes'"),
    "refused by its provider": _at_its_provider("observation_error = 'credential_invalid'"),
    "read in part": _at_its_provider("scope_complete = FALSE"),
    "without a known end": _at_its_provider(
        "lease_managed = TRUE, expiration_known = FALSE, expires_at = NULL"
    ),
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


def _in_a_virtual_machine(make: Any) -> Any:
    async def made(pool: Any, store: Storage) -> dict[str, Any]:
        turn = await make(pool, store)
        await pool.execute("UPDATE agent_threads SET execution_profile = 'untrusted-kata-v1'")
        return {**turn, "execution_profile": "untrusted-kata-v1"}

    return made


#: The kinds of turn, and how long ago the last restore of its sandbox failed.
KINDS = {
    "a new task": (_new, LONG_AGO),
    "a new task in a virtual machine": (_isolated, LONG_AGO),
    "a new task while new tasks are pinned": (_pinned, LONG_AGO),
    "a pinned task in a virtual machine": (_isolated_and_pinned, LONG_AGO),
    "a later turn": (_later, LONG_AGO),
    "a later turn with a checkpoint": (_later_with_a_checkpoint, LONG_AGO),
    "a later turn of a virtual machine with a checkpoint": (
        _in_a_virtual_machine(_later_with_a_checkpoint),
        LONG_AGO,
    ),
    "a sandbox in its checkpoint": (_cold, LONG_AGO),
    "a sandbox that left its server": (_cold_beside_its_container, LONG_AGO),
    "a virtual machine in its checkpoint": (_in_a_virtual_machine(_cold), LONG_AGO),
    "a virtual machine that left its server": (
        _in_a_virtual_machine(_cold_beside_its_container),
        LONG_AGO,
    ),
    "a restore that failed just now": (_restore_failed, JUST_NOW),
    "a restore that failed lately": (_restore_failed, LATELY),
    "a restore of a virtual machine that failed lately": (
        _in_a_virtual_machine(_restore_failed),
        LATELY,
    ),
}
#: Those that only the first server can run, but for one that has been silent for long: another
#: takes over a sandbox with a checkpoint.
OF_ITS_SERVER = {
    "a new task while new tasks are pinned",
    "a pinned task in a virtual machine",
    "a later turn",
}
OF_ITS_SERVER_UNLESS_SILENT = {
    "a later turn with a checkpoint",
    "a later turn of a virtual machine with a checkpoint",
}
#: Those whose sandbox the first server cannot take back.
LEFT_ITS_SERVER = {"a sandbox that left its server", "a virtual machine that left its server"}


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
                "agent_compute_nodes",
                "agent_compute_allocations",
            ):
                await conn.execute(f"DELETE FROM {table}")
            for host, state in ((A, a), (B, b)):
                await conn.execute(
                    "UPDATE agent_runner_hosts SET status = 'online', "
                    "last_heartbeat_at = NOW(), slots_used = 0, new_sandbox_error = NULL, "
                    "sandbox_archive_settings_applied_revision = 1, sandbox_runtime = $2, "
                    "compute_node_id = NULL, "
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


async def _in_the_way(pair: _Pair, host: str, states: dict[str, str], failed_s: int) -> list[str]:
    """What alone still keeps ``host`` from the turn, by what its claims get."""

    async def takes(state: str, failed: int) -> bool:
        return await pair.takes(
            host, *[state if one == host else states[one] for one in (A, B)], failed
        )

    cause = STATES[states[host]][0]
    found = {cause} if cause and not await takes(states[host], LONG_AGO) else set()
    if not await takes("free", failed_s):
        found.add("restore_failed")
    return [one for one in FARTHEST_FIRST if one in found]


async def _said(
    pair: _Pair, kind: str, states: dict[str, str], failed_s: int
) -> tuple[str, str | None, str | None]:
    """The cause to give while neither server is handed the turn, of what, and of which."""
    if failed_s == JUST_NOW:
        return "restore_failed", None, None
    if kind in OF_ITS_SERVER or (kind in OF_ITS_SERVER_UNLESS_SILENT and states[A] != "silent"):
        return (await _in_the_way(pair, A, states, failed_s))[0], "only", A

    there = [host for host in (A, B) if states[host] != "removed"]
    isolate = [host for host in there if not pair.isolated or states[host] != "without isolation"]
    could = [host for host in isolate if not (host == A and kind in LEFT_ITS_SERVER)]
    # What two claims agree on: with nothing in its way, each of these is handed the turn.
    for host in could:
        assert await pair.takes(
            host, *["free" if one == host else states[one] for one in (A, B)], LONG_AGO
        )
    if not there:
        return "server_offline", "every", None
    if not isolate:
        return "server_without_isolation", "every", None
    if not could:
        return "sandbox_left_server", None, A
    causes = {host: (await _in_the_way(pair, host, states, failed_s))[0] for host in could}
    if len(set(causes.values())) == 1:
        return causes[could[0]], "every", None
    nearest = max(could, key=lambda host: FARTHEST_FIRST.index(causes[host]))
    return causes[nearest], "nearest", nearest


@pytest.mark.parametrize("kind", list(KINDS))
async def test_the_cause_is_what_keeps_the_turn_from_the_servers(
    job_pool, job_store: Storage, kind: str
):
    make, failed_s = KINDS[kind]
    turn = await make(job_pool, job_store)
    await enrol_host(job_store, B, RESTORE_HOST)
    pair = _Pair(job_pool, job_store, turn)
    wrong = []
    for a, b in product(STATES, STATES_OF_B):
        wait = await pair.cause(a, b, failed_s)
        assert wait is not None
        taken = [host for host in (A, B) if await pair.takes(host, a, b, failed_s)]
        right = (
            ("unknown", None, None) if taken else await _said(pair, kind, {A: a, B: b}, failed_s)
        )
        said = (wait.cause, wait.said_of, wait.host)
        if said != right:
            wrong.append(f"{a} | {b}: taken by {taken}, said {said}, should be {right}")
    assert not wrong, "\n".join(wrong)
