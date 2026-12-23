"""What erasing an account reaches beyond its own rows, on real Postgres.

A deleted team's environment another person's conversation still names, the
stored objects of its installation snapshots, the rows that name its
conversations without a foreign key, and the turns and attempts that name each
other.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from tests.support.agent_jobs import claim_job, create_job, settled
from tests.support.follow_ups import append_follow_up
from tests.support.goal_wakeups import arm_test_wakeup
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.teams import join, new_team

from cloud_agent.accounts import config
from cloud_agent.environments.environments import EnvironmentAccessRevoked
from cloud_agent.storage._sql.local_erasure import (
    THREAD_KEYED_TABLES,
    _references,
    owner_tables,
)
from cloud_agent_shared.environment import EnvironmentScripts
from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

REPO = "org/app"
SECRET = "team-service-token"


@pytest.fixture(autouse=True)
def _secrets(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "erasure-test-key")
    monkeypatch.setenv(config.ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    config._derived.cache_clear()


async def _erase(storage, account_id: str):
    await act(storage, account_id, "delete")
    await finish_termination(storage, account_id)
    return await storage.local_accounts.erase_account(
        account_id=account_id, actor_id="admin-token", actor_account_id=None, admin_ip="t"
    )


async def _turn(storage, pool, owner: str, **selection) -> tuple[dict, str]:
    """A finished turn of a new conversation, and the environment binding it runs with."""
    job = await storage.conversation_commands.create_job(
        user_id=owner,
        repo=REPO,
        task_prompt="p",
        runtime="codex",
        model="m",
        environment_selection=selection,
    )
    async with pool.acquire() as conn:
        await conn.execute("UPDATE agent_jobs SET state = 'cancelled' WHERE id = $1", job["id"])
        binding = await conn.fetchval(
            "SELECT environment_binding_id FROM agent_threads WHERE id = $1", job["thread_id"]
        )
    return job, binding


async def _team_environment(storage, author: str, team_id: str) -> str:
    saved = await storage.environments.save_environment(
        author,
        repo=REPO,
        name="Shared dev",
        environment_id=None,
        revision=0,
        document=EnvironmentScripts(setup_script="npm ci").model_dump(),
        edits=[{"name": "SERVICE_TOKEN", "value": SECRET, "secret": True}],
        team_id=team_id,
    )
    return saved["id"]


async def _snapshot(pool, owner: str, environment_id: str, digit: str, state: str) -> str:
    """One snapshot row in ``state``, whose object is ``digit``'s; its object key."""
    key = snapshot_object_key(owner_hash(owner), digit * 32)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_environment_snapshots (id, user_id, environment_id, revision, "
            "setup_fingerprint, state, object_key, object_version_id, sha256, size_bytes, "
            "base_image, source_sha, ready_at) VALUES ($1, $2, $3, 1, $4, $5, $6, 'v1', $4, 1, "
            "'image', 'sha', NOW())",
            digit * 32,
            owner,
            environment_id,
            "f" * 64,
            state,
            key if state != "failed" else None,
        )
    return key


