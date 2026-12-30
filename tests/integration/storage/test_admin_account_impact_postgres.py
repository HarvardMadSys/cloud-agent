"""What an action on an account would reach, counted against real Postgres before it is taken."""

from __future__ import annotations

import os
from typing import Any

import pytest
from tests.support.local_accounts import (
    LOCAL_SECRET,
    act,
    finish_termination,
    make_account,
)

from cloud_agent.accounts import config, tokens
from cloud_agent.domain.accounts import AccountTransitionRefused
from cloud_agent.source_control.github_app import GITHUB_API

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_NOTHING = {
    "running_turns": 0,
    "queued_turns": 0,
    "waiting_messages": 0,
    "active_goals": 0,
    "live_sandboxes": 0,
    "resident_chats": 0,
    "environment_runs": 0,
    "environment_actions": 0,
    "sessions": 0,
    "teams_alone": 0,
    "teams_shared": 0,
    "sandboxes": 0,
    "unsettled_environment_runs": 0,
    "retained_archives": 0,
    "retained_snapshots": 0,
    "hosts_to_clear": [],
    "left_on_removed_hosts": [],
    "team_environments": 0,
    "termination_open": False,
}
_ISSUER = "https://id.example"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _turn(storage: Any, pool: Any, owner: str, state: str) -> dict[str, Any]:
    job = await storage.conversation_commands.create_job(
        user_id=owner,
        repo=None,
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection={},
    )
    if state != "queued":
        async with pool.acquire() as conn:
            await conn.execute("UPDATE agent_jobs SET state = $2 WHERE id = $1", job["id"], state)
    return job


async def _sandbox(
    conn: Any, sandbox_id: str, owner: str, thread_id: str, *, state: str = "running"
) -> None:
    # A server of the pool, which can still delete the sandbox.
    await conn.execute(
        "INSERT INTO agent_runner_hosts (host, status) VALUES ('runner-one', 'online') "
        "ON CONFLICT DO NOTHING"
    )
    await conn.execute(
        """INSERT INTO agent_sandboxes
           (id, user_id, origin_thread_id, host, container_id, container_name, runtime_id,
            execution_profile, memory_limit, cpu_limit, disk_limit_mib, state,
            created_at, last_activity_at, updated_at)
           VALUES ($1, $2, $3, 'runner-one', $4, $5, 'codex', 'untrusted-kata-v1', '4g', 2,
                   10240, $6, NOW(), NOW(), NOW())""",
        sandbox_id,
        owner,
        thread_id,
        f"container-{sandbox_id}",
        f"agent-{sandbox_id}",
        state,
    )


async def _deleted(conn: Any, sandbox_id: str, archive: str | None = None) -> None:
    """The sandbox deletion path's end: archived first, or discarded."""
    await conn.execute(
        "UPDATE agent_sandboxes SET deletion_state = 'deleted', deletion_discard = $2, "
        "deletion_archive_key = $3, deletion_sha256 = CASE WHEN $2 THEN NULL ELSE $4 END, "
        "deletion_size_bytes = CASE WHEN $2 THEN NULL ELSE 1 END WHERE id = $1",
        sandbox_id,
        archive is None,
        archive,
        "a" * 64,
    )


async def _session(conn: Any, owner: str, *, live: bool = True, revoked: bool = False) -> None:
    await conn.execute(
        "INSERT INTO agent_local_sessions (id, account_id, token_hash, expires_at, revoked_at) "
        "VALUES ($1, $2, $3, NOW() + make_interval(days => $4), "
        "CASE WHEN $5 THEN NOW() END)",
        tokens.new_account_id(),
        owner,
        os.urandom(32),
        1 if live else -1,
        revoked,
    )


async def _action(conn: Any, action_run: str, owner: str, thread_id: str) -> None:
    """An environment action the host is running for the account."""
    await conn.execute(
        "INSERT INTO agent_environment_action_runs "
        "(id, user_id, thread_id, binding_id, action_id, idempotency_key, state) "
        "VALUES ($1, $2, $3, 'bind-1', 'serve', $1, 'running')",
        action_run,
        owner,
        thread_id,
    )


