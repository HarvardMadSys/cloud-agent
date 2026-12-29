"""Erasing an account that used the whole product, on real Postgres.

Its turns go through the real claim, reservation, admission, settlement and
finish, so each names its attempt, its sandbox has the history the database
wrote, and an administrator's request deletes the sandbox. The account also
gets a row in every other table erasure reaches, which covers a table added
later. A second account did all the same and must keep every row.
"""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING, Any

import pytest
import tests.integration.servers.test_pending_message_queue as queue
from tests.integration.servers.test_pending_message_queue import api as api
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.model_connections import verified_connection
from tests.support.owner_rows import add_missing_rows, table_rows
from tests.support.sandbox_deletions import request_delete, worker_fence
from tests.support.teams import join, new_team

from cloud_agent.accounts import config
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.api.deps import get_owner_directory
from cloud_agent.domain.accounts import AccountTransitionRefused
from cloud_agent.storage._sql.local_erasure import (
    THREAD_KEYED_TABLES,
    _references,
    owner_tables,
)
from cloud_agent_host.environment_tests import environment_run_spec

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tests.integration.servers.test_pending_message_queue import Api

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

MODEL = "provider-model"
PROVIDED = "oconn_" + "f" * 32
ARCHIVE = "s3://archives/erased.tar"
#: A team's own rows: they name people and belong to nobody, and
#: ``test_account_erasure_store.py`` covers what erasure does to them.
TEAM_TABLES = {"agent_teams", "agent_team_invitations", "agent_team_audit_events"}


@pytest.fixture(autouse=True)
def _local_accounts(api, monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()
    owners = LocalOwnerDirectory(api.store.local_accounts)
    api.app.dependency_overrides[get_owner_directory] = lambda: owners


async def _erased_tables(conn: Any) -> list[str]:
    """Every table erasure reaches, by an owner column or through foreign keys."""
    references = await _references(conn)
    reached: set[str] = set()
    todo = [*await owner_tables(conn), *THREAD_KEYED_TABLES]
    while todo:
        table = todo.pop()
        if table not in reached:
            reached.add(table)
            todo += [ref.child for ref in references.get(table, [])]
    return sorted(reached - TEAM_TABLES)


def _asked_for(thread_id: str) -> Mapping[str, Mapping[str, Any]]:
    """What some tables need and the catalog does not say, such as the values of a check."""
    digest = "0" * 64
    return {
        "agent_environment_snapshots": {"setup_fingerprint": digest},
        "agent_environment_version_variables": {"phase": "runtime"},
        "agent_memories": {"origin": "manual"},
        "agent_native_memory_imports": {"content_digest": digest, "repo": "owner/repo"},
        "agent_native_session_edges": {"source_native_session_id": "source"},
        "agent_operation_measurements": {"thread_id": thread_id},
        "agent_operator_connection_residencies": {"operator_connection_id": PROVIDED},
        "agent_sandbox_checkpoints": {"sha256": digest},
        "agent_sandbox_deletion_attempts": {"stage": "stop_verification", "outcome": "running"},
        "agent_records": {"record": "note"},
        "agent_skills": {"source": "created"},
        "agent_spans": {"kind": "event", "state": "open", "clock": "read"},
        "agent_ssh_server_events": {"kind": "created"},
        "agent_subscription_models": {"models": ["m1"]},
    }


async def _use_everything(api: Api, monkeypatch, email: str, team: Any) -> str:
    """An account whose turns finished, failed, were stopped, forked and never started."""
    async with api.pool.acquire() as conn:
        tables = await _erased_tables(conn)
        before = await table_rows(conn, tables)
    owner = await make_account(api.store, email, admission="approved")
    await join(api.store, team.id, owner, owner=team.owner_user_id)
    # The fixture's owner override reads this name on every request.
    monkeypatch.setattr(queue, "_OWNER", owner)
    api.connection = await verified_connection(api.store, owner, models=(MODEL,))
    upload = await api.client.post(
        "/v1/agent/uploads",
        json={
            "path": "notes.txt",
            "content_type": "text/plain",
            "content_base64": base64.b64encode(b"notes").decode(),
        },
    )
    assert upload.status_code == 201, upload.text
    first = await api.create(model=MODEL, attachment_ids=[upload.json()["id"]])
    turn = await api.start(first)
    reported = await api.client.post(
        f"/v1/agent/worker/jobs/{first['id']}/events:batch",
        json={"events": [{"event_type": "message", "payload": {"text": "ok"}, "event_seq": 1}]},
        headers={"Authorization": f"Bearer {turn['worker_token']}"},
    )
    assert reported.status_code == 201, reported.text
    await api.finish(turn)
    for state in ("failed", "cancelled"):
        sent = await api.send(first["thread_id"], f"ends {state}")
        assert sent.status_code == 201, sent.text
        await api.run(sent.json()["job"], state)
    await api.fork(first)
    side_chat = await api.fork(first)
    goal = await api.create(model=MODEL, goal={"objective": "finish it", "max_rounds": 3})
    assert (await api.send(goal["thread_id"], "waits")).status_code == 201
    stopped = await api.client.post(f"/v1/agent/jobs/{goal['id']}/cancel")
    assert stopped.status_code == 200, stopped.text
    async with api.pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "UPDATE agent_threads SET side_chat_of = $1 WHERE id = $2",
            first["thread_id"],
            side_chat["thread_id"],
        )
        await add_missing_rows(
            conn,
            tables,
            user_id=owner,
            before=before,
            given=_asked_for(first["thread_id"]),
        )
    return owner


