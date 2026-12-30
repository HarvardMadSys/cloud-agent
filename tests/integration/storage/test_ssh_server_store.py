"""Real PostgreSQL behaviour of owners' SSH servers and their per-chat selection."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import asyncpg
import pytest
from tests.support.ssh_keys import host_key

from cloud_agent.application.integrations.ssh_servers import push_ssh_access
from cloud_agent.domain.ssh_servers import SshServerConflict, SshServerUnavailable
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.storage.repositories.ssh_servers import _RUNNING_GROUPS_SQL
from cloud_agent_shared.contract.call import Unread
from cloud_agent_shared.contract.manager_environment import APPLY_SSH_ACCESS

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_HOST_KEY = host_key()


async def _server(store, *, owner="alice", name="gpu", ready=True) -> dict:
    row = await store.ssh_servers.create_ssh_server(
        user_id=owner,
        values={
            "id": str(uuid.uuid4()),
            "name": name,
            "description": "",
            "address": "gpu.example.org",
            "port": 22,
            "username": "ubuntu",
            "public_key": "ssh-ed25519 AAAA cloud-agent:gpu",
            "private_key_ciphertext": "ciphertext-current",
        },
    )
    if ready:
        row = await store.ssh_servers.update_ssh_server(
            user_id=owner,
            server_id=row["id"],
            revision=row["revision"],
            values={
                "status": "ready",
                "pinned_ipv4": "93.184.216.34",
                "host_key_type": "ssh-ed25519",
                "host_key": _HOST_KEY,
            },
            event="verified",
        )
    return row


async def _chat(store, *, owner="alice", ssh_server_ids=None) -> dict:
    return await store.conversation_commands.create_job(
        user_id=owner,
        repo="org/repo",
        task_prompt="work",
        runtime="claude-code",
        model="test-model",
        environment_selection={},
        ssh_server_ids=ssh_server_ids,
    )


async def _events(pool, server_id: str) -> list[str]:
    async with pool.acquire() as conn:
        rows = await conn.fetch(
            "SELECT kind FROM agent_ssh_server_events WHERE server_id = $1::uuid ORDER BY id",
            server_id,
        )
    return [row["kind"] for row in rows]


async def test_names_are_unique_among_an_owners_live_servers(job_store, job_pool):
    first = await _server(job_store)
    with pytest.raises(SshServerConflict):
        await _server(job_store)
    assert (await _server(job_store, owner="bob"))["name"] == "gpu"
    assert await job_store.ssh_servers.get_ssh_server(user_id="bob", server_id=first["id"]) is None

    archived = await job_store.ssh_servers.archive_ssh_server(
        user_id="alice", server_id=first["id"]
    )

    assert archived["private_key_ciphertext"] is None and archived["status"] == "pending"
    assert (
        await job_store.ssh_servers.get_ssh_server(user_id="alice", server_id=first["id"]) is None
    )
    assert (await _server(job_store))["id"] != first["id"], "an archived name can be used again"
    assert await _events(job_pool, first["id"]) == ["created", "verified", "archived"]


async def test_updates_are_compare_and_set_and_keep_json(job_store):
    server = await _server(job_store, ready=False)
    scanned = [{"type": "ssh-ed25519", "key": _HOST_KEY, "fingerprint": "SHA256:x"}]

    updated = await job_store.ssh_servers.update_ssh_server(
        user_id="alice",
        server_id=server["id"],
        revision=server["revision"],
        values={"scanned_ipv4": "93.184.216.34", "scanned_host_keys": scanned},
        event="updated",
    )
    stale = await job_store.ssh_servers.update_ssh_server(
        user_id="alice",
        server_id=server["id"],
        revision=server["revision"],
        values={"description": "late"},
        event="updated",
    )

    assert updated["scanned_host_keys"] == scanned
    assert updated["revision"] == server["revision"] + 1
    assert stale is None
    await _server(job_store, name="other")
    with pytest.raises(SshServerConflict):
        await job_store.ssh_servers.update_ssh_server(
            user_id="alice",
            server_id=server["id"],
            revision=updated["revision"],
            values={"name": "other"},
            event="updated",
        )


async def test_a_ready_server_must_have_its_pin_and_key(job_store, job_pool):
    server = await _server(job_store, ready=False)
    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_ssh_servers SET status = 'ready' WHERE id = $1::uuid", server["id"]
            )


async def _reserve(store, server, *, owner="alice", limit=3) -> int | None:
    return await store.ssh_servers.reserve_ssh_check(
        user_id=owner, server_id=server["id"], step="scan", limit=limit, seconds=3600
    )


async def test_checks_are_counted_per_owner(job_store, job_pool):
    server = await _server(job_store, ready=False)
    for kind in ("scanned", "check_failed", "verified"):
        check = await _reserve(job_store, server)
        assert check is not None
        await job_store.ssh_servers.finish_ssh_check(check_id=check, kind=kind, detail={})
    # However each ended, it counts, once.
    assert await _events(job_pool, server["id"]) == [
        "created",
        "scanned",
        "check_failed",
        "verified",
    ]
    assert await _reserve(job_store, server, limit=3) is None
    assert await _reserve(job_store, server, limit=4) is not None
    others = await _server(job_store, owner="bob", ready=False)
    assert await _reserve(job_store, others, owner="bob", limit=1) is not None


async def test_an_owners_last_check_is_taken_once_and_counts_unfinished(job_store, job_pool):
    server = await _server(job_store, ready=False)
    taken = await asyncio.gather(*(_reserve(job_store, server, limit=2) for _ in range(5)))
    assert sum(check is not None for check in taken) == 2, "replicas share one limit"
    async with job_pool.acquire() as conn:
        details = await conn.fetch(
            "SELECT detail->>'step' AS step, detail->>'error' AS error "
            "FROM agent_ssh_server_events WHERE server_id = $1::uuid AND kind = 'check_failed'",
            server["id"],
        )
        assert [tuple(row) for row in details] == [("scan", "unfinished")] * 2
        # Out of the window, a check is counted no longer.
        await conn.execute(
            "UPDATE agent_ssh_server_events SET created_at = NOW() - INTERVAL '2 hours' "
            "WHERE server_id = $1::uuid",
            server["id"],
        )
    assert await _reserve(job_store, server, limit=1) is not None


async def test_a_chat_selects_only_its_owners_ready_servers(job_store, job_pool):
    ready = await _server(job_store)
    pending = await _server(job_store, name="lab", ready=False)
    foreign = await _server(job_store, owner="bob", name="bobs")
    chat = await _chat(job_store)

    with pytest.raises(SshServerUnavailable) as refused:
        await job_store.ssh_servers.replace_thread_ssh_bindings(
            user_id="alice", thread_id=chat["thread_id"], server_ids=[pending["id"], foreign["id"]]
        )
    assert set(refused.value.server_ids) == {pending["id"], foreign["id"]}
    assert (
        await job_store.ssh_servers.replace_thread_ssh_bindings(
            user_id="bob", thread_id=chat["thread_id"], server_ids=[]
        )
        is None
    )

    chosen = await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=chat["thread_id"], server_ids=[ready["id"]]
    )
    cleared = await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=chat["thread_id"], server_ids=[]
    )

    assert chosen == [{"server_id": ready["id"], "enabled": True, "name": "gpu", "status": "ready"}]
    assert cleared[0]["enabled"] is False
    assert await _events(job_pool, ready["id"]) == ["created", "verified", "enabled", "disabled"]


async def test_a_server_on_for_a_chat_stays_selectable_while_it_is_checked_again(job_store):
    gpu = await _server(job_store)
    lab = await _server(job_store, name="lab")
    fresh = await _server(job_store, name="fresh", ready=False)
    chat = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    await job_store.ssh_servers.update_ssh_server(
        user_id="alice",
        server_id=gpu["id"],
        revision=gpu["revision"],
        values={"status": "pending", "pinned_ipv4": None, "host_key": None},
        event="updated",
    )

    kept = await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=chat["thread_id"], server_ids=[gpu["id"], lab["id"]]
    )
    with pytest.raises(SshServerUnavailable) as refused:
        await job_store.ssh_servers.replace_thread_ssh_bindings(
            user_id="alice", thread_id=chat["thread_id"], server_ids=[gpu["id"], fresh["id"]]
        )

    assert {(row["name"], row["enabled"]) for row in kept} == {("gpu", True), ("lab", True)}
    assert refused.value.server_ids == [fresh["id"]]
    state = await job_store.ssh_servers.ssh_group_state(thread_id=chat["thread_id"])
    (member,) = state["members"]
    assert [server["name"] for server in member["servers"]] == ["lab"]


async def test_a_new_chat_gets_its_servers_in_the_creating_transaction(job_store, job_pool):
    ready = await _server(job_store)
    pending = await _server(job_store, name="lab", ready=False)

    chat = await _chat(job_store, ssh_server_ids=[ready["id"]])
    with pytest.raises(SshServerUnavailable):
        await _chat(job_store, ssh_server_ids=[ready["id"], pending["id"]])

    bindings = await job_store.ssh_servers.list_thread_ssh_bindings(
        user_id="alice", thread_id=chat["thread_id"]
    )
    assert [binding["server_id"] for binding in bindings] == [ready["id"]]
    async with job_pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM agent_threads") == 1


async def _group(pool, members: list[tuple[dict, int | None]]) -> str:
    origin = members[0][0]
    sandbox_id = f"asbx_{uuid.uuid4().hex[:12]}"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            INSERT INTO agent_sandboxes
                (id, user_id, origin_thread_id, host, container_name, runtime_id,
                 execution_profile, state)
            VALUES ($1, $2, $3, 'machine', $4, 'claude-code', 'trusted-v1', 'running')
            """,
            sandbox_id,
            origin["user_id"],
            origin["thread_id"],
            f"container-{sandbox_id}",
        )
        for job, slot in members:
            await conn.execute(
                """
                INSERT INTO agent_thread_sandbox_memberships
                    (thread_id, user_id, sandbox_id, resident_slot_id)
                VALUES ($1, $2, $3, $4)
                """,
                job["thread_id"],
                job["user_id"],
                sandbox_id,
                slot,
            )
    return sandbox_id


