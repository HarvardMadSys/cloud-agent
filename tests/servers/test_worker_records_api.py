"""What a host uploads of its turn: the records of its log, and what the host itself says."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from cloud_agent.tokens import mint_worker_token

# Imported pytest fixtures are intentionally named by test parameters.
# ruff: noqa: F811
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _claim_body,
    _create_job,
    client,
    store,
)

from cloud_agent_shared.trajectory.records import Open
from cloud_agent_shared.trajectory.uploads import MAX_UPLOAD_RECORDS

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from httpx import AsyncClient, Response
    from tests.support.fake_storage import FakeStorage

    Send = Callable[..., Awaitable[Response]]

pytestmark = pytest.mark.asyncio

_SAID = {"record": "open", "no": 1, "kind": "text", "state": "done", "output": "Hello."}


@pytest.fixture
async def job_id(client: AsyncClient) -> str:
    return await _create_job(client)


@pytest.fixture
async def send(client: AsyncClient, job_id: str) -> Send:
    """Upload as the host that claimed the job."""
    claim = await client.post("/v1/agent/worker/claim", json=_claim_body())
    token = claim.json()["worker_token"]

    async def upload(number: Any, *records: Any, token: str = token, **turn: Any) -> Response:
        return await client.post(
            f"/v1/agent/worker/jobs/{job_id}/records",
            json={"number": number, "records": records, "turn": turn},
            headers={"Authorization": f"Bearer {token}"},
        )

    return upload


async def test_an_upload_is_stored_with_what_the_host_says_of_its_turn(
    send: Send, store: FakeStorage
) -> None:
    answer = await send(1, _SAID, "no record", prompt_delivered=True, waiting_for_sign_in=False)

    assert (answer.status_code, answer.json()) == (201, {"cancel_requested": False})
    (upload,) = store.uploads
    assert upload.number == 1
    assert upload.records == (Open(no=1, kind="text", state="done", output="Hello."),)
    # What is no record costs the others nothing.
    assert upload.unread == ("no record",)
    assert (upload.prompt_delivered, upload.waiting_for_sign_in) == (True, False)


async def test_an_upload_answers_whether_the_owner_asked_to_stop(
    send: Send, client: AsyncClient, store: FakeStorage, job_id: str
) -> None:
    """One sent again too: its first answer may be what was lost."""
    before = await send(1, _SAID)
    assert (await client.post(f"/v1/agent/jobs/{job_id}/cancel")).status_code == 200
    again, after = await send(1, _SAID), await send(2)

    assert [answer.json()["cancel_requested"] for answer in (before, again, after)] == [
        False,
        True,
        True,
    ]
    assert [upload.number for upload in store.uploads] == [1, 2]


async def test_the_receipt_of_an_environment_is_recorded_after_the_log(
    send: Send, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    receipts: list[tuple[dict[str, Any], int]] = []

    async def record(_job: str, _attempt: int, _generation: int, receipt: dict[str, Any]) -> bool:
        receipts.append((receipt, len(store.uploads)))
        return True

    monkeypatch.setattr(store, "record_worker_environment_preparation", record, raising=False)

    assert (await send(1, _SAID, environment={"binding_id": "first"})).status_code == 201
    assert receipts == [({"binding_id": "first"}, 1)]


@pytest.mark.parametrize(
    ("runtime", "models", "kept"),
    [
        ("codex", ["gpt-6.2-sol", "no model", 7, "gpt-6.2-sol"], [("codex", ("gpt-6.2-sol",))]),
        ("codex", ["no model"], []),
        # It signs in to no vendor.
        ("opencode", ["gpt-6.2-sol"], []),
    ],
)
async def test_the_models_that_a_subscription_offers_are_kept(
    send: Send, store: FakeStorage, job_id: str, runtime: str, models: list[Any], kept: list[Any]
) -> None:
    await send(1, listed_models={"runtime": runtime, "models": models})
    assert store.recorded_listed_models == [(job_id, *each) for each in kept]


@pytest.mark.parametrize(
    ("told", "title"),
    [
        ('"Rattle language examples."', "Rattle language examples"),
        ("word " * 40, ("word " * 15).strip() + "…"),
        ("\u200b ... \n", None),
    ],
)
async def test_a_conversation_is_named_as_its_agent_names_its_session(
    send: Send, store: FakeStorage, job_id: str, told: str, title: str | None
) -> None:
    await send(1, session_title=told)
    assert store.adopted_agent_titles == ([(job_id, title)] if title else [])


async def test_a_host_that_lost_its_turn_changes_nothing(send: Send, store: FakeStorage) -> None:
    store.live_fence = (101, 2)
    answer = await send(1, _SAID, session_title="Rattle")

    assert answer.status_code == 409
    assert answer.json()["detail"]["error"]["type"] == "lease_lost"
    assert store.uploads == store.adopted_agent_titles == []


async def test_only_the_runner_of_the_turn_may_write_its_log(
    send: Send, store: FakeStorage
) -> None:
    another = mint_worker_token(job_id="ajob_other", attempt_id=1, lease_generation=1)
    assert (await send(1, _SAID, token="not-a-token")).status_code == 401
    assert (await send(1, _SAID, token=another)).status_code == 409
    assert store.uploads == []


@pytest.mark.parametrize(
    ("number", "records"),
    [(0, ()), (2**31, ()), ("one", ()), (1, (_SAID,) * (MAX_UPLOAD_RECORDS + 1))],
    ids=["zero", "past-its-column", "no-number", "too-many-records"],
)
async def test_an_upload_out_of_bounds_is_refused_whole(
    send: Send, store: FakeStorage, number: Any, records: tuple[Any, ...]
) -> None:
    assert (await send(number, *records)).status_code == 422
    assert store.uploads == []
