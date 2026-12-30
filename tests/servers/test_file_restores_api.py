"""Putting a chat's files back: what its owner may ask, and what is recorded of it."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import FakeStorage
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (  # noqa: F401 - shared pytest fixtures
    _api_key_secret,
    _attach_shared_workspace,
    _build_app,
    _claim_body,
    _create_job,
)
from tests.support.start_fences import fenced

from cloud_agent.domain.file_restores import NOT_DONE, UNKNOWN, BegunRestore, asked_at
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent_shared.contract.manager_files import (
    COMPARE_FILES,
    RESTORE_FILES,
    SAVE_FILE,
    RestoreRequest,
)
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP
from cloud_agent_shared.contract.manager_workspaces import RUNS_NOT_ENDED
from cloud_agent_shared.shared_protocol import LOST_RUN_CLEANUP_CAPABILITY

pytestmark = pytest.mark.asyncio

POINT, BEFORE = "0123456789abcdef", "fedcba9876543210"
_REQUEST = "request-0123456789"
#: Later than any request of a test, in microseconds.
_LATER = 1 << 62
_CHANGES = {
    "returns": {"count": 0, "paths": []},
    "changes": {"count": 1, "paths": ["a.py"]},
    "goes": {"count": 2, "paths": ["b.py", "c.py"]},
    "left_alone": {"count": 0, "paths": []},
}
_DONE = {**_CHANGES, "before": BEFORE, "now": POINT, "repeated": False, "unequal": []}


class _Restores:
    """The store's restores, in memory."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.told: list[str] = []
        self.asked_twice: set[str] = set()
        self.outdated = False

    async def begin(self, *, restore_id: str, **row: Any) -> BegunRestore:
        if restore_id in self.rows:
            self.asked_twice.add(restore_id)
        else:
            self.rows[restore_id] = {
                "id": restore_id,
                **row,
                "turn_no": 1,
                "before_point": None,
                "result": None,
                "requested_at": datetime.now(UTC),
                "finished_at": None,
            }
        return BegunRestore(self.rows[restore_id], self.outdated)  # type: ignore[arg-type]

    async def drop(self, *, restore_id: str) -> None:
        if restore_id not in self.asked_twice:
            del self.rows[restore_id]

    async def finish(self, *, restore_id: str, thread_id: str, told: bool, **done: Any) -> Any:
        assert thread_id
        if self.rows[restore_id]["finished_at"]:
            return self.rows[restore_id]
        self.rows[restore_id] |= {**done, "finished_at": datetime.now(UTC)}
        if told:
            self.told.append(restore_id)
        return self.rows[restore_id]

    async def close_unanswered(self, *, thread_id: str, since: int, until: int) -> None:
        assert thread_id
        for row in self.rows.values():
            if row["finished_at"] is None and asked_at(row) <= until:  # type: ignore[arg-type]
                error = NOT_DONE if asked_at(row) > since else UNKNOWN  # type: ignore[arg-type]
                row |= {"result": {"error": error}, "finished_at": datetime.now(UTC)}

    async def get(self, *, restore_id: str, sandbox_id: str) -> Any:
        row = self.rows.get(restore_id)
        return row if row and row["sandbox_id"] == sandbox_id else None

    async def newest(self, *, sandbox_id: str, limit: int) -> list[Any]:
        rows = [row for row in self.rows.values() if row["sandbox_id"] == sandbox_id]
        rows = [row for row in rows if (row["result"] or {}).get("error") != NOT_DONE]
        return list(reversed(rows))[:limit]


class _Host(AnswersCalls):
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.answer: dict[str, Any] | SandboxManagerError = _DONE
        self.unreachable: SandboxManagerError | None = None

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    @answers(REGISTER_GROUP)
    async def registered(self, asked: Asked) -> dict[str, Any]:
        if self.unreachable is not None:
            raise self.unreachable
        return await super().register(asked)

    def _answered(self, *call: str) -> dict[str, Any]:
        self.calls.append(call)
        if isinstance(self.answer, SandboxManagerError):
            raise self.answer
        return self.answer

    @answers(COMPARE_FILES)
    async def compare_files(self, asked: Asked) -> dict[str, Any]:
        return self._answered("compare", asked.workspace_id, asked.path["point"])

    @answers(SAVE_FILE)
    async def write_file(self, asked: Asked) -> Any:
        self.calls.append(("write", asked.workspace_id, asked.in_query.path))
        return {"kind": "file", "path": asked.in_query.path}

    @answers(RESTORE_FILES)
    async def restore_files(self, asked: Asked) -> dict[str, Any]:
        assert asked.request.asked_at > 0
        point, request_id = asked.path["point"], asked.request.request_id
        return self._answered("restore", asked.workspace_id, point, request_id)