@pytest.mark.parametrize("author_owns_the_team", [True, False])
async def test_a_former_members_chat_never_keeps_a_deleted_teams_environment(
    storage, pool, author_owns_the_team
):
    """Its author is erased with every value; the other's chat keeps running on nothing of it."""
    author = await make_account(storage, "author@lab.edu", admission="approved")
    member = await make_account(storage, "member@lab.edu", admission="approved")
    owner = author if author_owns_the_team else await make_account(storage, "lead@lab.edu")
    environments = storage.environments
    team = await new_team(storage, owner)
    await join(storage, team.id, member, owner=owner)
    if not author_owns_the_team:
        await join(storage, team.id, author, owner=owner)
        await storage.teams.set_member_role(
            owner,
            team.id,
            author,
            role="admin",
            expected_revision=(await storage.teams.get_team(owner, team.id)).revision,
        )
    environment = await _team_environment(storage, author, team.id)
    await environments.set_environment_default(member, REPO, environment, 0)
    job, binding = await _turn(storage, pool, member)
    # Copies the team's values into the member's own binding row.
    await environments.refresh_runtime_environment(member, binding, 0)
    await _snapshot(pool, member, environment, "a", "ready")
    await storage.teams.leave_team(member, team.id)
    if not author_owns_the_team:
        await storage.teams.delete_team(
            owner,
            team.id,
            expected_revision=(await storage.teams.get_team(owner, team.id)).revision,
        )

    result = await _erase(storage, author)

    assert result.deleted["agent_environments"] == 1
    assert result.deleted["agent_environment_version_variables"] == 1
    assert "agent_environment_bindings" not in result.deleted
    async with pool.acquire() as conn:
        kept = await conn.fetchrow(
            "SELECT * FROM agent_environment_bindings WHERE id = $1", binding
        )
        default = await conn.fetchrow(
            "SELECT environment_id, revision FROM agent_repository_environment_defaults "
            "WHERE user_id = $1",
            member,
        )
    assert (kept["user_id"], kept["team_id"]) == (member, team.id)
    assert kept["environment_version_id"] is None and kept["setup_fingerprint"] is None
    assert kept["runtime_variables"] is None
    assert json.loads(kept["runtime_secret_history"]) == []
    assert dict(default) == {"environment_id": None, "revision": 2}
    # Every read that hands values out refuses as before; the masked ones still answer.
    with pytest.raises(EnvironmentAccessRevoked):
        await environments.environment_for_claim(member, binding, job["id"])
    with pytest.raises(EnvironmentAccessRevoked):
        await environments.get_environment_binding(member, binding)
    with pytest.raises(EnvironmentAccessRevoked):
        await environments.refresh_runtime_environment(member, binding, 1)
    view = await environments.workspace_environment_view(member, job["thread_id"])
    assert (view["environment_name"], view["team"], view["variables"]) == (None, None, [])
    step = {"phase": "setup", "state": "succeeded", "output": "installed"}
    assert await environments.redact_environment_steps(member, binding, [step]) == [step]
    # The next conversation starts without it, and a host deletes what was built from it.
    _job, fresh = await _turn(storage, pool, member)
    assert (await environments.get_environment_binding(member, fresh)).environment_id is None
    [deletion] = await storage.environment_snapshots.deletions("host-a")
    assert (deletion["snapshot_id"], deletion["owner"]) == ("a" * 32, owner_hash(member))


async def test_erasing_reports_the_snapshot_objects_left_in_the_bucket(storage, pool):
    """Only their rows name the objects: the keys come back, and stay in the audit row."""
    account = await make_account(storage, "builder@lab.edu")
    other = await make_account(storage, "other@lab.edu")
    keys = {
        state: await _snapshot(pool, account, "env-1", digit, state)
        for digit, state in zip(
            "abcde", ("ready", "superseded", "deleting", "deleted", "failed"), strict=True
        )
    }
    await _snapshot(pool, other, "env-2", "0", "ready")
    left = [keys["ready"], keys["superseded"], keys["deleting"]]
    counted = await storage.admin_account_impact.account_impact(account)
    assert counted["retained_snapshots"] == len(left)

    result = await _erase(storage, account)

    assert result.retained_snapshots == left and result.retained_archives == []
    async with pool.acquire() as conn:
        audited = await conn.fetchval(
            "SELECT details->'retained_snapshots' FROM agent_admin_audit_log "
            "WHERE target_user_id = $1 AND action = 'agent.local_account.erase'",
            account,
        )
        owners = await conn.fetch("SELECT user_id FROM agent_environment_snapshots")
    assert json.loads(audited) == left
    assert [row["user_id"] for row in owners] == [other]


async def test_erasing_takes_the_rows_that_name_its_conversations_without_a_key(storage, pool):
    account = await make_account(storage, "goals@lab.edu", admission="approved")
    other = await make_account(storage, "other@lab.edu", admission="approved")
    jobs = {owner: (await _turn(storage, pool, owner))[0] for owner in (account, other)}
    async with pool.acquire() as conn:
        for owner, job in jobs.items():
            await conn.execute(
                "INSERT INTO agent_operation_measurements (measurement_id, interaction_id, "
                "profiling_run_id, schema_version, owner_id, job_id, thread_id, operation, "
                "boundary_version, producer, duration_us, outcome, collection_complete, "
                "observed_at, record, payload_hash) VALUES ($1, 'i', 'run', 1, $1, $2, $3, "
                "'file.read', 1, 'api', 1, 'ok', TRUE, NOW(), '{}', 'h')",
                owner,
                job["id"],
                job["thread_id"],
            )
    for job in jobs.values():
        await arm_test_wakeup(pool, job=job)

    result = await _erase(storage, account)

    for table in ("agent_goal_wakeups", "agent_operation_measurements"):
        assert result.deleted[table] == 1
        async with pool.acquire() as conn:
            threads = await conn.fetch(f"SELECT thread_id FROM {table}")
        assert [row["thread_id"] for row in threads] == [jobs[other]["thread_id"]], table


