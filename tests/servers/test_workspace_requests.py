"""What each request about a chat's workspace does, step by step, and what it is answered.

Files, Git, terminals, downloads, restores and a chat's environment all reach the chat's sandbox on
its host. Each situation here is one state of a chat, its access and its host. Each request is sent
to the main listener in it, with the real client of the Sandbox Manager and a host that answers for
itself. What the listener reads, asks GitHub, counts, sends to the host and logs is compared, in
order, with ``tests/fixtures/workspace_requests``. The records say what happens, whether or not it
is right: a change shows its effect as a diff of them.

To write them again after an intended change::

    WRITE_WORKSPACE_REQUESTS=1 uv run pytest tests/servers/test_workspace_requests.py

The real store decides whether a start is counted (``tests/integration/storage``).
"""

from __future__ import annotations

import contextlib
import difflib
import inspect
import json
import logging
import os
import re
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple
from urllib.parse import unquote

import httpx
import pytest
from tests.servers.test_file_restores_api import _DONE, _REQUEST, POINT, _Restores
from tests.support.fake_storage import _MCP_ENCRYPTION_KEY, _OWNER, _TERM_LIMITS, FakeStorage
from tests.support.jobs import _FakeOwners, _terminal_session_descriptor
from tests.support.owners import use_session_secret
from tests.support.services import use_services

from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory, get_storage
from cloud_agent.api.services import ApiServices
from cloud_agent.app import create_app
from cloud_agent.application.models import subscriptions
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent.sandbox_manager import (
    sandbox_manager_client,
    sandbox_manager_pool,
    sandbox_manager_routing,
)
from cloud_agent.source_control import entitlement
from cloud_agent.source_control.entitlement import RepoAccessUnavailable
from cloud_agent_shared.contract.manager_workspaces import REPOSITORY_CLOSED
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentScripts
from cloud_agent_shared.kept_logins import encode_login
from cloud_agent_shared.sandbox_restore import START_FENCE_HEADER
from cloud_agent_shared.subscriptions import subscription_source_id

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from fastapi import FastAPI

    from cloud_agent.domain.sandbox_group import TerminalControlRoute

pytestmark = pytest.mark.asyncio

_RECORDS = Path(__file__).resolve().parents[1] / "fixtures/workspace_requests"
_WRITING = bool(os.environ.get("WRITE_WORKSPACE_REQUESTS"))
_REWRITE = f"WRITE_WORKSPACE_REQUESTS=1 uv run pytest tests/servers/{Path(__file__).name}"

_HOST = "runner-a"
_BINDING = "bind"
_MISSING = "shared chat workspace is not materialized"
_NOT_COUNTED = {"moved", "host_revoked"}


class _Request(NamedTuple):
    method: str
    path: str
    params: dict[str, str] | None = None
    body: dict[str, Any] | None = None
    headers: dict[str, str] | None = None


