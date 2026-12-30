"""Observability writes never fail the turn, except by a lost lease."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest
from tests.support.record_plane import client_of

from cloud_agent_host.claimed_job import LeaseLost

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.control_plane_client import ControlPlane

_REPORTS: dict[str, Callable[[ControlPlane], None]] = {
    "continuity": lambda c: c.report_continuity("hot", "live"),
    "question_change": lambda c: c.report_question_change(),
    "environment_snapshot": lambda c: c.report_environment_snapshot(
        snapshot_id="snap_1", outcome="restored", base_sha="abc"
    ),
}


def _status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(code, json={"detail": "no"})


def _unreachable(request: httpx.Request) -> Any:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize("report", list(_REPORTS))
@pytest.mark.parametrize(
    "answer", [_status(500), _status(422), _unreachable], ids=["500", "422", "unreachable"]
)
def test_a_failed_report_is_only_logged(
    report: str,
    answer: Callable[[httpx.Request], httpx.Response],
    caplog: pytest.LogCaptureFixture,
) -> None:
    control = client_of(answer)
    try:
        _REPORTS[report](control)
    finally:
        control.close()

    (record,) = caplog.records
    assert "agent_control_failure" in record.getMessage()


@pytest.mark.parametrize("report", list(_REPORTS))
def test_a_lost_lease_still_escapes_a_report(report: str) -> None:
    control = client_of(_status(409))
    try:
        with pytest.raises(LeaseLost):
            _REPORTS[report](control)
    finally:
        control.close()
