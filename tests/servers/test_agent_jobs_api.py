"""API-surface tests for the agent-sandbox job router.

Runs against a minimal in-memory stand-in for the storage layer so the default
(no-database) suite covers the HTTP contract: owner scoping, capability-token
authentication, the fenced-write → 409 mapping, and SSE framing. The store's
own concurrency semantics are pinned separately by the ``dbtest`` suite.

Ported from the gateway with assertions untouched. Two things the router no
longer holds are supplied by the test app instead of by an import:

- **The owner's models and the MCP registry** come from the owner's own
  connections now, so the test app stands in an owner directory and a store.
- **The auth dependencies** are real now, so nothing stands in for them
  any more: ``get_current_user`` verifies this service's own session token and
  ``verify_admin_access`` compares ``ADMIN_TOKEN``. There is no API-key branch
  to stand in for since 2026-08-04 — it was deleted, along with the operational
  store it read; the session is the only owner credential here.

Workspace operations always route through the attempt's enrolled host. The
fake store returns one test host row and individual cases replace the client
factory with their in-memory sandbox manager; there is no global sandbox manager fallback.
"""

from __future__ import annotations

import asyncio
import base64
import json
from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from httpx import ASGITransport, AsyncClient

# ruff: noqa: F811
from tests.support.fake_storage import (
    _OTHER,
    _OWNER,
    FakeStorage,
)
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _TEST_MODELS,
    _api_key_secret,
    _attach_shared_workspace,
    _browser_session,
    _build_app,
    _create_job,
    _create_job_raw,
    _EndlessTerminalStream,
    _events,
    _FakeOwners,
    _FiniteTerminalStream,
    _next_turn,
    _send,
    _terminal_session_descriptor,
    _TerminalSessionSandboxManager,
    _thread_of,
    client,
    store,
)
from tests.support.owners import (
    CONNECTION_ID,
    connection_row,
    on_connection,
)

from cloud_agent.api import worker, workspace as agent_workspace
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.attachments.models import AttachmentError
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.tokens import (
    mint_residency_mcp_token,
    mint_worker_token,
    parse_residency_mcp_token,
)

pytestmark = pytest.mark.asyncio


class _WorkspaceContentsApp:
    """GitHub Contents stand-in that records the pinned reads the API makes."""

    def __init__(self, contents: dict[str, Any]) -> None:
        self.contents = contents
        self.calls: list[tuple[str, str, str]] = []

    async def repository_contents(self, repo: str, *, path: str, ref: str) -> Any:
        from cloud_agent.source_control.github_app import GitHubAppError

        self.calls.append((repo, path, ref))
        if path not in self.contents:
            raise GitHubAppError("not found", status=404)
        return self.contents[path]


async def test_execution_profile_is_server_owned_and_reserved_metadata_is_dropped(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """The deployment chooses the boundary; a request cannot forge or lower it."""
    monkeypatch.setenv("AGENT_DEFAULT_EXECUTION_PROFILE", "untrusted-kata-v1")
    created = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "fix it",
                "model": "glm-5.1",
                "metadata": {
                    "origin": "api-test",
                    "execution_profile": "trusted-v1",
                    "sandbox_runtime": "runc",
                    "guest_kernel": "forged",
                },
            }
        ),
    )

    assert created.status_code == 201
    assert created.json()["execution_profile"] == "untrusted-kata-v1"
    assert created.json()["metadata"] == {"origin": "api-test"}
    assert store.jobs[created.json()["id"]]["execution_profile"] == "untrusted-kata-v1"

    rejected = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "try to downgrade",
                "model": "glm-5.1",
                "execution_profile": "trusted-v1",
            }
        ),
    )
    assert rejected.status_code == 422
    assert "server-owned" in rejected.text


async def test_repo_filter_rejects_a_value_git_would_read_as_an_option(client: AsyncClient):
    """The filter is shape-checked like the create field it mirrors."""
    rejected = await client.get("/v1/agent/jobs?repo=--upload-pack=sh")
    assert rejected.status_code == 422


async def test_conversation_search_forwards_owner_filters_and_shapes_latest_job(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """Search returns the canonical title separately from the latest prompt."""
    job_id = await _create_job(client)
    job = store.jobs[job_id]
    job["updated_at"] = datetime(2026, 9, 10, tzinfo=UTC)
    search = AsyncMock(
        return_value={
            "conversations": [
                {
                    "job": await store.get_job(job_id),
                    "title": "Original conversation title",
                    "archived": True,
                    "last_activity_at": job["updated_at"],
                    "forked_from_thread_id": "athr_source",
                }
            ],
            "next_cursor": "opaque-page-boundary",
        }
    )
    monkeypatch.setattr(store, "list_conversations", search, raising=False)
    response = await client.get(
        "/v1/agent/conversations",
        params={
            "q": "  Original  ",
            "repo": "owner/name",
            "include_archived": "true",
            "pinned": "true",
            "limit": 17,
            "cursor": "previous-page",
        },
    )
    assert response.status_code == 200
    search.assert_awaited_once_with(
        user_id=_OWNER,
        q="Original",
        repo="owner/name",
        include_archived=True,
        pinned=True,
        limit=17,
        cursor="previous-page",
        temporary=False,
    )
    item = response.json()["conversations"][0]
    assert item["job"]["id"] == job_id
    assert "user_id" not in item["job"]
    assert item["title"] == "Original conversation title"
    assert item["archived"] is True
    assert item["last_activity_at"] == job["updated_at"].isoformat()
    assert item["forked_from_thread_id"] == "athr_source"
    assert response.json()["next_cursor"] == "opaque-page-boundary"


@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"repo": "--upload-pack=sh"},
    ],
)
async def test_conversation_search_rejects_invalid_parameters(client: AsyncClient, params):
    """Malformed searches never reach persistence."""
    response = await client.get("/v1/agent/conversations", params=params)
    assert response.status_code == 422


