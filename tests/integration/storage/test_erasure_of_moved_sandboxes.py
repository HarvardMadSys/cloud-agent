"""Erasing an account whose sandbox moved between servers: each may still hold a copy of its files."""

from __future__ import annotations

import itertools
import json
from datetime import timedelta
from typing import Any

import pytest
from tests.support.deletions import discarded
from tests.support.host_calls import AnswersCalls, Asked, answers, listed_sandbox
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.sandbox_restores import CONTAINER_NAME, RESTORE_HOST, covered, enrol_host

from cloud_agent.accounts import config
from cloud_agent.application.accounts import account_erasure
from cloud_agent.domain.accounts import AccountTransitionRefused
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_deletion import DISCARD_SANDBOX
from cloud_agent_shared.contract.manager_host import READ_INVENTORY

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

OWNER = "01MVED" + "0" * 20
SANDBOX = "asbx_restore"
HOSTS = ("runner-a", "runner-b", "runner-c")


class _Servers:
    """The sandbox managers of the servers: what each holds, and what it was asked."""

    def __init__(self) -> None:
        self.held: dict[str, list[dict[str, Any]]] = {}
        self.silent: set[str] = set()
        self.lose_answers = False
        self.asked: list[str] = []

    def manager(self, row: dict[str, Any]) -> Any:
        servers, host = self, row["host"]

        class Manager(AnswersCalls):
            @answers(READ_INVENTORY)
            async def listing(self, _asked: Asked) -> dict[str, Any]:
                servers.asked.append(host)
                if host in servers.silent:
                    raise SandboxManagerError(0, "no answer")
                return {"sandboxes": [listed_sandbox(**row) for row in servers.held.get(host, [])]}

            @answers(DISCARD_SANDBOX)
            async def discard(self, asked: Asked) -> dict[str, Any]:
                [container] = [
                    item
                    for item in servers.held[host]
                    if item["container_id"] == asked.request.expected_container_id
                ]
                assert container["origin_thread_id"] == asked.path["thread_id"]
                servers.held[host].remove(container)
                if servers.lose_answers:
                    raise SandboxManagerError(0, "no answer")
                return discarded(asked)

        return Manager()


@pytest.fixture
def servers(monkeypatch) -> _Servers:
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()
    servers = _Servers()
    monkeypatch.setattr(account_erasure, "sandbox_manager_for_host", servers.manager)
    return servers


async def _moved_from_a_to_b_to_c(
    pool, store, servers: _Servers, *, state: str = "stopped"
) -> None:
    """The account's one sandbox is on C, and A and B kept the containers it left."""
    await make_account(store, "moved@example.org", admission="approved", account_id=OWNER)
    job, _ = await covered(pool, store, user_id=OWNER)
    for host in HOSTS[1:]:
        await enrol_host(store, host, RESTORE_HOST)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_sandbox_checkpoints SELECT (jsonb_populate_record(c, "
            "jsonb_build_object('id', repeat('b', 32), 'host', 'runner-b', 'generation', 2, "
            "'object_key', c.object_key || '-b'))).* FROM agent_sandbox_checkpoints c"
        )
        await conn.execute(
            "UPDATE agent_sandboxes SET host = 'runner-c', generation = 3, state = $1, "
            "container_id = 'container-cc'",
            state,
        )
    servers.held = {
        host: [
            {
                "sandbox_id": SANDBOX,
                "generation": generation,
                "container_id": f"container-{host}",
                "origin_thread_id": job["thread_id"],
                "running": False,
            },
            {"sandbox_id": "asbx_someone_else", "container_id": "other", "running": True},
        ]
        for generation, host in enumerate(HOSTS[:2], start=1)
    }


async def _remove(pool, host: str) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET status = 'disabled', credential_hash = NULL "
            "WHERE host = $1",
            host,
        )


async def _close(store) -> None:
    await act(store, OWNER, "delete")
    await finish_termination(store, OWNER)


async def _delete_on_c(store) -> None:
    assert await request_delete(store, SANDBOX, discard=True) == "accepted"
    claim = await store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    assert await store.sandbox.complete_admin_sandbox_discard(**worker_fence(claim))


async def _erase(store) -> Any:
    return await account_erasure.erase_account(
        store, account_id=OWNER, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )


def _own(servers: _Servers, host: str) -> list[dict[str, Any]]:
    return [item for item in servers.held.get(host, []) if item["sandbox_id"] == SANDBOX]