_SIZE = {"rows": 24, "cols": 80}
_FILE = {"path": "{folder}/a.py"}
_REQUESTS = {
    "list the files": _Request("GET", "tasks/{job}/files"),
    "open a file": _Request("GET", "tasks/{job}/files", _FILE),
    "open a file to edit it": _Request("GET", "tasks/{job}/files", {**_FILE, "editing": "true"}),
    "save a file": _Request("PUT", "tasks/{job}/files", _FILE, {"content": "x"}),
    "show an image": _Request("GET", "tasks/{job}/files/image", _FILE),
    "download a file": _Request("GET", "tasks/{job}/files/download", _FILE),
    "list the screenshots": _Request("GET", "tasks/{job}/artifacts/images"),
    "download the workspace": _Request("GET", "tasks/{job}/workspace/archive"),
    "summarize the changes": _Request("GET", "tasks/{job}/git/metadata", {"changes_limit": "9"}),
    "show the changes": _Request("GET", "tasks/{job}/git"),
    "download a file as it was": _Request("GET", "tasks/{job}/git/file", _FILE),
    "preview a restore": _Request("GET", "tasks/{job}/files/restore"),
    "restore the files": _Request(
        "POST", "tasks/{job}/files/restore", {}, {"request_id": _REQUEST}
    ),
    "list the terminals": _Request("GET", "tasks/{job}/terminals"),
    "open a terminal": _Request("POST", "tasks/{job}/terminals", {}, _SIZE),
    "open a terminal with its stream": _Request("POST", "tasks/{job}/terminals/open", {}, _SIZE),
    "sign in in a terminal": _Request(
        "POST", "tasks/{job}/terminals", {}, {**_SIZE, "sign_in": True}
    ),
    "keep a sign-in": _Request("POST", "tasks/{job}/kept-sign-in"),
    "attach to a terminal": _Request("GET", "tasks/{job}/terminals/term_1/stream", {"after": "1"}),
    "type": _Request("POST", "tasks/{job}/terminals/term_1/input", {}, {"data": "bHMK"}),
    "resize a terminal": _Request("POST", "tasks/{job}/terminals/term_1/resize", {}, _SIZE),
    "close a terminal": _Request("DELETE", "tasks/{job}/terminals/term_1"),
    "start an action": _Request(
        "POST",
        "tasks/{job}/environment/actions/deploy/runs",
        headers={"Idempotency-Key": "first"},
    ),
    "start an action again": _Request(
        "POST",
        "tasks/{job}/environment/actions/deploy/runs",
        headers={"Idempotency-Key": "again"},
    ),
    "look at an action": _Request("GET", "environment-action-runs/run"),
    "stop an action": _Request("POST", "environment-action-runs/run/stop"),
    "prepare the environment": _Request("POST", "tasks/{job}/environment/retry"),
    "skip the start script": _Request("POST", "tasks/{job}/environment/skip-start"),
    "show the environment": _Request("GET", "tasks/{job}/environment"),
    "stop the turn": _Request("POST", "turns/{job}/cancel"),
}


class _Watched:
    """Notes each call that reaches one repository of the store, and passes it on."""

    def __init__(self, chat: _Chat, inner: Any, name: str = "") -> None:
        self._chat, self._inner, self._name = chat, inner, name

    def __getattr__(self, name: str) -> Any:
        value = getattr(self._inner, name)
        if not self._name:
            return _Watched(self._chat, value, name)
        if not inspect.iscoroutinefunction(value):
            return value

        async def call(*args: Any, **words: Any) -> Any:
            said = ""
            if name == "fence_workspace_start":
                said = f" of {words['host']}, generation {words['generation']}"
            elif name == "update_environment_action_run":
                said = f": {_text(args[2])}"
            self._chat.steps.append(f"store {self._name}.{name}{said}")
            return await value(*args, **words)

        return call


class _Environments:
    """The chat's environment, which has to be prepared, and one run of its action."""

    def __init__(self, store: FakeStorage) -> None:
        self._store = store
        scripts = EnvironmentScripts(setup_script="make").model_dump()
        self.bound = BoundEnvironment(binding_id=_BINDING, **scripts)
        self.run = {"id": "run", "binding_id": _BINDING, "terminal_id": None, "output": ""}

    async def require_binding_access(self, user_id: str, binding_id: str) -> None:
        await self._store.require_binding_access(user_id, binding_id)

    async def get_environment_binding(self, user_id: str, binding_id: str) -> BoundEnvironment:
        await self._store.require_binding_access(user_id, binding_id)
        return self.bound

    async def create_environment_action_run(self, *asked: str) -> dict[str, Any]:
        return {**self.run, "state": "starting", "created": asked[-1] == "first"}

    async def get_environment_action_run(self, _user: str, _run: str) -> dict[str, Any]:
        job_id = next(iter(self._store.jobs))
        return {**self.run, "state": "running", "terminal_id": "term_run", "job_id": job_id}

    async def update_environment_action_run(
        self, _user: str, _run: str, change: dict[str, Any]
    ) -> dict[str, Any]:
        return {**self.run, **change}

    async def record_environment_preparation(self, *_receipt: Any) -> None: ...

    async def request_skip_environment_start(self, *_asked: str) -> None: ...

    async def workspace_environment_view(self, _user: str, _thread: str) -> dict[str, Any]:
        return {"binding_id": _BINDING, "required": True, "steps": []}

    async def redact_environment_steps(self, _user: str, _binding: str, steps: Any) -> Any:
        return steps