async def _team(conn: Any, team_id: str, owner: str, *members: str, state="active") -> None:
    # The owner's membership is checked at commit: both rows go in together.
    async with conn.transaction():
        await _team_rows(conn, team_id, owner, *members, state=state)


async def _team_rows(conn: Any, team_id: str, owner: str, *members: str, state: str) -> None:
    await conn.execute(
        "INSERT INTO agent_teams (id, name, owner_user_id, created_by_user_id, "
        "create_request_key, state, deleted_at) "
        "VALUES ($1, $2, $3, $3, $1, $4, CASE WHEN $4 = 'deleted' THEN NOW() END)",
        team_id,
        f"Team {team_id}",
        owner,
        state,
    )
    for member in (owner, *members):
        await conn.execute(
            "INSERT INTO agent_team_members (team_id, user_id, role) VALUES ($1, $2, $3)",
            team_id,
            member,
            "admin" if member == owner else "member",
        )


async def test_an_account_with_nothing_is_counted_as_nothing(storage):
    owner = await make_account(storage, "idle@example.edu", admission="approved")
    assert await storage.admin_account_impact.account_impact(owner) == _NOTHING


async def test_work_ending_access_stops_is_counted_and_reads_zero_once_it_has(storage, pool):
    owner = await make_account(storage, "busy@example.edu", admission="approved")
    other = await make_account(storage, "else@example.edu", admission="approved")
    running = await _turn(storage, pool, owner, "running")
    await _turn(storage, pool, owner, "queued")
    finished = await _turn(storage, pool, owner, "cancelled")
    await _turn(storage, pool, other, "running")
    async with pool.acquire() as conn:
        await _sandbox(conn, "sbx-live", owner, running["thread_id"])
        await _sandbox(conn, "sbx-stopped", owner, finished["thread_id"], state="stopped")
        await conn.execute(
            "INSERT INTO agent_thread_sandbox_memberships (thread_id, user_id, sandbox_id, "
            "residency_status, residency_lease_expires_at) "
            "VALUES ($1, $2, 'sbx-live', 'hot', NOW() + INTERVAL '2 minutes')",
            running["thread_id"],
            owner,
        )
        await conn.execute(
            "INSERT INTO agent_pending_messages (id, thread_id, user_id, state, prompt) "
            "VALUES ('msg-1', $1, $2, 'queued', 'next'), ('msg-2', $1, $2, 'queued', 'after')",
            running["thread_id"],
            owner,
        )
        await conn.execute(
            "UPDATE agent_threads SET goal_objective = 'ship', goal_id = 'goal-1', "
            "goal_state = 'active' WHERE id = $1",
            running["thread_id"],
        )
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id) VALUES ('bind-1', $1)", owner
        )
        await conn.execute(
            "INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, host, "
            "state, cleanup_complete, cancel_requested) "
            "VALUES ('run-1', $1, 'o/r', 'abc', 'bind-1', 'host-a', 'running', FALSE, FALSE)",
            owner,
        )
        await _action(conn, "action-1", owner, running["thread_id"])
        await _session(conn, owner)
        await _session(conn, owner)
        # Neither an expired nor a revoked sign-in is signed out again.
        await _session(conn, owner, live=False)
        await _session(conn, owner, revoked=True)
    counted = await storage.admin_account_impact.account_impact(owner)
    assert counted == {
        **_NOTHING,
        "running_turns": 1,
        "queued_turns": 1,
        "waiting_messages": 2,
        "active_goals": 1,
        "live_sandboxes": 1,
        "resident_chats": 1,
        "environment_runs": 1,
        "environment_actions": 1,
        "sessions": 2,
        # The stopped sandbox is not live, but erasure still waits for both.
        "sandboxes": 2,
        "unsettled_environment_runs": 1,
    }

    await act(storage, owner, "suspend")
    await storage.owner_work.end_owner_work(owner)
    after = await storage.admin_account_impact.account_impact(owner)
    # What the pass settles reads zero. A running turn stops when its host
    # next reports, and a sandbox stays running until it is stopped or deleted.
    assert {
        name: after[name]
        for name in (
            "queued_turns",
            "waiting_messages",
            "active_goals",
            "resident_chats",
            "environment_runs",
            "environment_actions",
            "sessions",
        )
    } == dict.fromkeys(
        (
            "queued_turns",
            "waiting_messages",
            "active_goals",
            "resident_chats",
            "environment_runs",
            "environment_actions",
            "sessions",
        ),
        0,
    )
    assert (after["running_turns"], after["termination_open"]) == (1, True)
    # Another owner's work is never counted.
    assert (await storage.admin_account_impact.account_impact(other))["running_turns"] == 1


