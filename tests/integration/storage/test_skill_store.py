"""Real Postgres ownership, write fencing, and immutable turn selections."""

from __future__ import annotations

import asyncio

import pytest
from tests.support.agent_jobs import claim_job as _claim, create_job as _create_job
from tests.support.follow_ups import append_follow_up

from cloud_agent.skills.models import SkillConflict, SkillError
from cloud_agent.skills.selection import prompt_with_skills, resolve_skills

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def create(store, name="Review", *, user_id="user-1", **values):
    return await store.skills.create_skill(
        user_id=user_id,
        values={
            "name": name,
            "description": "Review changes",
            "instructions": "Read the diff.",
            "source": "created",
            "default_enabled": False,
            **values,
        },
    )


async def test_owner_scoping_name_uniqueness_and_soft_delete(job_store):
    row = await create(job_store)
    await create(job_store, user_id="user-2")
    assert len(await job_store.skills.list_skills(user_id="user-1")) == 1
    assert await job_store.skills.get_skill(user_id="user-2", skill_id=row["id"]) is None
    assert (
        await job_store.skills.update_skill(
            user_id="user-2", skill_id=row["id"], revision=1, values={"name": "Hijack"}
        )
        is None
    )
    assert not await job_store.skills.delete_skill(user_id="user-2", skill_id=row["id"], revision=1)
    with pytest.raises(SkillConflict):
        await create(job_store, "review")
    assert await job_store.skills.delete_skill(user_id="user-1", skill_id=row["id"], revision=1)
    assert await job_store.skills.get_skill(user_id="user-1", skill_id=row["id"]) is None
    replacement = await create(job_store, "REVIEW")
    assert replacement["id"] != row["id"]


async def test_concurrent_edits_have_exactly_one_winner(job_store):
    row = await create(job_store)
    results = await asyncio.gather(
        *(
            job_store.skills.update_skill(
                user_id="user-1", skill_id=row["id"], revision=1, values={"name": name}
            )
            for name in ("First", "Second")
        ),
        return_exceptions=True,
    )
    assert sum(isinstance(result, SkillConflict) for result in results) == 1
    saved = await job_store.skills.get_skill(user_id="user-1", skill_id=row["id"])
    assert saved["revision"] == 2
    with pytest.raises(SkillConflict):
        await job_store.skills.delete_skill(user_id="user-1", skill_id=row["id"], revision=1)


async def test_default_count_is_enforced_under_concurrent_writes(job_store):
    for index in range(15):
        await create(job_store, f"Skill {index}", default_enabled=True)
    results = await asyncio.gather(
        create(job_store, "First", default_enabled=True),
        create(job_store, "Second", default_enabled=True),
        return_exceptions=True,
    )
    assert sum(isinstance(result, SkillError) for result in results) == 1
    assert len(await resolve_skills(job_store.skills, user_id="user-1", skill_ids=None)) == 16


async def test_default_byte_limit_rolls_back_failed_update(job_store):
    await create(job_store, "Large", instructions="a" * 65536, default_enabled=True)
    second = await create(job_store, "Second", instructions="b" * 65536, default_enabled=True)
    third = await create(job_store, "Third")
    with pytest.raises(SkillError, match="128 KB"):
        await job_store.skills.update_skill(
            user_id="user-1",
            skill_id=third["id"],
            revision=1,
            values={"default_enabled": True},
        )
    unchanged = await job_store.skills.get_skill(user_id="user-1", skill_id=third["id"])
    assert unchanged["revision"] == 1 and not unchanged["default_enabled"]
    await job_store.skills.delete_skill(user_id="user-1", skill_id=second["id"], revision=1)
    assert (
        await job_store.skills.update_skill(
            user_id="user-1", skill_id=third["id"], revision=1, values={"default_enabled": True}
        )
    )["default_enabled"]


async def test_saved_turns_survive_edits_deletion_and_inherit_latest_selection(job_pool, job_store):
    skill = await create(job_store, default_enabled=True)
    original = await resolve_skills(job_store.skills, user_id="user-1", skill_ids=None)
    first = await _create_job(job_store, skills=original)
    await job_store.skills.update_skill(
        user_id="user-1",
        skill_id=skill["id"],
        revision=1,
        values={"instructions": "New instructions."},
    )
    latest = await resolve_skills(job_store.skills, user_id="user-1", skill_ids=[skill["id"]])
    assert latest[0]["revision"] == 2
    follow = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Continue"
    )
    assert follow["skills"] == original
    updated = await append_follow_up(
        job_pool,
        parent_job_id=first["id"],
        user_id="user-1",
        prompt="Use the update",
        skills=latest,
    )
    assert updated["skills"] == latest
    await job_store.skills.delete_skill(user_id="user-1", skill_id=skill["id"], revision=2)
    inherited = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Continue after deletion"
    )
    assert inherited["skills"] == latest
    assert inherited["parent_job_id"] == updated["id"]
    cleared = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Clear", skills=[]
    )
    after_clear = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Still cleared"
    )
    assert cleared["skills"] == after_clear["skills"] == []
    assert "Selected skills (JSON):\n[]" in prompt_with_skills(
        after_clear["task_prompt"], after_clear["skills"]
    )
    claim = await _claim(job_store, worker_id="skills-worker", lease_ttl_seconds=60)
    assert claim["id"] == first["id"]
    assert claim["skills"] == original
    assert claim["task_prompt"] == "fix the flaky test"
    assert original[0]["instructions"] == "Read the diff."


