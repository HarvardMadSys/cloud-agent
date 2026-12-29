"""Mocks of one capability that answer from the in-memory state a test arranged.

Each starts as :func:`tests.support.storage.capability_mock`, so a call the
repository's method would not take fails here too.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from tests.support.storage import capability_mock

from cloud_agent.schemas.model_preferences import ModelPreferenceView

if TYPE_CHECKING:
    from collections.abc import Mapping


def newest_turn_preferences(jobs: Mapping[str, Mapping[str, Any]]) -> Any:
    """The ``model_preferences`` capability, answering from a fake's jobs.

    The newest owned turn's model and connection, as the repository derives
    them. ``jobs`` is read on every call, so turns created later count.
    A test that wants another answer sets ``get_model_preference.side_effect``.
    """

    async def get_model_preference(user_id: str) -> ModelPreferenceView:
        owned = [job for job in jobs.values() if job.get("user_id") == user_id]
        if not owned:
            return ModelPreferenceView()
        newest = max(owned, key=lambda job: job["id"])
        return ModelPreferenceView(
            last_model=newest["model"], last_model_connection_id=newest.get("model_connection_id")
        )

    reader = capability_mock("model_preferences")
    reader.get_model_preference.side_effect = get_model_preference
    return reader
