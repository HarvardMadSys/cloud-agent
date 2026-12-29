"""What saving an environment accepts, refuses and records, on real Postgres."""

from __future__ import annotations

import json

import pytest
from tests.support.environments import save as _save
from tests.support.teams import join, new_team

from cloud_agent.environments.environments import EnvironmentConflict
from cloud_agent_shared.environment import EnvironmentInputError, EnvironmentScripts

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-saves-test-key")


async def _publish(store, user_id="alice", **over):
    """Save with the arguments the shared helper does not take."""
    return await store.environments.save_environment(
        user_id,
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


def _apart_from_time(environment):
    return {key: value for key, value in environment.items() if key != "updated_at"}


async def test_a_save_sent_again_after_its_answer_was_lost_is_answered_as_the_first(
    job_store, job_pool
):
    team = await new_team(job_store)
    token = {"name": "TOKEN", "value": "private-one"}
    region = {"name": "REGION", "value": "eu", "secret": False}
    keep = {"name": "TOKEN", "operation": "keep"}
    script = EnvironmentScripts(setup_script="npm ci").model_dump()
    for scope in ({}, {"team_id": team.id}, {"repo": None, "name": "Global"}):
        document = {"document": script} if scope.get("repo", "org/repo") else {}
        create = {**scope, "edits": [token]}
        made = await _publish(job_store, **create)
        assert _apart_from_time(await _publish(job_store, **create)) == _apart_from_time(made)

        edit = {**scope, **document, "environment_id": made["id"], "revision": 1}
        edit["edits"] = [keep, region]
        written = await _written(job_pool)
        saved = await _publish(job_store, **edit)
        assert _apart_from_time(await _publish(job_store, **edit)) == _apart_from_time(saved)
        assert saved["revision"] == 2
        assert await _written(job_pool) == (written[0], written[1] + 1)
    # The repeats are not in the team's log either.
    assert (
        await job_pool.fetchval(
            "SELECT COUNT(*) FROM agent_team_audit_events WHERE action LIKE 'environment_%'"
        )
        == 2
    )


@pytest.mark.parametrize(
    "other",
    [
        {"edits": [{"name": "TOKEN", "value": "private-two"}]},
        {"edits": [{"name": "TOKEN", "value": "private-one", "phase": "setup"}]},
        {"edits": []},
        {"document": EnvironmentScripts(setup_script="npm ci").model_dump()},
        {"name": "development"},
    ],
)
async def test_a_different_save_at_a_past_revision_is_refused(job_store, job_pool, other):
    """Another tab's save, a Secret's value included, is never taken for the one stored."""
    sent = {"edits": [{"name": "TOKEN", "value": "private-one"}]}
    env = await _publish(job_store, **sent)
    with pytest.raises(EnvironmentConflict, match="already uses this name"):
        await _publish(job_store, **{**sent, **other})

    sent = {**sent, "environment_id": env["id"], "revision": 1}
    await _publish(job_store, **sent)
    if other != {"edits": []}:  # An edit that names no variable leaves them as they were.
        with pytest.raises(EnvironmentConflict, match="refresh before saving"):
            await _publish(job_store, **{**sent, **other})
    # Nor once a later save replaced it.
    await _publish(job_store, **{**sent, "revision": 2, "edits": []})
    with pytest.raises(EnvironmentConflict, match="refresh before saving"):
        await _publish(job_store, **sent)
    assert await _written(job_pool) == (1, 3)


async def test_only_the_admin_who_saved_a_team_environment_repeats_the_save(job_store, job_pool):
    team = await new_team(job_store)
    await join(job_store, team.id, "bob")
    revision = (await job_store.teams.get_team("alice", team.id)).revision
    await job_store.teams.set_member_role(
        "alice", team.id, "bob", role="admin", expected_revision=revision
    )
    env = await _publish(job_store, team_id=team.id)
    edit = {
        "environment_id": env["id"],
        "revision": 1,
        "edits": [{"name": "TOKEN", "value": "private-one"}],
    }
    assert (await _publish(job_store, **edit))["revision"] == 2
    with pytest.raises(EnvironmentConflict, match="refresh before saving"):
        await _publish(job_store, user_id="bob", **edit)
    assert (await _publish(job_store, **edit))["revision"] == 2


async def test_a_repeat_makes_the_changes_the_version_records(job_store):
    """The same outcome reached by other changes is another save."""
    token = {"name": "TOKEN", "value": "private-one"}
    env = await _publish(job_store, edits=[token])
    edit = {"environment_id": env["id"], "revision": 1}
    await _publish(job_store, **edit, edits=[{"name": "TOKEN", "operation": "keep"}])
    with pytest.raises(EnvironmentConflict, match="refresh before saving"):
        await _publish(job_store, **edit, edits=[token])


async def test_an_import_into_the_global_variables_can_be_sent_again(job_store, job_pool):
    imported = {
        "repo": None,
        "name": "Global variables",
        "edits": [{"name": "TOKEN", "value": "private-one"}],
        "expected_global_revision": 0,
    }
    saved = await _publish(job_store, **imported)
    assert (await _publish(job_store, **imported))["revision"] == saved["revision"] == 1
    with pytest.raises(EnvironmentConflict, match="preview the import again"):
        await _publish(job_store, **{**imported, "edits": []})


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