class _Logins:
    async def keep_owner_login(self, **_login: Any) -> str:
        return "kept"


def _text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


class _Chat:
    """A project's chat whose turn is over, its owner's access to it, and its host."""

    def __init__(self) -> None:
        self.steps: list[str] = []
        self.store = FakeStorage()
        #: What GitHub says of a repository that is not open: ``refused`` or ``no answer``.
        self.github: dict[str, str] = {}
        #: The folder of the requests that name a file.
        self.folder = "api"
        self.route: dict[str, Any] = {}
        #: The group's state as the start is counted, when it is not the one that was read.
        self.state_at_start: str | None = None
        #: How the host answers a kind of request in place of doing it.
        self.host_says: dict[str, httpx.Response | Exception] = {}

    async def create(self) -> None:
        job = await self.store.create_job(
            user_id=_OWNER,
            repo=None,
            project_id="aproj_0123456789abcdef",
            thread_repositories=[
                {"repo": f"owner/{name}", "mount_path": name, "base_sha": "a" * 40, "ordinal": at}
                for at, name in enumerate(("api", "web"))
            ],
            task_prompt="Fix the shop",
            runtime="claude-code",
            model="glm-5.1",
        )
        self.job = self.store.jobs[job["id"]]
        self.thread_id = self.job["thread_id"]
        self.job.update(
            state="succeeded",
            project_name="Shop",
            environment_binding_id=_BINDING,
            files_point=POINT,
            thread_sandbox=self._sandbox(),
        )
        self.store.file_restores = _Restores()  # type: ignore[attr-defined]
        self.store.environments = _Environments(self.store)  # type: ignore[attr-defined]
        self.store.subscription_logins = _Logins()  # type: ignore[attr-defined]
        self.store.terminal_control_route = self._control_route  # type: ignore[method-assign]
        self.store.fence_workspace_start = self._count_start  # type: ignore[method-assign]

    def _sandbox(self) -> dict[str, Any]:
        return {
            "sandbox_id": "asbx_shop",
            "thread_id": self.thread_id,
            "origin_thread_id": self.thread_id,
            "host": _HOST,
            "generation": 3,
            "state": "stopped",
            "start_seq": 26,
            "runtime_id": "claude-code",
            "resident_slot_capacity": 4,
            "memory_limit": "4g",
            "cpu_limit": 2,
            "disk_limit_mib": 1024,
            "stop_timeout_seconds": 30,
            "group_members": [{"thread_id": self.thread_id, "resident_slot_id": 0}],
        }

    async def _control_route(self, *, job_id: str, user_id: str) -> TerminalControlRoute | None:
        read = await FakeStorage.terminal_control_route(self.store, job_id=job_id, user_id=user_id)
        return read and replace(read, **self.route)

    async def _count_start(self, *, host: str, **_group: Any) -> tuple[str, int | None]:
        state = self.state_at_start
        if state is None:
            state = "host_revoked" if self.route.get("host_revoked") else "stopped"
        return state, None if state in _NOT_COUNTED else 27

    def repository_is_open(self, repo: str, _env: Any = None) -> bool:
        said = self.github.get(repo, "open")
        self.steps.append(f"github {repo}: {said}")
        if said == "no answer":
            raise RepoAccessUnavailable("Repository access is temporarily unavailable.")
        return said == "open"

    def host_answers(self, request: httpx.Request) -> httpx.Response:
        path = unquote(request.url.path).replace(self.thread_id, "{chat}")
        waits = request.extensions["timeout"]["read"]
        said = [f"host {request.method} {path}", f"for {waits:g} s" if waits else "for any time"]
        if START_FENCE_HEADER in request.headers:
            said.insert(1, f"start {request.headers[START_FENCE_HEADER]}")
        if self.place is not None:
            said.append(f"in a place of {self.place}".replace(self.thread_id, "{chat}"))
        self.steps.append(", ".join(said))
        kind = _kind(path)
        if kind not in {"registration", "health", "resume"}:
            params = dict(request.url.params)
            if params:
                self.steps.append(f"  asks {_text(params)}")
            if request.content:
                self.steps.append(f"  sends {_text(_without_environment(request.content))}")
        answer = self.host_says.get(kind) or self.host_says.get("everything")
        if isinstance(answer, Exception):
            raise answer
        return answer or _served(request.method, path)

    place: str | None = None