async def test_owned_teams_are_counted_alone_and_with_other_members(storage, pool):
    owner = await make_account(storage, "owner@example.edu", admission="approved")
    member = await make_account(storage, "member@example.edu", admission="approved")
    async with pool.acquire() as conn:
        await _team(conn, "team-alone", owner)
        await _team(conn, "team-shared", owner, member)
        await _team(conn, "team-gone", owner, member, state="deleted")
        # A team it is only a member of is not its own.
        await _team(conn, "team-theirs", member, owner)
    counted = await storage.admin_account_impact.account_impact(owner)
    assert (counted["teams_alone"], counted["teams_shared"]) == (1, 1)
    assert (await storage.admin_account_impact.account_impact(member))["teams_alone"] == 0


async def test_what_erasure_refuses_on_is_counted_with_its_own_statements(storage, pool):
    owner = await make_account(storage, "closing@example.edu", admission="approved")
    member = await make_account(storage, "stays@example.edu", admission="approved")
    finished = await _turn(storage, pool, owner, "cancelled")
    archived = await _turn(storage, pool, owner, "cancelled")
    async with pool.acquire() as conn:
        await _sandbox(conn, "sbx-kept", owner, finished["thread_id"], state="stopped")
        await _sandbox(conn, "sbx-archived", owner, archived["thread_id"], state="stopped")
        await _deleted(conn, "sbx-archived", "sandbox-archives/sbx-archived.tar.zst")
        await _team(conn, "team-shared", owner, member)
        await conn.execute(
            "INSERT INTO agent_environments (id, user_id, repo, name, normalized_name, team_id, "
            "copy_request_key) VALUES ('env-team', $1, 'o/r', 'Shared', 'shared', "
            "'team-shared', 'copy-1')",
            owner,
        )
    await act(storage, owner, "delete")
    assert (await storage.admin_account_impact.account_impact(owner))["termination_open"]
    await finish_termination(storage, owner)
    async with pool.acquire() as conn:
        # An action its host recorded as running after the pass stopped the others.
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id) VALUES ('bind-1', $1)", owner
        )
        await _action(conn, "action-late", owner, finished["thread_id"])
    counted = await storage.admin_account_impact.account_impact(owner)
    assert {
        name: counted[name]
        for name in (
            "sandboxes",
            "environment_actions",
            "retained_archives",
            "teams_shared",
            "team_environments",
            "termination_open",
        )
    } == {
        "sandboxes": 1,
        "environment_actions": 1,
        "retained_archives": 1,
        "teams_shared": 1,
        "team_environments": 1,
        "termination_open": False,
    }

    async def erase():
        return await storage.local_accounts.erase_account(
            account_id=owner, actor_id="admin-token", actor_account_id=None, admin_ip="t"
        )

    with pytest.raises(AccountTransitionRefused) as running:
        await erase()
    assert running.value.code == "host_cleanup_pending" and "action-late" in str(running.value)
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE agent_environment_action_runs SET state = 'stopped' WHERE id = 'action-late'"
        )
    assert (await storage.admin_account_impact.account_impact(owner))["environment_actions"] == 0
    with pytest.raises(AccountTransitionRefused) as shared:
        await erase()
    assert shared.value.code == "team_transfer_required"
    await storage.local_accounts.transfer_owned_team(
        account_id=owner,
        team_id="team-shared",
        user_id=member,
        actor_id="admin-token",
        admin_ip="t",
    )
    with pytest.raises(AccountTransitionRefused) as kept:
        await erase()
    assert kept.value.code == "erase_blocked" and "sandbox" in str(kept.value)
    async with pool.acquire() as conn:
        await _deleted(conn, "sbx-kept")
    counted = await storage.admin_account_impact.account_impact(owner)
    # Nothing left that erasure's checks refuse on; what it settles is still there.
    assert {
        name: counted[name]
        for name in ("sandboxes", "teams_shared", "retained_archives", "team_environments")
    } == {"sandboxes": 0, "teams_shared": 0, "retained_archives": 1, "team_environments": 1}