async def test_a_group_state_lists_every_members_usable_servers_at_a_new_revision(
    job_store, job_pool
):
    gpu = await _server(job_store)
    lab = await _server(job_store, name="lab")
    plain = await _chat(job_store)
    assert await job_store.ssh_servers.ssh_group_state(thread_id=plain["thread_id"]) is None

    origin = await _chat(job_store, ssh_server_ids=[gpu["id"], lab["id"]])
    fork = await _chat(job_store)
    sandbox_id = await _group(job_pool, [(origin, 0), (fork, None)])
    await job_store.ssh_servers.archive_ssh_server(user_id="alice", server_id=lab["id"])

    first = await job_store.ssh_servers.ssh_group_state(thread_id=fork["thread_id"])
    second = await job_store.ssh_servers.ssh_group_state(thread_id=origin["thread_id"])

    assert second["revision"] > first["revision"]
    assert first["sandbox_id"] == sandbox_id
    members = {member["thread_id"]: member for member in first["members"]}
    assert members[origin["thread_id"]]["slot_id"] == 0
    assert [server["name"] for server in members[origin["thread_id"]]["servers"]] == ["gpu"]
    assert members[fork["thread_id"]] == {
        "thread_id": fork["thread_id"],
        "slot_id": None,
        "servers": [],
    }

    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=origin["thread_id"], server_ids=[]
    )
    emptied = await job_store.ssh_servers.ssh_group_state(thread_id=origin["thread_id"])
    assert emptied is not None, "a group that ever selected a server keeps receiving its state"
    assert all(member["servers"] == [] for member in emptied["members"])