def _without_environment(content: bytes) -> Any:
    body = json.loads(content)
    return {name: "..." if name == "environment" else value for name, value in body.items()}


def _kind(path: str) -> str:
    if path == "/health":
        return "health"
    if path.endswith("/register"):
        return "registration"
    if path.endswith("/terminals/resume"):
        return "resume"
    return "request"


_FRAME = b'event: exit\ndata: {"seq":2,"exit_code":0}\n\n'
_PICTURE = {
    "path": "a.py",
    "kind": "file",
    "content_base64": "aGk=",
    "media_type": "image/png",
    "size": 2,
}
_CHANGED = {"available": True, "revision": "a" * 64, "branch": "main", "changes": []}


async def _sent(content: bytes) -> AsyncIterator[bytes]:
    yield content


def _served(method: str, path: str) -> httpx.Response:
    """A host's answer to a request that it does."""
    _, _, what = path.removeprefix("/").partition("/")
    _, _, what = what.partition("/")
    prepared = {"binding_id": _BINDING, "container_id": "c1", "boot_id": "b1"}
    answers: dict[str, Any] = {
        "files": {"path": "", "kind": "directory", "entries": [], "writable": True},
        "files/image": _PICTURE,
        "files/bytes": _PICTURE,
        "artifacts/images": {"images": []},
        "git": _CHANGED,
        "git/file": _PICTURE,
        f"history/{POINT}": _DONE,
        f"history/{POINT}/restore": _DONE,
        "terminals": _terminal_session_descriptor(),
        "new-sign-in": {
            "changed": True,
            "content": encode_login(b'{"tokens": {}}'),
            "signed_in_at": 1,
        },
        "terminals/term_run/output": {**_terminal_session_descriptor(), "output": "so far"},
        "environment/prepare": {**prepared, "steps": []},
        "environment/status": {
            **prepared,
            "setup_done": True,
            "steps": [{"phase": "start", "state": "failed"}],
            "ready": False,
        },
    }
    if what == "archive":
        return httpx.Response(200, content=_sent(b"an archive"))
    if what.endswith("/stream"):
        return httpx.Response(200, content=_sent(_FRAME))
    if (method, what) == ("GET", "terminals"):
        return httpx.Response(
            200, json={"terminals": [_terminal_session_descriptor()], **_TERM_LIMITS}
        )
    if what.startswith("terminals/term_"):
        return httpx.Response(200, json=answers.get(what, _terminal_session_descriptor()))
    known = {"sandbox_id": "asbx_shop", "member_count": 1}
    settled = {"ok": True, "suspended": 0, "resumed": 0, **known}
    return httpx.Response(200, json=answers.get(what, settled))


