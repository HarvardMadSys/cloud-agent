"""What the owner is answered when the store turns a conversation write down.

The store decides under its locks, after the route's own checks passed, so most
cases change the conversation between the two. Each pins the whole answer and
that a refused write left the queue and the turns as they were.

The database is required (``-m dbtest``); a missing one fails, never skips.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.integration.servers.test_pending_message_queue import (
    _OWNER,
    _REPO,
    Api,
    api as api,
)

from cloud_agent.api import turns as turns_api
from cloud_agent.domain.pending_messages import PreparedHead, SettleOutcome
from cloud_agent.storage.repositories import pending_messages

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_ARCHIVED = (
    409,
    "session_archived",
    "Unarchive this session before continuing the conversation.",
)
_KEY_REUSED = (
    409,
    "idempotency_conflict",
    "This Idempotency-Key was already used for a different submission.",
)
_MESSAGE_GONE = (
    404,
    "pending_message_not_found",
    "This message is no longer waiting: it was sent or removed.",
)
_CONTEXT_LOST = (
    "This chat's retained sandbox has an indeterminate or lost context and cannot "
    "safely accept another message."
)
_ARCHIVE_SQL = "UPDATE agent_threads SET archived_at = NOW() WHERE id = $1"
_DELETE_SQL = "UPDATE agent_threads SET deleted_at = NOW() WHERE id = $1"
_LOSE_CONTEXT_SQL = (
    "UPDATE agent_thread_sandbox_memberships SET context_status = 'lost' WHERE thread_id = $1"
)


def _assert_refused(
    response: Any, expected: tuple[int, str, str], *, cache_control: str | None = None, **extra: Any
) -> None:
    status, error_type, message = expected
    assert response.status_code == status, response.text
    assert response.json() == {
        "detail": {"error": {"type": error_type, "message": message, **extra}}
    }
    assert response.headers.get("cache-control") == cache_control
    assert set(response.headers) - {"cache-control"} == {"content-length", "content-type"}


def _change_before(
    api: Api, monkeypatch: pytest.MonkeyPatch, method: str, sql: str, thread_id: str
) -> None:
    """Run ``sql`` after the route's checks and before the store's own."""
    repository = api.store.pending_messages
    original: Callable[..., Awaitable[Any]] = getattr(repository, method)

    async def changed(**kwargs: Any) -> Any:
        await api.pool.execute(sql, thread_id)
        return await original(**kwargs)

    monkeypatch.setattr(repository, method, changed)


async def _waiting(api: Api) -> tuple[dict[str, Any], str, dict[str, Any]]:
    """A chat whose first turn is running, with one message behind it."""
    job = await api.create()
    thread_id = job["thread_id"]
    await api.start(job)
    sent = await api.send(thread_id, "next", key="waiting-key")
    assert sent.status_code == 201, sent.text
    return job, thread_id, sent.json()["pending"]


async def _state(api: Api, thread_id: str) -> tuple[Any, Any]:
    return await api.queue(thread_id), await api.turns(thread_id)


async def _polled(api: Api, thread_id: str) -> dict[str, Any]:
    response = await api.client.get(f"/v1/agent/threads/{thread_id}/messages")
    assert response.status_code == 200, response.text
    (message,) = response.json()["pending_messages"]
    return message


async def _send_now(api: Api, thread_id: str, message: dict[str, Any]) -> Any:
    return await api.client.post(
        f"/v1/agent/threads/{thread_id}/messages/{message['id']}/send-now",
        json={"revision": message["revision"]},
    )


async def _write(api: Api, action: str, thread_id: str, message: dict[str, Any]) -> Any:
    if action == "edit":
        return await api.edit(thread_id, message, prompt="changed")
    if action == "delete":
        return await api.delete(thread_id, message)
    return await _send_now(api, thread_id, message)


async def test_a_key_used_for_something_else_is_refused_wherever_it_was_used(api: Api) -> None:
    _job, thread_id, _message = await _waiting(api)
    other = await api.client.post(
        "/v1/agent/jobs",
        json={
            "repo": _REPO,
            "task_prompt": "other",
            "model": "glm-5.1",
            "model_connection_id": api.connection["id"],
            "base_sha": "a" * 40,
        },
        headers={"Idempotency-Key": "turn-key"},
    )
    assert other.status_code == 201, other.text
    before = await _state(api, thread_id)

    # The key of a waiting message, then of a turn.
    _assert_refused(await api.send(thread_id, "different", key="waiting-key"), _KEY_REUSED)
    _assert_refused(await api.send(thread_id, "different", key="turn-key"), _KEY_REUSED)
    again = await api.client.post(
        "/v1/agent/jobs",
        json={"repo": _REPO, "task_prompt": "different", "model": "glm-5.1"},
        headers={"Idempotency-Key": "turn-key"},
    )
    _assert_refused(again, _KEY_REUSED, cache_control="no-store")

    assert await _state(api, thread_id) == before


@pytest.mark.parametrize("key", ["waiting-key", "turn-key"])
async def test_a_key_taken_after_the_routes_lookup_is_refused_by_the_write(
    api: Api, monkeypatch, key: str
) -> None:
    job, thread_id, _message = await _waiting(api)
    await api.pool.execute(
        "UPDATE agent_jobs SET client_request_id = 'turn-key', "
        "client_request_fingerprint = $2 WHERE id = $1",
        job["id"],
        "f" * 64,
    )
    before = await _state(api, thread_id)

    async def unseen(**_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(api.store.conversation_commands, "replayed_submission", unseen)
    monkeypatch.setattr(api.store.pending_messages, "replayed_message", unseen)

    _assert_refused(await api.send(thread_id, "different", key=key), _KEY_REUSED)
    assert await _state(api, thread_id) == before


async def test_a_key_that_lost_its_race_to_another_chat_is_refused(api: Api, monkeypatch) -> None:
    """The insert's unique index finds what the lookup under this thread's lock could not."""
    await _waiting(api)
    other = await api.create("another chat")
    looked_up = _miss_the_first_lookup(monkeypatch)
    before = await _state(api, other["thread_id"])

    async def unseen(**_kwargs: Any) -> None:
        return None

    monkeypatch.setattr(api.store.pending_messages, "replayed_message", unseen)

    refused = await api.send(other["thread_id"], "different", key="waiting-key")

    _assert_refused(refused, _KEY_REUSED)
    assert looked_up == [None, "real"]
    assert await _state(api, other["thread_id"]) == before


def _miss_the_first_lookup(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Make the store's first replay lookup miss, as one before the winner's commit does."""
    original = pending_messages._replayed_on
    calls: list[str | None] = []

    async def lookup(*args: Any, **kwargs: Any) -> Any:
        calls.append("real" if calls else None)
        return await original(*args, **kwargs) if len(calls) > 1 else None

    monkeypatch.setattr(pending_messages, "_replayed_on", lookup)
    return calls


