"""A turn whose agent is done ends, whether or not its sandbox manager answers."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from tests.support.host_calls import HostOf
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _claim_body,
    _create_job,
    client,
    store,
)

from cloud_agent.api import worker
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_shared.contract.manager_terminals import RESUME_TERMINALS, SUSPEND_TERMINALS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from httpx import AsyncClient, Response
    from tests.support.fake_storage import FakeStorage

pytestmark = pytest.mark.asyncio

_RESUMED = {"ok": True, "resumed": 0}
_SILENT = SandboxManagerError(503, "The live workspace is unavailable.", answered=False)
_BUSY = SandboxManagerError(503, "terminal resume could not be confirmed; retry resume")


@pytest.fixture()
async def running(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
) -> tuple[str, dict[str, str]]:
    """A running turn with a sandbox: its job id and its worker's authorization."""
    job_id = await _create_job(client)
    claim = (await client.post("/v1/agent/worker/claim", json=_claim_body())).json()
    _attach_shared_workspace(store, job_id)
    return job_id, {"Authorization": f"Bearer {claim['worker_token']}"}


def _manager(
    monkeypatch: pytest.MonkeyPatch, resume: Any, resumed: Mapping[str, Any] = _RESUMED
) -> AsyncMock:
    """A host whose terminals resume as ``resume`` says. Returned is what suspends them."""
    suspend = AsyncMock(return_value={"ok": True, "suspended": 0})
    manager = HostOf(
        {
            RESUME_TERMINALS: AsyncMock(side_effect=resume, return_value=resumed),
            SUSPEND_TERMINALS: suspend,
        }
    )
    monkeypatch.setattr(worker, "sandbox_manager_for_attempt", AsyncMock(return_value=manager))
    monkeypatch.setattr(worker, "hydrate_shared_sandbox_manager", AsyncMock(return_value=manager))
    return suspend


async def _finish(
    client: AsyncClient,  # noqa: F811
    turn: tuple[str, dict[str, str]],
    state: str = "succeeded",
) -> Response:
    job_id, auth = turn
    return await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": state}, headers=auth
    )


@pytest.mark.parametrize("failure", [_SILENT, _BUSY], ids=["unanswered", "answered"])
async def test_the_outcome_is_recorded_and_the_terminals_are_left(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    failure: SandboxManagerError,
) -> None:
    suspend = _manager(monkeypatch, failure)

    response = await _finish(client, running)

    assert response.status_code == 200, response.text
    job = store.jobs[running[0]]
    assert (job["state"], job["terminal_resume_pending"]) == ("succeeded", True)
    suspend.assert_not_awaited()