async def test_every_table_that_names_a_conversation_or_a_turn_is_reached(pool):
    """A table with a ``thread_id`` or ``job_id`` and no way to its owner would outlive them.

    Reached is a ``user_id`` of its own, or a chain of required foreign keys to a
    table with one: a row whose reference may be null can be missed. A table that
    can have neither goes in ``THREAD_KEYED_TABLES``, which erasure deletes by
    ``thread_id``.
    """
    async with pool.acquire() as conn:
        references = await _references(conn)
        reached = await owner_tables(conn)
        columns = await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema()"
        )
    frontier = list(reached)
    while frontier:
        for ref in references.get(frontier.pop(), []):
            if not ref.nullable and ref.child not in reached:
                reached.add(ref.child)
                frontier.append(ref.child)
    naming = {
        row["table_name"]
        for row in columns
        if re.search(r"(^|_)(thread|job)_ids?$", row["column_name"])
    }
    assert naming - reached == set(THREAD_KEYED_TABLES)


async def _run_the_queued_turn(pool, store, job_id: str, *, ends: str = "succeeded") -> None:
    """Claim the one queued turn and report how it ended, as a host does."""
    claim = await claim_job(store, worker_id="w1", lease_ttl_seconds=60)
    assert claim is not None and claim["id"] == job_id
    if ends == "succeeded":
        await settled(pool, store, job_id)
    assert await store.attempt_commands.transition(
        job_id=job_id,
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        from_states=("running",),
        to_state=ends,
    )
    # What the erasure has to get past: a finished turn still names its attempt.
    assert await pool.fetchval(
        "SELECT current_attempt_id FROM agent_jobs WHERE id = $1", job_id
    ) == int(claim["attempt_id"])


async def _owner_with_a_finished_turn(
    pool, store, email: str, *, ends: str = "succeeded"
) -> tuple[str, dict[str, Any]]:
    owner = await make_account(store, email, admission="approved")
    job = await create_job(store, user_id=owner)
    await _run_the_queued_turn(pool, store, job["id"], ends=ends)
    return owner, job


async def test_an_account_whose_turns_ran_is_erased(pool, storage) -> None:
    """A finished turn names its attempt and the attempt its turn, and a later turn its parent."""
    owner, job = await _owner_with_a_finished_turn(pool, storage, "ran@example.edu", ends="failed")
    follow_up = await append_follow_up(
        pool, parent_job_id=job["id"], user_id=owner, prompt="and the docs"
    )
    assert follow_up is not None
    await _run_the_queued_turn(pool, storage, follow_up["id"])
    other, kept = await _owner_with_a_finished_turn(pool, storage, "stays@example.edu")

    deleted = (await _erase(storage, owner)).deleted

    assert deleted["agent_threads"] == 1
    assert deleted["agent_jobs"] == 2
    assert deleted["agent_attempts"] == 2
    # The other owner's turn is whole, its attempt still named.
    left = await pool.fetch("SELECT id, user_id, current_attempt_id FROM agent_jobs")
    assert [(row["id"], row["user_id"]) for row in left] == [(kept["id"], other)]
    assert left[0]["current_attempt_id"] is not None


async def test_a_side_chat_is_let_go_of_when_its_conversation_goes_first(pool, storage) -> None:
    """The walk reaches a conversation through its environment before the side chat of it."""
    owner, job = await _owner_with_a_finished_turn(pool, storage, "side@example.edu")
    side = await create_job(storage, user_id=owner)
    await _run_the_queued_turn(pool, storage, side["id"])
    async with pool.acquire() as conn, conn.transaction():
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id) VALUES ('ebind_main', $1)", owner
        )
        await conn.execute(
            "UPDATE agent_threads SET environment_binding_id = CASE WHEN id = $1 "
            "THEN 'ebind_main' END, side_chat_of = CASE WHEN id = $2 THEN $1 END "
            "WHERE user_id = $3",
            job["thread_id"],
            side["thread_id"],
            owner,
        )

    assert (await _erase(storage, owner)).deleted["agent_threads"] == 2
