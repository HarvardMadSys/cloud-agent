"""A new task starts on the model and connection of the newest turn its owner wrote."""

from __future__ import annotations

import pytest
from tests.support.session_forks import forked, materialized

from cloud_agent.schemas.goals import GoalInput
from cloud_agent.schemas.model_preferences import ModelPreferenceView

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _last_job_model(store, user_id: str, model: str, connection_id: str | None) -> dict:
    """Give an owner one turn through the real write path."""
    return await store.conversation_commands.create_job(
        user_id=user_id,
        repo="example-org/example-repo",
        task_prompt="fix the flaky test",
        runtime="claude-code",
        model=model,
        model_connection_id=connection_id,
        environment_selection={},
    )


async def test_the_last_model_comes_from_the_owners_newest_turn(job_store):
    repo = job_store.model_preferences
    assert await repo.get_model_preference("carol") == ModelPreferenceView()

    await _last_job_model(job_store, "carol", "qwen-next", "mconn_" + "c" * 32)
    remembered = await repo.get_model_preference("carol")
    assert remembered.last_model == "qwen-next"
    assert remembered.last_model_connection_id == "mconn_" + "c" * 32

    # A newer turn moves it; someone else's turn never supplies it.
    await _last_job_model(job_store, "carol", "glm-5.1", "mconn_" + "d" * 32)
    await _last_job_model(job_store, "dave", "other-model", "mconn_" + "e" * 32)
    latest = await repo.get_model_preference("carol")
    assert (latest.last_model, latest.last_model_connection_id) == (
        "glm-5.1",
        "mconn_" + "d" * 32,
    )
    assert await repo.get_model_preference("erin") == ModelPreferenceView()


async def test_a_fork_copies_turns_without_choosing_their_model_again(job_store, monkeypatch):
    operation, source = await forked(job_store, monkeypatch, target_sorts_first=True)
    owner = source["user_id"]
    await _last_job_model(job_store, owner, "newer-model", "mconn_" + "c" * 32)

    await materialized(job_store, operation)
    assert await job_store.session_fork.finalize_session_fork(operation_id=operation["id"])

    remembered = await job_store.model_preferences.get_model_preference(owner)
    assert remembered.last_model == "newer-model"


async def test_an_automatic_round_is_not_the_owners_choice_of_model(job_store):
    owner = "carol"
    older = await _last_job_model(job_store, owner, "older-model", "mconn_" + "c" * 32)
    await _last_job_model(job_store, owner, "newer-model", "mconn_" + "d" * 32)
    goal = await job_store.goals.set_goal(
        thread_id=older["thread_id"], user_id=owner, goal=GoalInput(objective="ship it")
    )
    async with job_store.goal_wakeups.transaction() as conn:
        assert await job_store.conversation_commands.create_goal_round(
            conn=conn,
            thread_id=older["thread_id"],
            goal_id=goal["goal_id"],
            revision=goal["revision"],
            round_number=1,
            prompt="continue",
            client_request_id="goal:1",
            client_request_fingerprint="goal:1",
        )

    remembered = await job_store.model_preferences.get_model_preference(owner)
    assert remembered.last_model == "newer-model"
