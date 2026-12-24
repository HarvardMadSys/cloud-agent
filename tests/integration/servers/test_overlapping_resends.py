"""A send repeated under its ``Idempotency-Key`` while the first is still being checked.

A client that loses a response sends again, and the two requests may run at the same time. The
second looked for the key before the first had written anything, so its checks run against what
the first send has changed meanwhile. It is answered with the turn the first send made, and there
is one turn.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import (
    _OWNER,
    _REPO,
    Api,
    api as api,
)

from cloud_agent.application import follow_ups, job_admission

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _upload(api: Api) -> int:
    row = await api.store.attachments.create_attachment(
        user_id=_OWNER, path="notes.txt", content=b"hello", content_type="text/plain"
    )
    return int(row["id"])


@asynccontextmanager
async def _held_at_the_repository_check(
    module: Any, monkeypatch: pytest.MonkeyPatch, send: Callable[[], Awaitable[Any]]
) -> AsyncIterator[asyncio.Task[Any]]:
    """``send``, past its look for the key and waiting at the repository check until the exit."""
    real = module.require_entitled_repo
    arrived, released = asyncio.Event(), asyncio.Event()

    async def check(*args: Any, **kwargs: Any) -> Any:
        if not arrived.is_set():
            arrived.set()
            await released.wait()
        return await real(*args, **kwargs)

    monkeypatch.setattr(module, "require_entitled_repo", check)
    held = asyncio.ensure_future(send())
    try:
        await asyncio.wait_for(arrived.wait(), timeout=5)
        yield held
    finally:
        released.set()
        await asyncio.wait({held}, timeout=5)


async def _create_task(api: Api, prompt: str, *, upload: int) -> Any:
    return await api.client.post(
        "/v1/agent/jobs",
        headers={"Idempotency-Key": "task-key"},
        json={
            "repo": _REPO,
            "task_prompt": prompt,
            "model": "glm-5.1",
            "model_connection_id": api.connection["id"],
            "base_sha": "a" * 40,
            "attachment_ids": [upload],
        },
    )


async def test_a_task_sent_again_with_its_upload_is_answered_with_the_first_sends_job(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    upload = await _upload(api)

    def send() -> Awaitable[Any]:
        return _create_task(api, "read it", upload=upload)

    async with _held_at_the_repository_check(job_admission, monkeypatch, send) as resend:
        first = await send()
        assert first.status_code == 201, first.text

    again = await resend
    assert again.status_code == 201, again.text
    assert again.json()["id"] == first.json()["id"]
    assert await api.pool.fetchval("SELECT count(*) FROM agent_jobs") == 1


async def test_another_task_under_the_same_key_is_told_so_when_the_upload_is_gone(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """It asked for something else, so it is not answered with the first send's job."""
    upload = await _upload(api)

    def send_other() -> Awaitable[Any]:
        return _create_task(api, "something else", upload=upload)

    async with _held_at_the_repository_check(job_admission, monkeypatch, send_other) as other:
        assert (await _create_task(api, "read it", upload=upload)).status_code == 201

    refused = await other
    assert refused.status_code == 409, refused.text
    assert refused.json()["detail"]["error"]["type"] == "idempotency_conflict"
    assert await api.pool.fetchval("SELECT count(*) FROM agent_jobs") == 1


@pytest.mark.parametrize("keyed", [True, False], ids=["with-its-key", "without-a-key"])
async def test_a_message_sent_again_with_its_upload_is_answered_with_the_first_sends_turn(
    api: Api, monkeypatch: pytest.MonkeyPatch, keyed: bool
) -> None:
    job = await api.create(prompt="ship it")
    thread_id = job["thread_id"]
    await api.run(job)
    upload = await _upload(api)

    def send() -> Awaitable[Any]:
        key = "message-key" if keyed else None
        return api.send(thread_id, "read it", key=key, attachment_ids=[upload])

    async with _held_at_the_repository_check(follow_ups, monkeypatch, send) as resend:
        first = await send()
        assert first.status_code == 201, first.text
        assert first.json()["job"] is not None

    again = await resend
    if keyed:
        assert again.status_code == 201, again.text
        assert again.json()["job"]["id"] == first.json()["job"]["id"]
    else:
        # Without a key nothing says that the two are one: the upload is simply gone.
        assert again.status_code == 400, again.text
        assert again.json()["detail"]["error"]["type"] == "invalid_attachment_selection"
    assert [turn["task_prompt"] for turn in await api.turns(thread_id)] == ["ship it", "read it"]
    assert (await api.queue(thread_id))["messages"] == []


async def test_a_message_sent_again_as_its_repository_is_withdrawn_is_answered_with_its_turn(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whatever a check says of the resend by now, the first send was accepted."""
    job = await api.create(prompt="ship it")
    thread_id = job["thread_id"]
    await api.run(job)

    def send() -> Awaitable[Any]:
        return api.send(thread_id, "read it", key="message-key")

    async with _held_at_the_repository_check(follow_ups, monkeypatch, send) as resend:
        first = await send()
        assert first.status_code == 201, first.text
        monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "")

    again = await resend
    assert again.status_code == 201, again.text
    assert again.json()["job"]["id"] == first.json()["job"]["id"]
    refused = await api.send(thread_id, "read it", key="another-key")
    assert refused.status_code == 403, refused.text
    assert len(await api.turns(thread_id)) == 2


@pytest.mark.parametrize("waits", [True, False])
async def test_a_message_sent_again_on_other_choices_is_told_what_the_first_send_made(
    api: Api, waits: bool
):
    job = await api.create()
    if waits:
        await api.start(job)
    else:
        await api.run(job)
    upload = await _upload(api)
    thread_id = job["thread_id"]
    message = {"prompt": "continue", "attachment_ids": [upload], "key": "message-key"}
    first = (await api.send(thread_id, model="glm-5.1", **message)).json()
    kind = "pending" if waits else "job"

    again = await api.send(thread_id, model="glm-4.6", **message)

    assert again.status_code == 409
    error = again.json()["detail"]["error"]
    assert error["type"] == "idempotency_conflict"
    assert error["made"][kind]["id"] == first[kind]["id"]
    assert error["made"][kind]["model"] == "glm-5.1"
    assert (await api.send(thread_id, model="glm-5.1", **message)).json()[kind]["id"] == (
        first[kind]["id"]
    )


@pytest.mark.parametrize("change", ["text", "files", "conversation"])
async def test_a_key_used_for_another_message_does_not_name_that_one(api: Api, change: str):
    job = await api.create()
    await api.start(job)
    other = await api.create()
    await api.start(other)
    await api.send(job["thread_id"], "continue", key="message-key")

    again = await api.send(
        other["thread_id"] if change == "conversation" else job["thread_id"],
        "stop" if change == "text" else "continue",
        key="message-key",
        **({"attachment_ids": [await _upload(api)]} if change == "files" else {}),
    )

    assert again.status_code == 409
    assert "made" not in again.json()["detail"]["error"]
