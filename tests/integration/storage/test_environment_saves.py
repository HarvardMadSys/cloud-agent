"""What saving an environment accepts, refuses and records, on real Postgres.

A refused save writes nothing: every check runs in the transaction that would
publish the revision, or before it opens.
"""

from __future__ import annotations

import json

import pytest
from tests.support.environments import save as _save
from tests.support.teams import new_team

from cloud_agent.environments.environments import EnvironmentConflict
from cloud_agent_shared.environment import EnvironmentInputError, EnvironmentScripts

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-saves-test-key")


async def _publish(store, **over):
    """Save with the arguments the shared helper does not take."""
    return await store.environments.save_environment(
        "alice",
        **{
            "repo": "org/repo",
            "name": "Development",
            "environment_id": None,
            "revision": 0,
            "document": EnvironmentScripts().model_dump(),
            "edits": [],
            **over,
        },
    )


async def _written(pool):
    """How many environments and revisions exist."""
    return (
        await pool.fetchval("SELECT COUNT(*) FROM agent_environments"),
        await pool.fetchval("SELECT COUNT(*) FROM agent_environment_versions"),
    )


@pytest.mark.parametrize("name", ["", "   ", "n" * 81])
async def test_a_name_must_have_1_to_80_characters(job_store, job_pool, name):
    with pytest.raises(EnvironmentInputError, match="Environment name must have 1-80 characters"):
        await _publish(job_store, name=name)
    assert await _written(job_pool) == (0, 0)


async def test_a_name_is_saved_without_surrounding_spaces(job_store):
    assert (await _publish(job_store, name=f"  {'n' * 80}  "))["name"] == "n" * 80


async def test_the_global_scope_accepts_no_script(job_store, job_pool):
    with pytest.raises(EnvironmentInputError, match="Global scope accepts only variables"):
        await _publish(
            job_store, repo=None, document=EnvironmentScripts(setup_script="install").model_dump()
        )
    assert await _written(job_pool) == (0, 0)


async def test_one_save_edits_a_variable_once(job_store, job_pool):
    edit = {"name": "TOKEN", "value": "private-one"}
    with pytest.raises(EnvironmentInputError, match="Duplicate variable edit"):
        await _publish(job_store, edits=[edit, {"name": "TOKEN", "operation": "remove"}])
    assert await _written(job_pool) == (0, 0)


async def test_an_import_is_refused_once_the_global_variables_changed(job_store, job_pool):
    # No global variables yet is revision 0.
    env = await _publish(job_store, expected_global_revision=0)
    await _publish(job_store, repo=None, name="Global")
    before = await _written(job_pool)

    with pytest.raises(EnvironmentConflict, match="preview the import again") as refused:
        await _publish(job_store, environment_id=env["id"], revision=1, expected_global_revision=0)
    assert refused.value.current_revision == 1
    assert await _written(job_pool) == before

    saved = await _publish(
        job_store, environment_id=env["id"], revision=1, expected_global_revision=1
    )
    assert saved["revision"] == 2


async def test_an_environment_stays_in_its_repository(job_store, job_pool):
    env = await _save(job_store)
    with pytest.raises(EnvironmentInputError, match="repository cannot be changed"):
        await _save(job_store, environment_id=env["id"], revision=1, repo="org/another")
    assert await _written(job_pool) == (1, 1)


async def test_a_save_names_the_revision_it_started_from(job_store, job_pool):
    with pytest.raises(EnvironmentConflict) as new:
        await _save(job_store, revision=3)
    assert (str(new.value), new.value.current_revision) == ("Environment changed", 0)
    assert await _written(job_pool) == (0, 0)

    env = await _save(job_store)
    await _save(job_store, environment_id=env["id"], revision=1)
    with pytest.raises(EnvironmentConflict) as stale:
        await _save(job_store, environment_id=env["id"], revision=1, name="Renamed")
    assert (str(stale.value), stale.value.current_revision) == (
        "Environment changed; refresh before saving",
        2,
    )
    assert (await job_store.environments.get_environment("alice", env["id"]))[
        "name"
    ] == "Development"