@pytest.mark.parametrize("removed", [r for n in range(4) for r in itertools.combinations(HOSTS, n)])
async def test_every_server_a_sandbox_was_on_is_cleared_or_named(
    job_pool, job_store, servers, removed
):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    if "runner-c" not in removed:
        await _delete_on_c(job_store)
    for host in removed:
        await _remove(job_pool, host)

    impact = await job_store.admin_account_impact.account_impact(OWNER)
    result = await _erase(job_store)

    assert impact["hosts_to_clear"] == [host for host in HOSTS[:2] if host not in removed]
    assert [held["host"] for held in result.left_on_removed_hosts] == list(removed)
    assert impact["left_on_removed_hosts"] == result.left_on_removed_hosts
    for held in result.left_on_removed_hosts:
        assert held["sandboxes"] == [
            {"id": SANDBOX, "container_name": CONTAINER_NAME, "generation": 3}
        ]
    for host in HOSTS[:2]:
        assert bool(_own(servers, host)) == (host in removed)
        assert (host in servers.asked) != (host in removed)
        assert servers.held[host][-1]["sandbox_id"] == "asbx_someone_else"
    # Releasing a server later finds the end of the sandbox recorded for its receipts.
    recorded = await job_store.compute_resources.recorded_host_state(host="runner-a")
    assert recorded["erased"] == {SANDBOX: 3}


async def test_an_erasure_waits_for_the_silent_server_a_sandbox_came_from(
    job_pool, job_store, servers
):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    servers.silent = {"runner-a"}
    with pytest.raises(AccountTransitionRefused) as refused:
        await _erase(job_store)
    assert refused.value.code == "host_cleanup_pending"
    assert "runner-a" in str(refused.value) and "runner-b" not in str(refused.value)
    assert (await job_store.local_accounts.get_account(OWNER)).erased_at is None

    # B confirmed holding nothing any more, so it may be away for the next try.
    impact = await job_store.admin_account_impact.account_impact(OWNER)
    assert impact["hosts_to_clear"] == ["runner-a"]
    servers.silent = {"runner-b"}
    assert (await _erase(job_store)).account.erased_at is not None
    assert not _own(servers, "runner-a") and not _own(servers, "runner-b")


async def test_a_removal_whose_answer_was_lost_is_finished_by_the_next_erasure(
    job_pool, job_store, servers
):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    servers.lose_answers = True
    with pytest.raises(AccountTransitionRefused):
        await _erase(job_store)
    assert (await _erase(job_store)).account.erased_at is not None


async def test_a_running_copy_and_a_refused_erasure_delete_nothing(job_pool, job_store, servers):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    # The sandbox itself is still on a server in the pool: nothing else is touched before it.
    with pytest.raises(AccountTransitionRefused) as refused:
        await _erase(job_store)
    assert refused.value.code == "erase_blocked" and servers.asked == []

    await _remove(job_pool, "runner-c")
    servers.held["runner-a"][0]["running"] = True
    with pytest.raises(AccountTransitionRefused) as refused:
        await _erase(job_store)
    assert refused.value.code == "host_cleanup_pending" and _own(servers, "runner-a")
    # The server is online and answered: what is left to do is to stop the container there.
    assert "still running: container-ru on runner-a" in str(refused.value)
    assert "online" not in str(refused.value)

    servers.held["runner-a"][0]["running"] = False
    assert (await _erase(job_store)).account.erased_at is not None


async def test_a_server_with_a_running_and_an_undeleted_copy_is_told_as_both(
    job_pool, job_store, servers
):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    [copy] = _own(servers, "runner-a")
    # The generation is unreadable, so this one is not asked to be deleted.
    servers.held["runner-a"].append({**copy, "container_id": "odd", "generation": None})
    servers.held["runner-a"] += [
        {**copy, "container_id": f"running-{n}", "running": True} for n in range(7)
    ]
    with pytest.raises(AccountTransitionRefused) as refused:
        await _erase(job_store)
    assert "did not delete them: runner-a." in str(refused.value)
    assert "running-4 on runner-a and 2 more. Stop them" in str(refused.value)


async def _turn_on(pool, host: str) -> None:
    """A turn after this moment, which places the sandbox on ``host``, leaves a copy there."""
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_attempts SET host_id = $1, started_at = NOW(), finished_at = NOW() "
            "WHERE id = (SELECT max(id) FROM agent_attempts)",
            host,
        )