async def _delete_sandbox(api: Api, owner: str) -> None:
    """Archive and delete the account's sandbox as an administrator's request does."""
    async with api.pool.acquire() as conn:
        sandbox = await conn.fetchval("SELECT id FROM agent_sandboxes WHERE user_id = $1", owner)
    assert (
        await request_delete(
            api.store,
            sandbox,
            sandbox_manager_confirmed_stopped=True,
            confirmed_docker_status="stopped",
        )
        == "accepted"
    )
    claim = await api.store.sandbox.claim_due_admin_sandbox_deletion(ttl_seconds=60)
    assert claim is not None and claim["id"] == sandbox
    fence = worker_fence(claim)
    assert await api.store.sandbox.record_admin_sandbox_archive(
        **fence, archive_key=ARCHIVE, sha256="a" * 64, size_bytes=1
    )
    assert await api.store.sandbox.complete_admin_sandbox_deletion(**fence)


async def test_an_account_that_used_everything_is_erased_and_another_keeps_every_row(
    api: Api, monkeypatch
):
    lead = await make_account(api.store, "lead@example.org", admission="approved")
    team = await new_team(api.store, lead)
    await api.store.operator_models.create_operator_connection(
        values={
            "id": PROVIDED,
            "name": "Provider",
            "base_url": "https://provider.example/v1",
            "models": ["m1"],
            "api_key_ciphertext": "ciphertext",
            "model_checks": {},
        }
    )
    async with api.pool.acquire() as conn:
        tables = await _erased_tables(conn)
    await _use_everything(api, monkeypatch, "other@example.org", team)
    async with api.pool.acquire() as conn:
        others = await table_rows(conn, tables)
    owner = await _use_everything(api, monkeypatch, "owner@example.org", team)
    async with api.pool.acquire() as conn:
        used = await table_rows(conn, tables)
    assert [table for table in tables if not used[table] - others[table]] == []

    await act(api.store, owner, "delete")
    await finish_termination(api.store, owner)
    await _delete_sandbox(api, owner)
    result = await api.store.local_accounts.erase_account(
        account_id=owner, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )

    assert set(tables) <= set(result.deleted)
    assert result.retained_archives == [ARCHIVE]
    async with api.pool.acquire() as conn:
        left = await table_rows(conn, tables)
    assert {
        table: rows - others[table] for table, rows in left.items() if rows - others[table]
    } == {}
    assert {table: rows - left[table] for table, rows in others.items() if rows - left[table]} == {}


async def _erase(api: Api, owner: str) -> Any:
    return await api.store.local_accounts.erase_account(
        account_id=owner, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )


