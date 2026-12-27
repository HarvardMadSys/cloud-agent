"""A turn whose model request the vendor refused leaves a chat that takes the next message.

From the agent's own error answer, through the runner's decision, to the control plane's store.
"""

from __future__ import annotations

import pytest
from tests.integration.storage.test_unadmitted_turn_sandbox import (
    IDLE_TIMEOUT_S,
    _abandon,
    _fence,
    _finish,
    _second_turn,
)
from tests.support.follow_ups import append_follow_up
from tests.unit.test_acp_session import VENDOR_ERRORS, _AcpProcess, _answer, _opened, _session
from tests.unit.test_agent_runner import _run_shared_boundary_case

from cloud_agent_host.drivers import TurnInput

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


@pytest.mark.parametrize(("agent", "error"), VENDOR_ERRORS.values(), ids=VENDOR_ERRORS)
async def test_the_chat_takes_the_next_message_after_a_refused_model_request(
    job_pool, job_store, monkeypatch, tmp_path, agent, error
) -> None:
    session, _ = _session(
        _AcpProcess(*_opened(), _answer("prompt-3", error=error)), tmp_path, agent=agent
    )
    failed = session.start_turn(TurnInput(prompt="hi", model="grok-4.6")).wait()
    frame = {
        "kind": "result",
        "status": failed.status,
        "native_turn_settled": failed.native_turn_settled,
    }
    with monkeypatch.context() as patch:
        _, control, _, _ = _run_shared_boundary_case(patch, failed.exit_code, frame, "grok")

    job, claim, sandbox = await _second_turn(job_pool, job_store)
    turn = {"residency_generation": sandbox["residency_generation"], "job_id": job["id"]}
    assert await job_store.sandbox.admit_thread_sandbox_turn(**_fence(job, claim, sandbox), **turn)
    if control.abandon_chat_sandbox.called:
        lost = control.abandon_chat_sandbox.call_args.kwargs["lost"]
        await _abandon(job_store, job, claim, sandbox, lost=lost)
    else:
        assert await job_store.sandbox.settle_thread_sandbox(
            **_fence(job, claim, sandbox),
            **turn,
            context_status="live",
            native_session_id="native-1",
            idle_timeout_seconds=IDLE_TIMEOUT_S,
            base_sha=job["base_sha"],
        )
    await _finish(job_store, job, claim, "failed")

    assert await job_store.sandbox.thread_workspace_ready(thread_id=job["thread_id"])
    assert await append_follow_up(
        job_pool, parent_job_id=job["id"], user_id=job["user_id"], prompt="try again"
    )