async def test_conversation_search_rejects_invalid_cursor(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    search = AsyncMock(side_effect=ValueError("Invalid conversation cursor for this search"))
    monkeypatch.setattr(store, "list_conversations", search, raising=False)
    response = await client.get("/v1/agent/conversations", params={"cursor": "invalid"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid conversation cursor for this search"


async def test_conversation_search_requires_owner_and_accepts_browser_session(
    store: FakeStorage, monkeypatch
):
    """Anonymous searches are refused; signed-in searches use the JWT owner."""
    search = AsyncMock(return_value={"conversations": [], "next_cursor": None})
    monkeypatch.setattr(store, "list_conversations", search, raising=False)
    app = _build_app(store)
    app.dependency_overrides.pop(authenticate_agent_owner)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        anonymous = await client.get("/v1/agent/conversations")
        assert anonymous.status_code == 401
        search.assert_not_awaited()
        response = await client.get(
            "/v1/agent/conversations",
            headers={"Authorization": f"Bearer {_browser_session(store)}"},
        )
    assert response.status_code == 200
    assert response.json() == {"conversations": [], "next_cursor": None}
    search.assert_awaited_once_with(
        user_id=_OWNER,
        q="",
        repo=None,
        include_archived=False,
        pinned=None,
        limit=50,
        cursor=None,
        temporary=False,
    )


async def test_thread_reads_answer_from_the_owner_scoped_query_alone(
    client: AsyncClient, store: FakeStorage
):
    """Thread, stats, and event pages fence and serve in one owner-scoped read.

    The query that serves each read is already scoped to the caller's own,
    undeleted job, so a whole-job fetch before it — sandbox subqueries,
    skill summaries, conversation state — buys the handler nothing: it
    discards the row. Someone else's job and a missing one must stay one
    indistinguishable 404.
    """
    job_id = await _create_job(client)
    foreign_id = await _create_job(client)
    store.jobs[foreign_id]["user_id"] = _OTHER
    whole_job = store.conversation_queries.get_job
    calls = {"whole_job": 0}

    async def counting_get_job(job_id: str):
        calls["whole_job"] += 1
        return await whole_job(job_id)

    store.conversation_queries.get_job = counting_get_job

    for suffix in ("/thread", "/thread/stats", "/thread/events"):
        owned = await client.get(f"/v1/agent/jobs/{job_id}{suffix}")
        assert owned.status_code == 200, (suffix, owned.text)
        foreign = await client.get(f"/v1/agent/jobs/{foreign_id}{suffix}")
        assert foreign.status_code == 404, suffix
        missing = await client.get(f"/v1/agent/jobs/ajob_missing{suffix}")
        assert missing.status_code == 404, suffix
    assert calls["whole_job"] == 0


@pytest.mark.parametrize("title", [" \n\t ", "x" * 161])
async def test_rename_rejects_invalid_titles(client: AsyncClient, title):
    """Blank and oversized titles cannot overwrite a conversation's name."""
    job_id = await _create_job(client)
    response = await client.patch(f"/v1/agent/jobs/{job_id}/title", json={"title": title})
    assert response.status_code == 422


async def test_rename_accepts_trimmed_title_limit(client: AsyncClient):
    """Surrounding whitespace does not consume the canonical title limit."""
    job_id = await _create_job(client)
    response = await client.patch(
        f"/v1/agent/jobs/{job_id}/title", json={"title": " " + "名" * 160 + " "}
    )
    assert response.status_code == 200
    assert response.json()["title"] == "名" * 160


async def test_rename_hides_foreign_missing_and_deleted_jobs(
    client: AsyncClient, store: FakeStorage
):
    """Renaming exposes no other owner's jobs and cannot restore deleted history."""
    foreign_id = await _create_job(client)
    store.jobs[foreign_id]["user_id"] = _OTHER
    deleted_id = await _create_job(client)
    store.jobs[deleted_id]["deleted_at"] = datetime.now(UTC)
    for job_id in (foreign_id, deleted_id, "ajob_missing"):
        response = await client.patch(f"/v1/agent/jobs/{job_id}/title", json={"title": "New title"})
        assert response.status_code == 404
        assert response.json()["detail"]["error"]["type"] == "not_found"


async def test_follow_up_response_inherits_the_thread_pin(client: AsyncClient, store: FakeStorage):
    """A new turn reports the conversation state without waiting for a list refresh."""
    parent_id = await _create_job(client)
    pinned = await client.post(f"/v1/agent/jobs/{parent_id}/pin")

    follow_up = await _next_turn(client, store, parent_id, {"prompt": "also update the docs"})

    assert follow_up["pinned_at"] == pinned.json()["pinned_at"]


async def test_a_message_sent_during_a_turn_waits_then_follows_it_in_native_context(
    client: AsyncClient, store: FakeStorage
):
    """A user can send the next message while the current turn is active.

    It waits in the queue — editable, not yet in the transcript — and becomes
    the next turn when the current one finishes, continuing the same native
    session rather than a replayed one.
    """
    parent_id = await _create_job(client)
    sent = await _send(
        client,
        store,
        parent_id,
        {
            "prompt": "now add a regression test",
            "model": "qwen-next",
            "model_connection_id": CONNECTION_ID,
        },
    )
    assert sent.status_code == 201
    assert sent.json()["job"] is None
    waiting = sent.json()["pending"]
    assert waiting["state"] == "queued"
    assert waiting["prompt"] == "now add a regression test"
    assert waiting["model"] == "qwen-next"

    thread = await client.get(f"/v1/agent/jobs/{parent_id}/thread")
    assert thread.status_code == 200
    assert [message["content"] for message in thread.json()["messages"]] == ["fix it"]

    claim = (await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})).json()
    assert claim["job_id"] == parent_id
    blocked = await client.post("/v1/agent/worker/claim", json={"worker_id": "w2"})
    assert blocked.status_code == 200
    assert blocked.json() is None
    auth = {"Authorization": f"Bearer {claim['worker_token']}"}
    await client.post(
        f"/v1/agent/worker/jobs/{parent_id}/events:batch",
        json=_events({"event_type": "message", "payload": {"text": "implemented the fix"}}),
        headers=auth,
    )
    finished = await client.post(
        f"/v1/agent/worker/jobs/{parent_id}/finish",
        json={"state": "succeeded"},
        headers=auth,
    )
    assert finished.status_code == 200

    thread = (await client.get(f"/v1/agent/jobs/{parent_id}/thread")).json()
    child = next(job for job in thread["jobs"] if job["id"] != parent_id)
    assert child["state"] == "queued"
    assert child["parent_job_id"] == parent_id
    assert child["turn_no"] == 2
    assert child["model"] == "qwen-next"
    # The message is in the transcript now, after the turn it waited for.
    assert [message["content"] for message in thread["messages"]] == [
        "fix it",
        "implemented the fix",
        "now add a regression test",
    ]

    child_claim = (await client.post("/v1/agent/worker/claim", json={"worker_id": "w2"})).json()
    assert child_claim["job_id"] == child["id"]
    assert "context_patch" not in child_claim
    assert "context_messages" not in child_claim
    assert "context_checkpoint" not in child_claim


async def test_a_waiting_message_is_held_when_its_owners_agent_access_was_withdrawn(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
):
    """The turn in front ending is not the owner asking again.

    A waiting message is sent by the settlement, with no request of its
    owner's behind it, so only the settlement can notice that the Gateway no
    longer admits them. It holds the message with the reason instead of
    turning it into a turn that would run anyway.
    """
    parent_id = await _create_job(client)
    sent = await _send(client, store, parent_id, {"prompt": "now add a regression test"})
    assert sent.status_code == 201
    waiting = sent.json()["pending"]
    claim = (await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})).json()
    assert claim["job_id"] == parent_id

    async def withdrawn(self: Any, user_id: str) -> dict[str, Any]:
        return {"user_id": user_id, "allowed": False, "permissions": []}

    monkeypatch.setattr(_FakeOwners, "agent_access", withdrawn)
    finished = await client.post(
        f"/v1/agent/worker/jobs/{parent_id}/finish",
        json={"state": "succeeded"},
        headers={"Authorization": f"Bearer {claim['worker_token']}"},
    )
    assert finished.status_code == 200

    held = store.pending[waiting["id"]]
    assert held["state"] == "held"
    assert held["last_error"] == "Agent access has not been granted for this account."
    assert [job["id"] for job in store.jobs.values()] == [parent_id]


async def test_create_without_a_connection_is_a_verdict_not_an_outage(client: AsyncClient):
    """There is no other source: the owner is asked to choose a connection's model."""
    response = await client.post(
        "/v1/agent/jobs", json={"repo": "owner/name", "task_prompt": "fix it", "model": "glm-5.1"}
    )
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["error"]["type"] == "model_connection_required"


async def test_follow_up_model_switch_without_its_connection_is_refused(
    client: AsyncClient, store: FakeStorage
):
    parent_id = await _create_job(client)
    response = await _send(client, store, parent_id, {"prompt": "again", "model": "glm-5.1"})
    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "model_connection_required"
    assert store.pending == {}


async def test_an_unregistered_runtime_is_refused_at_create(client: AsyncClient):
    """An arbitrary runtime string dies here, not as a claimed-then-dead job."""
    response = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "fix it",
                "model": "glm-5.1",
                "runtime": "no-such-harness",
            }
        ),
    )
    assert response.status_code == 400
    assert "no-such-harness" in response.json()["detail"]["error"]["message"]


@pytest.mark.parametrize(
    "change",
    [
        {"task_prompt": "   \n  "},
        {"metadata": {f"key-{index}": index for index in range(65)}},
        {"metadata": {"blob": "x" * (16 * 1024)}},
    ],
)
async def test_a_first_turn_is_bounded_like_every_later_message(
    client: AsyncClient, store: FakeStorage, change: dict[str, Any]
):
    """Whitespace is not a task, and nothing a turn stores is unbounded.

    The first turn's prompt is stored twice and its metadata is copied onto
    every later turn and returned with every job read, so neither may be
    larger than a message to the same conversation could be.
    """
    response = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {"repo": "owner/name", "task_prompt": "fix it", "model": "glm-5.1", **change}
        ),
    )
    assert response.status_code == 422, response.text
    assert store.jobs == {}


async def test_an_upload_lost_between_resolving_and_claiming_is_a_400(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """The claim inside the create's transaction is the boundary, and says why.

    Another submission, the stale-upload sweep or a waiting message can take a
    file after the selection resolved. The store then refuses the claim and
    writes nothing; the owner gets the same refusal a vanished upload always
    gets, not a bare ``500 Internal Server Error``.
    """
    upload = {"id": 7, "path": "notes.md", "size_bytes": 5, "content_type": "text/plain"}
    monkeypatch.setattr(
        store, "select_attachments", AsyncMock(return_value=[upload]), raising=False
    )
    lost = AttachmentError("One or more uploads are no longer available. Attach them again.")
    monkeypatch.setattr(store, "create_job", AsyncMock(side_effect=lost))

    response = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "repo": "owner/name",
                "task_prompt": "read the notes",
                "model": "glm-5.1",
                "attachment_ids": [7],
            }
        ),
    )

    assert response.status_code == 400, response.text
    assert response.json()["detail"]["error"] == {
        "type": "invalid_attachment_selection",
        "message": "One or more uploads are no longer available. Attach them again.",
    }


async def test_a_message_cannot_name_a_harness(client: AsyncClient, store: FakeStorage):
    """The harness is fixed per thread; its session is the memory.

    A message has no ``runtime`` field at all — not even one echoing the
    thread's own, which the removed follow-up route tolerated. A request that
    names one is refused outright rather than having the field dropped.
    """
    parent_id = await _create_job(client)
    for runtime in ("codex", "claude-code", "no-such-harness"):
        response = await _send(client, store, parent_id, {"prompt": "continue", "runtime": runtime})
        assert response.status_code == 422, (runtime, response.text)
    assert store.pending == {}
    assert len(store.jobs) == 1