async def test_a_sent_message_whose_key_now_names_another_turn_is_still_accepted(
    api: Api, monkeypatch
) -> None:
    """Reading back what a send made is not a second submission, so it refuses nothing."""
    job = await api.create()
    thread_id = job["thread_id"]
    await api.run(job)
    advance = turns_api.advance

    async def settled_elsewhere(*args: Any, **kwargs: Any) -> SettleOutcome:
        outcome = await advance(*args, **kwargs)
        assert outcome.job is not None
        await api.pool.execute(
            "UPDATE agent_jobs SET client_request_fingerprint = $2 WHERE id = $1",
            outcome.job["id"],
            "f" * 64,
        )
        return SettleOutcome()

    monkeypatch.setattr(turns_api, "advance", settled_elsewhere)

    sent = await api.send(thread_id, "next", key="message-key")

    assert sent.status_code == 201, sent.text
    assert (sent.json()["job"], sent.json()["pending"]) == (None, None)


@pytest.mark.parametrize("action", ["send", "resume"])
@pytest.mark.parametrize("change", ["archived", "deleted"])
async def test_a_chat_archived_or_deleted_after_the_routes_check_refuses_the_write(
    api: Api, monkeypatch, action: str, change: str
) -> None:
    _job, thread_id, _message = await _waiting(api)
    before = await _state(api, thread_id)
    _change_before(
        api,
        monkeypatch,
        "submit_message" if action == "send" else "resume_queue",
        _ARCHIVE_SQL if change == "archived" else _DELETE_SQL,
        thread_id,
    )

    refused = await (api.send(thread_id, "late") if action == "send" else api.resume(thread_id))

    _assert_refused(
        refused,
        _ARCHIVED if change == "archived" else (404, "not_found", f"No such task: {thread_id}"),
    )
    assert await _state(api, thread_id) == before


