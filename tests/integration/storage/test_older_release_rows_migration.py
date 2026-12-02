"""``0138_settle_older_release_rows`` against a real database.

It settles four kinds of row only an earlier release wrote, each as the code
that used to handle it on every read or pass did, and changes no other row. It
drops the user-run connector tables, ``0008``'s quarantine and the publisher's
commit column. The downgrade puts that schema back, empty, and leaves the
settled rows as they are.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.storage.test_agent_job_store import pool as pool
from tests.support.db import db_config
from tests.support.migrations import apply_migrations, downgrade_to

if TYPE_CHECKING:
    import asyncpg

pytestmark = pytest.mark.dbtest

_BEFORE = "0137_snapshot_deletion_host"
_THIS = "0138_settle_older_release_rows"
_USER = "user-0138"
_BINDING = "abind-0138-existing"
_FINGERPRINT = "f" * 64
_TEST_SNAPSHOT = "a" * 32
_PREBUILD_SNAPSHOT = "b" * 32

#: Each allocation's renewal policy as an earlier release stored it, and after.
_POLICIES: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {
    "before-the-field": (
        {"enabled": True, "renew_before_seconds": 3600},
        {"enabled": True, "renew_before_seconds": 3600, "move_out_before_seconds": 7200},
    ),
    "never": ({"move_out_before_seconds": 0}, {"move_out_before_seconds": 0}),
    "empty": ({}, {"move_out_before_seconds": 7200}),
}

#: The schema this revision drops: (table, column), column ``None`` for a table.
_DROPPED = (
    ("agent_mcp_connectors", None),
    ("agent_mcp_connector_connections", None),
    ("agent_mcp_legacy_bindings", None),
    ("agent_mcp_connections", "connector_id"),
    ("agent_jobs", "published_commit_sha"),
)


async def _thread(conn: Any, name: str, *, setup: str | None = None, goal: bool = False) -> str:
    thread_id = f"athr_0138_{name}"
    await conn.execute(
        """
        INSERT INTO agent_threads
            (id, user_id, repo, title, title_source, execution_profile, setup_script,
             goal_id, goal_objective, goal_state, goal_revision)
        VALUES ($1, $2, 'owner/repo', 'Older', 'fallback', 'trusted-v1', $3,
                CASE WHEN $4 THEN 'agoal_0138' END, CASE WHEN $4 THEN 'ship it' END,
                CASE WHEN $4 THEN 'active' END, CASE WHEN $4 THEN 1 ELSE 0 END)
        """,
        thread_id,
        _USER,
        setup,
        goal,
    )
    return thread_id


async def _turns(conn: Any, thread_id: str, parent_state: str) -> None:
    """A finished first turn and a follow-up queued behind it."""
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, turn_no, user_id, task_prompt, runtime, model, state, native_turn_no)
        VALUES ($1 || '_parent', $1, 1, $2, 'go', 'codex', 'm', $3, 1)
        """,
        thread_id,
        _USER,
        parent_state,
    )
    await conn.execute(
        """
        INSERT INTO agent_jobs
            (id, thread_id, turn_no, parent_job_id, user_id, task_prompt, runtime, model)
        VALUES ($1 || '_child', $1, 2, $1 || '_parent', $2, 'more', 'codex', 'm')
        """,
        thread_id,
        _USER,
    )


