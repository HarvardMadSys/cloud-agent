"""A repository's default environment, as its owner's environments come and go."""

from __future__ import annotations

import pytest
from tests.support.environments import save as _save
from tests.support.teams import join, new_team

from cloud_agent_shared.environment import EnvironmentScripts

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

REPO = "org/repo"


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "environment-default-test-key")


async def _default(store, owner="alice"):
    """The names the owner's list marks as the repository's default, and its revision."""
    environments = await store.environments.list_environments(owner, REPO)
    named = [e["name"] for e in environments if e["is_default"]]
    return named, {e["default_revision"] for e in environments}


async def _remove(store, environment, owner="alice"):
    await store.environments.archive_environment(owner, environment["id"], environment["revision"])


async def _copy(store, source, name, *, team_id=None):
    return await store.environments.copy_environment(
        "alice", source["id"], repo=REPO, name=name, revision=source["revision"], team_id=team_id
    )


async def test_removing_the_default_hands_it_to_the_first_remaining_environment(job_store):
    main = await _save(job_store, name="Main")
    await _save(job_store, name="Zeta")
    alpha = await _save(job_store, name="Alpha")
    assert await _default(job_store) == (["Main"], {1})

    await _remove(job_store, main)
    # The first created, not the first listed; and a changed default moves
    # its revision, so a "Make default" sent from an older page fails.
    assert await _default(job_store) == (["Zeta"], {2})

    await _remove(job_store, alpha)
    assert await _default(job_store) == (["Zeta"], {2})


async def test_with_none_left_the_next_environment_created_becomes_the_default(job_store):
    only = await _save(job_store, name="Only")
    await _remove(job_store, only)
    assert await _default(job_store) == ([], set())

    await _save(job_store, name="Next")
    assert await _default(job_store) == (["Next"], {3})


async def test_a_default_the_owner_chose_is_kept_when_another_is_saved(job_store):
    first = await _save(job_store, name="First")
    second = await _save(job_store, name="Second")
    await job_store.environments.set_environment_default("alice", REPO, second["id"], 1)

    await _save(job_store, name="Third")
    await _save(job_store, environment_id=first["id"], revision=1, name="First")
    assert await _default(job_store) == (["Second"], {2})


async def test_removing_a_teams_environment_never_chooses_a_members_own(job_store):
    team = await new_team(job_store)
    await join(job_store, team.id, "bob")
    shared = await job_store.environments.save_environment(
        "alice",
        repo=REPO,
        name="Shared",
        environment_id=None,
        revision=0,
        document=EnvironmentScripts(setup_script="npm ci").model_dump(),
        edits=[],
        team_id=team.id,
    )
    own = await _save(job_store, owner="bob", name="Bob's")
    await job_store.environments.set_environment_default("bob", REPO, shared["id"], 1)
    assert await _default(job_store, "bob") == (["Shared"], {2})

    await _remove(job_store, shared)
    assert await _default(job_store, "bob") == ([], {3})
    # Editing one of their own does not choose it for them either; only a
    # first save does, as it always has.
    await _save(job_store, owner="bob", environment_id=own["id"], revision=1, name="Bob's")
    assert await _default(job_store, "bob") == ([], {3})
    await _save(job_store, owner="bob", name="Bob's next")
    assert await _default(job_store, "bob") == (["Bob's next"], {4})


@pytest.mark.parametrize("ending", ["deleted", "left", "removed"])
async def test_a_default_lost_with_its_team_makes_way_for_the_next_environment(job_store, ending):
    team = await new_team(job_store)
    await join(job_store, team.id, "bob")
    shared = await job_store.environments.save_environment(
        "alice",
        repo=REPO,
        name="Shared",
        environment_id=None,
        revision=0,
        document=EnvironmentScripts(setup_script="npm ci").model_dump(),
        edits=[],
        team_id=team.id,
    )
    own = await _save(job_store, owner="bob", name="Bob's")
    await job_store.environments.set_environment_default("bob", REPO, shared["id"], 1)
    # One that can still be used is kept.
    await _save(job_store, owner="bob", name="Bob's second")
    assert await _default(job_store, "bob") == (["Shared"], {2})

    if ending == "deleted":
        team = await job_store.teams.get_team("alice", team.id)
        await job_store.teams.delete_team("alice", team.id, expected_revision=team.revision)
    elif ending == "left":
        await job_store.teams.leave_team("bob", team.id)
    else:
        await job_store.teams.remove_member("alice", team.id, "bob")
    # As when a team removes the environment itself: only a new one takes its place.
    await _save(job_store, owner="bob", environment_id=own["id"], revision=1, name="Bob's")
    assert (await _default(job_store, "bob"))[0] == []
    await _save(job_store, owner="bob", name="Bob's next")
    assert (await _default(job_store, "bob"))[0] == ["Bob's next"]


async def test_a_copy_becomes_the_default_of_a_repository_that_has_none(job_store):
    elsewhere = await _save(job_store, repo="org/other", name="Elsewhere")
    # A repository the owner never had an environment for.
    copied = await _copy(job_store, elsewhere, "Copied")
    assert await _default(job_store) == (["Copied"], {1})
    # One that has a default keeps it.
    again = await _copy(job_store, elsewhere, "Copied again")
    assert await _default(job_store) == (["Copied"], {1})

    # And one whose default was cleared, its environments all removed.
    await _remove(job_store, copied)
    await _remove(job_store, again)
    assert await _default(job_store) == ([], set())
    await _copy(job_store, elsewhere, "Copied last")
    assert await _default(job_store) == (["Copied last"], {4})


async def test_a_copy_for_a_team_chooses_no_ones_default(job_store):
    team = await new_team(job_store)
    await join(job_store, team.id, "bob")
    elsewhere = await _save(job_store, repo="org/other", name="Elsewhere")

    await _copy(job_store, elsewhere, "Team copy", team_id=team.id)
    assert await _default(job_store) == ([], {0})
    assert await _default(job_store, "bob") == ([], {0})
