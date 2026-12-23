"""The queued-turn limit's setting, its refusal, and that no limit costs nothing."""

from __future__ import annotations

import pytest

from cloud_agent.api.errors import as_http_exception
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING, QueuedTurnLimitReached
from cloud_agent.settings import SETTINGS_BY_KEY
from cloud_agent.storage._sql.queued_turns import queued_turn_limit_reached, require_queue_room
from cloud_agent.storage.repositories.pending_messages import _require_room_for_next_turn


def test_the_setting_allows_twenty_by_default_and_zero_for_no_limit():
    setting = SETTINGS_BY_KEY[MAX_QUEUED_TURNS_SETTING]

    assert setting.default == 20
    assert setting.minimum == 0
    assert setting.kind == "integer"
    assert (setting.category, setting.label) == ("Operations", "Queued turns per user")


async def test_no_limit_runs_no_statement_and_takes_no_lock():
    # An object with no methods: any statement would fail.
    conn = object()

    assert await queued_turn_limit_reached(conn, user_id="owner", limit=0) is False
    await require_queue_room(conn, user_id="owner", limit=0)
    await _require_room_for_next_turn(conn, thread_id="thread", user_id="owner", limit=0)


@pytest.mark.parametrize(("limit", "counted"), [(1, "1 turn waiting"), (3, "3 turns waiting")])
def test_the_refusal_is_a_typed_429_that_names_the_limit(limit: int, counted: str):
    answer = as_http_exception(QueuedTurnLimitReached(limit))

    assert answer.status_code == 429
    error = answer.detail["error"]
    assert error["type"] == "queued_turn_limit"
    assert counted in error["message"]