async def _store_as_before(pool: asyncpg.Pool) -> dict[str, Any]:
    """Rows of each kind, beside rows of the same tables the revision leaves alone."""
    async with pool.acquire() as conn:
        stranded = await _thread(conn, "stranded", goal=True)
        await _turns(conn, stranded, "succeeded")
        failed = await _thread(conn, "failed_parent")
        await _turns(conn, failed, "failed")
        scripted = await _thread(conn, "scripted", setup="make setup")
        await _thread(conn, "unscripted")
        await conn.execute(
            "INSERT INTO agent_environment_bindings (id, user_id, repo) VALUES ($1, $2, 'owner/repo')",
            _BINDING,
            _USER,
        )
        bound = await _thread(conn, "bound")
        await conn.execute(
            "UPDATE agent_threads SET environment_binding_id = $1 WHERE id = $2", _BINDING, bound
        )
        for purpose, snapshot in (("test", _TEST_SNAPSHOT), ("prebuild", _PREBUILD_SNAPSHOT)):
            await conn.execute(
                """
                INSERT INTO agent_environment_runs (id, user_id, repo, base_sha, binding_id, purpose)
                VALUES ($1, $2, 'owner/repo', $3, $4, $5)
                """,
                f"arun-0138-{purpose}",
                _USER,
                "c" * 40,
                _BINDING,
                purpose,
            )
            await conn.execute(
                """
                INSERT INTO agent_environment_snapshots
                    (id, user_id, environment_id, revision, setup_fingerprint, state, run_id,
                     object_key, sha256, size_bytes, base_image, source_sha, ready_at)
                VALUES ($1, $2, 'aenv-0138', 1, $3, 'ready', $4,
                        'objects/' || $1, $3, 10, 'sha256:image', $5, NOW())
                """,
                snapshot,
                _USER,
                _FINGERPRINT,
                f"arun-0138-{purpose}",
                "c" * 40,
            )
        for name, (policy, _after) in _POLICIES.items():
            await conn.execute(
                """
                INSERT INTO agent_compute_allocations (id, name, provider_id, mode, policy)
                VALUES ($1, $1, 'existing_ssh', 'attach', $2::jsonb)
                """,
                f"acomp-0138-{name}",
                json.dumps(policy),
            )
        for state in ("pending", "succeeded"):
            await conn.execute(
                """
                INSERT INTO agent_compute_operations
                    (id, request_id, fingerprint, kind, state, parameters)
                VALUES ($1, $1, 'f', 'acquire', $2, $3::jsonb)
                """,
                f"aop-0138-{state}",
                state,
                json.dumps({"policy": {"enabled": False}}),
            )
        autoscaling = await conn.fetchval(
            "SELECT renewal_policy FROM agent_cloudlab_autoscaling_policy"
        )
        await conn.execute(
            "UPDATE agent_cloudlab_autoscaling_policy SET renewal_policy = '{\"enabled\": false}'"
        )
    return {"scripted": scripted, "bound": bound, "autoscaling": autoscaling}


async def _read(pool: asyncpg.Pool) -> dict[str, Any]:
    """What the revision may have changed, keyed by row."""
    async with pool.acquire() as conn:
        jobs = await conn.fetch(
            "SELECT id, state, detail FROM agent_jobs WHERE user_id = $1 ORDER BY id", _USER
        )
        threads = await conn.fetch(
            """
            SELECT t.id, t.goal_state, t.goal_pause_reason, t.goal_revision,
                   t.environment_binding_id, b.repo, b.setup_override, b.has_setup_override,
                   b.required, b.environment_version_id, b.global_version_id
            FROM agent_threads t
            LEFT JOIN agent_environment_bindings b ON b.id = t.environment_binding_id
            WHERE t.user_id = $1 ORDER BY t.id
            """,
            _USER,
        )
        snapshots = await conn.fetch(
            "SELECT id, state, detail FROM agent_environment_snapshots WHERE user_id = $1", _USER
        )
        allocations = await conn.fetch(
            "SELECT id, policy, revision FROM agent_compute_allocations WHERE id LIKE 'acomp-0138-%'"
        )
        operations = await conn.fetch(
            "SELECT id, parameters FROM agent_compute_operations WHERE id LIKE 'aop-0138-%'"
        )
        autoscaling = await conn.fetchval(
            "SELECT renewal_policy FROM agent_cloudlab_autoscaling_policy"
        )
    return {
        "jobs": {row["id"].removeprefix("athr_0138_"): dict(row) for row in jobs},
        "threads": {row["id"].removeprefix("athr_0138_"): dict(row) for row in threads},
        "snapshots": {row["id"]: (row["state"], row["detail"]) for row in snapshots},
        "allocations": {
            row["id"].removeprefix("acomp-0138-"): (json.loads(row["policy"]), row["revision"])
            for row in allocations
        },
        "operations": {
            row["id"].removeprefix("aop-0138-"): json.loads(row["parameters"]) for row in operations
        },
        "autoscaling": json.loads(autoscaling),
    }


async def _standing(pool: asyncpg.Pool) -> set[tuple[str, str | None]]:
    """Which of the dropped tables and columns exist."""
    async with pool.acquire() as conn:
        found = set()
        for table, column in _DROPPED:
            if column is None:
                present = await conn.fetchval("SELECT to_regclass($1) IS NOT NULL", table)
            else:
                present = await conn.fetchval(
                    "SELECT EXISTS (SELECT 1 FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = $1 AND column_name = $2)",
                    table,
                    column,
                )
            if present:
                found.add((table, column))
    return found


