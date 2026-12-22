"""Observability writes never fail the turn, except by a lost lease.

Each ``report_*`` method sends through one best-effort post: a refusal or an
unreachable control plane is swallowed, and only a lost lease (409) escapes,
since every later write of the attempt would be refused too.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent_host.control_plane_client import ControlPlane, LeaseLost

if TYPE_CHECKING:
    from collections.abc import Callable

_REPORTS: dict[str, Callable[[ControlPlane], None]] = {
    "continuity": lambda c: c.report_continuity("resume", context_status="LIVE"),
    "context_status": lambda c: c.report_context_status("NEW"),
    "question_change": lambda c: c.report_question_change("ajob_1"),
    "environment_snapshot": lambda c: c.report_environment_snapshot(
        snapshot_id="snap_1", outcome="restored", base_sha="abc"
    ),
    "resources": lambda c: c.report_resources({"attempt": 1}),
    "turn_resources": lambda c: c.report_turn_resources({"state": "final", "report_seq": 1}),
}


def _control(answer: Callable[[httpx.Request], httpx.Response]) -> ControlPlane:
    control = ControlPlane("https://control.test", "test-token")
    control.close()
    control.job_id = "ajob_1"
    control._client = httpx.Client(timeout=30, transport=httpx.MockTransport(answer))
    return control


def _status(code: int) -> Callable[[httpx.Request], httpx.Response]:
    return lambda _request: httpx.Response(code, json={"detail": "no"})


def _unreachable(request: httpx.Request) -> Any:
    raise httpx.ConnectError("refused", request=request)


@pytest.mark.parametrize("report", list(_REPORTS))
@pytest.mark.parametrize(
    "answer", [_status(500), _status(422), _unreachable], ids=["500", "422", "unreachable"]
)
def test_a_failed_report_is_swallowed(
    report: str, answer: Callable[[httpx.Request], httpx.Response]
) -> None:
    control = _control(answer)
    try:
        _REPORTS[report](control)
    finally:
        control.close()


@pytest.mark.parametrize("report", list(_REPORTS))
def test_a_lost_lease_still_escapes_a_report(report: str) -> None:
    control = _control(_status(409))
    try:
        with pytest.raises(LeaseLost):
            _REPORTS[report](control)
    finally:
        control.close()


def test_a_refused_resource_report_is_still_logged(caplog: pytest.LogCaptureFixture) -> None:
    def refuse(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            422, json={"detail": [{"loc": ["body", "extra"], "type": "extra_forbidden"}]}
        )

    control = _control(refuse)
    try:
        with caplog.at_level("WARNING"):
            control.report_resources({"extra": 1})
    finally:
        control.close()

    assert "agent_control_failure operation=report_resources" in caplog.text
    assert "first_error=body.extra:extra_forbidden" in caplog.text