@pytest.mark.parametrize("back", ["turn", "checkpoint"])
@pytest.mark.parametrize("answer", ["removed", "nothing-held"])
async def test_an_answer_counts_until_the_sandbox_was_on_the_server_again(
    job_pool, job_store, servers, answer, back
):
    """An erasure was refused after B had answered, and the account was reopened."""
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    servers.silent = {"runner-a"}
    copies = _own(servers, "runner-b")
    if answer == "nothing-held":
        servers.held["runner-b"] = []
    with pytest.raises(AccountTransitionRefused):
        await _erase(job_store)
    async with job_pool.acquire() as conn:
        closed_at = await conn.fetchval("SELECT deleted_at FROM agent_local_accounts")
        removed = await conn.fetchval("SELECT count(*) FROM agent_superseded_container_removals")
    assert removed == (answer == "removed")

    async def asked() -> list[str]:
        impact = await job_store.admin_account_impact.account_impact(OWNER)
        return impact["hosts_to_clear"]

    await act(job_store, OWNER, "resume")
    # It stayed where it was.
    assert await asked() == ["runner-a"]

    if back == "turn":
        await _turn_on(job_pool, "runner-b")
    else:
        async with job_pool.acquire() as conn:
            await conn.execute(
                "INSERT INTO agent_sandbox_checkpoints SELECT (jsonb_populate_record(c, "
                "jsonb_build_object('id', repeat('d', 32), 'generation', 4, 'recorded_at', NOW(), "
                "'object_key', c.object_key || '-d'))).* FROM agent_sandbox_checkpoints c "
                "WHERE c.host = 'runner-b'"
            )
    await _close(job_store)
    assert await asked() == ["runner-a", "runner-b"]
    # An answer from before the reopening that is written down late does not count.
    await job_store.local_accounts.record_no_copies(
        account_id=OWNER, closed_at=closed_at, host="runner-b", sandboxes=[SANDBOX]
    )
    assert await asked() == ["runner-a", "runner-b"]

    servers.silent = set()
    servers.held["runner-b"] = [{**copies[0], "container_id": "newer", "generation": 4}]
    assert (await _erase(job_store)).account.erased_at is not None
    assert not _own(servers, "runner-b")


async def test_an_erasure_the_rows_refuse_deletes_no_copy(job_pool, job_store, servers):
    """The sandbox was lost with the server it was on, so a copy it left is all there is of it."""
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers, state="lost")
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    async with job_pool.acquire() as conn:
        # Another owner's row that needs one of the account's, as a later feature may have.
        await conn.execute(
            "CREATE TABLE agent_tmp_borrow (user_id TEXT NOT NULL, "
            "job_id TEXT REFERENCES agent_jobs (id))"
        )
        try:
            await conn.execute("INSERT INTO agent_tmp_borrow SELECT 'other', id FROM agent_jobs")
            with pytest.raises(AccountTransitionRefused) as refused:
                await _erase(job_store)
        finally:
            await conn.execute("DROP TABLE agent_tmp_borrow")
    assert refused.value.code == "erase_blocked"
    assert servers.asked == [] and _own(servers, "runner-a") and _own(servers, "runner-b")


async def test_the_copy_of_a_lost_sandbox_goes_only_with_its_closed_account(
    job_pool, job_store, servers
):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers, state="lost")
    resources = job_store.compute_resources
    copy = _own(servers, "runner-a")
    assert await resources.authorize_erased_removals(host="runner-a", containers=copy) == []
    await _close(job_store)
    await _remove(job_pool, "runner-c")
    result = await _erase(job_store)
    assert [held["host"] for held in result.left_on_removed_hosts] == ["runner-c"]
    assert not _own(servers, "runner-a")


@pytest.mark.parametrize("changing", [False, True], ids=["for-good", "during-a-move"])
async def test_a_machine_its_provider_ended_holds_nothing(job_pool, job_store, servers, changing):
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _close(job_store)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations (id, name, provider_id, mode, observed_state) "
            "VALUES ('gone', 'gone', 'p', 'provision', 'terminated')"
        )
        await conn.execute(
            "INSERT INTO agent_compute_nodes (id, allocation_id, provider_node_id, instance_identity, "
            "name) VALUES ('node', 'gone', 'node', 'node', 'node')"
        )
        await conn.execute(
            "UPDATE agent_runner_hosts SET compute_node_id = 'node' WHERE host = 'runner-a'"
        )
        if changing:
            # A is moving to another server, which may have the containers already.
            await conn.execute(
                "INSERT INTO agent_host_admission_holds (host, allocation_id, purpose, source_id, "
                "scope) VALUES ('runner-a', 'gone', 'rotation', 'move', 'all_claims')"
            )
    impact = await job_store.admin_account_impact.account_impact(OWNER)
    assert ("runner-a" in impact["hosts_to_clear"]) is changing
    if changing:
        return
    await _remove(job_pool, "runner-a")
    await _remove(job_pool, "runner-c")
    result = await _erase(job_store)
    assert [held["host"] for held in result.left_on_removed_hosts] == ["runner-c"]
    async with job_pool.acquire() as conn:
        audited = await conn.fetchval(
            "SELECT details->'left_on_removed_hosts' FROM agent_admin_audit_log "
            "WHERE action = 'agent.local_account.erase'"
        )
    assert json.loads(audited) == result.left_on_removed_hosts