async def test_two_environments_of_a_repository_never_share_a_name(job_store, job_pool):
    await _save(job_store)
    other = await _save(job_store, name="Other")
    before = await _written(job_pool)

    with pytest.raises(EnvironmentConflict, match="already uses this name"):
        await _save(job_store, name="DEVELOPMENT")
    with pytest.raises(EnvironmentConflict, match="already uses this name"):
        await _save(job_store, environment_id=other["id"], revision=1, name="development")
    assert await _written(job_pool) == before


async def test_a_team_environment_needs_a_repository(job_store, job_pool):
    team = await new_team(job_store)
    with pytest.raises(EnvironmentInputError, match="belongs to one repository"):
        await _publish(job_store, repo=None, team_id=team.id)
    assert await _written(job_pool) == (0, 0)


async def test_a_teams_audit_log_records_each_save(job_store, job_pool):
    team = await new_team(job_store)
    env = await _publish(job_store, team_id=team.id)
    await _publish(job_store, environment_id=env["id"], revision=1, name="Renamed")

    rows = await job_pool.fetch(
        "SELECT action, actor_user_id, details FROM agent_team_audit_events "
        "WHERE target_id=$1 ORDER BY action",
        env["id"],
    )
    assert [(r["action"], r["actor_user_id"], json.loads(r["details"])) for r in rows] == [
        (
            "environment_created",
            "alice",
            {"name": "Development", "repo": "org/repo", "revision": 1},
        ),
        ("environment_updated", "alice", {"name": "Renamed", "repo": "org/repo", "revision": 2}),
    ]


async def test_a_save_keeps_replaces_and_removes_variables(job_store, job_pool):
    env = await _save(
        job_store,
        variables=[
            {"name": "KEPT", "value": "kept-value", "secret": False},
            {"name": "GONE", "value": "gone-value", "secret": False},
            {"name": "CHANGED", "value": "first-value", "secret": False},
            {"name": "UNTOUCHED", "value": "same-value", "secret": False},
        ],
    )
    edits = [
        # Keeping a value may still hide it and move it to another phase.
        {"name": "KEPT", "operation": "keep", "secret": True, "phase": "runtime"},
        {"name": "GONE", "operation": "remove"},
        {"name": "NEVER_THERE", "operation": "remove"},
        {"name": "CHANGED", "value": "second-value", "secret": False, "phase": "setup"},
    ]
    saved = await _save(job_store, environment_id=env["id"], revision=1, variables=edits)

    assert {v["name"]: (v["value"], v["secret"], v["phase"]) for v in saved["variables"]} == {
        "KEPT": (None, True, "runtime"),
        "CHANGED": ("second-value", False, "setup"),
        "UNTOUCHED": ("same-value", False, "both"),
    }
    recorded = await job_pool.fetchval(
        "SELECT changes FROM agent_environment_versions WHERE environment_id=$1 AND revision=2",
        env["id"],
    )
    # The history says what was edited and never holds a value.
    assert json.loads(recorded) == [
        {"name": "KEPT", "operation": "keep", "secret": True, "phase": "runtime"},
        {"name": "GONE", "operation": "remove", "secret": True, "phase": "both"},
        {"name": "NEVER_THERE", "operation": "remove", "secret": True, "phase": "both"},
        {"name": "CHANGED", "operation": "replace", "secret": False, "phase": "setup"},
    ]


async def test_a_variable_that_was_never_saved_cannot_be_kept(job_store, job_pool):
    with pytest.raises(EnvironmentInputError, match="Secret values must be replaced"):
        await _publish(job_store, edits=[{"name": "TOKEN", "operation": "keep"}])
    assert await _written(job_pool) == (0, 0)