async def test_a_deleted_chat_no_longer_opens_its_servers_to_the_group(job_store, job_pool):
    gpu = await _server(job_store)
    origin = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    fork = await _chat(job_store)
    await _group(job_pool, [(origin, 0), (fork, 1)])
    # The owner deletes the chat that had gpu on; a failed Fork's placeholder
    # is tombstoned the same way. Neither runs again, and neither can be
    # switched off any more: the bindings routes no longer find the chat.
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1", origin["thread_id"]
        )
    assert (
        await job_store.ssh_servers.list_thread_ssh_bindings(
            user_id="alice", thread_id=origin["thread_id"]
        )
        is None
    )

    state = await job_store.ssh_servers.ssh_group_state(thread_id=fork["thread_id"])

    assert state is not None, "the group is still told, so the host closes what was open"
    assert all(member["servers"] == [] for member in state["members"])


async def test_a_change_reaches_the_running_groups_of_its_chats_and_servers(job_store, job_pool):
    gpu = await _server(job_store)
    origin = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    other = await _chat(job_store)
    sandbox_id = await _group(job_pool, [(origin, 1)])
    await _group(job_pool, [(other, 0)])

    by_server = await job_store.ssh_servers.running_groups_for_ssh_change(server_id=gpu["id"])
    by_thread = await job_store.ssh_servers.running_groups_for_ssh_change(
        thread_ids=[origin["thread_id"]]
    )

    assert by_server == [
        {
            "sandbox_id": sandbox_id,
            "origin_thread_id": origin["thread_id"],
            "host": "machine",
            "sandbox_manager_url": None,
            "resident_thread_id": None,
        }
    ]
    assert by_thread == by_server
    async with job_pool.acquire() as conn:
        await conn.execute("UPDATE agent_sandboxes SET state = 'stopped' WHERE id = $1", sandbox_id)
    assert await job_store.ssh_servers.running_groups_for_ssh_change(server_id=gpu["id"]) == []