async def test_legacy_jobs_and_followups_keep_null_selection(job_pool, job_store):
    first = await _create_job(job_store)
    follow = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Continue"
    )
    assert first["skills"] is None and follow["skills"] is None


@pytest.mark.parametrize("skill_ids", [None, []])
async def test_no_skills_preserves_original_worker_prompt_across_turns(
    job_pool, job_store, skill_ids
):
    if skill_ids == []:
        # Explicitly opting out must still bypass an enabled account default.
        await create(job_store, default_enabled=True)
    selection = await resolve_skills(job_store.skills, user_id="user-1", skill_ids=skill_ids)
    first = await _create_job(job_store, skills=selection)
    follow = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Continue", skills=[]
    )
    inherited = await append_follow_up(
        job_pool, parent_job_id=first["id"], user_id="user-1", prompt="Continue again"
    )
    claim = await _claim(job_store, worker_id="no-skills-worker", lease_ttl_seconds=60)
    assert claim["id"] == first["id"]
    for turn in (first, follow, inherited, claim):
        assert turn["skills"] is None
        assert prompt_with_skills(turn["task_prompt"], turn["skills"]) == turn["task_prompt"]


async def test_default_toggle_keeps_content_identity_and_fences_stale_writes(job_store):
    original = await create(job_store)
    toggled = await job_store.skills.update_skill(
        user_id="user-1",
        skill_id=original["id"],
        revision=1,
        values={"default_enabled": True},
    )
    assert toggled["revision"] == 2
    assert toggled["content_revision"] == original["content_revision"] == 1
    assert (await resolve_skills(job_store.skills, user_id="user-1", skill_ids=None))[0][
        "revision"
    ] == 1
    with pytest.raises(SkillConflict):
        await job_store.skills.update_skill(
            user_id="user-1",
            skill_id=original["id"],
            revision=1,
            values={"default_enabled": False},
        )
    edited = await job_store.skills.update_skill(
        user_id="user-1",
        skill_id=original["id"],
        revision=2,
        values={"instructions": "Read more carefully."},
    )
    assert edited["revision"] == 3 and edited["content_revision"] == 2
    assert (await resolve_skills(job_store.skills, user_id="user-1", skill_ids=None))[0][
        "revision"
    ] == 2


async def test_library_and_job_reads_exclude_bodies_while_inheritance_keeps_them(
    job_pool, job_store
):
    chosen = await create(job_store, instructions="中文", default_enabled=True)
    await create(job_store, "Unselected", instructions="x" * 65536)
    summaries = await job_store.skills.list_skills(user_id="user-1")
    assert all("instructions" not in row for row in summaries)
    assert summaries[0]["instruction_bytes"] == 6
    selected = await job_store.skills.select_skills(user_id="user-1", skill_ids=[chosen["id"]])
    assert [row["id"] for row in selected] == [chosen["id"]]
    assert selected[0]["instructions"] == "中文"
    assert await job_store.skills.select_skills(user_id="user-2", skill_ids=[chosen["id"]]) == []
    snapshots = await resolve_skills(job_store.skills, user_id="user-1", skill_ids=None)
    job = await _create_job(job_store, skills=snapshots)
    listed = await job_store.conversation_queries.list_jobs(user_id="user-1")
    detail = await job_store.conversation_queries.get_job(job["id"])
    thread = await job_store.conversation_queries.get_thread_for_job(
        job_id=job["id"], user_id="user-1"
    )
    for public in [*listed, detail, *thread["jobs"]]:
        assert public["skills"] == [
            {key: value for key, value in snapshots[0].items() if key != "instructions"}
        ]
    follow = await append_follow_up(
        job_pool,
        parent_job_id=job["id"],
        user_id="user-1",
        prompt="Continue",
    )
    assert follow["skills"] == snapshots


async def test_github_content_immutability_is_enforced_by_storage(job_store):
    row = await create(job_store, source="github", source_revision="a" * 40)
    with pytest.raises(SkillError, match=r"^Imported GitHub skills are read-only\.$"):
        await job_store.skills.update_skill(
            user_id="user-1",
            skill_id=row["id"],
            revision=1,
            values={"instructions": "Spoofed content"},
        )
    assert (await job_store.skills.get_skill(user_id="user-1", skill_id=row["id"]))[
        "instructions"
    ] == row["instructions"]