async def test_config_reports_where_a_new_task_should_start(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """A new task starts where the newest one ran, while that connection still offers it."""
    first = (await client.get("/v1/agent/config")).json()
    assert (first["default_model"], first["default_model_connection_id"]) == (None, None)

    await _create_job(client, model="qwen-next")
    remembered = (await client.get("/v1/agent/config")).json()
    assert (remembered["default_model"], remembered["default_model_connection_id"]) == (
        "qwen-next",
        CONNECTION_ID,
    )

    # The connection no longer lists the model: nothing is pre-selected.
    async def narrowed(*, user_id):
        return [connection_row(user_id, models=("glm-5.1",))]

    monkeypatch.setattr(store, "list_model_connections", narrowed)
    gone = (await client.get("/v1/agent/config")).json()
    assert (gone["default_model"], gone["default_model_connection_id"]) == (None, None)


async def test_follow_up_is_refused_when_retained_context_is_lost(
    client: AsyncClient, store: FakeStorage
):
    job_id = await _create_job(client)
    store.jobs[job_id]["state"] = "failed"
    store.jobs[job_id]["thread_sandbox"] = {
        "sandbox_id": "asbx_1",
        "state": "stopped",
        "context_status": "lost",
    }

    response = await _send(client, store, job_id, {"prompt": "try the next message"})

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "sandbox_context_lost"
    assert len(store.jobs) == 1
    assert store.pending == {}


async def test_chat_without_shared_native_state_cannot_be_forked(
    client: AsyncClient, store: FakeStorage
):
    """Fork never falls back to copying transcript rows or workspace data."""
    source_id = await _create_job(client)
    store.jobs[source_id]["state"] = "succeeded"

    response = await client.post(f"/v1/agent/jobs/{source_id}/fork")

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "native_context_unavailable"
    assert len(store.jobs) == 1


async def test_a_fork_from_a_removed_hosts_sandbox_says_its_server_is_gone(
    client: AsyncClient, store: FakeStorage, monkeypatch: pytest.MonkeyPatch
):
    source_id = await _create_job(client)
    store.jobs[source_id].update(
        state="succeeded",
        thread_sandbox={"sandbox_id": "asbx_shared"},
    )

    async def _on_a_removed_host(**_kwargs):
        return {"error": "host_removed"}

    monkeypatch.setattr(store, "prepare_session_fork", _on_a_removed_host)
    response = await client.post(f"/v1/agent/jobs/{source_id}/fork")

    assert response.status_code == 409
    error = response.json()["detail"]["error"]
    assert error["type"] == "native_context_unavailable"
    assert "server that has been removed" in error["message"]


async def test_fork_of_an_active_turn_is_refused(client: AsyncClient, store: FakeStorage):
    """A running turn's output is not history yet, so it cannot anchor a fork."""
    job_id = await _create_job(client)

    queued = await client.post(f"/v1/agent/jobs/{job_id}/fork")
    assert queued.status_code == 409
    assert queued.json()["detail"]["error"]["type"] == "not_settled"
    assert queued.json()["detail"]["error"]["message"] == (
        "This turn is still active; wait for it to settle before forking it."
    )

    store.jobs[job_id]["state"] = "running"
    running = await client.post(f"/v1/agent/jobs/{job_id}/fork")
    assert running.status_code == 409


async def test_fork_is_advertised_only_from_a_succeeded_turn_with_a_native_ordinal(
    client: AsyncClient,
    store: FakeStorage,
):
    """A failed turn is neither advertised nor accepted as a fork anchor.

    A successful turn needs a persisted native ordinal before fork is advertised.
    """
    job_id = await _create_job(client)
    job = store.jobs[job_id]
    job.update(
        state="failed",
        native_turn_no=1,
        thread_sandbox={
            "sandbox_id": "asbx_shared",
            "native_fork_capable": True,
            "native_state": "ready",
            "fork_operation_id": None,
            "active_attempt_id": None,
            "last_settled_job_id": job_id,
        },
    )

    detail = await client.get(f"/v1/agent/jobs/{job_id}")
    fork = await client.post(f"/v1/agent/jobs/{job_id}/fork")

    assert detail.status_code == 200
    assert detail.json()["native_fork_available"] is False
    assert fork.status_code == 409
    assert fork.json()["detail"]["error"]["type"] == "anchor_not_settled"

    job.update(state="succeeded", native_turn_no=None)
    without_ordinal = await client.get(f"/v1/agent/jobs/{job_id}")
    job["native_turn_no"] = 1
    with_ordinal = await client.get(f"/v1/agent/jobs/{job_id}")

    assert without_ordinal.json()["native_fork_available"] is False
    assert with_ordinal.json()["native_fork_available"] is True


@pytest.mark.parametrize("with_plugins, lease_seconds", [(False, 210), (True, 990)])
async def test_shared_chat_fork_creates_two_native_sessions_in_one_container(
    store: FakeStorage, monkeypatch, with_plugins: bool, lease_seconds: int
):
    """Clicking Fork immediately materializes a sibling process, not a clone."""

    class SandboxManager:
        def __init__(self) -> None:
            self.calls: list[tuple[str, dict[str, Any]]] = []

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.calls.append((source_thread_id, kwargs))
            assert kwargs["identity"]["expected_container_id"] == "container-shared"
            assert kwargs["identity"]["disk_limit_mib"] == 16384
            assert kwargs["identity"]["origin_thread_id"] == source_thread_id
            assert kwargs["source_native_session_id"] == "native-session-source"
            assert kwargs["source_native_turn_no"] == 1
            assert kwargs["target_thread_id"] != source_thread_id
            assert kwargs["source_launch"]["plugins"] == plugins
            assert kwargs["target_launch"]["plugins"] == plugins
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-child",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 7,
                "target_process_generation": 1,
            }

    sandbox_manager = SandboxManager()
    plugins = (
        [{"plugin": "reviewer@team-tools", "marketplace": "owner/plugins"}] if with_plugins else []
    )
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        source = store.jobs[job_id]
        source["plugins"] = plugins
        source["state"] = "succeeded"
        source["thread_sandbox"] = {
            "thread_id": source["thread_id"],
            "sandbox_id": "asbx_shared",
            "generation": 3,
            "activation_generation": 4,
            "container_id": "container-shared",
            "container_name": "freeinference-chat-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "sandbox_image_digest": "sha256:shared-image",
            "native_session_id": "native-session-source",
            "state": "running",
            "context_status": "live",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
            "disk_limit_mib": 16384,
            "group_members": [],
        }

        response = await client.post(
            f"/v1/agent/jobs/{job_id}/fork",
            headers={"Idempotency-Key": "fork-on-click"},
        )
        # A lost success response remains idempotent after the host disappears.
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: None)
        retried = await client.post(
            f"/v1/agent/jobs/{job_id}/fork",
            headers={"Idempotency-Key": "fork-on-click"},
        )

    assert response.status_code == 201
    assert retried.status_code == 201
    assert retried.json()["id"] == response.json()["id"]
    forked = store.jobs[response.json()["id"]]
    assert forked["thread_id"] != source["thread_id"]
    assert forked["thread_sandbox"]["sandbox_id"] == source["thread_sandbox"]["sandbox_id"]
    assert forked["thread_sandbox"]["container_id"] == source["thread_sandbox"]["container_id"]
    assert forked["thread_sandbox"]["native_session_id"] == "native-session-child"
    assert response.json()["plugins"] == plugins
    assert next(iter(store.session_forks.values()))["coordinator_lease_seconds"] == lease_seconds
    assert len(sandbox_manager.calls) == 1


async def test_shared_chat_can_fork_from_a_specific_historical_turn(
    store: FakeStorage, monkeypatch
):
    """The host receives the selected prefix, not an implicit latest fork."""

    class SandboxManager:
        def __init__(self) -> None:
            self.native_turns: list[int] = []

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.native_turns.append(kwargs["source_native_turn_no"])
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-at-turn-one",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 3,
                "target_process_generation": 1,
            }

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        first_id = await _create_job(client)
        first = store.jobs[first_id]
        first["state"] = "succeeded"
        first["thread_sandbox"] = {
            "thread_id": first["thread_id"],
            "sandbox_id": "asbx_shared_historical",
            "generation": 2,
            "activation_generation": 2,
            "container_id": "container-shared-historical",
            "container_name": "freeinference-chat-shared-historical",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "sandbox_image_digest": "sha256:shared-image",
            "native_session_id": "native-session-source",
            "state": "running",
            "context_status": "live",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
            "group_members": [],
        }
        second_response = await _send(
            client, store, first_id, {"prompt": "a second completed turn"}
        )
        assert second_response.status_code == 201
        second = store.jobs[second_response.json()["job"]["id"]]
        second["state"] = "succeeded"

        response = await client.post(
            f"/v1/agent/jobs/{first_id}/fork",
            headers={"Idempotency-Key": "fork-historical-turn-one"},
        )

    assert response.status_code == 201
    forked = store.jobs[response.json()["id"]]
    assert forked["turn_no"] == 1
    assert forked["fork_source_job_id"] == first_id
    assert sandbox_manager.native_turns == [1]
    assert second["thread_id"] == first["thread_id"]


