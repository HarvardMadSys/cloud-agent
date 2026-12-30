"""One account's own cap on running turns, against real claims.

It replaces the deployment's cap for that account alone: higher, lower, the
same, or no limit. ``None`` (no exception) and ``0`` (no limit) are stored
apart. ``tests/integration/storage/test_running_turns_per_user.py`` covers the
deployment's cap.
"""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any

import asyncpg
import pytest
from tests.support.agent_jobs import claim_job, create_job, settled
from tests.support.db import db_config
from tests.support.follow_ups import append_follow_up
from tests.support.held_claims import HeldPool, held_claim, recorded
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.migrations import apply_migrations, downgrade_to
from tests.support.sandbox_restores import settled_stopped_group

from cloud_agent.accounts import config as account_config
from cloud_agent.domain.accounts import AccountTransitionRefused, AccountVersionConflict
from cloud_agent.storage.assembly import Storage
from cloud_agent.storage.repositories.attempt_commands import claims as attempt_claims
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_SELECTION = "FOR UPDATE OF j SKIP LOCKED"
_NEW_ATTEMPT = "INSERT INTO agent_attempts"
_LOCK = "pg_try_advisory_xact_lock"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(account_config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    account_config._derived.cache_clear()


async def _claim(
    store: Storage, *, host: str = "runner-a", default: int = 0, exceptions: bool = True
) -> dict[str, Any] | None:
    return await claim_job(
        store,
        worker_id=f"{host}-worker",
        lease_ttl_seconds=60,
        host=host,
        max_running_turns_per_user=default,
        running_turn_exceptions=exceptions,
    )


async def _owner(store: Storage, name: str = "owner") -> str:
    return await make_account(store, f"{name}@example.edu", admission="approved")


async def _set_cap(store: Storage, account_id: str, cap: int | None, **changes: Any) -> Any:
    record = await store.local_accounts.get_account(account_id)
    assert record is not None
    return await store.local_accounts.set_account_values(
        **{
            "account_id": account_id,
            "values": {"max_running_turns": cap},
            "expected_version": record.version,
            "actor_id": "admin-token",
            "actor_account_id": None,
            "admin_ip": "test",
            **changes,
        }
    )


async def _queue(store: Storage, owner: str, turns: int) -> list[str]:
    return [(await create_job(store, user_id=owner))["id"] for _ in range(turns)]


async def _started(store: Storage, *, default: int, most: int = 10) -> list[str]:
    """The owners of the turns that start, one claim after another, until none does."""
    owners: list[str] = []
    while len(owners) < most:
        claim = await _claim(store, default=default)
        if claim is None:
            break
        owners.append(claim["user_id"])
    return owners


@pytest.mark.parametrize(
    ("default", "own", "expected"),
    [
        pytest.param(2, 4, 4, id="above-the-default"),
        pytest.param(3, 1, 1, id="below-the-default"),
        pytest.param(2, 2, 2, id="equal-to-the-default"),
        pytest.param(2, 0, 5, id="no-limit"),
        pytest.param(2, None, 2, id="no-exception"),
        pytest.param(0, 2, 2, id="no-default"),
        pytest.param(0, 0, 5, id="no-limit-and-no-default"),
        pytest.param(0, None, 5, id="no-exception-and-no-default"),
    ],
)
async def test_an_accounts_own_cap_replaces_the_deployments(
    job_store, default: int, own: int | None, expected: int
):
    owner, other = await _owner(job_store), await _owner(job_store, "other")
    await _set_cap(job_store, owner, own)
    await _queue(job_store, owner, 5)
    await _queue(job_store, other, 5)

    started = await _started(job_store, default=default)
    assert started.count(owner) == expected
    # Everyone else keeps the deployment's cap.
    assert started.count(other) == (default or 5)


async def test_a_removed_exception_puts_the_deployments_cap_back(job_pool, job_store):
    owner = await _owner(job_store)
    await _set_cap(job_store, owner, 3)
    await _queue(job_store, owner, 5)
    claims = [await _claim(job_store, default=1) for _ in range(3)]
    assert all(claims)

    # It stops nothing: the three run on, and none starts until under the default.
    await _set_cap(job_store, owner, None)
    assert await _claim(job_store, default=1) is None
    running = "SELECT COUNT(*) FROM agent_jobs WHERE user_id = $1 AND state = 'running'"
    assert await job_pool.fetchval(running, owner) == 3
    for claim in claims:
        assert claim is not None
        assert await _claim(job_store, default=1) is None
        await settled(job_pool, job_store, claim["id"])
        assert await job_store.attempt_commands.transition(
            job_id=claim["id"],
            attempt_id=claim["attempt_id"],
            lease_generation=claim["lease_generation"],
            to_state="succeeded",
        )
    assert await _claim(job_store, default=1) is not None
    assert await _claim(job_store, default=1) is None


async def test_no_exception_and_no_limit_are_stored_apart(job_pool, job_store):
    owner = await _owner(job_store)
    accounts = job_store.local_accounts
    stored = "SELECT max_running_turns FROM agent_local_accounts WHERE id = $1"
    assert (await accounts.get_account(owner)).max_running_turns is None
    assert await accounts.running_turn_exceptions_exist() is False

    assert (await _set_cap(job_store, owner, 0)).max_running_turns == 0
    assert await job_pool.fetchval(stored, owner) == 0
    assert await accounts.running_turn_exceptions_exist() is True

    assert (await _set_cap(job_store, owner, None)).max_running_turns is None
    assert await job_pool.fetchval(stored, owner) is None
    assert await accounts.running_turn_exceptions_exist() is False

    with pytest.raises(asyncpg.CheckViolationError):
        await _set_cap(job_store, owner, -1)


def _but_the_selection(queries: list[str]) -> list[str]:
    """The other statements, without the counter asyncpg names savepoints by."""
    return [re.sub(r"savepoint_\w+", "savepoint", q) for q in queries if _SELECTION not in q]


async def test_without_a_cap_or_an_exception_a_claim_adds_no_statement(job_store):
    """What the process remembers decides it, so the claim asks nothing to find out."""
    limited, free = await _owner(job_store), await _owner(job_store, "free")
    assert await _claim(job_store, exceptions=False) is None
    await _queue(job_store, free, 3)
    captured: list[Any] = []
    async with recorded(captured) as store:
        assert await _claim(store, exceptions=False) is not None
        plain = [item.query for item in captured]
        captured.clear()
        # An exception exists, but not for this owner, who has no limit.
        await _set_cap(job_store, limited, 1)
        assert await _claim(store) is not None
        unlimited = [item.query for item in captured]
        captured.clear()
        await _set_cap(job_store, free, 5)
        assert await _claim(store) is not None
        capped = [item.query for item in captured]

    assert not any("max_running_turns" in query or _LOCK in query for query in plain)
    assert not any("$8" in query for query in plain if _SELECTION in query)
    # Only the selection differs for an owner without a limit: no lock, no count.
    assert len(unlimited) == len(plain)
    assert _but_the_selection(unlimited) == _but_the_selection(plain)
    assert len(capped) == len(plain) + 2


async def _two_hosts(store: Storage) -> None:
    """Enrol both hosts: a claim on an empty queue registers its host."""
    for host in ("runner-a", "runner-b"):
        assert await _claim(store, host=host) is None


async def test_a_claim_counts_again_against_the_owners_own_cap(job_pool, job_store):
    """The owner reached its own cap, below the default, after the selection."""
    await _two_hosts(job_store)
    owner, other = await _owner(job_store), await _owner(job_store, "other")
    await _set_cap(job_store, owner, 1)
    first, second = await _queue(job_store, owner, 2)
    (others,) = await _queue(job_store, other, 1)

    held = HeldPool(job_pool, _SELECTION, after=True)
    async with held_claim(held, host="runner-a", cap=5, exceptions=True) as claiming:
        meanwhile = await _claim(job_store, host="runner-b", default=5)
        assert meanwhile is not None and meanwhile["id"] == second
        held.go_on.set()
        claimed = await asyncio.wait_for(claiming, timeout=10)
    # It passed over the owner's first turn, which stays queued.
    assert claimed is not None and claimed["id"] == others
    assert await job_pool.fetchval("SELECT state FROM agent_jobs WHERE id = $1", first) == "queued"


async def test_a_cap_lowered_after_the_selection_is_the_one_counted_against(job_pool, job_store):
    await _two_hosts(job_store)
    owner = await _owner(job_store)
    await _set_cap(job_store, owner, 2)
    await _queue(job_store, owner, 2)
    assert await _claim(job_store) is not None

    held = HeldPool(job_pool, _SELECTION, after=True)
    async with held_claim(held, host="runner-b", cap=0, exceptions=True) as claiming:
        await _set_cap(job_store, owner, 1)
        held.go_on.set()
        assert await asyncio.wait_for(claiming, timeout=10) is None


async def test_two_claims_start_two_turns_of_an_owner_without_a_limit(job_pool, job_store):
    """The lock is for owners with a cap: here it would leave a host idle for nothing."""
    await _two_hosts(job_store)
    owner = await _owner(job_store)
    await _set_cap(job_store, owner, 0)
    first, second = await _queue(job_store, owner, 2)

    held = HeldPool(job_pool, _NEW_ATTEMPT)
    async with held_claim(held, host="runner-a", cap=1, exceptions=True) as claiming:
        meanwhile = await asyncio.wait_for(_claim(job_store, host="runner-b", default=1), 5)
        assert meanwhile is not None and meanwhile["id"] == second
        held.go_on.set()
        claimed = await asyncio.wait_for(claiming, timeout=10)
    assert claimed is not None and claimed["id"] == first


async def test_many_claims_at_once_never_exceed_each_owners_cap(job_pool, job_store):
    hosts = [f"runner-{n}" for n in range(8)]
    for host in hosts:
        assert await _claim(job_store, host=host) is None
    raised, default = await _owner(job_store, "raised"), await _owner(job_store, "default")
    lowered = await _owner(job_store, "lowered")
    await _set_cap(job_store, raised, 4)
    await _set_cap(job_store, lowered, 1)
    caps = {raised: 4, default: 2, lowered: 1}
    for _ in range(8):
        for owner in caps:
            await create_job(job_store, user_id=owner)

    async def running() -> dict[str, int]:
        rows = await job_pool.fetch(
            "SELECT user_id, COUNT(*) AS n FROM agent_jobs WHERE state = 'running' GROUP BY 1"
        )
        return {row["user_id"]: row["n"] for row in rows}

    for _ in range(6):
        await asyncio.gather(*(_claim(job_store, host=host, default=2) for host in hosts))
        assert all(count <= caps[owner] for owner, count in (await running()).items())
    assert await running() == caps


@pytest.mark.parametrize(("default", "own", "started"), [(1, 0, 8), (1, 3, 3), (0, 3, 3)])
async def test_claims_at_once_start_every_turn_the_accounts_own_cap_allows(
    job_pool, job_store, monkeypatch, default, own, started
):
    """A claim that met another of the owner's waits for it, whichever cap is lower."""
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_WAIT_MS", 20_000)
    monkeypatch.setattr(attempt_claims, "CLAIM_OWNER_LOCK_WAIT_MS", 20_000)
    waited: list[str] = []
    wait_for_owner = attempt_claims._wait_for_owner

    async def waits(conn: Any, waited_for: str, **until: float) -> bool:
        waited.append(waited_for)
        return await wait_for_owner(conn, waited_for, **until)

    monkeypatch.setattr(attempt_claims, "_wait_for_owner", waits)
    hosts = [f"runner-{n}" for n in range(8)]
    for host in hosts:
        assert await _claim(job_store, host=host) is None
    owner = await _owner(job_store)
    await _set_cap(job_store, owner, own)
    await _queue(job_store, owner, 8)
    async with asyncpg.create_pool(**db_config(), min_size=8, max_size=8) as pool:
        store = Storage(pool)
        claims = await asyncio.gather(
            *(_claim(store, host=host, default=default) for host in hosts)
        )
    assert sum(claim is not None for claim in claims) == started
    if own == 0:
        assert not waited, "an owner without a limit is never waited for"


async def test_autoscaling_counts_against_each_owners_own_cap(job_store):
    async def observed(default: int, *, exceptions: bool = True) -> int:
        seen = await job_store.host_pool.autoscaling_observation(
            expected_deployment_sha="test-deployment",
            max_running_turns_per_user=default,
            running_turn_exceptions=exceptions,
        )
        return seen["runnable_new_group_jobs"]

    raised, unlimited = await _owner(job_store, "raised"), await _owner(job_store, "unlimited")
    for owner in (raised, unlimited, "no-account"):
        await _queue(job_store, owner, 5)
    assert await observed(0, exceptions=False) == 15
    assert await observed(1) == 3
    await _set_cap(job_store, raised, 3)
    await _set_cap(job_store, unlimited, 0)
    assert await observed(1) == 3 + 5 + 1
    assert await observed(0) == 3 + 5 + 5

    # A running turn takes one of its owner's places.
    claim = await _claim(job_store, default=1)
    assert claim is not None and claim["user_id"] == raised
    assert await observed(1) == 2 + 5 + 1


@pytest.mark.parametrize(
    ("default", "own", "demand"), [(0, 1, 0), (5, 1, 0), (1, 2, 1), (1, 0, 1), (1, None, 0)]
)
async def test_an_older_follow_up_takes_a_place_of_its_owners_own_cap(
    job_pool, job_store, default, own, demand
):
    """The autoscaler counts the new chat only if the owner has a place besides it."""
    job, _ = await settled_stopped_group(job_pool, job_store)
    follow_up = await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id="user-1", prompt="continue"
    )
    assert follow_up is not None and "error" not in follow_up
    await create_job(job_store)
    owner = await _owner(job_store)
    if own is not None:
        await _set_cap(job_store, owner, own)
    # The turns become the account's. Only their own owner is read here.
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL session_replication_role = replica")
        await conn.execute("UPDATE agent_jobs SET user_id = $1", owner)
    seen = await job_store.host_pool.autoscaling_observation(
        expected_deployment_sha="test-deployment",
        max_running_turns_per_user=default,
        running_turn_exceptions=True,
    )
    assert seen["runnable_new_group_jobs"] == demand