async def test_a_resume_with_a_wrong_field_in_its_answer_is_one_that_was_done(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job_id, auth = running
    wrong = {"ok": "wrong"}
    suspend = _manager(monkeypatch, None, resumed=wrong)
    suspend.return_value = wrong
    for step in ("suspend", "resume"):
        path = f"/v1/agent/worker/jobs/{job_id}/terminals/{step}"
        answer = await client.post(path, json={"phase": "workspace_preparing"}, headers=auth)
        assert answer.status_code == 200, answer.text

    assert (await _finish(client, running)).status_code == 200
    job = store.jobs[job_id]
    assert (job["state"], job["terminal_resume_pending"]) == ("succeeded", False)
    suspend.assert_awaited_once()


async def test_the_outcome_is_recorded_when_the_sandbox_cannot_be_registered(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _manager(monkeypatch, None)
    monkeypatch.setattr(worker, "hydrate_shared_sandbox_manager", AsyncMock(side_effect=_SILENT))

    assert (await _finish(client, running)).status_code == 200
    job = store.jobs[running[0]]
    assert (job["state"], job["terminal_resume_pending"]) == ("succeeded", True)


async def test_the_outcome_is_recorded_when_the_host_names_no_manager(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(worker, "sandbox_manager_for_attempt", AsyncMock(return_value=None))

    assert (await _finish(client, running)).status_code == 200
    job = store.jobs[running[0]]
    assert (job["state"], job["terminal_resume_pending"]) == ("succeeded", True)


async def test_a_manager_that_hangs_is_given_up_before_the_runner_asks_again(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def hangs(*_args: Any, **_kwargs: Any) -> None:
        await asyncio.sleep(60)

    _manager(monkeypatch, hangs)
    monkeypatch.setattr(worker, "_FINISH_RESUME_TIMEOUT_S", 0.05)

    async with asyncio.timeout(10):
        assert (await _finish(client, running)).status_code == 200
    job = store.jobs[running[0]]
    assert (job["state"], job["terminal_resume_pending"]) == ("succeeded", True)


@pytest.mark.parametrize(("ended", "suspended"), [(False, 1), (True, 0)])
async def test_terminals_are_suspended_again_only_for_a_turn_that_goes_on(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    ended: bool,
    suspended: int,
) -> None:
    """Nothing would resume the terminals of a turn that ended while this finish waited."""
    suspend = _manager(monkeypatch, _SILENT)

    async def refused(**_kwargs: Any) -> bool:
        if ended:
            store.jobs[running[0]]["state"] = "failed"
        return False

    monkeypatch.setattr(store, "transition", refused)

    assert (await _finish(client, running)).status_code == 409
    assert suspend.await_count == suspended


async def test_a_failed_database_is_reported_and_the_terminals_are_suspended_again(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    suspend = _manager(monkeypatch, None)
    # Nothing of this answer is used, so a wrong field in it is no failure to suspend them.
    suspend.return_value = {"ok": "wrong"}
    read = store.get_job

    async def first(**_kwargs: Any) -> bool:
        monkeypatch.setattr(store, "get_job", AsyncMock(side_effect=OSError("the second failure")))
        raise RuntimeError("the first failure")

    monkeypatch.setattr(store, "transition", first)

    with pytest.raises(RuntimeError, match="the first failure"):
        await _finish(client, running)
    suspend.assert_awaited_once()
    assert "agent_terminal_resume_compensation_failed" not in caplog.messages
    monkeypatch.setattr(store, "get_job", read)
    assert store.jobs[running[0]]["state"] == "running"


@pytest.mark.parametrize("failure", [_SILENT, _BUSY], ids=["unanswered", "not_ready"])
async def test_a_turn_that_never_reached_its_agent_is_not_failed_for_its_manager(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    failure: SandboxManagerError,
) -> None:
    """Its lease ends then, which returns it to the queue. A failure would be final."""
    _manager(monkeypatch, failure)

    assert (await _finish(client, running, "failed")).status_code == 503
    assert store.jobs[running[0]]["state"] == "running"


@pytest.mark.parametrize("told", ["admitted_job_id", "last_settled_job_id"])
async def test_a_turn_that_reached_its_agent_fails_without_its_manager(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    told: str,
) -> None:
    _manager(monkeypatch, _SILENT)
    store.jobs[running[0]]["thread_sandbox"][told] = running[0]

    assert (await _finish(client, running, "failed")).status_code == 200
    assert store.jobs[running[0]]["state"] == "failed"


async def test_a_sandbox_that_another_attempt_holds_does_not_fail_the_turn(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The end of this attempt's lease leaves that one alone, and returns the turn to the queue."""
    _manager(monkeypatch, _SILENT)
    job = store.jobs[running[0]]
    job["thread_sandbox"]["active_attempt_id"] = job["current_attempt_id"] + 1

    assert (await _finish(client, running, "failed")).status_code == 503
    assert store.jobs[running[0]]["state"] == "running"


async def test_a_turn_that_still_holds_its_sandbox_fails_and_keeps_the_context(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """As one refused right after its reservation. Its lease would end with the context lost."""
    _manager(monkeypatch, _SILENT)
    job = store.jobs[running[0]]
    job["thread_sandbox"]["active_attempt_id"] = job["current_attempt_id"]

    assert (await _finish(client, running, "failed")).status_code == 200
    assert store.jobs[running[0]]["state"] == "failed"


async def test_a_turn_fails_for_its_own_reason_when_the_manager_answers(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _manager(monkeypatch, SandboxManagerError(404, "no such workspace"))

    assert (await _finish(client, running, "failed")).status_code == 200
    assert store.jobs[running[0]]["state"] == "failed"


async def test_a_stopped_turn_ends_without_its_manager(
    client: AsyncClient,  # noqa: F811
    store: FakeStorage,  # noqa: F811
    running: tuple[str, dict[str, str]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _manager(monkeypatch, _SILENT)
    store.jobs[running[0]]["cancel_requested"] = True

    assert (await _finish(client, running, "failed")).status_code == 200
    assert store.jobs[running[0]]["state"] != "running"