async def test_same_native_fork_request_has_one_external_coordinator(
    store: FakeStorage, monkeypatch
):
    """Two API workers must not rotate residencies or fork the CLI twice."""

    started = asyncio.Event()
    finish = asyncio.Event()

    class SandboxManager:
        calls = 0

        async def fork_shared_session(self, source_thread_id: str, **kwargs: Any):
            self.calls += 1
            started.set()
            await finish.wait()
            return {
                "operation_id": kwargs["operation_id"],
                "sandbox_id": kwargs["identity"]["sandbox_id"],
                "sandbox_generation": kwargs["identity"]["generation"],
                "container_id": kwargs["identity"]["expected_container_id"],
                "runtime_id": kwargs["identity"]["runtime_id"],
                "runtime_version": kwargs["identity"]["runtime_version"],
                "source_thread_id": source_thread_id,
                "source_native_session_id": kwargs["source_native_session_id"],
                "target_thread_id": kwargs["target_thread_id"],
                "target_native_session_id": "native-session-child",
                "target_resident_slot_id": kwargs["target_slot_id"],
                "source_residency_generation": kwargs["source_launch"]["residency_generation"],
                "target_residency_generation": kwargs["target_launch"]["residency_generation"],
                "source_process_generation": 2,
                "target_process_generation": 1,
            }

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        source = store.jobs[job_id]
        source["state"] = "succeeded"
        source["thread_sandbox"] = {
            "thread_id": source["thread_id"],
            "sandbox_id": "asbx_shared",
            "generation": 1,
            "activation_generation": 1,
            "container_id": "container-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "native_session_id": "native-session-source",
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
        }
        path = f"/v1/agent/jobs/{job_id}/fork"
        headers = {"Idempotency-Key": "same-click"}
        first = asyncio.create_task(client.post(path, headers=headers))
        await asyncio.wait_for(started.wait(), timeout=1)
        competing = await client.post(path, headers=headers)
        finish.set()
        completed = await first

    assert competing.status_code == 409
    assert competing.json()["detail"]["error"]["type"] == "fork_in_progress"
    assert competing.headers["retry-after"] == "2"
    assert completed.status_code == 201
    assert sandbox_manager.calls == 1


async def test_fork_is_owner_scoped(client: AsyncClient, store: FakeStorage):
    """Someone else's job id forks as 404, indistinguishable from absent."""
    job_id = await _create_job(client)
    store.jobs[job_id]["state"] = "succeeded"
    store.jobs[job_id]["user_id"] = _OTHER

    response = await client.post(f"/v1/agent/jobs/{job_id}/fork")

    assert response.status_code == 404


async def test_an_ended_session_is_refused(store: FakeStorage):
    """A session ended server-side (sign-out, password change) authenticates nothing."""

    app = _build_app(store)
    app.dependency_overrides.pop(authenticate_agent_owner)
    token = _browser_session(store)
    store.local_accounts.revoke_all()

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as session_client:
        response = await session_client.get(
            "/v1/agent/jobs",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid authentication token."


async def test_sandbox_token_stays_out_of_owner_routes(store: FakeStorage):
    """A structured Agent token must not be mistaken for a browser JWT."""
    app = _build_app(store)
    app.dependency_overrides.pop(authenticate_agent_owner)
    # The runner's: the only worker token there is since claims stopped
    # carrying an ``mcp``-scoped one. The refusal reads the token's prefix.
    token = mint_worker_token(
        job_id="ajob_0001",
        attempt_id=1,
        lease_generation=1,
    )

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as sandbox_client:
        response = await sandbox_client.get(
            "/v1/agent/jobs",
            headers={"Authorization": f"Bearer {token}"},
        )

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["type"] == "insufficient_scope"


async def test_other_users_jobs_are_404_not_403(client: AsyncClient, store: FakeStorage):
    """Someone else's job is indistinguishable from a missing one."""
    foreign = await store.conversation_commands.create_job(
        user_id=_OTHER,
        repo="owner/other",
        task_prompt="not yours",
        runtime="claude-code",
        model="glm-5.1",
    )
    for path in (
        f"/v1/agent/jobs/{foreign['id']}",
        f"/v1/agent/jobs/{foreign['id']}/events",
        f"/v1/agent/jobs/{foreign['id']}/files",
        f"/v1/agent/jobs/{foreign['id']}/git",
        f"/v1/agent/jobs/{foreign['id']}/git/metadata",
    ):
        response = await client.get(path)
        assert response.status_code == 404, path

    write = await client.put(
        f"/v1/agent/jobs/{foreign['id']}/files",
        params={"path": "README.md"},
        json={"content": "forbidden"},
    )
    terminal_session_requests = [
        await client.post(
            f"/v1/agent/jobs/{foreign['id']}/terminals",
            json={"rows": 24, "cols": 80},
        ),
        await client.get(f"/v1/agent/jobs/{foreign['id']}/terminals"),
        await client.get(f"/v1/agent/jobs/{foreign['id']}/terminals/term_1/stream"),
        await client.post(
            f"/v1/agent/jobs/{foreign['id']}/terminals/term_1/input",
            json={"data": "bHMK"},
        ),
        await client.post(
            f"/v1/agent/jobs/{foreign['id']}/terminals/term_1/resize",
            json={"rows": 30, "cols": 100},
        ),
        await client.delete(f"/v1/agent/jobs/{foreign['id']}/terminals/term_1"),
    ]
    assert write.status_code == 404
    assert all(response.status_code == 404 for response in terminal_session_requests)
    cancel = await client.post(f"/v1/agent/jobs/{foreign['id']}/cancel")
    assert cancel.status_code == 404
    for method in (client.post, client.delete):
        archive = await method(f"/v1/agent/jobs/{foreign['id']}/archive")
        assert archive.status_code == 404
        missing = await method("/v1/agent/jobs/ajob_missing/archive")
        assert missing.status_code == 404
        pin = await method(f"/v1/agent/jobs/{foreign['id']}/pin")
        assert pin.status_code == 404
        missing_pin = await method("/v1/agent/jobs/ajob_missing/pin")
        assert missing_pin.status_code == 404


async def test_live_workspace_routes_use_the_job_sandbox_manager(store: FakeStorage, monkeypatch):
    """Files and Git address the same retained chat workspace."""

    class SandboxManager:
        def __init__(self) -> None:
            self.calls: list[tuple] = []

        def with_start_seq(self, _start_seq: int | None):
            return self

        async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
            return None

        async def files(self, workspace_id: str, path: str, *, profiling=None):
            self.calls.append(("files", workspace_id, path))
            return {
                "path": path,
                "kind": "directory",
                "entries": [],
                "writable": True,
                "source": "workspace",
            }

        async def write_file(self, workspace_id: str, path: str, content: str):
            self.calls.append(("write", workspace_id, path, content))
            return {
                "path": path,
                "kind": "file",
                "content": content,
                "size": len(content),
                "writable": True,
                "source": "workspace",
            }

        async def git_metadata(self, workspace_id: str, base_sha: str | None = None):
            self.calls.append(("git_metadata", workspace_id, base_sha))
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "agent/thread",
                "changes": [{"code": " M", "path": "README.md"}],
                "change_count": 1,
            }

        async def git(self, workspace_id: str, base_sha: str | None = None):
            self.calls.append(("git", workspace_id, base_sha))
            return {
                "available": True,
                "revision": "a" * 64,
                "branch": "agent/thread",
                "changes": [{"code": " M", "path": "README.md"}],
                "patch": "diff --git a/README.md b/README.md\n",
                "commits": [],
            }

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        workspace_id = _attach_shared_workspace(store, job_id)
        listing = await local_client.get(f"/v1/agent/jobs/{job_id}/files")
        saved = await local_client.put(
            f"/v1/agent/jobs/{job_id}/files",
            params={"path": "README.md"},
            json={"content": "updated"},
        )
        metadata = await local_client.get(f"/v1/agent/jobs/{job_id}/git/metadata")
        git = await local_client.get(f"/v1/agent/jobs/{job_id}/git")

    assert listing.status_code == 200
    assert listing.json()["writable"] is True
    assert listing.json()["source"] == "workspace"
    assert saved.status_code == 200
    assert metadata.json() == {
        "available": True,
        "revision": "a" * 64,
        "branch": "agent/thread",
        "changes": [{"code": " M", "path": "README.md"}],
        "change_count": 1,
    }
    assert "patch" not in metadata.json()
    assert git.json()["branch"] == "agent/thread"
    assert sandbox_manager.calls == [
        ("files", workspace_id, ""),
        ("write", workspace_id, "README.md", "updated"),
        ("git_metadata", workspace_id, store.jobs[job_id].get("base_sha")),
        ("git", workspace_id, store.jobs[job_id].get("base_sha")),
    ]
    # Each request may start the stopped container, so each fences it first.
    assert store.workspace_start_fences == [workspace_id] * 4


