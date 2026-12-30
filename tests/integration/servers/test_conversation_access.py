"""Whether a chat may go on, as each place that asks decides it.

An owner can lose what a chat rests on while the chat waits: the use of Agent, a repository on
GitHub, or the team whose environment it has. So the question is asked again when a chat is
started, a message is sent, a waiting message or a goal's round goes out, a host claims the turn,
an environment is tested, a chat is forked, its workspace is used and somebody joins a team. Each of
these moments is here in each situation, with the real routes, store and GitHub client. What is
answered, what is left in the database, what GitHub and the host are asked and what is logged is
compared with ``tests/fixtures/conversation_access``. The records say what happens, whether or not
it is right. ``tests/servers/test_workspace_requests.py`` records the requests about a workspace in
the situations that are left out here.

No transaction is open while GitHub is asked. That is a check of its own, and in no record.

To write the records again after an intended change, against a test database::

    WRITE_CONVERSATION_ACCESS=1 uv run pytest -n0 -m dbtest \
        tests/integration/servers/test_conversation_access.py
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import os
import re
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, NamedTuple
from unittest.mock import AsyncMock, Mock, patch

import httpx
import pytest
import pytest_asyncio
import tests.integration.servers.test_pending_message_queue as queue
from tests.integration.servers.test_fork_source_release import _Host
from tests.integration.servers.test_pending_message_queue import (
    _HOST,
    _IMAGE_DIGEST,
    _REPO,
    _claim_body,
    api as api,
)
from tests.servers.test_file_restores_api import _DONE, POINT
from tests.support.due_chats import advance_due
from tests.support.host_calls import TERMINAL_LIMITS
from tests.support.jobs import _terminal_session_descriptor
from tests.support.local_accounts import LOCAL_SECRET, act, make_account
from tests.support.model_connections import use_test_cipher, verified_connection
from tests.support.teams import invite, join, new_team, token_hash
from tests.unit.test_agent_github_app import config, keypair  # noqa: F401 - shared pytest fixtures

from cloud_agent.accounts.config import ENV_LOCAL_SESSION_SECRET
from cloud_agent.accounts.directory import LocalOwnerDirectory
from cloud_agent.api import _owner_auth, environments, teams, workspace
from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory
from cloud_agent.app import install_environment_errors
from cloud_agent.application.accounts.owner_termination import (
    enforce_ended_access,
    terminate_owner_access,
)
from cloud_agent.application.workspace import chat_terminals
from cloud_agent.domain.execution import SUCCEEDED
from cloud_agent.environments.environments import EnvironmentEncryptionError
from cloud_agent.sandbox_manager import sandbox_manager_client, sandbox_manager_routing
from cloud_agent.source_control.github_app import GitHubAppCredentials
from cloud_agent.source_control.source_control_runtime import SourceControlUnavailable
from cloud_agent_shared.shared_protocol import (
    CLOSED_REPOSITORIES_CAPABILITY,
    SHARED_SANDBOX_CAPABILITY,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from tests.integration.servers.test_pending_message_queue import Api

    from cloud_agent.source_control.github_app import AppConfig

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_RECORDS = Path(__file__).resolve().parents[2] / "fixtures/conversation_access"
_WRITING = bool(os.environ.get("WRITE_CONVERSATION_ACCESS"))

_OWNER = "01J0000000000000000000WNER"
#: Whose teams the owner is in.
_ALICE = "01J000000000000000000A11CE"
_SECOND = "owner/second"
_MODELS = ("glm-5.1", "glm-4.6")
_INSTALLATION = 11
_OPEN_TRANSACTIONS_SQL = (
    "SELECT count(*) FROM pg_stat_activity "
    "WHERE datname = current_database() AND state LIKE 'idle in transaction%'"
)


class _GitHub:
    """GitHub's two repositories, and what it says of each: that its owner may push, by default."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        #: ``lost``, ``renamed``, ``withheld`` or ``silent``, by repository.
        self.says: dict[str, str] = {}
        self.requests: list[str] = []
        self.asked_in_a_transaction: list[str] = []

    async def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.requests.append(f"{request.method} {path}")
        if await self._pool.fetchval(_OPEN_TRANSACTIONS_SQL):
            self.asked_in_a_transaction.append(path)
        if path.startswith("/app/installations/"):
            return httpx.Response(201, json={"token": "ghs_minted"})
        kind, first, second, *rest = [*path.strip("/").split("/"), "", ""]
        if kind == "repositories" and second == "installation":
            return httpx.Response(200, json={"id": _INSTALLATION})
        if kind == "repositories":
            return self._described("owner/new-name")
        repo = f"{first}/{second}"
        says = self.says.get(repo)
        if says == "silent":
            return httpx.Response(502, json={"message": "Bad Gateway"})
        if says == "renamed":
            location = "https://api.test/repositories/7" + "".join(f"/{part}" for part in rest[:1])
            return httpx.Response(301, headers={"location": location}, json={"url": location})
        if rest[0] == "installation":
            covering = _INSTALLATION if says != "lost" else 99
            return httpx.Response(200, json={"id": covering})
        if rest[0] == "branches":
            return httpx.Response(200, json={"commit": {"sha": "a" * 40}})
        if says == "withheld":
            return httpx.Response(403, headers={"x-github-sso": "required"}, json={})
        return self._described(repo)

    @staticmethod
    def _described(repo: str) -> httpx.Response:
        body = {"full_name": repo, "default_branch": "main", "permissions": {"push": True}}
        return httpx.Response(200, json=body)


