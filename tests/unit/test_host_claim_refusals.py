"""A claim the control plane refuses: back off, and say why.

A refused claim is not an empty queue. A control plane that cannot hand out
work (its sandbox manager credential unset, its database down) answers every
claim 503 until an operator fixes it, and the work it holds waits. The host
used to print only the HTTP status and ask again after one tick: a staging host
asked more than 6,700 times in under ten hours, and its log never named the
reason the control plane gave. It now waits twice as long after each refusal,
up to a minute or as long as ``Retry-After`` asks, prints the control plane's
reason once each time it changes, and says when claims are accepted again.
"""

# ruff: noqa: F811 -- imported pytest fixtures remain parameters
from __future__ import annotations

import time
from typing import Any

import httpx
from tests.unit.test_runner_host_service import (
    FakeHandle,
    service,  # noqa: F401 - the pytest fixture
)

from cloud_agent_host.service import host_control, host_service, runner_stop
from cloud_agent_host.service.host_control import ClaimRefusals, claim_refusal_reason
from cloud_agent_host.service.host_runtime import LAUNCH_STARTED, LaunchResult

_CLAIM_URL = "http://control/v1/agent/worker/claim"


def _refusal(
    status: int = 503,
    *,
    body: Any = None,
    content: bytes | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    request = httpx.Request("POST", _CLAIM_URL)
    if content is not None:
        return httpx.Response(status, content=content, headers=headers, request=request)
    return httpx.Response(status, json=body, headers=headers, request=request)


_UNCONFIGURED = {
    "detail": {
        "error": {
            "type": "workspace_unavailable",
            "message": "The retained sandbox manager credential is not configured.",
        }
    }
}


def test_the_reason_is_the_control_planes_own():
    assert claim_refusal_reason(_refusal(body=_UNCONFIGURED)) == (
        "503 Service Unavailable (workspace_unavailable) "
        "The retained sandbox manager credential is not configured."
    )
    assert (
        claim_refusal_reason(_refusal(500, body={"detail": "Internal Server Error"}))
        == "500 Internal Server Error Internal Server Error"
    )
    # A proxy's HTML page, or an empty body: the status is all there is.
    assert claim_refusal_reason(_refusal(502, content=b"<html>bad gateway</html>")) == (
        "502 Bad Gateway"
    )
    assert claim_refusal_reason(_refusal(503, body=None)) == "503 Service Unavailable"


def test_each_refusal_doubles_the_wait_up_to_the_cap():
    refusals = ClaimRefusals(5.0)
    waits = [refusals.refused(_refusal(body=_UNCONFIGURED))[0] for _ in range(6)]
    assert waits == [5.0, 10.0, 20.0, 40.0, 60.0, 60.0]


def test_retry_after_is_honoured_within_the_tick_and_the_cap():
    refusals = ClaimRefusals(5.0)
    assert refusals.refused(_refusal(headers={"Retry-After": "30"}))[0] == 30.0
    assert refusals.refused(_refusal(headers={"Retry-After": "600"}))[0] == 60.0
    assert refusals.refused(_refusal(headers={"Retry-After": "0"}))[0] == 5.0
    # Not a number of seconds: the doubling applies (the fourth refusal).
    assert refusals.refused(_refusal(headers={"Retry-After": "nan"}))[0] == 40.0
    assert refusals.refused(_refusal(headers={"Retry-After": "soon"}))[0] == 60.0


def test_the_reason_is_reported_once_each_time_it_changes():
    refusals = ClaimRefusals(5.0)
    unconfigured = _refusal(body=_UNCONFIGURED)
    reports = [refusals.refused(unconfigured)[1] for _ in range(3)]
    assert reports[0] is not None and "sandbox manager credential" in reports[0]
    assert reports[1:] == [None, None]
    other = refusals.refused(_refusal(500, body={"detail": "boom"}))[1]
    assert other == "500 Internal Server Error boom"


def test_an_answer_resets_the_wait_and_says_claims_recovered():
    refusals = ClaimRefusals(5.0)
    assert refusals.answered() is None, "nothing to say when nothing was refused"
    for _ in range(3):
        refusals.refused(_refusal(body=_UNCONFIGURED))
    assert refusals.answered() == "claims accepted again after 3 refused"
    assert refusals.answered() is None
    delay, report = refusals.refused(_refusal(body=_UNCONFIGURED))
    assert delay == 5.0
    assert report is not None, "the same reason is new again after a recovery"


def test_a_cap_below_the_tick_never_waits_less_than_the_tick():
    assert ClaimRefusals(90.0, cap_s=60.0).refused(_refusal())[0] == 90.0
    assert host_control.CLAIM_REFUSAL_BACKOFF_CAP_S == 60.0


def test_the_claim_loop_backs_off_and_names_the_reason(service, monkeypatch, capsys):
    """Three refusals, then an empty queue: longer waits, one report, one recovery line."""
    _identity, backend, _released = service
    answers: list[Any] = [_refusal(body=_UNCONFIGURED)] * 3 + [None]
    sleeps: list[float] = []

    def claim(**_kwargs: Any) -> dict | None:
        answer = answers.pop(0)
        if isinstance(answer, httpx.Response):
            raise httpx.HTTPStatusError("refused", request=answer.request, response=answer)
        runner_stop.STOPPING.set()
        return answer

    monkeypatch.setattr(host_service, "claim_payload", claim)
    monkeypatch.setattr(time, "sleep", sleeps.append)

    served = host_service.run_forever(
        base_url="http://control",
        worker_id="runner-a",
        backend=backend,
        host="host-a",
        spawn_turn=lambda _p: LaunchResult(LAUNCH_STARTED, FakeHandle()),
        tick_s=5.0,
    )

    assert served == 0
    assert answers == []
    assert sleeps[:3] == [5.0, 10.0, 20.0], "each refusal waits twice as long"
    err = capsys.readouterr().err
    assert err.count("claim refused: 503 Service Unavailable (workspace_unavailable)") == 1
    assert "The retained sandbox manager credential is not configured." in err
    assert "claims accepted again after 3 refused" in err
    assert "claim failed unexpectedly" not in err
