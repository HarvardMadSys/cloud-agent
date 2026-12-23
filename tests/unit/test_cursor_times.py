"""A cursor whose time, number or text no query can take is refused like any other bad cursor.

A cursor is not signed, so a caller can write one, and the request would answer 500.
"""

from __future__ import annotations

import base64
import json
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent.context.context_insights import ContextInsightsCursor
from cloud_agent.domain.cursors import decode_cursor
from cloud_agent.schemas.admin_conversations import ConversationTurnsCursor
from cloud_agent.schemas.notification_state import decode_notification_cursor, notification_scope
from cloud_agent.storage._sql.sessions import decode_conversation_cursor, decode_session_cursor
from cloud_agent.usage.owner_usage import OwnerContainerCursor

if TYPE_CHECKING:
    from collections.abc import Callable

    from pydantic import BaseModel

STORED = "2026-12-20T10:00:00+00:00"

_INSIGHTS = {"since": STORED, "until": STORED, "number": 1, "at": STORED, "thread_id": "athr_1"}
_CONVERSATION = {"v": 1, "pin": STORED, "activity": STORED, "thread": "athr_1"}
_NOTIFICATIONS = {
    "database_snapshot": "100:104:",
    "bootstrap": True,
    "bootstrap_at": STORED,
    "bootstrap_phase": "recent",
    "after_changed_at": STORED,
    "after_id": "ajob_1",
}


def _notifications(cursor: str, _scope: str) -> object:
    return decode_notification_cursor(cursor, user_id="owner", limit=50)


@pytest.mark.parametrize("time", ["0001-01-01T00:00:00+05:00", "9999-12-31T23:00:00-05:00"])
@pytest.mark.parametrize(
    ("decode", "fields", "name"),
    [
        (
            lambda cursor, scope: decode_cursor(cursor, OwnerContainerCursor, scope),
            {"rank": 0, "last_activity_at": STORED, "id": "asbx_1"},
            "last_activity_at",
        ),
        *(
            (
                lambda cursor, scope: decode_cursor(cursor, ContextInsightsCursor, scope),
                _INSIGHTS,
                name,
            )
            for name in ("since", "until", "at")
        ),
        (decode_session_cursor, {"at": STORED, "id": "athr_1"}, "at"),
        (decode_conversation_cursor, _CONVERSATION, "pin"),
        (decode_conversation_cursor, _CONVERSATION, "activity"),
        (_notifications, _NOTIFICATIONS, "bootstrap_at"),
        (_notifications, _NOTIFICATIONS, "after_changed_at"),
    ],
)
def test_a_time_utc_cannot_hold_makes_a_bad_cursor(
    decode: Callable[[str, str], object], fields: dict[str, Any], name: str, time: str
) -> None:
    scope = notification_scope("owner", 50)

    def cursor(values: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps({"scope": scope, **values}).encode()).decode()

    assert decode(cursor(fields), scope) is not None
    with pytest.raises(ValueError, match=r"^Invalid"):
        decode(cursor({**fields, name: time}), scope)


@pytest.mark.parametrize(
    ("schema", "fields", "name", "value"),
    [
        (ContextInsightsCursor, _INSIGHTS, "number", 2**63),
        (ContextInsightsCursor, _INSIGHTS, "number", -(2**63) - 1),
        (ContextInsightsCursor, _INSIGHTS, "thread_id", "athr\x00"),
        (ConversationTurnsCursor, {"before_turn_no": 1}, "before_turn_no", 2**31),
    ],
)
def test_a_number_or_text_postgres_cannot_hold_makes_a_bad_cursor(
    schema: type[BaseModel], fields: dict[str, Any], name: str, value: object
) -> None:
    def cursor(values: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps({"scope": "s", **values}).encode()).decode()

    assert decode_cursor(cursor(fields), schema, "s") is not None
    with pytest.raises(ValueError, match=r"^Invalid"):
        decode_cursor(cursor({**fields, name: value}), schema, "s")
