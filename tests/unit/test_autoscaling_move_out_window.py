"""The move-out flag the Admin autoscaling view shows for each member."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

from cloud_agent.storage.repositories.compute.autoscaling import _in_move_out_window

_NOW = datetime(2026, 12, 2, tzinfo=UTC)


def _member(policy: dict[str, Any], *, left: timedelta) -> dict[str, Any]:
    return {
        "allocation_id": "acomp-1",
        "expires_at": _NOW + left,
        "expiration_known": True,
        "observed_now": _NOW,
        "renewal_policy": json.dumps(policy),
    }


def test_a_member_is_moving_out_within_its_window() -> None:
    assert _in_move_out_window(_member({}, left=timedelta(hours=1))) is True
    assert _in_move_out_window(_member({}, left=timedelta(hours=3))) is False


def test_a_stored_policy_that_does_not_validate_reads_as_not_moving_out() -> None:
    """The reconciler moves nothing out under it, and the view still renders."""
    invalid = {"renew_before_seconds": 20000}
    assert _in_move_out_window(_member(invalid, left=timedelta(minutes=5))) is False
