"""Why a turn is not a Fork anchor, as the job view tells its owner.

``native_fork_blocker`` returns ``None`` exactly when every check the job view
made for ``native_fork_available`` passes, and otherwise the first reason that
applies, in the order an owner can act on.
"""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent.api._job_views import native_fork_blocker


def _anchor(**job: Any) -> dict[str, Any]:
    """A settled, succeeded Claude Code turn with a forkable native session."""
    return {
        "id": "ajob_1",
        "runtime": "claude-code",
        "model_connection_id": "mconn_owner",
        "state": "succeeded",
        "native_turn_no": 1,
        **job,
    }


def _sandbox(**sandbox: Any) -> dict[str, Any]:
    return {
        "sandbox_id": "asbx_1",
        "native_fork_capable": True,
        "native_state": "ready",
        "fork_operation_id": None,
        "active_attempt_id": None,
        "last_settled_job_id": "ajob_1",
        **sandbox,
    }


def test_a_settled_succeeded_turn_has_no_blocker() -> None:
    assert native_fork_blocker(_anchor(), _sandbox()) is None


@pytest.mark.parametrize(
    ("job", "sandbox", "reason"),
    [
        ({}, None, "workspace"),
        ({"state": "running"}, {}, "running"),
        ({"state": "queued"}, {}, "running"),
        ({}, {"active_attempt_id": 7}, "running"),
        ({}, {"fork_operation_id": "afork_1"}, "forking"),
        ({}, {"native_state": "fork_preparing"}, "forking"),
        ({"state": "failed"}, {}, "not_succeeded"),
        ({"state": "cancelled"}, {}, "not_succeeded"),
        ({"runtime": "grok"}, {}, "runtime"),
        ({"model_connection_id": "sub_claude-code"}, {}, "subscription"),
        ({}, {"native_fork_capable": False}, "host"),
        ({}, {"native_state": "lost"}, "session"),
        ({}, {"state": "lost"}, "session"),
        ({}, {"native_state": "new"}, "session"),
        ({}, {"last_settled_job_id": None}, "session"),
        ({"native_turn_no": None}, {}, "session"),
        ({"native_turn_no": True}, {}, "session"),
        ({"native_turn_no": 0}, {}, "session"),
    ],
)
def test_each_failed_check_names_its_reason(
    job: dict[str, Any], sandbox: dict[str, Any] | None, reason: str
) -> None:
    assert native_fork_blocker(_anchor(**job), {} if sandbox is None else _sandbox(**sandbox)) == (
        reason
    )


def test_a_run_still_going_is_named_before_what_it_runs_on() -> None:
    """A running Grok Build turn says to wait, not that Grok Build cannot fork."""
    blocker = native_fork_blocker(
        _anchor(state="running", runtime="grok"), _sandbox(active_attempt_id=3)
    )

    assert blocker == "running"
