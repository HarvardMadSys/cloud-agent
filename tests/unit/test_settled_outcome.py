"""A settlement says how the turn ends, in the words of the finish that follows it."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent.schemas.workers import (
    WORKER_FINISH_DETAIL_MAX_CHARS,
    WorkerFinishRequest,
    WorkerSandboxSettleRequest,
    WorkerSettledOutcome,
)
from cloud_agent_host.control_plane_client import ControlPlane, LeaseLost

_SETTLEMENT = {
    "sandbox_generation": 1,
    "activation_generation": 1,
    "residency_generation": 1,
    "context_status": "live",
}


def _read(**fields: Any) -> WorkerSandboxSettleRequest:
    return WorkerSandboxSettleRequest.model_validate({**_SETTLEMENT, **fields})


# ── the runner ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("status", "code", "ends"),
    [
        ("completed", 0, ("succeeded", "agent completed (shared workspace)")),
        ("failed", 1, ("failed", "agent failed at native turn boundary: API error")),
        ("cancelled", 130, ("cancelled", "cancelled by owner")),
    ],
)
def test_a_settlement_says_what_the_finish_will(monkeypatch, status, code, ends):
    frame = {"kind": "result", "status": status, "native_turn_settled": True}
    _, control, _, finish = _run_shared_boundary_case(monkeypatch, code, frame, "claude-code")

    settled = control.settle_chat_sandbox.call_args.kwargs
    assert (settled["final_state"], settled["final_detail"]) == ends
    assert finish.call_args.args[:2] == ends


@pytest.mark.parametrize("lost", ["the finish", "the upload before it"])
def test_a_host_that_loses_its_lease_after_the_settlement_takes_nothing_back(monkeypatch, lost):
    """The control plane then ends the turn as the settlement said, with the chat's context."""

    def configure(control, _supervisor, finish):
        def refuse(event, *_args, **_kwargs):
            if event.payload.get("phase") == "shared_workspace_settled":
                raise LeaseLost("409 lease_lost")

        if lost == "the finish":
            finish.side_effect = LeaseLost("409 lease_lost")
        else:
            control.append_event.side_effect = refuse

    frame = {"kind": "result", "status": "completed", "native_turn_settled": True}
    _, control, supervisor, finish = _run_shared_boundary_case(
        monkeypatch, 0, frame, "claude-code", configure=configure
    )

    assert control.settle_chat_sandbox.call_args.kwargs["final_state"] == "succeeded"
    assert finish.call_count == (1 if lost == "the finish" else 0)
    control.abandon_chat_sandbox.assert_not_called()
    supervisor.abandon_shared.assert_not_called()


def test_the_outcome_is_sent_masked_and_in_text_the_database_can_store():
    sent: list[dict[str, Any]] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={})

    control = ControlPlane("http://control.test", "token", secrets={"KEY": "s3cr3t-value-1234"})
    control._client.close()
    control._client = httpx.Client(transport=httpx.MockTransport(answer))
    control.job_id = "ajob_1"
    try:
        control.settle_chat_sandbox(
            sandbox_generation=1,
            activation_generation=1,
            residency_generation=1,
            context_status="live",
            native_session_id="native",
            idle_timeout_seconds=60.0,
            base_sha=None,
            final_state="failed",
            final_detail="refused s3cr3t-value-1234\x00",
        )
    finally:
        control._client.close()

    (body,) = sent
    assert body["outcome"]["state"] == "failed"
    assert "s3cr3t" not in body["outcome"]["detail"]
    assert "\x00" not in body["outcome"]["detail"]
    # What the runner sends is what the control plane reads.
    read = WorkerSandboxSettleRequest.model_validate(body)
    assert read.outcome == WorkerSettledOutcome(**body["outcome"])


# ── the control plane ──────────────────────────────────────────────────────


@pytest.mark.parametrize("detail", [None, "ended", "a\x00b", "x" * 100_000])
def test_the_text_of_an_outcome_is_read_as_that_of_a_finish(detail):
    settled = _read(outcome={"state": "failed", "detail": detail}).outcome
    assert settled is not None
    assert settled.detail == WorkerFinishRequest(state="failed", detail=detail).detail
    assert len(settled.detail or "") <= WORKER_FINISH_DETAIL_MAX_CHARS


@pytest.mark.parametrize(
    "outcome",
    [
        None,
        "succeeded",
        [],
        {},
        {"state": "paused"},
        {"state": None},
        {"state": "failed", "detail": 7},
    ],
)
def test_an_outcome_that_cannot_be_read_does_not_refuse_the_settlement(outcome):
    assert _read(outcome=outcome).outcome is None


def test_a_settlement_without_an_outcome_is_read():
    assert _read().outcome is None


def test_a_settlement_may_say_more_than_this_release_reads():
    """So a runner may send a new field to a control plane of the release before."""
    settled = _read(later="field", outcome={"state": "succeeded", "events": 40})
    assert settled.outcome == WorkerSettledOutcome(state="succeeded")
    assert "later" not in settled.model_dump()