async def test_missing_shared_workspace_is_a_conflict_not_a_missing_file(
    store: FakeStorage, monkeypatch
):
    """The sandbox manager's shared-only 404 describes the workspace, not a file path."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    class SandboxManager:
        def with_start_seq(self, _start_seq: int | None):
            return self

        async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
            return None

        async def files(self, _workspace_id: str, _path: str, *, profiling=None):
            raise SandboxManagerError(404, "shared chat workspace is not materialized")

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: SandboxManager())
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        response = await client.get(f"/v1/agent/jobs/{job_id}/files")

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == {
        "type": "workspace_unavailable",
        "message": "This chat has no retained workspace.",
    }


async def test_retained_mutations_honor_thread_fence_even_through_a_settled_turn_url(
    store: FakeStorage, monkeypatch
):
    """Sandbox Manager restart cannot bypass a protected latest-turn workspace phase."""

    class SandboxManager:
        def __init__(self) -> None:
            self.calls: list[tuple[Any, ...]] = []

        def with_start_seq(self, _start_seq: int | None):
            return self

        async def register_shared_sandbox(self, _sandbox: dict[str, Any]):
            return None

        async def write_file(self, workspace_id: str, path: str, content: str):
            self.calls.append(("write", workspace_id, path, content))
            raise AssertionError("durably fenced write reached the sandbox manager")

        async def terminal_input(self, workspace_id: str, terminal_id: str, *, data: str):
            self.calls.append(("input", workspace_id, terminal_id, data))
            raise AssertionError("durably fenced input reached the sandbox manager")

        async def resize_terminal(
            self, workspace_id: str, terminal_id: str, *, rows: int, cols: int
        ):
            self.calls.append(("resize", workspace_id, terminal_id, rows, cols))
            raise AssertionError("durably fenced resize reached the sandbox manager")

        async def delete_terminal(self, workspace_id: str, terminal_id: str):
            self.calls.append(("delete", workspace_id, terminal_id))
            return _terminal_session_descriptor(state="closed")

    sandbox_manager = SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        job = store.jobs[job_id]
        job["state"] = "succeeded"
        _attach_shared_workspace(store, job_id)
        store.thread_workspace_readiness[job["thread_id"]] = False

        saved = await client.put(
            f"/v1/agent/jobs/{job_id}/files?path=README.md",
            json={"content": "blocked"},
        )
        wrote = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input",
            json={"data": "eA=="},
        )
        resized = await client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/resize",
            json={"rows": 30, "cols": 100},
        )
        killed = await client.delete(f"/v1/agent/jobs/{job_id}/terminals/term_1")

    assert {saved.status_code, wrote.status_code, resized.status_code} == {409}
    for response in (saved, wrote, resized):
        assert response.json()["detail"]["error"]["type"] == "workspace_not_ready"
    assert killed.status_code == 200
    assert sandbox_manager.calls == [("delete", job["thread_id"], "term_1")]


async def test_a_live_terminal_stream_ends_at_the_owner_stream_cap_between_frames(
    store: FakeStorage, monkeypatch
):
    """Admission is checked when a stream opens, so a live shell's is not open forever.

    The relay stops after the cap, and only where a frame ends: the browser
    resumes after the last sequence it applied, and that request is admitted
    again. The sandbox manager's stream is released.
    """
    sandbox_manager = _TerminalSessionSandboxManager()
    sandbox_manager.stream = _EndlessTerminalStream()  # type: ignore[assignment]
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    monkeypatch.setattr(agent_workspace, "OWNER_STREAM_MAX_S", 0.1)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        response = await asyncio.wait_for(
            client.get(f"/v1/agent/jobs/{job_id}/terminals/term_1/stream"), 5
        )

    assert response.status_code == 200
    *frames, rest = response.content.split(b"\n\n")
    assert rest == b"", "the relay stopped where a frame ends"
    sequences = [json.loads(frame.split(b"data: ", 1)[1])["seq"] for frame in frames]
    assert sequences == list(range(1, len(frames) + 1))
    assert sequences, "frames before the cap are relayed"
    assert sandbox_manager.stream.closed is True


async def test_worker_suspends_terminals_around_protected_workspace_phases(
    store: FakeStorage, monkeypatch
):
    """Preparation and capture pause PTYs; execution and settled jobs resume them."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        claim = await local_client.post(
            "/v1/agent/worker/claim",
            json={"worker_id": "worker-1"},
        )
        auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
        workspace_id = _attach_shared_workspace(store, job_id)

        preparing = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/suspend",
            json={"phase": "workspace_preparing"},
            headers=auth,
        )
        resumed = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/resume",
            headers=auth,
        )
        input_during_run = await local_client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input",
            json={"data": "eA=="},
        )
        finalizing = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/suspend",
            json={"phase": "workspace_finalizing"},
            headers=auth,
        )
        input_during_capture = await local_client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input",
            json={"data": "eA=="},
        )
        finished = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/finish",
            json={"state": "succeeded"},
            headers=auth,
        )
        input_after_finish = await local_client.post(
            f"/v1/agent/jobs/{job_id}/terminals/term_1/input",
            json={"data": "eA=="},
        )

    assert preparing.status_code == 200
    assert resumed.status_code == 200
    assert input_during_run.status_code == 200
    assert finalizing.status_code == 200
    assert input_during_capture.status_code == 409
    assert finished.status_code == 200
    assert input_after_finish.status_code == 200
    assert sandbox_manager.calls == [
        ("suspend_all", workspace_id, job_id),
        ("resume_all", workspace_id, job_id),
        ("input", workspace_id, "term_1", "eA=="),
        ("suspend_all", workspace_id, job_id),
        ("input", workspace_id, "term_1", "eA=="),
        ("resume_all", workspace_id, job_id),
        ("input", workspace_id, "term_1", "eA=="),
    ]


async def test_settled_terminal_access_replays_durable_resume_after_restart(
    store: FakeStorage,
    monkeypatch,
):
    """The first owner access repairs a persisted resume missed before restart."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        workspace_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["state"] = "cancelled"
        store.jobs[job_id]["terminal_resume_pending"] = True
        response = await local_client.get(f"/v1/agent/jobs/{job_id}/terminals")

    assert response.status_code == 200
    assert sandbox_manager.calls == [
        ("resume_settled", workspace_id, job_id),
        ("list", workspace_id),
    ]
    assert store.jobs[job_id]["terminal_resume_pending"] is False


async def test_worker_re_suspends_terminals_if_ready_event_loses_lease(
    store: FakeStorage,
    monkeypatch,
):
    """A lease expiring during sandbox manager resume cannot expose background processes."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        claim = await local_client.post(
            "/v1/agent/worker/claim",
            json={"worker_id": "worker-1"},
        )
        auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
        workspace_id = _attach_shared_workspace(store, job_id)
        await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/suspend",
            json={"phase": "workspace_preparing"},
            headers=auth,
        )

        async def lose_lease_before_ready(**_kwargs):
            store.live_fence = None
            return None

        monkeypatch.setattr(store, "append_event", lose_lease_before_ready)
        response = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/resume",
            headers=auth,
        )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "lease_lost"
    assert sandbox_manager.calls == [
        ("suspend_all", workspace_id, job_id),
        ("resume_all", workspace_id, job_id),
        ("suspend_all", workspace_id, job_id),
    ]