@pytest.mark.parametrize(
    ("own", "at_cap"),
    [
        (None, {0: False, 1: True, 2: True, 3: False}),
        (0, {0: False, 1: False, 2: False, 3: False}),
        (1, {0: True, 1: True, 2: True, 3: True}),
        (2, {0: True, 1: True, 2: True, 3: True}),
        (3, {0: False, 1: False, 2: False, 3: False}),
    ],
)
async def test_an_owner_is_at_the_cap_by_their_own_or_else_the_default(
    job_pool, job_store, own, at_cap
):
    """With two turns running, for each of the deployment's caps."""
    await _two_hosts(job_store)
    owner = await _owner(job_store)
    first, *_ = await _queue(job_store, owner, 3)
    assert await _started(job_store, default=0, most=2) == [owner, owner]
    if own is not None:
        await _set_cap(job_store, owner, own)
    queries = PostgresConversationQueries(job_pool)
    assert {
        default: await queries.at_running_turn_cap(user_id=owner, default_cap=default)
        for default in at_cap
    } == at_cap
    # Without one of the two, a cap of two is not reached.
    assert await queries.at_running_turn_cap(user_id=owner, default_cap=2, except_job_id=first) is (
        own == 1
    )


async def test_a_deleted_account_keeps_its_cap_and_an_erased_one_loses_it(job_store):
    owner = await _owner(job_store)
    await _set_cap(job_store, owner, 4)
    await act(job_store, owner, "delete")
    deleted = await job_store.local_accounts.get_account(owner)
    assert deleted.max_running_turns == 4
    await finish_termination(job_store, owner)
    await act(job_store, owner, "resume")
    assert (await job_store.local_accounts.get_account(owner)).max_running_turns == 4

    await act(job_store, owner, "delete")
    if await job_store.local_accounts.open_terminations(limit=1):
        await finish_termination(job_store, owner)
    erased = await job_store.local_accounts.erase_account(
        account_id=owner, actor_id="admin-token", actor_account_id=None, admin_ip="test"
    )
    assert erased.account.max_running_turns is None
    assert await job_store.local_accounts.running_turn_exceptions_exist() is False
    for values in (
        {"max_running_turns": 2},
        {"max_running_turns": None},
        {"admin_note": "Kept"},
        {"suspension_message": "Kept"},
    ):
        with pytest.raises(AccountTransitionRefused):
            await _set_cap(job_store, owner, 2, values=values)
    assert await job_store.local_accounts.get_account(owner) == erased.account