async def test_a_change_reads_only_the_memberships_of_its_chats(job_pool):
    """Every turn's start asks this, so it must not read the memberships of every chat."""
    async with job_pool.acquire() as conn, conn.transaction():
        await conn.execute("SET LOCAL enable_seqscan = off")
        plan = await conn.fetch(f"EXPLAIN {_RUNNING_GROUPS_SQL}", ["chat"], None, None, 100)
    # A plan that reads all of them, in the table or in an index, has no such condition.
    assert "Index Cond: (thread_id = " in "\n".join(row[0] for row in plan)


async def test_batch_states_preserve_revocation_and_revision_order_in_three_queries(
    job_store, job_pool
):
    from contextlib import asynccontextmanager

    from cloud_agent.storage.repositories.ssh_servers import PostgresSshServerRepository

    gpu = await _server(job_store)
    first = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    peer = await _chat(job_store)
    second = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    first_group = await _group(job_pool, [(first, 0), (peer, 1)])
    second_group = await _group(job_pool, [(second, 0)])
    origins = [first["thread_id"], second["thread_id"]]
    queries = []

    class Connection:
        def __init__(self, conn):
            self.conn = conn

        async def fetch(self, sql, *args):
            queries.append(sql)
            return await self.conn.fetch(sql, *args)

    class Pool:
        @asynccontextmanager
        async def acquire(self):
            async with job_pool.acquire() as conn:
                yield Connection(conn)

    repository = PostgresSshServerRepository(Pool())
    before = await repository.ssh_group_states(thread_ids=origins)
    assert len(queries) == 3
    assert "nextval" in queries[0]
    assert [before[origin]["sandbox_id"] for origin in origins] == [first_group, second_group]
    assert len(before[origins[0]]["members"]) == 2
    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=origins[0], server_ids=[]
    )
    after = await repository.ssh_group_states(thread_ids=origins)
    assert all(
        after[origin]["revision"] > max(s["revision"] for s in before.values())
        for origin in origins
    )
    assert all(member["servers"] == [] for member in after[origins[0]]["members"])
    assert after[origins[1]]["members"][0]["servers"][0]["id"] == gpu["id"]
    first_page = await repository.running_groups_for_ssh_change(server_id=gpu["id"], limit=1)
    second_page = await repository.running_groups_for_ssh_change(
        server_id=gpu["id"], limit=1, after_sandbox_id=first_page[0]["sandbox_id"]
    )
    assert {first_page[0]["sandbox_id"], second_page[0]["sandbox_id"]} == {
        first_group,
        second_group,
    }


async def _manager_host(store, host: str) -> str:
    """Enroll a host whose sandbox manager answers at its own address."""
    url = f"http://{host}.test:9000"
    await store.host_pool.register_host(
        host=host, credential_hash=f"hash-{host}", sandbox_manager_url=url
    )
    return url


def _sandbox_managers(monkeypatch, known: dict[str, set[str]]) -> list[tuple[str, str, Any]]:
    """Sandbox managers that know only these chats, as one does right after a restart.

    Each answers an unknown chat with the 404 its SSH route gives. Returns the
    states applied, with the manager and the chat each was addressed to.
    """
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "ssh-store-test-signing-key")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "ssh-store-test-key")
    applied: list[tuple[str, str, Any]] = []

    async def send(client, call, asked, *, reading, workspace_id):
        assert (call, reading) == (APPLY_SSH_ACCESS, Unread)
        if workspace_id not in known.get(client._base_url, set()):
            raise SandboxManagerError(404, "shared chat workspace is not materialized")
        applied.append((client._base_url, workspace_id, asked.access))
        return reading()

    monkeypatch.setattr(SandboxManagerClient, "send", send)
    return applied