class _ChatHost(_Host):
    """The chat's host, which also tells what each request says of closed repositories."""

    def __init__(self) -> None:
        super().__init__()
        # A list, and what opening one answers.
        self._terminals = {
            **_terminal_session_descriptor(),
            **TERMINAL_LIMITS,
            "terminals": [_terminal_session_descriptor()],
        }
        self.answers |= {
            "terminals": httpx.Response(200, json=self._terminals),
            "term_1": httpx.Response(200, json=_terminal_session_descriptor(state="closed")),
            "input": httpx.Response(200, json=_terminal_session_descriptor()),
            "files": httpx.Response(
                200, json={"path": "", "kind": "directory", "entries": [], "writable": True}
            ),
            "git": httpx.Response(
                200, json={"available": True, "revision": "a" * 64, "branch": "main", "changes": []}
            ),
            "restore": httpx.Response(200, json=_DONE),
        }

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/archive"):
            self.requests.append(("archive", None))
            return httpx.Response(200, content=_sent(b"an archive"))
        answer = super()._answer(request)
        told = request.url.params.get("closed")
        if told is None and "mounts" in request.url.params:
            mounts = json.loads(request.url.params["mounts"])
            told = ", ".join(f"{mount['repo']} {mount.get('closed', 'open')}" for mount in mounts)
        if told:
            action, fence = self.requests.pop()
            self.requests.append((f"{action} with {told}", fence))
        return answer


async def _sent(content: bytes) -> AsyncIterator[bytes]:
    yield content


class _World:
    """One owner with an account, a GitHub connection, a team and its environment."""

    def __init__(self, api: Api, monkeypatch: pytest.MonkeyPatch, config: AppConfig) -> None:  # noqa: F811
        self.api, self.store, self.pool = api, api.store, api.pool
        self.monkeypatch, self.config = monkeypatch, config
        self.github = _GitHub(api.pool)
        self.to_github = httpx.AsyncClient(transport=httpx.MockTransport(self.github))
        self.owners = LocalOwnerDirectory(api.store.local_accounts)
        #: The deployment's App.
        self.credentials: GitHubAppCredentials | None = None
        self.app_loads = True
        self.repos = [_REPO]
        self.environment: dict[str, Any] = {}
        self.team_id = ""
        self.host = _ChatHost()

    def forget_github(self) -> None:
        """Go on with an App that remembers no answer, as another process would."""
        self.credentials = GitHubAppCredentials(self.config, client=self.to_github)
        # Read now: a situation may change the deployment's key.
        assert self.credentials.cipher

    def github_app(self) -> SimpleNamespace:
        def get() -> GitHubAppCredentials | None:
            if not self.app_loads:
                raise SourceControlUnavailable("the App cannot be loaded")
            return self.credentials

        return SimpleNamespace(get=get)

    async def chat(self, **fields: Any) -> dict[str, Any]:
        """A chat whose first turn waits, on the situation's repositories."""
        return await self.api.create(**await self.selection(), **fields)

    async def selection(self) -> dict[str, Any]:
        if self.repos == [_REPO]:
            return {
                "environment_id": self.environment["id"],
                "environment_revision": self.environment["revision"],
            }
        if not self.repos:
            return {"repo": None, "base_sha": None}
        project = await self.api.client.post(
            "/v1/agent/named-projects",
            json={"name": "Shop", "repositories": [{"repo": repo} for repo in self.repos]},
        )
        assert project.status_code == 201, project.text
        return {"repo": None, "base_sha": None, "project_id": project.json()["id"]}

    async def finished_chat(self) -> dict[str, Any]:
        job = await self.chat()
        started = await self.api.start(job)
        await self.api.finish({**started, "base_sha": "a" * 40})
        return job


# -- the situations: what became of the owner's access after the chat was prepared -----------------


async def _all_granted(world: _World) -> None:
    """The owner may do everything that the chat needs."""


async def _account_withdrawn(world: _World) -> None:
    """An administrator has withdrawn the owner's use of Agent."""
    await act(world.store, _OWNER, "revoke")


