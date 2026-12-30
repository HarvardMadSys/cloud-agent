"""The runner pool document both the admin API and the drain command answer with."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from cloud_agent.application.compute import host_pool_view
from cloud_agent.domain.host_pool import HOST_ONLINE


@pytest.mark.parametrize(
    "row",
    [
        # The optional display fields may be absent from a hand-built row, but
        # the protocol generation and the revision never are: their columns are NOT NULL.
        {
            "host": "hand-built",
            "first_seen_at": datetime.now(UTC),
            "last_seen_at": datetime.now(UTC),
            "is_active": False,
            "drain_fence_epoch": uuid4(),
            "settings_revision": 0,
        }
    ],
)
def test_a_row_without_optional_pool_columns_still_renders(row):
    item = host_pool_view.host_item(row)

    assert item.status == HOST_ONLINE
    assert item.enrolled is False
    assert item.slots_used == 0
    assert item.slots_total is None
    assert item.drain_fence_epoch == row["drain_fence_epoch"]