def _refusal(status: int, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


# -- the situations -----------------------------------------------------------------------------


def _all_open(chat: _Chat) -> None:
    """Everything is open to the owner, and the chat's container is stopped."""


def _plain_chat(chat: _Chat) -> None:
    """The chat has one repository and no environment."""
    chat.store._thread_repos_map().clear()
    chat.job.update(
        repo="owner/api",
        project_id=None,
        project_name=None,
        environment_binding_id=None,
        base_sha="b" * 40,
    )


def _on_a_subscription(chat: _Chat) -> None:
    """The chat's agent runs on its owner's own subscription, which it has a place for."""
    chat.job.update(runtime="codex", model_connection_id=subscription_source_id("codex"))
    chat.job["thread_sandbox"]["resident_slot_id"] = 1


def _other_repository_closed(chat: _Chat) -> None:
    """One repository of the project is closed to the owner, and the requests name another's file."""
    chat.github["owner/web"] = "refused"


def _named_repository_closed(chat: _Chat) -> None:
    """The requests name a file of the project's one repository that is closed to the owner."""
    chat.github["owner/web"] = "refused"
    chat.folder = "web"


def _closed_on_an_older_host(chat: _Chat) -> None:
    """One repository is closed, and the host does not know how to close a folder."""
    chat.github["owner/web"] = "refused"
    chat.store.advertised_capabilities = set()


def _every_repository_closed(chat: _Chat) -> None:
    """Each repository of the project is closed to the owner."""
    chat.github.update({"owner/api": "refused", "owner/web": "refused"})


def _github_silent(chat: _Chat) -> None:
    """GitHub does not answer for any repository."""
    chat.github.update({"owner/api": "no answer", "owner/web": "no answer"})


def _team_left(chat: _Chat) -> None:
    """The owner has left the team whose environment the chat uses."""
    chat.store.revoked_team_bindings = {_BINDING}  # type: ignore[attr-defined]


def _someone_elses(chat: _Chat) -> None:
    """The chat belongs to another owner."""
    chat.job["user_id"] = "someone-else"


def _never_started(chat: _Chat) -> None:
    """No turn of the chat ever had a sandbox, and none waits for one."""
    chat.job.update(thread_sandbox=None, state="cancelled")


def _waits_for_a_sandbox(chat: _Chat) -> None:
    """The chat's first turn waits in the queue."""
    chat.job.update(thread_sandbox=None, state="queued")


def _container_not_made(chat: _Chat) -> None:
    """A server has the chat's first turn, and has not made its container yet."""
    chat.job.update(state="running")
    chat.job["thread_sandbox"]["state"] = chat.route["group_state"] = "starting"


def _locked(chat: _Chat) -> None:
    """The agent prepares or saves the workspace."""
    chat.store.thread_workspace_readiness[chat.thread_id] = False
    chat.store.thread_files_readiness[chat.thread_id] = False


def _no_host(chat: _Chat) -> None:
    """No server is known for the chat."""
    chat.route["host"] = None


def _held_by_a_checkpoint(chat: _Chat) -> None:
    """Only a checkpoint holds the group, until a turn makes it again."""
    chat.route["group_state"] = "cold"
    chat.state_at_start = "cold"


def _host_removed(chat: _Chat) -> None:
    """The chat's server has been removed."""
    chat.route["host_revoked"] = True


def _taken_since(chat: _Chat) -> None:
    """Another server took the group after the chat was read."""
    chat.route["host"] = {"host": "runner-b", "sandbox_manager_url": "http://runner-b.test:8092"}


def _host_unreachable(chat: _Chat) -> None:
    """The host refuses the connection."""
    chat.host_says["everything"] = httpx.ConnectError("refused")


def _failing_after_registration(chat: _Chat) -> None:
    """The host registers the group, and then fails its health check."""
    chat.host_says["health"] = _refusal(500, "not well")


def _registration_refused(chat: _Chat) -> None:
    """The host is busy with the group, and refuses its registration."""
    busy = "shared sandbox lifecycle check is in progress"
    chat.host_says["registration"] = _refusal(409, busy)


def _taken_as_it_is_sent(chat: _Chat) -> None:
    """Another server takes the group while the chat's host answers the registration."""
    chat.state_at_start = "moved"


def _left_as_it_is_sent(chat: _Chat) -> None:
    """The group leaves for a checkpoint while the chat's host answers the registration."""
    chat.state_at_start = "restoring"


def _removed_as_it_is_sent(chat: _Chat) -> None:
    """The chat's host is removed while it answers the registration."""
    chat.state_at_start = "host_revoked"


def _request_unanswered(chat: _Chat) -> None:
    """The host registers the group, and never answers the request itself."""
    chat.host_says["request"] = httpx.ReadTimeout("silent")


def _workspace_missing(chat: _Chat) -> None:
    """The host does not know the chat's workspace."""
    chat.host_says["request"] = _refusal(404, _MISSING)


def _request_refused(chat: _Chat) -> None:
    """The host refuses the request itself."""
    chat.host_says["request"] = _refusal(409, "the workspace is busy")


def _path_leads_to_a_closed_repository(chat: _Chat) -> None:
    """The host finds that the file is in the repository that is closed to the owner."""
    chat.github["owner/web"] = "refused"
    chat.host_says["request"] = _refusal(REPOSITORY_CLOSED.status, "closed")


def _terminals_left_frozen(chat: _Chat) -> None:
    """The chat's last turn ended and its terminals are still suspended."""
    chat.job["terminal_resume_pending"] = True


def _terminals_not_resumed(chat: _Chat) -> None:
    """The terminals are still suspended, and the host does not resume them."""
    chat.job["terminal_resume_pending"] = True
    chat.host_says["resume"] = _refusal(503, "not now")


_SITUATIONS: dict[str, Callable[[_Chat], None]] = {
    situation.__name__.strip("_"): situation
    for situation in (
        _all_open,
        _plain_chat,
        _on_a_subscription,
        _other_repository_closed,
        _named_repository_closed,
        _closed_on_an_older_host,
        _every_repository_closed,
        _github_silent,
        _team_left,
        _someone_elses,
        _never_started,
        _waits_for_a_sandbox,
        _container_not_made,
        _locked,
        _no_host,
        _held_by_a_checkpoint,
        _host_removed,
        _taken_since,
        _host_unreachable,
        _failing_after_registration,
        _registration_refused,
        _taken_as_it_is_sent,
        _left_as_it_is_sent,
        _removed_as_it_is_sent,
        _request_unanswered,
        _workspace_missing,
        _request_refused,
        _path_leads_to_a_closed_repository,
        _terminals_left_frozen,
        _terminals_not_resumed,
    )
}


# -- sending the requests -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def main_app() -> FastAPI:
    return create_app()


class _Listener:
    """The main listener, and the chat that its requests are about."""

    def __init__(self, app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> None:
        self._app = app
        self.chat = _Chat()
        app.dependency_overrides = {
            get_owner_directory: _FakeOwners,
            get_agent_app_credentials: lambda: None,
            authenticate_agent_owner: lambda: {"user_id": _OWNER, "authenticated": True},
            get_storage: lambda: _Watched(self.chat, self.chat.store),
        }
        monkeypatch.setattr(
            entitlement, "repo_is_allowed", lambda *asked: self.chat.repository_is_open(*asked)
        )

        def transport() -> httpx.MockTransport:
            return httpx.MockTransport(lambda request: self.chat.host_answers(request))

        for module in (sandbox_manager_client, sandbox_manager_routing):
            monkeypatch.setattr(module, "manager_transport", transport)
        lend = sandbox_manager_pool.SandboxManagerPoolLease.borrow

        @contextlib.asynccontextmanager
        async def borrow(
            lease: Any, places: str | None = None, timeout: float | None = None
        ) -> AsyncIterator[Any]:
            async with lend(lease, places, timeout) as client:
                self.chat.place = places
                try:
                    yield client
                finally:
                    self.chat.place = None

        monkeypatch.setattr(sandbox_manager_pool.SandboxManagerPoolLease, "borrow", borrow)

    async def ask(self, name: str, situation: Callable[[_Chat], None]) -> httpx.Response:
        """One request about a new chat in ``situation``."""
        self.chat = chat = _Chat()
        await chat.create()
        situation(chat)
        use_services(self._app, ApiServices)
        method, path, params, body, headers = _REQUESTS[name]
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self._app), base_url="http://test"
        ) as client:
            return await client.request(
                method,
                f"/v1/{path.format(job=chat.job['id'])}",
                params={
                    key: value.format(folder=chat.folder) for key, value in (params or {}).items()
                },
                json=body,
                headers=headers,
            )