def _the_account_reads(world: _World, answer: AsyncMock) -> None:
    """Let ``answer`` be what a read of the owner's account gives. Others' are read as before."""
    read = world.store.local_accounts.get_account

    async def get_account(account_id: str) -> Any:
        return await (answer if account_id == _OWNER else read)(account_id)

    world.monkeypatch.setattr(world.store.local_accounts, "get_account", get_account)


async def _account_unknown(world: _World) -> None:
    """The account is not in the directory any more."""
    _the_account_reads(world, AsyncMock(return_value=None))


def _silent() -> AsyncMock:
    return AsyncMock(side_effect=ConnectionError("no answer"))


async def _account_store_silent(world: _World) -> None:
    """The account cannot be read."""
    _the_account_reads(world, _silent())


async def _repository_lost(world: _World) -> None:
    """The owner's GitHub connection does not cover the first repository any more."""
    world.github.says[_REPO] = "lost"


async def _repository_renamed(world: _World) -> None:
    """The first repository has another name on GitHub, where the owner may push to it."""
    world.github.says[_REPO] = "renamed"


async def _repository_withheld(world: _World) -> None:
    """GitHub opens the first repository only after its organization's single sign-on."""
    world.github.says[_REPO] = "withheld"


async def _github_to_reconnect(world: _World) -> None:
    """GitHub cannot be asked as the owner until they connect it again."""
    await world.pool.execute("UPDATE agent_github_accounts SET access_token_ciphertext = NULL")


async def _github_silent(world: _World) -> None:
    """GitHub does not answer for any repository."""
    world.github.says.update({_REPO: "silent", _SECOND: "silent"})


async def _connection_store_silent(world: _World) -> None:
    """The owner's GitHub connection cannot be read."""
    world.monkeypatch.setattr(world.store.source_control, "list_repo_grants", _silent())