class _Page:
    """An owner's chat whose first turn has a saved state."""

    def __init__(self, client: AsyncClient, store: FakeStorage, host: _Host, job_id: str) -> None:
        self.client, self.store, self.host, self.job_id = client, store, host, job_id
        self.workspace_id = _attach_shared_workspace(store, job_id)
        self.job = store.jobs[job_id]
        self.job["files_point"] = POINT
        self.restores: _Restores = store.file_restores  # type: ignore[attr-defined]

    async def restore(self, request_id: str = _REQUEST, **body: Any) -> Any:
        return await self.client.post(
            f"/v1/agent/jobs/{self.job_id}/files/restore",
            json={"request_id": request_id, **body},
        )

    async def preview(self, **params: Any) -> Any:
        return await self.client.get(f"/v1/agent/jobs/{self.job_id}/files/restore", params=params)

    async def listed(self) -> list[dict[str, Any]]:
        answer = await self.client.get(f"/v1/agent/jobs/{self.job_id}/files/restores")
        assert answer.status_code == 200
        return answer.json()["restores"]


@pytest.fixture()
async def page(monkeypatch: pytest.MonkeyPatch):
    store, host = FakeStorage(), _Host()
    store.file_restores = _Restores()  # type: ignore[attr-defined]
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: host)
    async with AsyncClient(
        transport=ASGITransport(app=_build_app(store)), base_url="http://t"
    ) as client:
        yield _Page(client, store, host, await _create_job(client))


def _type(answer: Any) -> str:
    return answer.json()["detail"]["error"]["type"]


async def test_a_preview_changes_nothing(page: _Page) -> None:
    page.host.answer = _CHANGES
    answer = await page.preview()
    assert (answer.status_code, answer.json()) == (200, _CHANGES)
    assert page.host.calls == [("compare", page.workspace_id, POINT)]
    assert await page.listed() == []


async def test_a_restore_is_recorded_and_its_repeat_is_not_asked_again(page: _Page) -> None:
    answer = await page.restore()
    assert answer.status_code == 200
    done = answer.json()
    assert (done["job_id"], done["turn_no"], done["reverses"]) == (page.job_id, 1, None)
    assert (done["complete"], done["reversible"]) == (True, True)
    assert done["changes"]["goes"] == {"count": 2, "paths": ["b.py", "c.py"]}
    assert (await page.restore()).json() == done
    assert await page.listed() == [done]
    assert page.host.calls == [("restore", page.workspace_id, POINT, _REQUEST)]
    assert page.restores.told == [_REQUEST]


async def test_a_restore_can_be_undone(page: _Page) -> None:
    await page.restore()
    page.host.answer = _CHANGES
    assert (await page.preview(reverses=_REQUEST)).status_code == 200
    page.host.answer = _DONE
    undone = await page.restore("request-9876543210", reverses=_REQUEST)
    assert (undone.status_code, undone.json()["reverses"]) == (200, _REQUEST)
    assert [call[2] for call in page.host.calls] == [POINT, BEFORE, BEFORE]


async def test_agents_are_not_told_of_a_restore_that_changed_nothing(page: _Page) -> None:
    page.host.answer = {"before": BEFORE, "now": BEFORE}
    assert (await page.restore()).json()["complete"] is True
    assert page.restores.told == []


@pytest.mark.parametrize(
    ("answer", "status", "type", "said"),
    [
        ({"error": "unknown_point", "before": None}, 409, "files_no_longer_saved", "no longer"),
        (
            {"error": "not_writable", "path": "a/b", "before": None},
            409,
            "files_not_restored",
            "the folder a/b belongs to another user. Its owner or an admin has to",
        ),
        ({"error": "not_opened", "before": None}, 409, "files_not_restored", "Try again."),
        ({"error": "damaged", "before": None}, 409, "files_not_restored", "could not be compared"),
        (
            {"error": "earlier_restore", "before": BEFORE},
            409,
            "files_not_restored",
            "An earlier restore",
        ),
        (SandboxManagerError(409, "a run goes on"), 409, "workspace_unavailable", "a run goes on"),
    ],
)
async def test_a_refused_restore_leaves_no_record(
    page: _Page, answer: Any, status: int, type: str, said: str
) -> None:
    page.host.answer = answer
    refused = await page.restore()
    assert (refused.status_code, _type(refused)) == (status, type)
    assert said in refused.json()["detail"]["error"]["message"]
    assert page.restores.rows == {}


