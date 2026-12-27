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
from cloud_agent.file_activity.models import OperationsCursor
from cloud_agent.schemas.admin_conversations import ConversationTurnsCursor
from cloud_agent.schemas.admin_sandbox_inventory import SandboxInventoryCursor
from cloud_agent.schemas.notification_state import NotificationStateCursor
from cloud_agent.storage._sql.sessions import ConversationListCursor, SessionCursor
from cloud_agent.usage.owner_usage import OwnerContainerCursor

if TYPE_CHECKING:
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


@pytest.mark.parametrize(
    ("schema", "fields", "name"),
    [
        (
            OwnerContainerCursor,
            {"rank": 0, "last_activity_at": STORED, "id": "asbx_1"},
            "last_activity_at",
        ),
        *((ContextInsightsCursor, _INSIGHTS, name) for name in ("since", "until", "at")),
        (SessionCursor, {"at": STORED, "id": "athr_1"}, "at"),
        (ConversationListCursor, _CONVERSATION, "pin"),
        (ConversationListCursor, _CONVERSATION, "activity"),
        (NotificationStateCursor, _NOTIFICATIONS, "bootstrap_at"),
        (NotificationStateCursor, _NOTIFICATIONS, "after_changed_at"),
        (OperationsCursor, {"at": STORED, "event_id": 1}, "at"),
    ],
)
def test_a_time_without_a_zone_or_past_utc_makes_a_bad_cursor(
    schema: type[BaseModel], fields: dict[str, Any], name: str
) -> None:
    def cursor(values: dict[str, Any]) -> str:
        return base64.urlsafe_b64encode(json.dumps({"scope": "s", **values}).encode()).decode()

    assert decode_cursor(cursor(fields), schema, "s") is not None
    for time in (
        "0001-01-01T00:00:00+05:00",
        "9999-12-31T23:00:00-05:00",
        "2026-12-20T10:00:00",
    ):
        with pytest.raises(ValueError, match=r"^Invalid"):
            decode_cursor(cursor({**fields, name: time}), schema, "s")


@pytest.mark.parametrize(
    ("schema", "fields", "name", "value"),
    [
        (ContextInsightsCursor, _INSIGHTS, "number", 2**63),
        (ContextInsightsCursor, _INSIGHTS, "number", -(2**63) - 1),
        (ContextInsightsCursor, _INSIGHTS, "thread_id", "athr\x00"),
        (ConversationTurnsCursor, {"before_turn_no": 1}, "before_turn_no", 2**31),
        (SandboxInventoryCursor, {"snapshot_id": "a"}, "snapshot_id", "a\x00"),
        (SessionCursor, {"at": STORED, "id": "athr_1"}, "id", "athr\x00"),
        (ConversationListCursor, _CONVERSATION, "thread", "athr\x00"),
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