async def test_an_idle_only_message_is_refused_when_the_context_is_lost_meanwhile(
    api: Api, monkeypatch
) -> None:
    job = await api.create()
    thread_id = job["thread_id"]
    await api.run(job)
    before = await _state(api, thread_id)
    _change_before(api, monkeypatch, "submit_message", _LOSE_CONTEXT_SQL, thread_id)

    refused = await api.send(thread_id, "late", require_idle=True, expected_latest_job_id=job["id"])

    _assert_refused(refused, (409, "sandbox_context_lost", _CONTEXT_LOST))
    assert await _state(api, thread_id) == before


async def test_a_settlement_that_finds_the_context_lost_holds_the_message_and_keeps_its_marker(
    api: Api,
) -> None:
    """The refused turn is undone alone: what the settlement wrote before it commits."""
    job, thread_id, message = await _waiting(api)
    await api.pool.execute(
        "UPDATE agent_jobs SET state = 'succeeded', native_turn_no = 1 WHERE id = $1", job["id"]
    )
    await api.pool.execute(_LOSE_CONTEXT_SQL, thread_id)

    outcome = await api.store.pending_messages.settle_queue(
        thread_id=thread_id,
        prepared=PreparedHead(
            message_id=message["id"], revision=message["revision"], parent_job_id=job["id"]
        ),
    )

    assert outcome == SettleOutcome()
    queue = await api.queue(thread_id)
    assert queue["queue_settled_job_id"] == job["id"]
    assert [(row["state"], row["last_error"]) for row in queue["messages"]] == [
        ("held", _CONTEXT_LOST)
    ]
    assert len(await api.turns(thread_id)) == 1


@pytest.mark.parametrize("action", ["edit", "delete", "send-now"])
async def test_a_write_to_a_message_that_is_not_there_is_a_404(
    api: Api, monkeypatch, action: str
) -> None:
    _job, thread_id, message = await _waiting(api)
    monkeypatch.setattr(turns_api, "mid_turn_input_supported", lambda _job: True)
    before = await _state(api, thread_id)

    _assert_refused(
        await _write(api, action, thread_id, {**message, "id": "apmsg_gone"}), _MESSAGE_GONE
    )
    method = {"edit": "edit_message", "delete": "delete_message", "send-now": "begin_send_now"}
    _change_before(api, monkeypatch, method[action], _DELETE_SQL, thread_id)
    _assert_refused(await _write(api, action, thread_id, message), _MESSAGE_GONE)

    assert await _state(api, thread_id) == before


@pytest.mark.parametrize("action", ["edit", "delete", "send-now"])
async def test_a_write_to_a_message_that_moved_on_carries_it_as_it_is_now(
    api: Api, monkeypatch, action: str
) -> None:
    _job, thread_id, message = await _waiting(api)
    monkeypatch.setattr(turns_api, "mid_turn_input_supported", lambda _job: True)
    current = await _polled(api, thread_id)

    _assert_refused(
        await _write(api, action, thread_id, {**message, "revision": message["revision"] + 1}),
        (
            409,
            "revision_conflict",
            "This message changed since you read it. The current version is attached.",
        ),
        current=current,
    )

    await api.pool.execute(
        "UPDATE agent_pending_messages SET state = 'sending', "
        "send_now_job_id = (SELECT id FROM agent_jobs WHERE thread_id = $2), "
        "send_now_requested_at = NOW() WHERE id = $1",
        message["id"],
        thread_id,
    )
    current = await _polled(api, thread_id)
    assert current["state"] == "sending"
    before = await _state(api, thread_id)

    _assert_refused(
        await _write(api, action, thread_id, message),
        (
            409,
            "not_editable",
            "This message is being handed to the running turn and cannot change now.",
        ),
        current=current,
    )
    assert await _state(api, thread_id) == before


async def test_send_now_refuses_a_held_message_and_an_archived_chat(api: Api, monkeypatch) -> None:
    _job, thread_id, message = await _waiting(api)
    monkeypatch.setattr(turns_api, "mid_turn_input_supported", lambda _job: True)
    held = (await api.edit(thread_id, message, state="held")).json()["pending"]
    current = await _polled(api, thread_id)

    _assert_refused(
        await _send_now(api, thread_id, held),
        (
            409,
            "not_editable",
            "This message is being edited or was refused; save it first.",
        ),
        current=current,
    )

    queued = (await api.edit(thread_id, held, state="queued")).json()["pending"]
    before = await _state(api, thread_id)
    _change_before(api, monkeypatch, "begin_send_now", _ARCHIVE_SQL, thread_id)
    _assert_refused(await _send_now(api, thread_id, queued), _ARCHIVED)
    assert await _state(api, thread_id) == before