@pytest.mark.parametrize(
    "failure",
    [
        SandboxManagerError(503, "no answer", answered=False),
        SandboxManagerError(500, "a fault"),
        {"error": "failed", "path": None, "before": None},
    ],
)
async def test_a_restore_whose_answer_never_came_stays_and_can_be_asked_again(
    page: _Page, failure: Any
) -> None:
    page.host.answer = failure
    assert (await page.restore()).status_code == 503
    (row,) = await page.listed()
    assert (row["finished_at"], row["complete"], row["reversible"]) == (None, False, False)
    # A refusal of the repeat says nothing about the first request, which may still go on.
    page.host.answer = SandboxManagerError(409, "busy")
    assert (await page.restore()).status_code == 409
    assert len(await page.listed()) == 1
    page.host.answer = _DONE
    assert (await page.restore()).json()["complete"] is True


async def test_an_unanswered_restore_is_not_done_after_something_else_was(page: _Page) -> None:
    page.host.answer = SandboxManagerError(500, "a fault")
    await page.restore()
    page.restores.outdated = True
    page.host.answer = _DONE
    assert _type(await page.restore()) == "restore_outdated"
    assert len(page.host.calls) == 1


async def test_a_later_restore_brings_the_end_of_an_unanswered_one(page: _Page) -> None:
    page.host.answer = SandboxManagerError(503, "no answer", answered=False)
    await page.restore()
    page.host.answer = {**_DONE, "ended_restores": [{"id": _REQUEST, **_DONE, "before": POINT}]}
    assert (await page.restore("request-9876543210")).status_code == 200
    later, earlier = await page.listed()
    assert (earlier["id"], earlier["complete"], earlier["reversible"]) == (_REQUEST, True, True)
    assert page.restores.rows[_REQUEST]["before_point"] == POINT
    assert "ended_restores" not in page.restores.rows[later["id"]]["result"]
    assert page.restores.told == [_REQUEST, later["id"]]


@pytest.mark.parametrize("known", [True, False])
async def test_a_later_restore_closes_an_unanswered_one_that_its_host_never_did(
    page: _Page, known: bool
) -> None:
    page.host.answer = SandboxManagerError(503, "no answer", answered=False)
    await page.restore()
    asked = asked_at(page.restores.rows[_REQUEST])  # type: ignore[arg-type]
    heard = {"since": asked - known, "until": asked}
    page.host.answer = {**_DONE, "ended_restores": [], "heard": heard}
    assert (await page.restore("request-9876543210")).status_code == 200
    later, *earlier = await page.listed()
    assert (later["complete"], later["unknown"]) == (True, False)
    # Of one from before the time that its host knows, the page says that nobody can tell.
    assert [(row["id"], row["unknown"]) for row in earlier] == [(_REQUEST, True)][known:]
    assert _type(await page.restore()) == "restore_outdated"