@pytest.mark.parametrize("before", [False, True], ids=["copied-before", "deleted-before"])
@pytest.mark.parametrize("host", ["runner-a", "runner-c"])
async def test_an_erasure_waits_for_a_replacement_with_a_copy(
    job_pool, job_store, servers, host, before
):
    """Runner C deleted the chat, and runner A its earlier container, before or after the copy."""
    await _moved_from_a_to_b_to_c(job_pool, job_store, servers)
    await _delete_on_c(job_store)
    await _close(job_store)
    servers.silent = {"runner-b"}
    # A deletes its container, and B keeps this erasure open.
    with pytest.raises(AccountTransitionRefused):
        await _erase(job_store)
    servers.silent = set()
    async with job_pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_compute_allocations "
            "(id, name, provider_id, mode, observed_state, slot_host) "
            "VALUES ('new', 'replacement-1', 'p', 'provision', 'ready', $1)",
            host,
        )
        await conn.execute(
            "INSERT INTO agent_compute_operations (id, request_id, fingerprint, kind, "
            "allocation_id, parameters, state, result, created_at) VALUES "
            "('copy', 'copy', 'f', 'acquire', 'new', '{}', 'succeeded', "
            "'{\"copy_started\": true}', NOW() + $1::interval)",
            timedelta(hours=1) if before else timedelta(hours=-1),
        )
    if not before:
        with pytest.raises(AccountTransitionRefused, match="replacement-1") as refused:
            await _erase(job_store)
        assert refused.value.code == "host_cleanup_pending"
        async with job_pool.acquire() as conn:
            await conn.execute("UPDATE agent_compute_allocations SET observed_state='terminated'")
    assert (await _erase(job_store)).account.erased_at is not None


async def _handed_over_by_a(pool, store, servers: _Servers) -> None:
    """The sandbox lives in its checkpoint, and runner A still has the container it left."""
    await make_account(store, "moved@example.org", admission="approved", account_id=OWNER)
    job, _ = await covered(pool, store, user_id=OWNER)
    await enrol_host(store, "runner-c", RESTORE_HOST)
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'cold'")
    servers.held = {
        "runner-a": [
            {
                "sandbox_id": SANDBOX,
                "generation": 1,
                "container_id": "container-aa",
                "origin_thread_id": job["thread_id"],
                "running": False,
            }
        ]
    }


async def _deleted_without_asking(store) -> None:
    await _close(store)
    assert await request_delete(store, SANDBOX, discard=True) == "accepted"


async def test_a_removed_server_that_a_waiting_sandbox_left_is_named(job_pool, job_store, servers):
    """The deletion asked no server, so it says nothing of the container."""
    await _handed_over_by_a(job_pool, job_store, servers)
    await _remove(job_pool, "runner-a")
    await _deleted_without_asking(job_store)

    [left] = (await _erase(job_store)).left_on_removed_hosts

    assert left["host"] == "runner-a"
    assert [held["container_name"] for held in left["sandboxes"]] == [CONTAINER_NAME]


@pytest.mark.parametrize("returns", [True, False])
async def test_a_silent_server_that_a_waiting_sandbox_left_is_waited_for(
    job_pool, job_store, servers, returns
):
    """The administrator can end the wait by removing it."""
    await _handed_over_by_a(job_pool, job_store, servers)
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET last_heartbeat_at = NOW() - INTERVAL '3 days' "
            "WHERE host = 'runner-a'"
        )
    servers.silent = {"runner-a"}
    await _deleted_without_asking(job_store)

    with pytest.raises(AccountTransitionRefused) as refused:
        await _erase(job_store)
    assert refused.value.code == "host_cleanup_pending"
    assert "runner-a" in str(refused.value)

    if returns:
        servers.silent = set()
    else:
        await _remove(job_pool, "runner-a")
    result = await _erase(job_store)

    named = [left["host"] for left in result.left_on_removed_hosts]
    assert (named, len(_own(servers, "runner-a"))) == (([], 0) if returns else (["runner-a"], 1))