async def _on_the_allowlist(world: _World) -> None:
    """The deployment allows the repositories to everyone, and GitHub knows nothing of the owner."""
    world.monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/*")
    world.github.says[_REPO] = "lost"


async def _no_app(world: _World) -> None:
    """The deployment has no GitHub App."""
    world.credentials = None


async def _app_not_loaded(world: _World) -> None:
    """The deployment's GitHub App cannot be loaded just now."""
    world.app_loads = False


async def _team_left(world: _World) -> None:
    """The owner has left the team whose environment the chat uses."""
    await world.store.teams.leave_team(_OWNER, world.team_id)


async def _environment_store_silent(world: _World) -> None:
    """The team's members cannot be read."""
    world.monkeypatch.setattr(type(world.store.environments), "_team_access", _silent())


async def _environment_unreadable(world: _World) -> None:
    """The deployment's key does not open the environment's Secrets."""
    unreadable = Mock(side_effect=EnvironmentEncryptionError("another key"))
    world.monkeypatch.setattr(type(world.store.environments), "_environment_decode", unreadable)


async def _withdrawn_while_the_account_is_silent(world: _World) -> None:
    """An administrator has withdrawn the use of Agent, and the account cannot be read since."""
    await _account_withdrawn(world)
    await _account_store_silent(world)


async def _everything_lost(world: _World) -> None:
    """The use of Agent, the repository and the team are all gone."""
    await _team_left(world)
    await _repository_lost(world)
    await _account_withdrawn(world)


async def _lost_while_the_account_is_silent(world: _World) -> None:
    """The repository is gone, and the account cannot be read."""
    await _repository_lost(world)
    await _account_store_silent(world)


async def _team_left_while_github_is_silent(world: _World) -> None:
    """The owner has left the team, and GitHub does not answer."""
    await _team_left(world)
    await _github_silent(world)


async def _one_repository_silent(world: _World) -> None:
    """GitHub does not answer for the second repository of the project."""
    world.github.says[_SECOND] = "silent"


async def _one_lost_and_one_silent(world: _World) -> None:
    """The first repository gives no answer, and the second is lost."""
    world.github.says.update({_REPO: "silent", _SECOND: "lost"})


class _Situation(NamedTuple):
    happens: Callable[[_World], Awaitable[None]]
    repos: tuple[str, ...] = (_REPO,)
    #: Only for a moment that asks for this, as it changes nothing for the others.
    only_for: str | None = None


_PROJECT = (_REPO, _SECOND)
_SITUATIONS: dict[str, _Situation] = {
    "all granted": _Situation(_all_granted),
    "account withdrawn": _Situation(_account_withdrawn),
    "account unknown": _Situation(_account_unknown),
    "account store silent": _Situation(_account_store_silent),
    "repository lost": _Situation(_repository_lost),
    "repository renamed": _Situation(_repository_renamed),
    "repository withheld": _Situation(_repository_withheld),
    "GitHub to reconnect": _Situation(_github_to_reconnect),
    "GitHub silent": _Situation(_github_silent),
    "connection store silent": _Situation(_connection_store_silent),
    "on the allowlist": _Situation(_on_the_allowlist),
    "no App": _Situation(_no_app),
    "App not loaded": _Situation(_app_not_loaded, only_for="App"),
    "team left": _Situation(_team_left),
    "environment store silent": _Situation(_environment_store_silent, only_for="environment"),
    "environment unreadable": _Situation(_environment_unreadable, only_for="environment"),
    "everything lost": _Situation(_everything_lost),
    "account withdrawn, then silent": _Situation(
        _withdrawn_while_the_account_is_silent, only_for="ended access"
    ),
    "repository lost, account store silent": _Situation(_lost_while_the_account_is_silent),
    "team left, GitHub silent": _Situation(_team_left_while_github_is_silent),
    "no repository": _Situation(_github_silent, repos=()),
    "project: all granted": _Situation(_all_granted, repos=_PROJECT),
    "project: one repository lost": _Situation(_repository_lost, repos=_PROJECT),
    "project: one repository renamed": _Situation(_repository_renamed, repos=_PROJECT),
    "project: one repository silent": _Situation(_one_repository_silent, repos=_PROJECT),
    "project: one lost and one silent": _Situation(_one_lost_and_one_silent, repos=_PROJECT),
}


# -- the moments: each prepares its chat, and returns what then asks --------------------------------

type _Ask = Callable[[], Awaitable[list[str]]]


def _answer(response: httpx.Response) -> str:
    if response.status_code < 400:
        return f"answer {response.status_code}"
    try:
        body = response.json()
    except ValueError:
        body = {"detail": response.text}
    # A team's refusal has no ``detail`` around it.
    detail = body.get("detail", body)
    error = detail.get("error") if isinstance(detail, dict) else None
    said = detail if error is None else f"{error['type']}: {error['message']}"
    after = response.headers.get("retry-after")
    return f"answer {response.status_code} {said}" + (f" (after {after} s)" if after else "")


async def _start_a_chat(world: _World) -> _Ask:
    selection = await world.selection()

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            "/v1/agent/jobs",
            json={
                "repo": _REPO,
                "task_prompt": "fix it",
                "model": _MODELS[0],
                "model_connection_id": world.api.connection["id"],
                "base_sha": "a" * 40,
                **selection,
            },
        )
        return [_answer(answer)]

    return ask


async def _send_a_message(world: _World) -> _Ask:
    job = await world.finished_chat()

    async def ask() -> list[str]:
        return [_answer(await world.api.send(job["thread_id"], "go on"))]

    return ask


async def _change_a_waiting_message(world: _World) -> _Ask:
    job = await world.chat()
    await world.api.start(job)
    waiting = (await world.api.send(job["thread_id"], "go on")).json()["pending"]
    changes = {"model": _MODELS[1], "model_connection_id": world.api.connection["id"]}
    # The route loads the App itself, as this one is not a dependency of it.
    world.monkeypatch.setattr(
        "cloud_agent.api.turns.get_agent_app_credentials", lambda _runtime: world.credentials
    )

    async def ask() -> list[str]:
        return [_answer(await world.api.edit(job["thread_id"], waiting, **changes))]

    return ask


async def _send_the_waiting_message(world: _World) -> _Ask:
    job = await world.chat()
    turn = await world.api.start(job)
    assert (await world.api.send(job["thread_id"], "go on")).json()["job"] is None
    # Not through the finish route, which would send the message itself.
    assert await world.store.sandbox.settle_thread_sandbox(
        **turn["fence"],
        residency_generation=turn["residency_generation"],
        job_id=turn["job_id"],
        context_status="live",
        native_session_id=f"native-{turn['thread_id']}",
        idle_timeout_seconds=1800,
        base_sha="a" * 40,
    )
    assert await world.store.attempt_commands.transition(
        job_id=turn["job_id"],
        attempt_id=turn["attempt_id"],
        lease_generation=turn["lease_generation"],
        to_state=SUCCEEDED,
        detail=None,
    )

    async def ask() -> list[str]:
        advanced = await advance_due(
            world.store, owners=world.owners, github_app=world.github_app()
        )
        return [f"advanced {advanced}"]

    return ask


async def _start_a_goal_round(world: _World) -> _Ask:
    job = await world.finished_chat()
    url = f"/v1/agent/threads/{job['thread_id']}/goal"
    with patch("cloud_agent.api.jobs.start_goal", AsyncMock()):
        written = await world.api.client.put(url, json={"goal": {"objective": "it works"}})
    assert written.status_code == 200, written.text

    async def ask() -> list[str]:
        advanced = await advance_due(
            world.store, owners=world.owners, github_app=world.github_app()
        )
        return [f"advanced {advanced}"]

    return ask


async def _claim_a_turn(world: _World) -> _Ask:
    await world.chat()

    async def ask() -> list[str]:
        answer = await world.api.client.post("/v1/agent/worker/claim", json=_claim_body("w"))
        handed = answer.status_code == 200 and answer.json()
        with_ = " with the environment" if handed and handed["environment"] else ""
        return [_answer(answer) + with_]

    return ask


async def _claim_an_environment_test(world: _World) -> _Ask:
    await world.store.environments.create_environment_run(
        _OWNER,
        repo=_REPO,
        base_sha="a" * 40,
        selection={"environment_id": world.environment["id"], "environment_id_provided": True},
        key="first",
        ref=None,
    )

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            "/v1/agent/worker/environment-runs/claim",
            json={"attestation": _claim_body("w")["attestation"]},
        )
        return [_answer(answer)]

    return ask


async def _fork_a_chat(world: _World) -> _Ask:
    job = await world.finished_chat()

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            f"/v1/agent/jobs/{job['id']}/fork",
            headers={"Idempotency-Key": "first"},
            json={"workspace": "shared"},
        )
        return [_answer(answer)]

    return ask


async def _use_newer_variables(world: _World) -> _Ask:
    job = await world.finished_chat()

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            f"/v1/agent/jobs/{job['id']}/thread/environment/runtime", json={"runtime_revision": 0}
        )
        return [_answer(answer)]

    return ask


async def _open_a_terminal(world: _World) -> _Ask:
    job = await world.finished_chat()

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            f"/v1/agent/jobs/{job['id']}/terminals", json={"rows": 24, "cols": 80}
        )
        return [_answer(answer)]

    return ask


async def _open_terminal(world: _World, *, minutes: int) -> str:
    """The chat of a terminal that was opened so long ago that a check is due, or overdue."""
    job = await world.finished_chat()
    size = {"rows": 24, "cols": 80}
    opened = await world.api.client.post(f"/v1/agent/jobs/{job['id']}/terminals", json=size)
    assert opened.status_code == 200, opened.text
    world.monkeypatch.setattr(chat_terminals, "RECHECK_S", 0.0)
    if minutes >= chat_terminals.UNANSWERED_S / 60:
        world.monkeypatch.setattr(chat_terminals, "UNANSWERED_S", 0.0)
    return str(job["id"])


async def _checked(world: _World) -> None:
    """Wait for the check that a request started and did not wait for."""
    access = world.api.app.state.services.terminal_access
    async with asyncio.timeout(10):
        while access._running:
            await asyncio.sleep(0.01)


async def _type(world: _World, *, minutes: int) -> _Ask:
    job_id = await _open_terminal(world, minutes=minutes)

    async def ask() -> list[str]:
        answers = []
        for time in ("first", "then"):
            answer = await world.api.client.post(
                f"/v1/agent/jobs/{job_id}/terminals/term_1/input", json={"data": "bHMK"}
            )
            answers.append(f"{time} {_answer(answer)}")
            await _checked(world)
        return answers

    return ask


async def _watch(world: _World, *, minutes: int) -> _Ask:
    job_id = await _open_terminal(world, minutes=minutes)
    job = await world.store.conversation_queries.get_job(job_id)
    assert job is not None
    # The session, which is asked first, has tests of its own.
    session = SimpleNamespace(account=SimpleNamespace(id=_OWNER))
    world.monkeypatch.setattr(_owner_auth, "local_session_owner", AsyncMock(return_value=session))
    world.monkeypatch.setattr(_owner_auth, "LOCAL_STREAM_RECHECK_S", 0.0)
    request = SimpleNamespace(app=world.api.app, state=SimpleNamespace(), headers={})

    async def ask() -> list[str]:
        goes_on = workspace._terminal_stream_guard(
            request,  # type: ignore[arg-type]
            {"user_id": _OWNER},
            job,
            world.store,
            world.credentials,
        )
        said = []
        for time in ("first", "then"):
            try:
                said.append(f"{time} the output {'goes on' if await goes_on() else 'ends'}")
            except Exception as exc:
                said.append(f"{time} raised {type(exc).__name__}")
            await _checked(world)
        return said

    return ask


async def _request(world: _World, method: str, path: str, **sent: Any) -> _Ask:
    """A request about the workspace of a chat, on a host that can close a repository's folder."""
    job = await world.finished_chat()
    await world.store.host_pool.record_host_heartbeat(
        host=_HOST,
        capabilities=[SHARED_SANDBOX_CAPABILITY, CLOSED_REPOSITORIES_CAPABILITY],
        sandbox_image_digest=_IMAGE_DIGEST,
    )
    await world.pool.execute("UPDATE agent_jobs SET files_point = $1", POINT)
    binding = await world.pool.fetchval("SELECT id FROM agent_environment_bindings")
    failed = {"phase": "start", "state": "failed"}
    receipt = {"binding_id": binding, "setup_done": True, "steps": [failed], "ready": False}
    prepared = {"binding_id": binding, "container_id": "box", "boot_id": "boot", "steps": []}
    world.host.answers |= {
        "prepare": httpx.Response(200, json=prepared),
        "status": httpx.Response(200, json=receipt),
    }

    async def ask() -> list[str]:
        url = f"/v1/agent/jobs/{job['id']}/{path}"
        return [_answer(await world.api.client.request(method, url, **sent))]

    return ask


async def _team_with(world: _World, *, member: bool) -> str:
    """Another team of Alice's, that the owner is in, or has asked to join. Alice asks now."""
    team = await new_team(world.store, _ALICE, name="Second", key="create-2")
    if member:
        await join(world.store, team.id, _OWNER, owner=_ALICE, label="link-2")
    else:
        await invite(world.store, team.id, _ALICE, label="link-2")
        await world.store.teams.claim_invitation(_OWNER, token_hash=token_hash("link-2"))
    await make_account(world.store, "alice@example.org", admission="approved", account_id=_ALICE)
    world.monkeypatch.setattr(queue, "_OWNER", _ALICE)
    return str(team.id)


async def _team_after(world: _World, team_id: str) -> str:
    members = await world.store.teams.list_members(_ALICE, team_id)
    who = {_ALICE: "Alice", _OWNER: "the account"}
    return "the team: " + ", ".join(sorted(f"{who[m.user_id]} is {m.role}" for m in members))


async def _approve_a_join_request(world: _World) -> _Ask:
    team_id = await _team_with(world, member=False)
    (request,) = await world.store.teams.list_join_requests(_ALICE, team_id)

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            f"/v1/agent/teams/{team_id}/join-requests/{request.id}/decision",
            json={"approve": True},
        )
        return [_answer(answer), await _team_after(world, team_id)]

    return ask


async def _hand_over_a_team(world: _World) -> _Ask:
    team_id = await _team_with(world, member=True)
    revision = (await world.store.teams.get_team(_ALICE, team_id)).revision

    async def ask() -> list[str]:
        answer = await world.api.client.post(
            f"/v1/agent/teams/{team_id}/transfer-ownership",
            json={"user_id": _OWNER, "expected_revision": revision},
        )
        return [_answer(answer), await _team_after(world, team_id)]

    return ask


async def _end_the_work_of_an_owner(world: _World) -> _Ask:
    await world.chat()

    async def ask() -> list[str]:
        try:
            ended = await terminate_owner_access(world.store, _OWNER)
        except Exception as exc:
            return [f"raised {type(exc).__name__}"]
        return [f"nothing is left to end: {ended}"]

    return ask


async def _look_for_ended_access(world: _World) -> _Ask:
    await world.chat()

    async def ask() -> list[str]:
        return [f"ended the work of {await enforce_ended_access(world.store)}"]

    return ask


class _Moment(NamedTuple):
    prepare: Callable[[_World], Awaitable[Any]]
    #: What it asks that not every moment does.
    asks: str | None = None
    #: ``test_workspace_requests.py`` has the situations of ``_SHOWN_THERE`` for it.
    also_there: bool = False


def _of_a_workspace(
    method: str, path: str, asks: str | None = "environment", **sent: Any
) -> _Moment:
    return _Moment(partial(_request, method=method, path=path, **sent), asks, also_there=True)


_MOMENTS: dict[str, _Moment] = {
    "start a chat": _Moment(_start_a_chat, "environment"),
    "send a message": _Moment(_send_a_message),
    "change a waiting message": _Moment(_change_a_waiting_message),
    "send the waiting message": _Moment(_send_the_waiting_message, "App"),
    "start a goal round": _Moment(_start_a_goal_round, "App"),
    "claim a turn": _Moment(_claim_a_turn, "environment"),
    "claim an environment test": _Moment(_claim_an_environment_test, "environment"),
    "fork a chat": _Moment(_fork_a_chat, "environment"),
    "use newer variables": _Moment(_use_newer_variables, "environment"),
    "open a terminal": _Moment(_open_a_terminal, "environment"),
    "type a minute later": _Moment(partial(_type, minutes=1), "environment"),
    "type a quarter of an hour later": _Moment(partial(_type, minutes=15), "environment"),
    "watch a minute later": _Moment(partial(_watch, minutes=1), "environment"),
    "watch a quarter of an hour later": _Moment(partial(_watch, minutes=15), "environment"),
    "list the files": _of_a_workspace("GET", "files", None),
    "show the changes": _of_a_workspace("GET", "git", None),
    "restore the files": _of_a_workspace(
        "POST", "files/restore", None, json={"request_id": "request-0123456789"}
    ),
    "download the workspace": _of_a_workspace("GET", "workspace/archive", None),
    "start a saved command": _of_a_workspace(
        "POST",
        "thread/environment/actions/test/runs",
        headers={"Idempotency-Key": "first"},
    ),
    "prepare the environment again": _of_a_workspace("POST", "thread/environment/retry"),
    "skip the start script": _of_a_workspace("POST", "thread/environment/skip-start"),
    "approve a join request": _Moment(_approve_a_join_request, "account"),
    "hand over a team": _Moment(_hand_over_a_team, "account"),
    "end the work of an owner": _Moment(_end_the_work_of_an_owner, "ended access"),
    "look for ended access": _Moment(_look_for_ended_access, "ended access"),
}
#: What only a chat of one repository has, as the team's environment is of that one.
_OF_AN_ENVIRONMENT = {"claim an environment test", "start a saved command"}
_SHOWN_THERE = {
    "repository lost",
    "GitHub silent",
    "team left",
    "project: all granted",
    "project: one repository lost",
}


def _pairs() -> list[Any]:
    return [
        pytest.param(moment, situation, id=f"{moment}-{situation}".replace(" ", "_"))
        for moment, asked in _MOMENTS.items()
        for situation, given in _SITUATIONS.items()
        if given.only_for in (None, asked.asks)
        and (given.repos == (_REPO,) or moment not in _OF_AN_ENVIRONMENT)
        and (asked.asks not in {"account", "ended access"} or _is_about_the_account(situation))
        and not (asked.also_there and situation in _SHOWN_THERE)
    ]


def _is_about_the_account(situation: str) -> bool:
    return situation in {"all granted", "everything lost"} or situation.startswith("account")


# -- the world, and what is left of it --------------------------------------------------------------


@pytest_asyncio.fixture
async def world(
    api: Api,
    config: AppConfig,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_World]:
    monkeypatch.setenv(ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "conversation-access-test-key")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/*")
    use_test_cipher(monkeypatch)
    # The queue fixture's owner override reads this name on every request.
    monkeypatch.setattr(queue, "_OWNER", _OWNER)
    await make_account(api.store, "owner@example.org", admission="approved", account_id=_OWNER)
    api.connection = await verified_connection(api.store, _OWNER, models=_MODELS)
    api.app.include_router(environments.router)
    api.app.include_router(teams.router)
    install_environment_errors(api.app)
    world = _World(api, monkeypatch, config)
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _row: world.host.client())
    # A download has a client of its own.
    to_host = partial(httpx.MockTransport, world.host._answer)
    monkeypatch.setattr(sandbox_manager_client, "manager_transport", to_host)
    team = await new_team(api.store, _ALICE)
    await join(api.store, team.id, _OWNER, owner=_ALICE)
    world.team_id = team.id
    world.environment = await api.store.environments.save_environment(
        _ALICE,
        repo=_REPO,
        name="Shared",
        environment_id=None,
        revision=0,
        document={
            "setup_script": "npm ci",
            "actions": [{"id": "test", "name": "Test", "command": "npm test"}],
        },
        edits=[{"name": "TOKEN", "value": "a-team-secret", "secret": True}],
        team_id=team.id,
    )
    world.forget_github()
    assert world.credentials is not None
    await api.store.source_control.connect_github_account(
        user_id=_OWNER,
        github_user_id=7,
        login="owner",
        installations=[{"installation_id": _INSTALLATION, "account_login": "owner"}],
        connected_to=world.credentials.api_address,
        access_token_ciphertext=world.credentials.cipher.encrypt("ghu_user"),
    )
    api.app.dependency_overrides[get_owner_directory] = lambda: world.owners
    api.app.dependency_overrides[get_agent_app_credentials] = lambda: world.credentials
    # A failure that no route answers is the server's 500, as an owner gets it.
    transport = httpx.ASGITransport(app=api.app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        api.client = client
        yield world
    await world.host.http.aclose()
    await world.to_github.aclose()


async def _left(world: _World) -> list[str]:
    """What the database says of the owner's work."""
    lines = []
    for turn in await world.pool.fetch(
        "SELECT turn_source, state, detail, "
        "(SELECT count(*) FROM agent_attempts a WHERE a.job_id = j.id) AS attempts, "
        "CASE WHEN state = 'queued' AND claim_retry_at > NOW() THEN "
        "  round(extract(epoch FROM claim_retry_at - NOW()) / 10) * 10 END AS waits "
        "FROM agent_jobs j ORDER BY created_at, turn_no"
    ):
        waits = "" if turn["waits"] is None else f", again in about {int(turn['waits'])} s"
        said = f": {turn['detail']}" if turn["detail"] else ""
        lines.append(f"turn {turn['turn_source']} {turn['state']}{waits}{said}")
    for message in await world.pool.fetch(
        "SELECT p.state, p.last_error, t.queue_paused_reason FROM agent_pending_messages p "
        "JOIN agent_threads t ON t.id = p.thread_id ORDER BY p.position"
    ):
        paused = message["queue_paused_reason"]
        lines.append(
            f"message {message['state']}"
            + (f", the queue paused: {paused}" if paused else "")
            + (f": {message['last_error']}" if message["last_error"] else "")
        )
    for goal in await world.pool.fetch(
        "SELECT goal_state, goal_pause_reason, goal_pause_detail FROM agent_threads "
        "WHERE goal_id IS NOT NULL"
    ):
        reason = goal["goal_pause_reason"]
        paused = f" for {reason}: {goal['goal_pause_detail']}" if reason else ""
        lines.append(f"goal {goal['goal_state']}{paused}")
    for wakeup in await world.pool.fetch(
        "SELECT state, attempts, detail, not_before > NOW() AS later FROM agent_goal_wakeups"
    ):
        later = " for later" if wakeup["later"] else ""
        lines.append(
            f"wakeup {wakeup['state']}{later}, attempts {wakeup['attempts']}: {wakeup['detail']}"
        )
    for run in await world.pool.fetch("SELECT state, detail FROM agent_environment_runs"):
        lines.append(f"environment test {run['state']}: {run['detail']}")
    for run in await world.pool.fetch("SELECT state, output FROM agent_environment_action_runs"):
        lines.append(f"saved command {run['state']}: {run['output']}")
    for fork in await world.pool.fetch("SELECT state, last_error FROM agent_session_forks"):
        lines.append(f"fork {fork['state']}: {fork['last_error']}")
    return lines


def _logged(caplog: pytest.LogCaptureFixture) -> list[str]:
    lines = []
    for record in caplog.records:
        if record.levelno < logging.WARNING or not record.name.startswith("cloud_agent"):
            continue
        why = [
            f"{name}={getattr(record, name)}"
            for name in ("reason", "error_type")
            if hasattr(record, name)
        ]
        lines.append(" ".join(["log", getattr(record, "event", record.getMessage()), *why]))
    return list(dict.fromkeys(lines))


def _compare(moment: str, situation: str, lines: list[str]) -> None:
    """Compare with the moment's record, or write the situation's part of it."""
    path = _RECORDS / f"{moment.replace(' ', '-')}.txt"
    parts = re.split(r"^== (.*)$\n", path.read_text("utf-8") if path.exists() else "", flags=re.M)
    recorded = dict(zip(parts[1::2], parts[2::2], strict=True))
    text = "".join(f"{line}\n" for line in lines)
    if _WRITING:
        recorded[situation] = text
        path.parent.mkdir(exist_ok=True)
        ordered = [name for name in _SITUATIONS if name in recorded]
        path.write_text("".join(f"== {name}\n{recorded[name]}" for name in ordered), "utf-8")
        return
    before = recorded.get(situation, "").splitlines()
    difference = "\n".join(difflib.unified_diff(before, lines, "recorded", "now", lineterm=""))
    assert not difference, f"{moment}, {situation}:\n{difference}"


@pytest.mark.parametrize(("moment", "situation"), _pairs())
async def test_what_a_moment_makes_of_a_situation(
    world: _World, caplog: pytest.LogCaptureFixture, moment: str, situation: str
) -> None:
    given = _SITUATIONS[situation]
    world.repos = list(given.repos)
    ask = await _MOMENTS[moment].prepare(world)
    world.monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "")
    world.forget_github()
    await given.happens(world)
    world.github.requests.clear()
    world.github.asked_in_a_transaction.clear()
    world.host.requests.clear()
    caplog.clear()

    lines = await ask()

    lines += await _left(world)
    lines += [f"github {request}" for request in sorted(world.github.requests)]
    lines += [f"host {action}" for action, _fence in world.host.requests]
    _compare(moment, situation, [*lines, *_logged(caplog)])
    assert not world.github.asked_in_a_transaction


async def test_every_record_is_of_a_moment_and_situation_that_is_tested() -> None:
    tested = {tuple(param.values) for param in _pairs()}
    recorded = {
        (path.stem.replace("-", " "), name)
        for path in _RECORDS.glob("*.txt")
        for name in re.findall(r"^== (.*)$", path.read_text("utf-8"), flags=re.M)
    }
    assert json.dumps(sorted(recorded)) == json.dumps(sorted(tested))