@pytest.mark.parametrize("knows", ["fork"])
async def test_a_push_reaches_its_group_through_a_chat_its_manager_knows(
    job_store, job_pool, monkeypatch, knows
):
    gpu = await _server(job_store)
    origin = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    fork = await _chat(job_store)
    url = await _manager_host(job_store, "machine")
    # The fork holds a slot and the origin none, as after the owner deleted
    # the origin chat: the fork is the chat a push used to address.
    await _group(job_pool, [(origin, None), (fork, 1)])
    async with job_pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_thread_sandbox_memberships SET native_session_id = 'native-fork' "
            "WHERE thread_id = $1",
            fork["thread_id"],
        )
    # A restarted manager has re-learned only the origin, from its container's
    # labels; one that has since been sent the group's manifest knows only the
    # chats holding slots.
    thread = {"origin": origin["thread_id"], "fork": fork["thread_id"]}[knows]
    applied = _sandbox_managers(monkeypatch, {url: {thread}})
    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=origin["thread_id"], server_ids=[]
    )

    await push_ssh_access(job_store, thread_ids=[origin["thread_id"]])

    [(where, workspace_id, access)] = applied
    assert (where, workspace_id) == (url, thread)
    assert access.members == [], "gpu is off: the group keeps nothing"


async def test_a_push_goes_to_the_groups_host_not_where_a_members_turn_runs(
    job_store, job_pool, monkeypatch
):
    gpu = await _server(job_store)
    chat = await _chat(job_store, ssh_server_ids=[gpu["id"]])
    home = await _manager_host(job_store, "machine")
    elsewhere = await _manager_host(job_store, "elsewhere")
    await _group(job_pool, [(chat, 0)])
    # The chat's latest job has an attempt running on another host.
    async with job_pool.acquire() as conn:
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, host_id)
            VALUES ($1, $2, 1, 'worker', 1, NOW() + INTERVAL '5 minutes', 'elsewhere')
            RETURNING id
            """,
            chat["id"],
            chat["thread_id"],
        )
        await conn.execute(
            "UPDATE agent_jobs SET state = 'running', current_attempt_id = $2 WHERE id = $1",
            chat["id"],
            attempt_id,
        )
    applied = _sandbox_managers(
        monkeypatch, {home: {chat["thread_id"]}, elsewhere: {chat["thread_id"]}}
    )
    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id="alice", thread_id=chat["thread_id"], server_ids=[]
    )

    await push_ssh_access(job_store, thread_ids=[chat["thread_id"]])

    assert [(where, workspace_id) for where, workspace_id, _ in applied] == [
        (home, chat["thread_id"])
    ]


async def test_a_fork_starts_with_its_sources_ssh_selection(job_store, job_pool):
    from tests.support.agent_jobs import reserve_shared_chat as _reserve_shared_chat

    job, claim, sandbox = await _reserve_shared_chat(job_store)
    owner = job["user_id"]
    gpu = await _server(job_store, owner=owner)
    lab = await _server(job_store, owner=owner, name="lab")
    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id=owner, thread_id=job["thread_id"], server_ids=[gpu["id"], lab["id"]]
    )
    await job_store.ssh_servers.replace_thread_ssh_bindings(
        user_id=owner, thread_id=job["thread_id"], server_ids=[gpu["id"]]
    )
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-ssh-fork", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )
    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-source",
        idle_timeout_seconds=1800,
        base_sha=job["base_sha"],
    )
    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="succeeded",
    )

    operation = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=owner, idempotency_key="ssh-fork"
    )

    assert operation is not None
    async with job_pool.acquire() as conn:
        copied = await conn.fetch(
            """
            SELECT server_id::text AS server_id, enabled FROM agent_ssh_thread_bindings
            WHERE thread_id = $1 ORDER BY enabled
            """,
            operation["target_thread_id"],
        )
    assert [(row["server_id"], row["enabled"]) for row in copied] == [
        (lab["id"], False),
        (gpu["id"], True),
    ]
