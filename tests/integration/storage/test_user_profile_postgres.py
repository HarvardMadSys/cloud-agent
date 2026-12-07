"""Owner profile persistence survives reloads and rejects stale concurrent edits."""

from __future__ import annotations

import asyncio

import asyncpg
import pytest
from tests.unit.test_user_profile import data_url, picture

from cloud_agent.profile.user_profile import ProfileConflict, sanitize_profile_image
from cloud_agent.schemas.user_profile import ProfileView

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def test_profiles_are_persistent_owner_scoped_and_revision_checked(job_store, job_pool):
    repo = job_store.user_profile
    assert await repo.get_user_profile("alice") == ProfileView()
    image = sanitize_profile_image(data_url(picture()))
    args = {
        "first_name": "沐昕",
        "last_name": "田",
        "expected_revision": 0,
        "replace_image": True,
        "image_data_url": image,
    }
    results = await asyncio.gather(
        repo.save_user_profile("alice", **args),
        repo.save_user_profile("alice", **args),
        return_exceptions=True,
    )
    assert sum(isinstance(result, ProfileConflict) for result in results) == 1
    saved = await repo.get_user_profile("alice")
    assert saved == ProfileView(first_name="沐昕", last_name="田", image_data_url=image, revision=1)
    assert await repo.get_user_profile("bob") == ProfileView()
    kept = await repo.save_user_profile(
        "alice",
        **{
            **args,
            "first_name": "New",
            "expected_revision": 1,
            "replace_image": False,
            "image_data_url": None,
        },
    )
    assert kept.image_data_url == image
    removed = await repo.save_user_profile(
        "alice", **{**args, "expected_revision": 2, "image_data_url": None}
    )
    assert removed.image_data_url is None
    assert (await repo.get_user_profile("alice")).revision == 3
    async with job_pool.acquire() as conn:
        columns = await conn.fetch(
            "SELECT column_name FROM information_schema.columns WHERE table_name = 'agent_user_profiles'"
        )
        assert "email" not in {row["column_name"] for row in columns}
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_user_profiles SET first_name = repeat('x', 101) WHERE user_id = 'alice'"
            )