async def test_worker_re_suspends_terminals_if_finish_loses_lease(
    store: FakeStorage,
    monkeypatch,
):
    """A failed terminal transition compensates after sandbox manager resume."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        claim = await local_client.post(
            "/v1/agent/worker/claim",
            json={"worker_id": "worker-1"},
        )
        auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
        workspace_id = _attach_shared_workspace(store, job_id)
        await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/terminals/suspend",
            json={"phase": "workspace_finalizing"},
            headers=auth,
        )

        async def lose_lease_before_finish(**_kwargs):
            store.live_fence = None
            return False

        monkeypatch.setattr(store, "transition", lose_lease_before_finish)
        response = await local_client.post(
            f"/v1/agent/worker/jobs/{job_id}/finish",
            json={"state": "succeeded"},
            headers=auth,
        )

    assert response.status_code == 409
    assert response.json()["detail"]["error"]["type"] == "lease_lost"
    assert sandbox_manager.calls == [
        ("suspend_all", workspace_id, job_id),
        ("resume_all", workspace_id, job_id),
        ("suspend_all", workspace_id, job_id),
    ]


async def test_terminal_routes_recheck_entitlement_before_contacting_sandbox_manager(
    store: FakeStorage, monkeypatch
):
    """Owning a chat does not bypass current repository entitlement."""
    job = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="someone/private",
        task_prompt="old task",
        runtime="claude-code",
        model="glm-5.1",
    )
    _attach_shared_workspace(store, job["id"])
    job["state"] = "succeeded"
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        response = await local_client.post(
            f"/v1/agent/jobs/{job['id']}/terminals",
            json={"rows": 24, "cols": 80},
        )

    assert response.status_code == 403
    assert response.json()["detail"]["error"]["type"] == "repo_not_allowed"
    assert sandbox_manager.calls == []


async def test_terminal_routes_report_missing_sandbox_manager_and_workspace_as_conflicts(
    store: FakeStorage, monkeypatch
):
    """A retained chat reports missing sandbox manager/workspace as actionable conflicts."""
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["state"] = "succeeded"
        monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: None)
        missing_sandbox_manager = await local_client.post(
            f"/v1/agent/jobs/{job_id}/terminals",
            json={"rows": 24, "cols": 80},
        )

        class MissingSandboxManager(_TerminalSessionSandboxManager):
            async def create_terminal(
                self, workspace_id: str, *, rows: int, cols: int, profiling=None
            ):
                raise SandboxManagerError(404, "shared chat workspace is not materialized")

        monkeypatch.setattr(
            sandbox_manager_routing,
            "_client_for",
            lambda _host: MissingSandboxManager(),
        )
        missing_workspace = await local_client.post(
            f"/v1/agent/jobs/{job_id}/terminals",
            json={"rows": 24, "cols": 80},
        )

    assert missing_sandbox_manager.status_code == 409
    assert missing_sandbox_manager.json()["detail"]["error"]["type"] == "workspace_unavailable"
    assert missing_workspace.status_code == 409
    assert missing_workspace.json()["detail"]["error"]["type"] == "workspace_unavailable"


@pytest.mark.parametrize(
    ("path", "method", "body"),
    [
        ("terminals", "post", {"rows": 1, "cols": 80}),
        ("terminals/term_1/input", "post", {"data": "not base64"}),
        (
            "terminals/term_1/input",
            "post",
            {"data": base64.b64encode(b"x" * (64 * 1024 + 1)).decode()},
        ),
        ("terminals/term_1/stream?after=-1", "get", None),
    ],
)
async def test_interactive_terminal_request_bounds(
    client: AsyncClient, path: str, method: str, body: dict[str, Any] | None
):
    """PTY dimensions, input bytes, and replay cursors are bounded at the gateway."""
    job_id = await _create_job(client)
    url = f"/v1/agent/jobs/{job_id}/{path}"
    if body is None:
        response = await getattr(client, method)(url)
    else:
        response = await getattr(client, method)(url, json=body)

    assert response.status_code == 422


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "../secret",
        "/etc/passwd",
        "C:/Windows",
        r"dir\file",
        ".GIT/config",
        "a//b",
        "nul\x00path",
    ],
)
async def test_workspace_files_reject_path_traversal(store: FakeStorage, unsafe_path: str):
    """Decoded traversal and platform-specific aliases fail before GitHub is called."""
    from cloud_agent.api.deps import get_agent_app_credentials

    app_creds = _WorkspaceContentsApp({"": []})
    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        store.jobs[job_id]["base_sha"] = "b" * 40
        response = await local_client.get(
            f"/v1/agent/jobs/{job_id}/files", params={"path": unsafe_path}
        )

    assert response.status_code == 400
    assert response.json()["detail"]["error"]["type"] == "invalid_path"
    assert app_creds.calls == []


async def test_workspace_files_recheck_repository_entitlement(store: FakeStorage):
    """Owning a legacy row does not entitle its repository after access is revoked."""
    from cloud_agent.api.deps import get_agent_app_credentials

    foreign_repo_job = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="someone/private",
        task_prompt="old task",
        runtime="claude-code",
        model="glm-5.1",
        base_sha="c" * 40,
    )
    app_creds = _WorkspaceContentsApp({"": []})
    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: app_creds
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        response = await local_client.get(f"/v1/agent/jobs/{foreign_repo_job['id']}/files")

    assert response.status_code == 403
    assert app_creds.calls == []


async def test_cancel_requeued_job_authoritatively_resumes_terminals(
    store: FakeStorage,
    monkeypatch,
):
    """Cancellation must not strand sessions paused by an expired attempt."""
    sandbox_manager = _TerminalSessionSandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as local_client:
        job_id = await _create_job(local_client)
        thread_id = _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["current_attempt_id"] = 100
        response = await local_client.post(f"/v1/agent/jobs/{job_id}/cancel")

    assert response.status_code == 200
    assert response.json()["state"] == "cancelled"
    assert sandbox_manager.calls == [("resume_settled", thread_id, job_id)]
    assert store.jobs[job_id]["terminal_resume_pending"] is False


async def test_cancel_reports_its_commit_when_the_workspace_host_cannot_be_reached(
    store: FakeStorage,
    monkeypatch,
):
    """Stop answers with the cancel it committed, not with the host it could not reach.

    The retained group's sandbox manager cannot be hydrated, so the terminals are not
    resumed now; the durable marker stays set for the reaper's next pass.
    """
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError

    sandbox_manager = _TerminalSessionSandboxManager()

    async def unreachable(_sandbox: dict[str, Any]) -> None:
        raise SandboxManagerError(503, "The shared chat supervisor is temporarily unavailable.")

    monkeypatch.setattr(sandbox_manager, "register_shared_sandbox", unreachable)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        job_id = await _create_job(client)
        _attach_shared_workspace(store, job_id)
        store.jobs[job_id]["current_attempt_id"] = 100
        response = await client.post(f"/v1/agent/jobs/{job_id}/cancel")

    assert response.status_code == 200, response.text
    assert response.json()["state"] == "cancelled"
    assert response.json()["cancel_requested"] is True
    assert sandbox_manager.calls == []
    assert store.jobs[job_id]["terminal_resume_pending"] is True, "left for the reaper"


async def test_worker_flow_claim_event_finish(client: AsyncClient, store: FakeStorage):
    """The worker path is claim → token → event → fenced finish."""
    job_id = await _create_job(client)

    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    assert claim.status_code == 200
    body = claim.json()
    assert body["job_id"] == job_id
    token = body["worker_token"]
    auth = {"Authorization": f"Bearer {token}"}

    beat = await client.post(f"/v1/agent/worker/jobs/{job_id}/heartbeat", json={}, headers=auth)
    assert beat.status_code == 200
    assert beat.json()["cancel_requested"] is False

    event = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json=_events({"event_type": "message", "payload": {"text": "hello"}}),
        headers=auth,
    )
    assert event.status_code == 201
    assert event.json()["event_ids"] == [1]

    # The owner can read the event back. Git changes remain in the retained
    # workspace and are never uploaded as a per-turn worker artifact.
    events = await client.get(f"/v1/agent/jobs/{job_id}/events")
    assert [event["event_type"] for event in events.json()["events"]] == ["message"]
    assert events.json()["next_cursor"] == 1

    finish = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish",
        json={"state": "succeeded"},
        headers=auth,
    )
    assert finish.status_code == 200
    assert store.jobs[job_id]["state"] == "succeeded"


async def test_worker_residency_establish_uses_the_token_attempt_fence(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """The API must not substitute a same-host current attempt for its caller."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    calls: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []

    async def establish_residency(**kwargs: Any) -> dict[str, Any]:
        calls.append(dict(kwargs))
        return {
            "thread_id": store.jobs[job_id]["thread_id"],
            "sandbox_id": "asbx_test",
            "generation": 7,
            "establishing_attempt_id": kwargs["attempt_id"],
            "user_id": _OWNER,
            "model": store.jobs[job_id]["model"],
            "runtime": store.jobs[job_id]["runtime"],
            "model_connection_id": CONNECTION_ID,
        }

    async def record_shared_thread_residency(**kwargs: Any) -> bool:
        records.append(dict(kwargs))
        return True

    monkeypatch.setattr(store, "establish_residency", establish_residency, raising=False)
    monkeypatch.setattr(
        store, "record_shared_thread_residency", record_shared_thread_residency, raising=False
    )
    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/residency",
        json={
            "sandbox_id": "asbx_test",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
        },
        headers=auth,
    )

    assert response.status_code == 200, response.text
    assert response.json()["generation"] == 7
    # The process's MCP credential names this residency, not the attempt.
    assert parse_residency_mcp_token(response.json()["mcp_credential"]) == {
        "thread_id": store.jobs[job_id]["thread_id"],
        "residency_generation": 7,
    }
    assert calls[0]["attempt_id"] == 100
    assert calls[0]["lease_generation"] == 1
    assert calls[0]["thread_id"] == store.jobs[job_id]["thread_id"]
    assert calls[0]["host"] == "runner-test"
    assert records == [
        {
            "thread_id": store.jobs[job_id]["thread_id"],
            "attempt_id": 100,
            "lease_generation": 1,
            "sandbox_id": "asbx_test",
            "residency_generation": 7,
        }
    ]


async def test_retained_lifecycle_writes_echo_every_generation_fence(
    client: AsyncClient, store: FakeStorage
):
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}

    process = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/process",
        json={
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
            "process_generation": 4,
        },
        headers=auth,
    )
    admitted = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/admit",
        json={
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
        },
        headers=auth,
    )
    settled = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/settle",
        json={
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
            "context_status": "live",
            "native_session_id": "native-one",
        },
        headers=auth,
    )

    assert process.status_code == 200, process.text
    assert admitted.status_code == 200, admitted.text
    assert settled.status_code == 200, settled.text
    assert store.sandbox_processes == [
        {
            "thread_id": store.jobs[job_id]["thread_id"],
            "attempt_id": 100,
            "lease_generation": 1,
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
            "process_generation": 4,
        }
    ]
    assert store.sandbox_admissions == [
        {
            "thread_id": store.jobs[job_id]["thread_id"],
            "job_id": job_id,
            "attempt_id": 100,
            "lease_generation": 1,
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
        }
    ]
    assert store.sandbox_settlements == [
        {
            "thread_id": store.jobs[job_id]["thread_id"],
            "attempt_id": 100,
            "lease_generation": 1,
            "sandbox_generation": 3,
            "activation_generation": 7,
            "residency_generation": 11,
            "job_id": job_id,
            "context_status": "live",
            "native_session_id": "native-one",
            "base_sha": None,
            "idle_timeout_seconds": 1800.0,
        }
    ]