async def test_the_host_is_told_when_a_restore_was_first_asked_for() -> None:
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(200, json=_DONE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as http:
        client = SandboxManagerClient("http://sandbox-manager", "secret", client=http)
        asked = RestoreRequest(request_id=_REQUEST, asked_at=5)
        await client.send(RESTORE_FILES, asked, workspace_id="athr_1", point=POINT)
    body = RestoreRequest.model_validate_json(sent[0].content)
    assert (body.request_id, body.asked_at) == (_REQUEST, 5)


async def test_a_request_that_its_host_finds_too_late_is_refused(page: _Page) -> None:
    page.host.answer = {"error": "outdated", "path": None, "before": None}
    assert _type(await page.restore()) == "restore_outdated"
    assert page.restores.rows == {}


async def test_the_next_run_brings_the_end_of_an_unanswered_restore(page: _Page) -> None:
    page.host.answer = SandboxManagerError(503, "no answer", answered=False)
    await page.restore()
    # The stand-in workspace has too few fields for a claim's answer.
    workspace = page.job.pop("thread_sandbox")
    claimed = await page.client.post("/v1/agent/worker/claim", json=_claim_body())
    page.job["thread_sandbox"] = workspace
    admitted = await page.client.post(
        f"/v1/agent/worker/jobs/{page.job_id}/sandbox/admit",
        json={
            "sandbox_generation": 1,
            "activation_generation": 1,
            "residency_generation": 1,
            "files_point": POINT,
            "files_restores": [{"id": _REQUEST, "before": BEFORE, **_CHANGES}],
            "files_restores_heard": {"since": 1, "until": _LATER},
        },
        headers={"Authorization": f"Bearer {claimed.json()['worker_token']}"},
    )
    assert admitted.status_code == 200, admitted.text
    (row,) = await page.listed()
    assert (row["complete"], row["reversible"], row["changes"]) == (True, True, _CHANGES)
    assert page.restores.told == [_REQUEST]


async def test_a_restore_that_was_cut_short_can_be_undone(page: _Page) -> None:
    page.host.answer = {"error": "no_space", "path": None, "before": BEFORE}
    cut = (await page.restore()).json()
    assert (cut["complete"], cut["reversible"]) == (False, True)
    assert page.restores.told == [_REQUEST]


async def test_what_cannot_be_asked(page: _Page) -> None:
    assert (await page.restore("short")).status_code == 422
    assert _type(await page.restore(reverses="unknown")) == "not_found"
    assert _type(await page.preview(reverses="unknown")) == "not_found"
    await page.restore()
    # Another restore under a request's id is not taken for its repeat.
    assert _type(await page.restore(reverses=_REQUEST)) == "request_id_used"
    page.job["files_point"] = None
    assert _type(await page.preview()) == "files_not_saved"
    assert _type(await page.restore()) == "files_not_saved"
    page.job["user_id"] = "someone-else"
    for answer in (await page.preview(), await page.restore()):
        assert answer.status_code == 404
    assert len(page.host.calls) == 1


async def test_a_repeat_is_answered_while_the_next_run_works(page: _Page) -> None:
    done = (await page.restore()).json()
    page.store.thread_files_readiness[page.workspace_id] = False
    again = await page.restore()
    assert (again.status_code, again.json()) == (200, done)


async def test_a_repeat_is_answered_while_the_server_cannot_be_reached(page: _Page) -> None:
    done = (await page.restore()).json()
    page.host.unreachable = SandboxManagerError(503, "no answer", answered=False)
    again = await page.restore()
    assert (again.status_code, again.json()) == (200, done)
    assert (await page.restore("request-of-another-restore")).status_code == 503
    assert [call[0] for call in page.host.calls] == ["restore"]


async def test_a_restore_waits_for_a_run_of_any_chat_of_the_files(page: _Page) -> None:
    page.store.thread_files_readiness[page.workspace_id] = False
    assert _type(await page.restore()) == "workspace_not_ready"
    assert page.host.calls == []


async def test_a_chat_that_lost_its_session_is_told_when_its_run_has_not_ended_yet(
    page: _Page,
) -> None:
    page.store.advertised_capabilities.add(LOST_RUN_CLEANUP_CAPABILITY)
    page.job["thread_sandbox"]["context_status"] = "lost"
    for said, code, type in (
        ("this waits for the workspace's runs to end", None, "files_in_use"),
        ("in other words", RUNS_NOT_ENDED.code, "files_in_use"),
        ("the sandbox has just stopped", "transition", "workspace_unavailable"),
    ):
        page.host.answer = SandboxManagerError(409, said, code=code)
        refused = await page.restore()
        assert (refused.status_code, _type(refused)) == (409, type)
        assert page.restores.rows == {}
    page.host.answer = _DONE
    assert (await page.restore()).status_code == 200


async def test_a_host_that_would_leave_a_lost_run_going_restores_nothing(page: _Page) -> None:
    page.job["thread_sandbox"]["context_status"] = "lost"
    assert _type(await page.restore()) == "workspace_not_ready"
    assert page.host.calls == []
    page.job["thread_sandbox"]["context_status"] = "live"
    assert (await page.restore()).status_code == 200


async def test_a_lost_chats_files_can_be_changed_and_no_terminal_opened(page: _Page) -> None:
    """The storage asks for an intact session for a terminal alone."""
    page.store.advertised_capabilities.add(LOST_RUN_CLEANUP_CAPABILITY)
    page.job["thread_sandbox"]["context_status"] = "lost"
    page.store.thread_workspace_readiness[page.workspace_id] = False
    url = f"/v1/agent/jobs/{page.job_id}"
    assert (await page.restore()).status_code == 200
    saved = await page.client.put(f"{url}/files?path=a.py", json={"content": "x"})
    assert saved.status_code == 200
    opened = await page.client.post(f"{url}/terminals", json={"rows": 24, "cols": 80})
    assert (opened.status_code, _type(opened)) == (409, "workspace_not_ready")
    assert [call[0] for call in page.host.calls] == ["restore", "write"]