class _Logged(logging.Handler):
    """Puts the lines of the service's log between the other steps."""

    def __init__(self, listener: _Listener) -> None:
        super().__init__(logging.INFO)
        self._listener = listener

    def emit(self, record: logging.LogRecord) -> None:
        reason = getattr(record, "reason", None)
        said = "" if reason is None else f", reason {reason}"
        self._listener.chat.steps.append(
            f"log {record.levelname.lower()} {record.getMessage()}{said}"
        )


@pytest.fixture()
async def listener(main_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Listener]:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _MCP_ENCRYPTION_KEY)
    use_session_secret(monkeypatch)
    # Another test may have left a connection to a host of the same name.
    await sandbox_manager_routing.close_sandbox_manager_clients()
    saved = subscriptions.get_setting
    monkeypatch.setattr(
        subscriptions, "get_setting", lambda key: key == enabled_key("codex") or saved(key)
    )
    listener = _Listener(main_app, monkeypatch)
    logged, service = _Logged(listener), logging.getLogger("cloud_agent")
    level = service.level
    service.addHandler(logged)
    service.setLevel(logging.INFO)
    yield listener
    service.removeHandler(logged)
    service.setLevel(level)
    await sandbox_manager_routing.close_sandbox_manager_clients()


#: The answer's headers that only repeat its body.
_PLAIN_HEADERS = {"content-length", "content-type"}
_TIME = re.compile(r"\d{4}-\d\d-\d\d[T ][\d:.]+(Z|\+00:00)?|(?<=\"asked_at\": )\d+")