async def test_marking_a_group_running_pushes_its_ssh_state_as_it_is_now(
    client: AsyncClient, store: FakeStorage, monkeypatch
):
    """A change made while the group started reached no push; this one reaches it.

    The claim's SSH state was read before the group was reserved, and an
    owner's change only looks for running groups. Once the group is running,
    every later change finds it, and this push covers the ones before.
    """
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    thread_id = _thread_of(store, job_id)
    pushes: list[tuple[Any, dict[str, Any]]] = []

    async def push(storage: Any, **kwargs: Any) -> None:
        pushes.append((storage, kwargs))

    async def mark_thread_sandbox_running(**kwargs: Any) -> dict[str, Any] | None:
        if not store._fenced(kwargs["attempt_id"], kwargs["lease_generation"]):
            return None
        return {
            "thread_id": kwargs["thread_id"],
            "sandbox_id": "asbx_test",
            "generation": kwargs["sandbox_generation"],
            "host": "runner-test",
            "container_id": kwargs["container_id"],
            "container_name": "freeinference-test",
            "runtime_id": "claude-code",
            "execution_profile": "trusted-v1",
            "state": "running",
            "context_status": kwargs["context_status"],
            "activation_generation": kwargs["activation_generation"],
            "process_generation": 0,
        }

    monkeypatch.setattr(worker, "push_ssh_access", push, raising=False)
    monkeypatch.setattr(
        store, "mark_thread_sandbox_running", mark_thread_sandbox_running, raising=False
    )
    body = {
        "sandbox_generation": 3,
        "activation_generation": 7,
        "container_id": "container-test",
        "context_status": "new",
    }

    running = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/running", json=body, headers=auth
    )

    assert running.status_code == 200, running.text
    assert pushes == [(store, {"thread_ids": [thread_id]})]

    # A superseded attempt confirms nothing, and so pushes nothing.
    store.live_fence = (101, 2)
    lost = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/sandbox/running", json=body, headers=auth
    )

    assert lost.status_code == 409, lost.text
    assert len(pushes) == 1


async def test_shared_abandon_releases_the_exact_residency(store: FakeStorage, monkeypatch):
    """A pre-admission process failure must not leave its residency open."""

    app = _build_app(store)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        job_id = await _create_job(client)
        claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
        auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}

        job = store.jobs[job_id]
        sandbox = {
            "thread_id": job["thread_id"],
            "sandbox_id": "asbx_shared",
            "generation": 3,
            "host": "runner-a",
            "container_id": "container-shared",
            "container_name": "freeinference-shared",
            "runtime_id": "claude-code",
            "runtime_version": "2.1.220",
            "sandbox_image_digest": "sha256:shared",
            "execution_profile": "trusted-v1",
            "state": "stopping",
            "context_status": "new",
            "activation_generation": 7,
            "process_generation": 4,
            "origin_thread_id": job["thread_id"],
            "resident_state": "stopped",
            "residency_generation": 11,
            "resident_slot_id": 0,
            "resident_slot_capacity": 8,
        }
        releases: list[tuple[str, int, str]] = []

        async def abandon_thread_sandbox(**kwargs: Any) -> dict[str, Any]:
            assert kwargs["attempt_id"] == 100
            assert kwargs["lease_generation"] == 1
            return sandbox

        async def release_residency(*, thread_id: str, generation: int, host: str) -> bool:
            releases.append((thread_id, generation, host))
            return True

        monkeypatch.setattr(
            store,
            "abandon_thread_sandbox",
            abandon_thread_sandbox,
            raising=False,
        )
        monkeypatch.setattr(store, "release_residency", release_residency)

        response = await client.post(
            f"/v1/agent/worker/jobs/{job_id}/sandbox/abandon",
            json={
                "sandbox_generation": 3,
                "activation_generation": 7,
                "lost": False,
                "detail": "process failed before admission",
            },
            headers=auth,
        )

    assert response.status_code == 200, response.text
    assert releases == [(job["thread_id"], 11, "runner-a")]


async def test_worker_api_bounds_oversized_events_without_failing_or_duplicating_the_turn(
    client: AsyncClient, store: FakeStorage
):
    """A runner can upload a large event; the API stores a labelled preview."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    payload = {"tool_use_id": "tool-1", "content": "image data " * 100_000}
    body = _events({"event_type": "tool_result", "payload": payload})
    path = f"/v1/agent/worker/jobs/{job_id}/events:batch"
    first = await client.post(path, json=body, headers=auth)
    replay = await client.post(path, json=body, headers=auth)
    assert first.status_code == replay.status_code == 201
    assert first.json()["event_ids"] == replay.json()["event_ids"]
    assert len(store.events) == 1
    payload = store.events[0]["payload"]
    assert len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= 256 * 1024
    assert payload["truncated"] is True
    assert payload["tool_use_id"] == "tool-1"
    assert "truncated" in payload["content"]


async def test_lost_lease_maps_to_409_on_every_write_path(client: AsyncClient, store: FakeStorage):
    """Once the fence moves on, every remaining worker write returns 409."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}

    # The reaper hands ownership to a new attempt/generation.
    store.live_fence = (101, 2)

    events = f"/v1/agent/worker/jobs/{job_id}/events:batch"
    calls = [
        ("post", f"/v1/agent/worker/jobs/{job_id}/heartbeat", {}),
        ("post", events, _events({"event_type": "message"})),
        ("post", f"/v1/agent/worker/jobs/{job_id}/finish", {"state": "succeeded"}),
    ]
    for method, path, payload in calls:
        response = await getattr(client, method)(
            path, json=payload if payload is not None else {}, headers=auth
        )
        assert response.status_code == 409, path
        assert response.json()["detail"]["error"]["type"] == "lease_lost"


async def test_worker_token_is_required_and_scoped(client: AsyncClient):
    """Missing, malformed, and cross-job tokens are all rejected."""
    job_id = await _create_job(client)
    path = f"/v1/agent/worker/jobs/{job_id}/events:batch"
    body = _events({"event_type": "message"})

    missing = await client.post(path, json=body)
    assert missing.status_code == 401

    bad = await client.post(path, json=body, headers={"Authorization": "Bearer not-a-token"})
    assert bad.status_code == 401

    # A valid token minted for another job must not work here.
    foreign_token = mint_worker_token(job_id="ajob_other", attempt_id=1, lease_generation=1)
    wrong_job = await client.post(
        path, json=body, headers={"Authorization": f"Bearer {foreign_token}"}
    )
    assert wrong_job.status_code == 409