async def _chat_and_unclean_run(api: Api, monkeypatch) -> tuple[str, dict[str, Any]]:
    """An account whose sandbox and ended environment run only their server can clean up."""
    owner = await make_account(api.store, "left@example.org", admission="approved")
    monkeypatch.setattr(queue, "_OWNER", owner)
    api.connection = await verified_connection(api.store, owner, models=(MODEL,))
    job = await api.create(model=MODEL)
    await api.run(job)
    async with api.pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, host, "
            "state, lease_generation) SELECT 'run-left', $1, 'o/r', 'sha', "
            "t.environment_binding_id, $2, 'failed', 1 "
            "FROM agent_threads t WHERE t.id = $3",
            owner,
            queue._HOST,
            job["thread_id"],
        )
        sandbox = await conn.fetchrow(
            "SELECT id, container_name, generation FROM agent_sandboxes WHERE user_id = $1", owner
        )
    await act(api.store, owner, "delete")
    await finish_termination(api.store, owner)
    return owner, dict(sandbox)


async def test_what_a_removed_server_still_holds_is_named_and_does_not_stop_an_erasure(
    api: Api, monkeypatch
):
    owner, sandbox = await _chat_and_unclean_run(api, monkeypatch)
    # Nobody can delete it: the sandbox still counts as running, and nobody answers for it.
    assert await api.store.host_pool.remove_host(host=queue._HOST, allow_unmoved=True) == "ok"
    assert await request_delete(api.store, sandbox["id"], discard=True) == "not_stopped"
    spec = environment_run_spec("run-left", 1, None)
    run = {"id": "run-left", "container_name": spec.container_name, "generation": 1}
    left = [{"host": queue._HOST, "sandboxes": [sandbox], "environment_runs": [run]}]
    impact = await api.store.admin_account_impact.account_impact(owner)
    assert impact["left_on_removed_hosts"] == left
    assert impact["sandboxes"] == impact["unsettled_environment_runs"] == 0

    result = await _erase(api, owner)

    assert result.left_on_removed_hosts == left
    async with api.pool.acquire() as conn:
        assert not await conn.fetchval("SELECT count(*) FROM agent_sandboxes")
        audited = await conn.fetchval(
            "SELECT details->'left_on_removed_hosts' FROM agent_admin_audit_log "
            "WHERE target_user_id = $1 AND action = 'agent.local_account.erase'",
            owner,
        )
    assert json.loads(audited) == left


async def test_an_erasure_waits_for_a_server_that_is_only_offline(api: Api, monkeypatch):
    owner, sandbox = await _chat_and_unclean_run(api, monkeypatch)
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET status = 'offline', "
            "last_heartbeat_at = NOW() - INTERVAL '30 days'"
        )
    impact = await api.store.admin_account_impact.account_impact(owner)
    assert impact["left_on_removed_hosts"] == []
    assert impact["sandboxes"] == impact["unsettled_environment_runs"] == 1
    with pytest.raises(AccountTransitionRefused) as run:
        await _erase(api, owner)
    assert run.value.code == "host_cleanup_pending"
    async with api.pool.acquire() as conn:
        await conn.execute("UPDATE agent_environment_runs SET cleanup_complete = TRUE")
    with pytest.raises(AccountTransitionRefused) as held:
        await _erase(api, owner)
    assert held.value.code == "erase_blocked"
    async with api.pool.acquire() as conn:
        assert await conn.fetchval("SELECT id FROM agent_sandboxes") == sandbox["id"]


async def test_an_erasure_waits_for_a_deletion_a_removed_server_is_still_answering(
    api: Api, monkeypatch
):
    owner, sandbox = await _chat_and_unclean_run(api, monkeypatch)
    assert await api.store.host_pool.remove_host(host=queue._HOST, allow_unmoved=True) == "ok"
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at = NOW() + INTERVAL '1 minute'"
        )
    with pytest.raises(AccountTransitionRefused) as held:
        await _erase(api, owner)
    assert held.value.code == "erase_blocked"
    async with api.pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_sandboxes SET deletion_claim_expires_at = NOW() - INTERVAL '1 minute'"
        )
    assert (await _erase(api, owner)).left_on_removed_hosts[0]["sandboxes"] == [sandbox]
