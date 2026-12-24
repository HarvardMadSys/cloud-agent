"""What erasing an account reaches beyond its own rows, on real Postgres.

A deleted team's environment another person's conversation still names, the
stored objects of its installation snapshots, and the rows that name its
conversations without a foreign key.
"""

from __future__ import annotations

import json
import re
from typing import Any

import pytest
from tests.support.goal_wakeups import arm_test_wakeup
from tests.support.heavy_owner import HEAVY_CHATS_PER_REPO, HEAVY_OWNER, seed_one_heavy_owner
from tests.support.local_accounts import LOCAL_SECRET, act, finish_termination, make_account
from tests.support.teams import join, new_team

from cloud_agent.accounts import config
from cloud_agent.environments.environments import EnvironmentAccessRevoked
from cloud_agent.storage._sql.local_erasure import (
    THREAD_KEYED_TABLES,
    _references,
    erase_owner_rows,
    owner_tables,
)
from cloud_agent_shared.environment import EnvironmentScripts
from cloud_agent_shared.environment_snapshots import owner_hash, snapshot_object_key

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

REPO = "org/app"
#: Tables with a column that names a person, which the walk over an owner's rows
#: does not reach.
CLEARED_WITH_THE_IDENTITY = {
    "agent_local_auth_tokens",
    "agent_local_broadcast_recipients",
    "agent_local_login_events",
    "agent_local_login_identities",
    "agent_local_password_credentials",
    "agent_local_phone_codes",
    "agent_local_sessions",
}
#: Closing the account takes it off every browser.
CLEARED_ON_CLOSING = {"agent_local_browser_accounts", "agent_local_browser_sessions"}
KEPT_ON_PURPOSE = {
    # The audit trail, and the account's own tombstone.
    "agent_admin_audit_log",
    "agent_admin_audit_outcomes",
    "agent_admin_audit_write_failures",
    "agent_local_access_terminations",
    "agent_local_admissions",
    # Who changed something of the deployment's.
    "agent_admin_tokens",
    "agent_cloudlab_autoscaling_policy",
    "agent_compute_operations",
    "agent_host_enroll_tokens",
    "agent_local_broadcasts",
    "agent_local_signup_domains",
    "agent_operation_profiling_commands",
    "agent_operation_profiling_control",
    "agent_operation_profiling_runs",
    # A team outlives the people it names.
    "agent_team_audit_events",
    "agent_team_invitations",
    "agent_teams",
}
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


def _plan_nodes(node: dict[str, Any]) -> list[dict[str, Any]]:
    """Every node of one ``EXPLAIN (FORMAT JSON)`` plan, subplans included."""
    return [node, *(item for child in node.get("Plans", []) for item in _plan_nodes(child))]


async def test_checking_whose_requests_go_looks_up_nobody_elses(pool):
    """No step of the check repeats for each request of the other accounts."""
    checks: list[str] = []

    def keep(statement: Any) -> None:
        if 'FROM "agent_recent_requests" WHERE' in statement.query and (
            "user_id <> $1" in statement.query
        ):
            checks.append(statement.query)

    async with pool.acquire() as conn:
        await seed_one_heavy_owner(conn)
        await conn.execute(
            "INSERT INTO agent_thread_messages (thread_id, job_id, role, content, mid_turn) "
            "SELECT thread_id, id, 'user', 'p', n > 1 FROM agent_jobs CROSS JOIN LATERAL "
            "generate_series(1, CASE WHEN user_id = $1 THEN 1 ELSE 20 END) n",
            HEAVY_OWNER,
        )
        await conn.execute("ANALYZE agent_thread_messages, agent_recent_requests")
        transaction = conn.transaction()
        await transaction.start()
        conn.add_query_logger(keep)
        deleted = await erase_owner_rows(conn, HEAVY_OWNER)
        conn.remove_query_logger(keep)
        await transaction.rollback()
        repeats = []
        for check in checks:
            plan = await conn.fetchval(f"EXPLAIN (ANALYZE, FORMAT JSON) {check}", HEAVY_OWNER)
            nodes = _plan_nodes(json.loads(plan)[0]["Plan"])
            repeats.append(max(node["Actual Loops"] for node in nodes))
    own = deleted["agent_recent_requests"]
    assert own == 4 * HEAVY_CHATS_PER_REPO * 5
    assert repeats and max(repeats) <= own


async def _reached(conn) -> set[str]:
    """The tables whose every row the walk finds: an owner column, or a chain of required keys.

    A row whose reference may be null can be missed, so such a key does not count.
    """
    references = await _references(conn)
    reached = await owner_tables(conn)
    frontier = list(reached)
    while frontier:
        for ref in references.get(frontier.pop(), []):
            if not ref.nullable_cols and ref.child not in reached:
                reached.add(ref.child)
                frontier.append(ref.child)
    return reached


async def _tables_with(conn, column: str) -> set[str]:
    """The tables with a column whose name matches the pattern."""
    rows = await conn.fetch(
        "SELECT table_name, column_name FROM information_schema.columns "
        "JOIN information_schema.tables USING (table_schema, table_name) "
        "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
    )
    return {row["table_name"] for row in rows if re.search(column, row["column_name"])}


async def test_every_table_that_names_a_conversation_or_a_turn_is_reached(pool):
    """A table with a ``thread_id`` or ``job_id`` and no way to its owner would outlive them.

    A table that can have neither an owner column nor a key goes in
    ``THREAD_KEYED_TABLES``, which erasure deletes by ``thread_id``.
    """
    async with pool.acquire() as conn:
        naming = await _tables_with(conn, r"(^|_)(thread|job)_ids?$")
        assert naming - await _reached(conn) == set(THREAD_KEYED_TABLES)


async def test_every_table_that_names_a_person_is_erased_or_kept_on_purpose(pool):
    """An owner's data in a column the walk does not look for would outlive the account.

    A new table keeps the owner in ``user_id``, which erasure deletes by. One
    that names a person for another reason goes in one of the sets above.
    """
    async with pool.acquire() as conn:
        naming = await _tables_with(conn, r"(^|_)(user|account|owner|actor)(_id|_key)?$|_by$")
        assert naming - await _reached(conn) - set(THREAD_KEYED_TABLES) == (
            CLEARED_WITH_THE_IDENTITY | CLEARED_ON_CLOSING | KEPT_ON_PURPOSE
        )