async def test_finish_rejects_non_terminal_state(client: AsyncClient):
    """A worker cannot 'finish' into a non-terminal state."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    response = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "running"}, headers=auth
    )
    assert response.status_code == 400


async def test_sse_resumes_from_last_event_id(client: AsyncClient, store: FakeStorage):
    """Last-Event-ID skips already-delivered events."""
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}
    texts = [{"event_type": "message", "payload": {"text": text}} for text in ("one", "two")]
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch", json=_events(*texts), headers=auth
    )
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    async with client.stream(
        "GET", f"/v1/agent/jobs/{job_id}/stream", headers={"Last-Event-ID": "1"}
    ) as response:
        body = "".join([chunk async for chunk in response.aiter_text()])

    assert '"text": "one"' not in body
    assert '"text": "two"' in body


async def test_missing_store_returns_503(store: FakeStorage):
    """Without a database the agent API reports 503 rather than crashing."""
    app = _build_app(None)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/v1/agent/jobs")
    assert response.status_code == 503


async def test_claim_requires_an_enrolled_host_identity(store: FakeStorage):
    """An ordinary customer cannot dequeue and read another tenant's job.

    Regression: claim_job takes the oldest queued job across all tenants and
    the response carries that job's repo, prompt, metadata, and a working
    capability token — so plain API-key auth here was a cross-tenant leak.
    """
    await store.conversation_commands.create_job(
        user_id="somebody-else",
        repo="private/repo",  # entitled below; the point here is the auth gate
        task_prompt="confidential task",
        runtime="claude-code",
        model="glm-5.1",
    )

    app = _build_app(store, role="pro", claim_auth=False)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        denied = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    assert denied.status_code in (401, 403)
    assert store.jobs[next(iter(store.jobs))]["state"] == "queued"

    app = _build_app(store, claim_auth=True)
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        allowed = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    assert allowed.status_code == 200
    assert allowed.json()["repo"] == "private/repo"


async def test_worker_cannot_inject_sse_frames_via_event_type(
    client: AsyncClient, store: FakeStorage
):
    """A newline in event_type must not break out of the SSE event field.

    Regression: event_type was interpolated raw into "event: {type}", so a
    worker could append a crafted type and inject arbitrary frames — including
    a fake job_finished — into the owner's live stream.
    """
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}

    rejected = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json=_events({"event_type": "message\nevent: job_finished\ndata: {}\n\nx", "payload": {}}),
        headers=auth,
    )
    assert rejected.status_code == 422

    # Belt and braces: a row that somehow carries a bad type still renders safely.
    store.events.append(
        {
            "id": 999,
            "job_id": job_id,
            "attempt_id": 100,
            "seq": 1,
            "event_type": "evil\nevent: job_finished\ndata: {}\n",
            "payload": {},
            "created_at": None,
        }
    )
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )
    async with client.stream("GET", f"/v1/agent/jobs/{job_id}/stream") as response:
        body = "".join([chunk async for chunk in response.aiter_text()])
    assert "event: evil" not in body
    assert "event: malformed" in body
    # The payload still *contains* the crafted text, but only JSON-escaped
    # inside a data field — it never starts a frame. Count frame boundaries,
    # not substrings: exactly one real job_finished frame was emitted.
    assert body.count("\n\nevent: job_finished") == 1
    assert "\nevent: job_finished" not in body.split("data: ", 1)[1].split("\n\n", 1)[0]


async def test_lease_ttl_is_capped_server_side(client: AsyncClient):
    """A worker cannot pick a lease long enough to outlive the reaper.

    Regression: lease_ttl_seconds had no upper bound, so a worker could claim
    with a decade-long lease. The reaper would never reclaim the job, making
    the attempt's capability token neither self-revoking nor cancellable.
    """
    await _create_job(client)
    response = await client.post(
        "/v1/agent/worker/claim",
        json={"worker_id": "w1", "lease_ttl_seconds": 99_999_999},
    )
    assert response.status_code == 422


async def test_terminal_stream_drains_beyond_one_page(client: AsyncClient, store: FakeStorage):
    """A finished job with multiple pages of backlog delivers every event.

    Regression: the terminal path drained exactly one extra page before
    emitting job_finished, so a client attaching to a finished job with a
    large backlog silently lost everything past the second page.
    """
    job_id = await _create_job(client)
    claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
    auth = {"Authorization": f"Bearer {claim.json()['worker_token']}"}

    # More than two pages (page size is 500).
    total = 1100
    for index in range(total):
        await store.attempt_commands.append_event(
            attempt_id=100,
            lease_generation=1,
            event_type="message",
            payload={"index": index},
        )
    await client.post(
        f"/v1/agent/worker/jobs/{job_id}/finish", json={"state": "succeeded"}, headers=auth
    )

    async with client.stream("GET", f"/v1/agent/jobs/{job_id}/stream") as response:
        body = "".join([chunk async for chunk in response.aiter_text()])

    assert body.count("event: message\n") == total
    assert f'"index": {total - 1}' in body
    assert "event: job_finished" in body
    tail = json.loads(body.split("event: job_finished\ndata: ")[1].split("\n")[0])
    assert tail["last_event_id"] == total


async def test_the_claim_hands_over_the_owners_connection_and_no_sandbox_grant(
    client: AsyncClient, store: FakeStorage
):
    """The runner gets its control token and the turn's connection; there is no grant.

    The runner's control token parses in this service's own namespace; the
    sandbox's CLI runs on the owner's provider key from the connection.
    """
    await _create_job(client)
    body = (await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})).json()
    assert "sandbox_token" not in body
    assert body["model_connection"]["connection_id"] == CONNECTION_ID

    from cloud_agent.tokens import SCOPE_FULL, parse_worker_token

    assert parse_worker_token(body["worker_token"])["scope"] == SCOPE_FULL


async def test_the_sandbox_credential_cannot_write_job_state(client: AsyncClient):
    """A credential leaked from inside the sandbox cannot poison the job.

    This is the payoff of running the runner outside the sandbox: the MCP
    credential a member's CLI holds (its residency's) opens the MCP relay, not
    event-log writes, terminal transitions, or lease renewal. The claim hands
    the sandbox nothing in the worker namespace: the ``mcp``-scoped token it
    used to carry got a 403 here, and the residency's credential is not a
    worker token at all, so it fails to parse and gets a 401.
    """
    job_id = await _create_job(client)
    body = (await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})).json()
    assert "mcp_token" not in body
    credential = mint_residency_mcp_token(thread_id=body["thread_id"], residency_generation=1)
    sandbox_auth = {"Authorization": f"Bearer {credential}"}

    for path, payload in (
        (f"/v1/agent/worker/jobs/{job_id}/events:batch", _events({"event_type": "message"})),
        (f"/v1/agent/worker/jobs/{job_id}/finish", {"state": "succeeded"}),
        (f"/v1/agent/worker/jobs/{job_id}/heartbeat", {}),
    ):
        response = await client.post(path, json=payload, headers=sandbox_auth)
        assert response.status_code == 401, path
        assert response.json()["detail"]["error"]["type"] == "unauthorized"

    # The runner's own token still works.
    runner_auth = {"Authorization": f"Bearer {body['worker_token']}"}
    ok = await client.post(
        f"/v1/agent/worker/jobs/{job_id}/events:batch",
        json=_events({"event_type": "message", "payload": {}}),
        headers=runner_auth,
    )
    assert ok.status_code == 201


async def test_the_claim_carries_a_read_only_clone_credential(store: FakeStorage):
    """Checkout stays read-only, and no GitHub token for the sandbox is minted at all."""
    from cloud_agent.api.deps import get_agent_app_credentials

    asked: list[dict[str, Any]] = []

    class FakeApp:
        async def token_for(self, repo: str, **kwargs: Any) -> str:
            asked.append({"repo": repo, **kwargs})
            return "ghs_clone_only"

    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: FakeApp()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await _create_job(client)
        claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})

    assert claim.json()["clone_token"] == "ghs_clone_only"
    assert asked == [
        {
            "repo": claim.json()["repo"],
            "permissions": {"contents": "read"},
            "repository_scoped": True,
        }
    ]
    # git and gh in the sandbox hold the residency's relay placeholder instead.
    assert "github_token" not in claim.json()


async def test_an_uninstalled_app_hands_the_job_over_without_a_credential(
    store: FakeStorage,
):
    """A settled "not installed here" must not block the job.

    A public repository clones anonymously, and a private one fails with a
    message the owner can act on — which retrying would not improve.
    """
    from cloud_agent.api.deps import get_agent_app_credentials
    from cloud_agent.source_control.github_app import AppNotInstalled

    class UninstalledApp:
        async def token_for(self, repo: str, **kwargs: Any) -> str:
            raise AppNotInstalled(f"no App installation covers {repo}", status=404)

    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: UninstalledApp()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        job_id = await _create_job(client)
        claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})

    assert claim.status_code == 200
    assert claim.json()["job_id"] == job_id
    assert claim.json()["clone_token"] is None
    assert "github_token" not in claim.json()


async def test_a_transient_credential_error_is_retryable_not_terminal(store: FakeStorage):
    """GitHub having a bad minute must not permanently fail someone's job.

    Handing the runner a null token here sends it off to clone anonymously,
    fail on a private repository, and mark the job *terminally* failed.
    Abandoning the attempt instead is the retryable path: the lease expires
    unheartbeated and the reaper requeues it.
    """
    from cloud_agent.api.deps import get_agent_app_credentials

    class FlakyApp:
        async def token_for(self, repo: str, **kwargs: Any) -> str:
            raise TimeoutError("api.github.com timed out")

    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: FlakyApp()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        await _create_job(client)
        claim = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})

    assert claim.status_code == 503, "a null token here would terminally fail the job"
    # And the claim is handed back, not merely left to lapse. A lapsed lease
    # still spends a retry, so an outage lasting three claim cycles would fail
    # the job outright — the outcome this path exists to avoid, only slower.
    assert store.released, "the attempt must be returned to the queue"
    assert store.jobs[store.released[0][0]]["state"] == "queued"


async def test_an_unentitled_repo_is_refused_at_creation(client: AsyncClient):
    """The requester picks the repo; the platform supplies the GitHub authority.

    Without this check the two combine into a confused deputy: name any
    repository the App can reach, and read it back through your own job's
    events and retained workspace browser.
    """
    response = await client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {"repo": "someone-else/private", "task_prompt": "exfiltrate", "model": "m"}
        ),
    )

    assert response.status_code == 403
    assert "repo_not_allowed" in response.text


async def test_an_unentitled_row_gets_no_credential_and_does_not_block_the_next_job(
    store: FakeStorage,
):
    """A row written before the check existed must not yield a token now.

    The refusal is definitive: it ends that oldest job, so it cannot block the next.
    """
    from cloud_agent.api.deps import get_agent_app_credentials

    minted: list[str] = []

    class FakeApp:
        async def token_for(self, repo: str, **kwargs: Any) -> str:
            minted.append(repo)
            return "ghs_clone_only"

    # Straight into the store, bypassing the API — the shape a pre-existing row has.
    denied = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="someone-else/private",
        task_prompt="legacy",
        runtime="claude-code",
        model="m",
    )
    ready = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="o/n",
        task_prompt="ready",
        runtime="claude-code",
        model="m",
    )

    app = _build_app(store)
    app.dependency_overrides[get_agent_app_credentials] = lambda: FakeApp()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        refused = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})
        assert refused.status_code == 403
        assert minted == [], "no credential may be minted for an unentitled repo"
        # A definitive refusal ends the oldest job so it cannot monopolize claims.
        assert store.released == []
        assert store.jobs[denied["id"]]["state"] == "failed"
        accepted = await client.post("/v1/agent/worker/claim", json={"worker_id": "w1"})

    assert accepted.status_code == 200
    assert accepted.json()["job_id"] == ready["id"]
    assert minted == ["o/n"]