async def test_a_change_needs_the_current_version_and_a_current_administrator(job_pool, job_store):
    owner = await _owner(job_store)
    former = await make_account(job_store, "admin@example.edu", admission="approved", admin=True)
    with pytest.raises(AccountVersionConflict):
        await _set_cap(job_store, owner, 2, expected_version=1)
    await act(job_store, former, "revoke_admin")
    with pytest.raises(AccountTransitionRefused) as refused:
        await _set_cap(job_store, owner, 2, actor_account_id=former)
    assert refused.value.code == "actor_not_admin"
    assert (await job_store.local_accounts.get_account(owner)).max_running_turns is None
    assert not await job_pool.fetchval(
        "SELECT COUNT(*) FROM agent_admin_audit_log "
        "WHERE action = 'agent.local_account.set_running_turns'"
    )


async def test_every_change_is_audited_with_both_values(job_pool, job_store):
    owner = await _owner(job_store)
    for cap in (3, 0, None):
        await _set_cap(job_store, owner, cap)
    rows = await job_pool.fetch(
        "SELECT actor_id, target_user_id, details FROM agent_admin_audit_log "
        "WHERE action = 'agent.local_account.set_running_turns' ORDER BY id"
    )
    assert {(row["actor_id"], row["target_user_id"]) for row in rows} == {("admin-token", owner)}
    details = [json.loads(row["details"]) for row in rows]
    assert [(item["from"], item["to"]) for item in details] == [
        ({"running_turns": "default"}, {"running_turns": 3}),
        ({"running_turns": 3}, {"running_turns": "no limit"}),
        ({"running_turns": "no limit"}, {"running_turns": "default"}),
    ]


async def test_the_migration_starts_without_exceptions_and_its_downgrade_drops_them(
    mcp_pool, upgrade_store
):
    config = db_config()
    owner = await _owner(upgrade_store)
    downgrade_to(config, "0164_running_turns_index")
    apply_migrations(config, "0165_account_running_turns")
    # Read at that revision: the repository reads columns that later ones add.
    async with mcp_pool.acquire() as conn:
        [cap] = await conn.fetchrow(
            "SELECT max_running_turns FROM agent_local_accounts WHERE id = $1", owner
        )
        assert cap is None
        await conn.execute("UPDATE agent_local_accounts SET max_running_turns = 7")
    downgrade_to(config, "0164_running_turns_index")
    apply_migrations(config, "head")
    assert (await upgrade_store.local_accounts.get_account(owner)).max_running_turns is None