async def _link(pool: Any, account_id: str, subject: str, issuer: str = _ISSUER) -> None:
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_local_login_identities "
            "(account_id, kind, value, value_normalized, verified_at, verified_by) "
            "VALUES ($1, 'provider', $2, $3, NOW(), 'provider')",
            account_id,
            subject,
            f"{issuer} {subject}",
        )


async def test_the_accounts_an_issuer_change_unlinks_are_counted(storage, pool):
    admin = await make_account(storage, "admin@example.edu", admission="approved", admin=True)
    await _link(pool, admin, "sub-admin")
    provider_only = tokens.new_account_id()
    assert await storage.local_accounts.create_provider_account(
        account_id=provider_only, subject="sub only", identity_key=f"{_ISSUER} sub only"
    )
    elsewhere = await make_account(storage, "elsewhere@example.edu")
    await _link(pool, elsewhere, "sub-elsewhere", issuer="https://old.example")
    await make_account(storage, "unlinked@example.edu")

    links = storage.admin_account_impact.provider_links
    assert await links(_ISSUER, admin) == {
        "accounts": 2,
        "administrators": 1,
        "provider_only": 1,
        "includes_you": True,
    }
    # The deployment's token is no account; another administrator is not among them.
    assert (await links(_ISSUER, None))["includes_you"] is False
    assert (await links(_ISSUER, elsewhere))["includes_you"] is False
    assert (await links("https://old.example", None))["accounts"] == 1
    # An issuer is matched whole, never as the start of a longer one.
    assert (await links("https://id.ex", None))["accounts"] == 0
    assert (await links("https://nobody.example", admin)) == {
        "accounts": 0,
        "administrators": 0,
        "provider_only": 0,
        "includes_you": False,
    }


async def test_only_users_with_a_saved_github_token_are_counted(storage):
    async def connect(login: str, number: int, token: str | None) -> str:
        user = await make_account(storage, f"{login}@example.edu")
        await storage.source_control.connect_github_account(
            user_id=user,
            github_user_id=number,
            login=login,
            installations=[],
            connected_to=GITHUB_API,
            access_token_ciphertext=token,
        )
        return user

    count = storage.admin_account_impact.github_tokens
    assert await count() == 0
    await connect("ada", 1, "sealed-ada")
    ben = await connect("ben", 2, "sealed-ben")
    # Connected before tokens were kept.
    await connect("cleo", 3, None)
    assert await count() == 2
    # GitHub refused it, so it is forgotten and the connection stays.
    assert await storage.source_control.clear_github_tokens(
        user_id=ben, access_token_ciphertext="sealed-ben"
    )
    assert await count() == 1
    # A deleted account keeps its rows until it is erased, and connects nothing again.
    dora = await connect("dora", 4, "sealed-dora")
    assert await count() == 2
    await act(storage, dora, "delete")
    assert await count() == 1