async def _clean_up(pool: asyncpg.Pool, autoscaling: Any) -> None:
    async with pool.acquire() as conn:
        await conn.execute("DELETE FROM agent_compute_operations WHERE id LIKE 'aop-0138-%'")
        await conn.execute("DELETE FROM agent_compute_allocations WHERE id LIKE 'acomp-0138-%'")
        await conn.execute("DELETE FROM agent_environment_snapshots WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_runs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_jobs WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_threads WHERE user_id = $1", _USER)
        await conn.execute("DELETE FROM agent_environment_bindings WHERE user_id = $1", _USER)
        if autoscaling is not None:
            await conn.execute(
                "UPDATE agent_cloudlab_autoscaling_policy SET renewal_policy = $1::jsonb",
                autoscaling,
            )


@pytest.mark.asyncio
async def test_older_rows_are_settled_and_nothing_else_changes(pool) -> None:
    config = db_config()
    downgrade_to(config, _BEFORE)
    seeded: dict[str, Any] = {"autoscaling": None}
    try:
        seeded = await _store_as_before(pool)
        before = await _read(pool)

        apply_migrations(config, _THIS)
        after = await _read(pool)

        # The stranded follow-up fails, and the goal that queued it pauses.
        assert after["jobs"]["stranded_child"]["state"] == "failed"
        assert after["jobs"]["stranded_child"]["detail"] == (
            "not run because its parent predates retained-session continuity"
        )
        stranded = after["threads"]["stranded"]
        assert (stranded["goal_state"], stranded["goal_pause_reason"]) == ("paused", "context_lost")
        assert stranded["goal_revision"] == before["threads"]["stranded"]["goal_revision"] + 1
        # A follow-up of a failed turn is claimable, and every other turn stays.
        for job in ("stranded_parent", "failed_parent_parent", "failed_parent_child"):
            assert after["jobs"][job] == before["jobs"][job]

        # Each conversation without a binding gets one that carries its setup
        # but is not required, so its turns run as they did.
        bindings = {
            name: (
                row["repo"],
                row["setup_override"],
                row["has_setup_override"],
                row["required"],
                row["environment_version_id"],
                row["global_version_id"],
            )
            for name, row in after["threads"].items()
        }
        assert bindings["scripted"] == ("owner/repo", "make setup", True, False, None, None)
        assert bindings["unscripted"] == ("owner/repo", None, False, False, None, None)
        assert after["threads"]["bound"]["environment_binding_id"] == _BINDING
        assert len({row["environment_binding_id"] for row in after["threads"].values()}) == len(
            after["threads"]
        )

        # Only the snapshot a test run saved is retired.
        assert after["snapshots"] == {
            _TEST_SNAPSHOT: ("deleting", "Saved by an environment test"),
            _PREBUILD_SNAPSHOT: ("ready", None),
        }

        # Each renewal policy says the two hours it was read as; no revision moves.
        assert after["allocations"] == {
            name: (policy, before["allocations"][name][1])
            for name, (_before, policy) in _POLICIES.items()
        }
        assert after["autoscaling"] == {"enabled": False, "move_out_before_seconds": 7200}
        assert after["operations"] == {
            "pending": {"policy": {"enabled": False, "move_out_before_seconds": 7200}},
            "succeeded": {"policy": {"enabled": False}},
        }

        assert await _standing(pool) == set()
    finally:
        apply_migrations(config)
        await _clean_up(pool, seeded["autoscaling"])


@pytest.mark.asyncio
async def test_a_downgrade_restores_the_schema_and_keeps_the_settled_rows(pool) -> None:
    config = db_config()
    downgrade_to(config, _BEFORE)
    seeded: dict[str, Any] = {"autoscaling": None}
    try:
        seeded = await _store_as_before(pool)
        apply_migrations(config, _THIS)
        migrated = await _read(pool)

        downgrade_to(config, _BEFORE)

        assert await _read(pool) == migrated
        assert await _standing(pool) == set(_DROPPED)
        async with pool.acquire() as conn:
            for table in ("agent_mcp_connectors", "agent_mcp_connector_connections"):
                assert await conn.fetchval(f"SELECT count(*) FROM {table}") == 0
    finally:
        apply_migrations(config)
        await _clean_up(pool, seeded["autoscaling"])