async def test_an_upload_taken_meanwhile_undoes_the_send_or_the_edit(api: Api, monkeypatch) -> None:
    _job, thread_id, message = await _waiting(api)
    before = await _state(api, thread_id)
    repository = api.store.pending_messages
    refusal = (
        400,
        "invalid_attachment_selection",
        "One or more uploads are no longer available. Attach them again.",
    )

    for method, write in (
        ("submit_message", lambda ids: api.send(thread_id, "read it", attachment_ids=ids)),
        (
            "edit_message",
            lambda ids: api.edit(thread_id, message, prompt="read it", attachment_ids=ids),
        ),
    ):
        upload = await api.store.attachments.create_attachment(
            user_id=_OWNER, path=f"{method}.txt", content=b"x", content_type="text/plain"
        )
        original = getattr(repository, method)

        async def taken(
            _original: Any = original, _upload: Any = upload["id"], **kwargs: Any
        ) -> Any:
            await api.pool.execute("DELETE FROM agent_job_attachments WHERE id = $1", _upload)
            return await _original(**kwargs)

        monkeypatch.setattr(repository, method, taken)
        _assert_refused(await write([upload["id"]]), refusal)

    assert await _state(api, thread_id) == before


_RESET_REFUSED = (
    400,
    "session_reset_refused",
    "/clear, /new and /reset do not work in a task. To start over, open New task.",
)


@pytest.mark.parametrize("prompt", ["/clear", "/new\nfix the login", " /reset it "])
async def test_a_message_that_would_reset_claude_is_refused_and_the_chat_goes_on(
    api: Api, prompt: str
) -> None:
    _job, thread_id, waiting = await _waiting(api)
    before = await _state(api, thread_id)

    _assert_refused(await api.send(thread_id, prompt), _RESET_REFUSED)
    _assert_refused(await api.edit(thread_id, waiting, prompt=prompt), _RESET_REFUSED)

    assert await _state(api, thread_id) == before
    sent = await api.send(thread_id, "/clearance is wrong")
    assert sent.status_code == 201, sent.text


async def test_a_reset_command_starts_no_turn_in_an_idle_chat(api: Api) -> None:
    job = await api.create()
    await api.run(job)
    before = await _state(api, job["thread_id"])
    _assert_refused(await api.send(job["thread_id"], "/clear"), _RESET_REFUSED)
    assert await _state(api, job["thread_id"]) == before


async def test_a_waiting_reset_command_is_held_with_its_reason(api: Api) -> None:
    """One that was stored before the refusal, or past it, still does not become a turn."""
    job = await api.create()
    thread_id = job["thread_id"]
    turn = await api.start(job)
    sent = await api.send(thread_id, "next")
    assert sent.status_code == 201, sent.text
    await api.pool.execute(
        "UPDATE agent_pending_messages SET prompt = '/clear' WHERE thread_id = $1", thread_id
    )
    await api.finish(turn)

    messages = (await api.queue(thread_id))["messages"]
    assert (messages[0]["state"], messages[0]["last_error"]) == ("held", _RESET_REFUSED[2])
    assert len(await api.turns(thread_id)) == 1


async def test_archiving_or_deleting_a_selection_is_refused_whole(api: Api) -> None:
    job = await api.create()
    thread_id = job["thread_id"]
    await api.run(job)

    async def archive(*thread_ids: str) -> Any:
        return await api.client.post(
            "/v1/agent/sessions/archive", json={"thread_ids": thread_ids, "archived": True}
        )

    async def delete(*thread_ids: str) -> Any:
        return await api.client.post("/v1/agent/sessions/delete", json={"thread_ids": thread_ids})

    missing = (404, "not_found", "One or more selected sessions are no longer available.")
    _assert_refused(await archive(thread_id, "athr_missing"), missing)
    _assert_refused(await delete(thread_id, "athr_missing"), missing)

    operation = await api.store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id=_OWNER, idempotency_key="refusal-test-fork"
    )
    assert operation is not None
    _assert_refused(
        await delete(thread_id),
        (
            409,
            "fork_in_progress",
            "A selected session is being forked. Wait for the fork to finish.",
        ),
    )

    thread = await api.pool.fetchrow(
        "SELECT archived_at, deleted_at FROM agent_threads WHERE id = $1", thread_id
    )
    assert tuple(thread) == (None, None)