def _answer(response: httpx.Response) -> str:
    headers = {name: v for name, v in response.headers.items() if name not in _PLAIN_HEADERS}
    said = f"answer {response.status_code} {response.text.rstrip()}"
    return f"{said}\n  with {_text(headers)}" if headers else said


async def _record(listener: _Listener, situation: Callable[[_Chat], None]) -> str:
    """What each request does in ``situation``; those that do the same stand together."""
    done: dict[str, list[str]] = {}
    for name in _REQUESTS:
        response = await listener.ask(name, situation)
        chat = listener.chat
        steps = "\n".join([*chat.steps, _answer(response)])
        steps = steps.replace(chat.thread_id, "{chat}").replace(chat.job["id"], "{job}")
        done.setdefault(_TIME.sub("<time>", steps), []).append(name)
    parts = [f"== {', '.join(names)}\n{steps}\n" for steps, names in done.items()]
    return "\n".join([f"{inspect.getdoc(situation)}\n", *parts])


@pytest.mark.parametrize("name", _SITUATIONS)
async def test_a_request_does_what_is_recorded(listener: _Listener, name: str) -> None:
    left = await _record(listener, _SITUATIONS[name])
    file = _RECORDS / f"{name.replace('_', '-')}.txt"
    if _WRITING:
        file.parent.mkdir(exist_ok=True)
        file.write_text(left, "utf-8")
    before = file.read_text("utf-8") if file.exists() else ""
    if left != before:
        diff = difflib.unified_diff(
            before.splitlines(), left.splitlines(), "as recorded", "as it is", lineterm="", n=5
        )
        pytest.fail(
            f"{name}: a request does something else:\n"
            + "\n".join(diff)
            + f"\n\nIf that is intended, write the records again: {_REWRITE}",
            pytrace=False,
        )


async def test_each_situation_has_its_record() -> None:
    assert {file.stem.replace("-", "_") for file in _RECORDS.iterdir()} == set(_SITUATIONS)
