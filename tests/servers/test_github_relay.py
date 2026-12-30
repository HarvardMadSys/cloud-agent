"""The GitHub relay, end to end: placeholder in, the owner's token out, or nothing at all."""

from __future__ import annotations

import asyncio
import base64
import gc
import gzip
import json
import logging
import os
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

import httpx
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.relays import live_turn
from cloud_agent.relays.github import (
    pushes,
    records as _github_relay_records,
    relay as github_relay,
)
from cloud_agent.relays.github.limits import GitHubLimits
from cloud_agent.relays.github.records import PullRequestRecords
from cloud_agent.source_control import github_user_token
from cloud_agent.source_control.github_app import GITHUB_API, GitHubAppError
from cloud_agent.source_control.source_control import SourceControlCipher
from cloud_agent.tokens import mint_residency_github_token
from cloud_agent.workers.stop_notice import STOP_NOTICE
from cloud_agent_shared.shared_protocol import RESIDENCY_GITHUB_CREDENTIAL_PREFIX

if TYPE_CHECKING:
    from collections.abc import Sequence

pytestmark = pytest.mark.asyncio

_OID = "a" * 40
_ZERO = "0" * 40
_OWNER_TOKEN = "ghu_owner_token"
_GIT_REFS = "https://github.com/owner/repo.git/info/refs?service=git-upload-pack"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "github-relay-test-secret")
    # What one test's GitHub accepted says nothing of the next test's.
    monkeypatch.setattr(github_relay, "_token_accepted", {})


class _Store:
    """A running turn of ``athr_1`` on ``owner/repo``, owned by ``user_1``.

    The owner's token lives for ``expires_in``. ``record_failures`` are raised by the first
    writes of a pull request, in order.
    """

    def __init__(
        self,
        *,
        running: bool = True,
        connected: bool = True,
        connected_to: str = GITHUB_API,
        expires_in: timedelta = timedelta(hours=1),
        record_failures: Sequence[Exception] = (),
    ) -> None:
        self.recorded: list[dict[str, Any]] = []
        self.record_failures = list(record_failures)
        self.cleared: list[str] = []
        store = self

        class Relay:
            async def resolve_github_caller(self, *, thread_id, residency_generation):
                if not running or (thread_id, residency_generation) != ("athr_1", 2):
                    return None
                return {
                    "job_id": "ajob_1",
                    "attempt_id": 1,
                    "thread_id": thread_id,
                    "user_id": "user_1",
                    "repo": "owner/repo",
                }

            async def record_pull_request(self, **row):
                if store.record_failures:
                    raise store.record_failures.pop(0)
                store.recorded.append(row)

        class SourceControl:
            leased = False

            async def get_github_account(self, *, user_id):
                if not connected:
                    return None
                return {
                    "access_token_ciphertext": "ciphertext",
                    "access_expires_at": datetime.now(UTC) + expires_in,
                    "connected_to": connected_to,
                }

            @asynccontextmanager
            async def try_serialize_github_account(self, *, user_id):
                yield self

            async def claim_github_token_refresh(self, **_claim):
                if self.leased:
                    return None
                self.leased = True  # a renewal that fails keeps its lease, for longer than a test
                return {
                    "refresh_generation": 1,
                    "refresh_token_ciphertext": "refresh ciphertext",
                    "access_token_ciphertext": "ciphertext",
                }

            async def clear_github_tokens(self, *, user_id, access_token_ciphertext):
                store.cleared.append(user_id)
                return True

        self.github_relay = Relay()
        self.source_control = SourceControl()


class _GitHub:
    """GitHub, answering every request with ``status`` and recording what it got.

    As ``api.github.com`` does, it gzips the answer to a request that offers gzip.
    """

    def __init__(
        self, status: int = 200, body: Any = None, headers: dict[str, str] | None = None
    ) -> None:
        self.requests: list[httpx.Request] = []
        self.bodies: list[bytes] = []
        self.status = status
        self.body = body if body is not None else {"ok": True}
        self.headers = headers or {}

    async def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        self.bodies.append(await request.aread())
        answer = json.dumps(self.body).encode()
        headers = {"content-type": "application/json", **self.headers}
        if "gzip" in request.headers.get("accept-encoding", ""):
            answer = gzip.compress(answer)
            headers["content-encoding"] = "gzip"
        # A stream, as from the network: the relay streams it back unread.
        return httpx.Response(self.status, headers=headers, stream=httpx.ByteStream(answer))


def _upstream(github: _GitHub) -> httpx.AsyncClient:
    """The listener's own client, reaching ``github`` in place of the network."""
    return github_relay.relay_client(httpx.MockTransport(github.handle))


def _app(
    store: _Store,
    client_for_github: httpx.AsyncClient,
    limits: GitHubLimits | None,
    records: PullRequestRecords | None = None,
    renewal_failure: Exception | None = None,
    cipher: Any = None,
) -> FastAPI:
    async def refresh_user_token(_refresh_token: str, *, timeout_s: float) -> None:
        assert renewal_failure is not None
        raise renewal_failure

    app = FastAPI()
    app.include_router(github_relay.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_agent_app_credentials] = lambda: SimpleNamespace(
        api_address=GITHUB_API,
        cipher=cipher or SimpleNamespace(decrypt=lambda ciphertext: _OWNER_TOKEN),
        request_timeout_s=30.0,
        refresh_user_token=refresh_user_token,
    )
    app.dependency_overrides[github_relay.get_relay_client] = lambda: client_for_github
    # Each test's own bounds, so no request of another test is counted against it.
    held = limits if limits is not None else GitHubLimits()
    app.dependency_overrides[github_relay.get_limits] = lambda: held
    later = records if records is not None else PullRequestRecords(delays=())
    app.dependency_overrides[github_relay.get_records] = lambda: later
    return app


async def _send(
    store: _Store,
    github: _GitHub,
    method: str,
    url: str,
    *,
    auth: str | None = None,
    upstream: httpx.AsyncClient | None = None,
    limits: GitHubLimits | None = None,
    records: PullRequestRecords | None = None,
    renewal_failure: Exception | None = None,
    cipher: Any = None,
    **kwargs: Any,
) -> httpx.Response:
    client_for_github = upstream if upstream is not None else _upstream(github)
    app = _app(store, client_for_github, limits, records, renewal_failure, cipher)
    headers = dict(kwargs.pop("headers", {}))
    if auth is not None:
        headers["Authorization"] = auth
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="https://x") as client:
            return await client.request(method, url, headers=headers, **kwargs)
    finally:
        if upstream is None:
            await client_for_github.aclose()


def _placeholder(generation: int = 2) -> str:
    return mint_residency_github_token(thread_id="athr_1", residency_generation=generation)


def _basic(token: str) -> str:
    return "Basic " + base64.b64encode(f"x-access-token:{token}".encode()).decode()


def _pkt(text: str) -> bytes:
    return f"{len(text) + 4:04x}".encode() + text.encode()


async def test_the_conversation_s_repository_is_reached_with_the_owner_s_token():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/pulls?state=open",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 200
    (sent,) = github.requests
    assert str(sent.url) == "https://api.github.com/repos/owner/repo/pulls?state=open"
    assert sent.headers["authorization"] == f"Bearer {_OWNER_TOKEN}"


@pytest.mark.parametrize(
    ("method", "url"),
    [
        (
            "DELETE",
            "https://api.github.com/repos/owner/repo/issues/1/labels/"
            "x%5C..%5C..%5C..%5C..%5Cgit%5Crefs%5Cheads%5Cmain",
        ),
    ],
)
async def test_an_escaped_backslash_does_not_reach_github(method, url):
    """Read with ``\\`` as ``/``, these are ``GET hooks`` and a branch deletion."""
    github = _GitHub()
    response = await _send(_Store(), github, method, url, auth=f"token {_placeholder()}")
    assert response.status_code == 403
    assert response.json() == {"message": "a backslash in a path is not relayed"}
    assert github.requests == []


@pytest.mark.parametrize(
    "name",
    ["X_HTTP_Method_Override", "X-HTTP_Method-Override"],
)
async def test_a_method_override_header_spelled_with_underscores_does_not_reach_github(name):
    """Rack and other CGI-style servers file ``_`` and ``-`` under one name."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "t", "head": "feature", "base": "dev"},
        headers={name: "DELETE"},
    )
    assert response.status_code == 200
    (sent,) = github.requests
    assert sent.method == "POST"
    assert name.lower() not in {header.lower() for header in sent.headers}


async def test_a_cookie_one_answer_sets_goes_out_with_no_later_request():
    """Every owner's requests share one client, which keeps nothing between them."""
    github = _GitHub(headers={"set-cookie": "_gh_sess=first-caller; Path=/"})
    async with _upstream(github) as upstream:
        as_owner = await _send(
            _Store(),
            github,
            "GET",
            "https://api.github.com/repos/owner/repo",
            auth=f"token {_placeholder()}",
            upstream=upstream,
        )
        as_nobody = await _send(
            _Store(), github, "GET", "https://api.github.com/repos/owner/repo", upstream=upstream
        )
    assert as_owner.status_code == as_nobody.status_code == 200
    assert [request.headers.get("cookie") for request in github.requests] == [None, None]


async def _answer_as_received(
    github: _GitHub, url: str, accept_encoding: str | None, **headers: str
) -> tuple[httpx.Headers, bytes]:
    """The answer's headers and its body as sent, for a client that offers ``accept_encoding``."""
    async with _upstream(github) as upstream:
        transport = ASGITransport(app=_app(_Store(), upstream, None))
        async with AsyncClient(transport=transport) as client:
            request = client.build_request("GET", url, headers=headers)
            # The test client offers gzip unless told otherwise.
            del request.headers["accept-encoding"]
            if accept_encoding is not None:
                request.headers["accept-encoding"] = accept_encoding
            answer = await client.send(request, stream=True)
            return answer.headers, b"".join([chunk async for chunk in answer.aiter_raw()])


_RELEASE = "https://api.github.com/repos/cli/cli/releases/latest"


@pytest.mark.parametrize("url", [_RELEASE, "https://api.github.com/repos/owner/repo"])
async def test_a_client_that_offers_no_encoding_gets_a_plain_answer(url):
    """Plain ``curl`` offers none, and what reads its output cannot decode gzip."""
    github = _GitHub(body={"tag_name": "v1.2.3"})
    headers, body = await _answer_as_received(
        github, url, None, authorization=f"token {_placeholder()}"
    )
    assert "content-encoding" not in headers
    assert json.loads(body) == {"tag_name": "v1.2.3"}


# What gh, git and ``curl --compressed`` send, and a client that refuses every encoding.
@pytest.mark.parametrize("offered", ["gzip", "deflate, gzip, br, zstd", "identity", ""])
async def test_an_encoding_the_client_names_is_what_github_is_asked_for(offered):
    github = _GitHub(body={"tag_name": "v1.2.3"})
    headers, body = await _answer_as_received(github, _RELEASE, offered)
    (sent,) = github.requests
    assert sent.headers["accept-encoding"] == offered
    if "gzip" in offered:
        assert headers["content-encoding"] == "gzip"
        body = gzip.decompress(body)
    assert json.loads(body) == {"tag_name": "v1.2.3"}


async def test_another_repository_is_reached_as_nobody():
    github = _GitHub()
    await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/other/repo/pulls",
        auth=f"token {_placeholder()}",
    )
    (sent,) = github.requests
    assert "authorization" not in sent.headers


async def test_a_placeholder_without_a_running_turn_buys_nothing():
    github = _GitHub()
    stopped = await _send(
        _Store(running=False),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder()}",
    )
    rotated = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder(generation=1)}",
    )
    forged = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth="token agh.e30.AAAA",
    )
    assert [stopped.status_code, rotated.status_code, forged.status_code] == [401, 401, 401]
    assert github.requests == []


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("POST", "https://api.github.com/graphql"),
        # A branch of another repository in the fork network.
        ("GET", "https://api.github.com/repos/owner/repo/compare/main...someone%3Afork%3Asecret"),
        # GitHub reads ``prod%2Feu`` as one environment; the policy reads it decoded.
        ("GET", "https://api.github.com/repos/owner/repo/environments/prod%2Feu/variables"),
    ],
)
async def test_refused_requests_never_reach_github(method, url):
    github = _GitHub()
    response = await _send(_Store(), github, method, url, auth=f"token {_placeholder()}")
    assert response.status_code == 403
    assert "message" in response.json()
    assert github.requests == []


@pytest.mark.parametrize(
    ("configured", "app_name"),
    [
        (None, "Cloud Agent"),
        ("Acme", "Acme"),
        # A name an admin cleared shows as the web app shows it, not as a gap.
        ("   ", "Cloud Agent"),
    ],
)
async def test_an_owner_without_github_is_told_to_connect_it(monkeypatch, configured, app_name):
    """The message names this deployment's application, and links nowhere of its own."""
    if configured is None:
        monkeypatch.delenv("AGENT_WEB_APP_NAME", raising=False)
    else:
        monkeypatch.setenv("AGENT_WEB_APP_NAME", configured)
    github = _GitHub()
    response = await _send(
        _Store(connected=False),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 403
    assert response.json() == {
        "message": "The owner of this chat has not connected GitHub, or must reconnect it, "
        f"in {app_name} before this chat can act on GitHub as them."
    }
    assert github.requests == []


async def test_an_owner_whose_token_is_for_another_address_is_told_so():
    github = _GitHub()
    store = _Store(connected_to="https://github.example.org/api/v3")
    pull = "https://api.github.com/repos/owner/repo"
    response = await _send(store, github, "GET", pull, auth=f"token {_placeholder()}")
    assert response.status_code == 403
    assert response.json() == {"message": github_user_token.ADDRESS_CHANGED}
    assert github.requests == []


async def test_an_owner_s_own_credential_passes_through_untouched():
    github = _GitHub()
    await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/graphql",
        auth="Bearer ghp_owner_injected",
        json={"query": "{viewer{login}}"},
    )
    (sent,) = github.requests
    assert sent.headers["authorization"] == "Bearer ghp_owner_injected"


async def test_an_escaped_repository_segment_is_refused():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner%2Frepo/x/pulls",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 400
    assert github.requests == []


@pytest.mark.parametrize(
    "html_url",
    [
        "https://github.com/owner/repo/pull/42",
        # GitHub names a repository in its own letter case, whatever the conversation's.
        "https://github.com/Owner/Repo/pull/42",
    ],
)
async def test_a_created_pull_request_is_recorded_for_the_conversation(html_url):
    github = _GitHub(
        201,
        {
            "number": 42,
            "html_url": html_url,
            "head": {"ref": "fix/model-picker"},
            "base": {"ref": "dev"},
            "draft": True,
        },
    )
    store = _Store()
    response = await _send(
        store,
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "Fix", "head": "fix/model-picker", "base": "dev", "draft": True},
    )
    assert response.status_code == 201
    assert response.json()["number"] == 42
    assert json.loads(github.bodies[0])["head"] == "fix/model-picker"
    assert store.recorded == [
        {
            "thread_id": "athr_1",
            "job_id": "ajob_1",
            "user_id": "user_1",
            "repo": "owner/repo",
            "number": 42,
            "url": html_url,
            "head_ref": "fix/model-picker",
            "base_ref": "dev",
            "draft": True,
        }
    ]


async def _create_pull_request(
    store: _Store,
    html_url: str = "https://github.com/owner/repo/pull/42",
    records: PullRequestRecords | None = None,
    github_class: type[_GitHub] = _GitHub,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    github = github_class(201, {"number": 42, "html_url": html_url, "head": {"ref": "fix"}})
    return await _send(
        store,
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "Fix", "head": "fix", "base": "dev"},
        records=records,
        headers=headers or {},
    )


class _BrotliGitHub(_GitHub):
    """A GitHub that answers a request that offers Brotli in Brotli."""

    async def handle(self, request: httpx.Request) -> httpx.Response:
        answer = await super().handle(request)
        if "br" in request.headers.get("accept-encoding", ""):
            answer.headers["content-encoding"] = "br"
        return answer


@pytest.mark.parametrize("offered", ["gzip, deflate, br", "br", "identity"])
async def test_a_created_pull_request_is_read_whatever_encoding_its_client_offers(offered):
    """The relay reads this answer, and decodes no Brotli."""
    store = _Store()
    response = await _create_pull_request(
        store, github_class=_BrotliGitHub, headers={"Accept-Encoding": offered}
    )
    assert response.status_code == 201 and response.json()["number"] == 42
    assert [row["number"] for row in store.recorded] == [42]


@pytest.mark.parametrize(
    "html_url",
    [
        "https://github.com.evil.example/owner/repo/pull/42",
        "javascript:alert(1)//https://github.com/owner/repo/pull/42",
        "https://github.com/other/repo/pull/42",
        "https://github.com/owner/repo/pull/42\n",
    ],
)
async def test_an_answer_naming_another_page_records_no_pull_request(html_url):
    """The conversation shows the address as a link, so only GitHub's own page for it is one."""
    store = _Store()
    response = await _create_pull_request(store, html_url)
    assert response.status_code == 201
    assert response.json()["html_url"] == html_url
    assert store.recorded == []


def _logged(records: list[logging.LogRecord], event: str) -> list[logging.LogRecord]:
    return [record for record in records if record.getMessage() == event]


async def _written(records: PullRequestRecords) -> None:
    """Return once no record waits to be written any more."""
    async with asyncio.timeout(5):
        while records.count:
            await asyncio.sleep(0)


async def test_a_created_pull_request_is_answered_before_it_can_be_recorded(caplog):
    """An error here would have the agent create it again, which GitHub refuses."""
    store = _Store(record_failures=[TimeoutError("no connection"), OSError("the database is away")])
    records = PullRequestRecords(delays=(0.0,) * 5, answer_wait_s=0.0)
    with caplog.at_level(logging.INFO, logger="cloud_agent.github_relay"):
        response = await _create_pull_request(store, records=records)
        assert response.status_code == 201 and response.json()["number"] == 42
        await _written(records)
    assert [row["number"] for row in store.recorded] == [42]
    assert len(_logged(caplog.records, "agent_github_relay_pull_request_retry")) == 2
    [recorded] = _logged(caplog.records, "agent_github_relay_pull_request_recorded")
    assert (recorded.thread_id, recorded.job_id, recorded.pr_number) == ("athr_1", "ajob_1", 42)


async def test_a_pull_request_is_recorded_by_the_time_it_is_answered():
    """The owner's page, told of the answer, reads the record at once."""
    store = _Store(record_failures=[OSError("the database is away")])
    records = PullRequestRecords(delays=(0.0,))
    await _create_pull_request(store, records=records)
    assert [row["number"] for row in store.recorded] == [42]


async def test_a_pull_request_that_is_never_recorded_is_logged(caplog):
    """Given up within a bound, with what it takes to record it by hand."""
    store = _Store(record_failures=[OSError("the database is away")] * 10)
    records = PullRequestRecords(delays=(0.0, 0.0))
    with caplog.at_level(logging.INFO, logger="cloud_agent.github_relay"):
        response = await _create_pull_request(store, records=records)
        await _written(records)
    assert response.status_code == 201
    assert store.recorded == [] and len(store.record_failures) == 7  # tried three times
    [lost] = _logged(caplog.records, "agent_github_relay_pull_request_lost")
    assert lost.levelno == logging.ERROR
    assert (lost.thread_id, lost.job_id, lost.pr_number) == ("athr_1", "ajob_1", 42)


async def test_a_write_the_database_never_answers_is_ended_and_tried_again(monkeypatch):
    monkeypatch.setattr(_github_relay_records, "_TRY_S", 0.01)
    store = _Store()
    write = store.github_relay.record_pull_request
    hung = 0

    async def hangs_once(**row: Any) -> None:
        nonlocal hung
        if not hung:
            hung += 1
            await asyncio.Event().wait()
        await write(**row)

    store.github_relay.record_pull_request = hangs_once
    records = PullRequestRecords(delays=(0.0,), answer_wait_s=0.0)
    assert (await _create_pull_request(store, records=records)).status_code == 201
    await _written(records)
    assert [row["number"] for row in store.recorded] == [42]


async def test_a_pull_request_whose_answer_breaks_off_is_a_refusal_that_says_so():
    """GitHub may have created it, and an agent that tries again at once meets it."""

    class Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"number": 42,'
            raise httpx.ReadError("connection reset")

    def handle(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(201, headers={"content-type": "application/json"}, stream=Broken())

    limits, store = GitHubLimits(), _Store()
    async with github_relay.relay_client(httpx.MockTransport(handle)) as upstream:
        response = await _send(
            store,
            _GitHub(),
            "POST",
            "https://api.github.com/repos/owner/repo/pulls",
            auth=f"token {_placeholder()}",
            json={"title": "Fix", "head": "fix", "base": "dev"},
            upstream=upstream,
            limits=limits,
        )
    assert response.status_code == 502
    assert "may have been carried out" in response.json()["message"]
    assert store.recorded == []
    assert limits.in_flight == 0


@pytest.mark.parametrize("database_back", [True, False])
async def test_a_process_that_stops_tries_each_waiting_record_once_more(caplog, database_back):
    failures = [OSError("the database is away")] * (1 if database_back else 5)
    store = _Store(record_failures=failures)
    records = PullRequestRecords(delays=(3600.0, 3600.0), answer_wait_s=0.0)
    with caplog.at_level(logging.INFO, logger="cloud_agent.github_relay"):
        await _create_pull_request(store, records=records)
        async with asyncio.timeout(5):
            while len(store.record_failures) == len(failures):
                await asyncio.sleep(0)
        assert store.recorded == [] and records.count == 1
        await records.close()
    assert records.count == 0
    assert [row["number"] for row in store.recorded] == ([42] if database_back else [])
    lost = _logged(caplog.records, "agent_github_relay_pull_request_lost")
    assert len(lost) == (0 if database_back else 1)


_LFS_BATCH = "https://github.com/owner/repo.git/info/lfs/objects/batch"
_LFS_TYPE = "application/vnd.git-lfs+json"


async def _lfs(github: _GitHub, body: Any) -> httpx.Response:
    """What ``git lfs`` gets for a batch request, sent as it sends one."""
    return await _send(
        _Store(),
        github,
        "POST",
        _LFS_BATCH,
        auth=_basic(_placeholder()),
        content=json.dumps(body).encode(),
        headers={"Accept": _LFS_TYPE, "Content-Type": f"{_LFS_TYPE}; charset=utf-8"},
    )


def _lfs_objects(**step: Any) -> dict[str, Any]:
    download = {"href": "https://objects.example/1?X-Amz-Signature=abc", "expires_in": 3600, **step}
    return {"objects": [{"oid": "1" * 64, "size": 3, "actions": {"download": download}}]}


async def test_git_lfs_reads_the_conversation_s_objects_as_its_owner():
    """Without the owner's token a private repository's files stayed pointers."""
    github = _GitHub(body=_lfs_objects())
    asked = {"operation": "download", "transfers": ["basic"], "objects": [{"oid": "1" * 64}]}
    response = await _lfs(github, asked)
    assert response.status_code == 200
    assert response.json() == _lfs_objects()
    (sent,) = github.requests
    assert sent.headers["authorization"] == _basic(_OWNER_TOKEN)
    assert sent.headers["accept"] == sent.headers["content-type"] == _LFS_TYPE
    assert json.loads(github.bodies[0]) == asked


@pytest.mark.parametrize(
    ("body", "said"),
    [
        ({"operation": "upload", "objects": []}, "uploading Git LFS objects"),
        ({"objects": []}, "only a Git LFS download"),
        ([], "only a Git LFS download"),
    ],
)
async def test_a_git_lfs_upload_does_not_reach_github(body, said):
    """An answer to one can hold a credential; ``git lfs`` prints a JSON answer's message."""
    github = _GitHub()
    response = await _lfs(github, body)
    assert response.status_code == 403
    assert response.headers["content-type"] == _LFS_TYPE
    assert said in response.json()["message"]
    assert github.requests == []


async def test_a_refused_git_lfs_request_says_why_in_json():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/info/lfs/locks",
        auth=_basic(_placeholder()),
        json={"path": "a.bin"},
    )
    assert response.status_code == 403
    assert "Git LFS" in response.json()["message"]
    assert github.requests == []


@pytest.mark.parametrize(
    "address",
    [
        "owner/repo.git/info/lfs/objects/batch",
        "owner/repo.git/info/lfs/locks/verify",
        "owner/repo/info/lfs/objects/batch",
        "owner/repo.GIT/info/lfs/locks/verify",
        "other/repo.git/info/lfs/objects/batch",
    ],
)
@pytest.mark.parametrize(("status", "answered"), [(401, 403), (404, 404)])
async def test_git_lfs_never_gets_a_401_for_a_credential_it_sent(address, status, answered):
    """It met each 401 with the same placeholder, thousands of times."""
    github, limits = _GitHub(status, {"message": "GitHub"}), GitHubLimits()
    response = await _send(
        _Store(),
        github,
        "POST",
        f"https://github.com/{address}",
        auth=_basic(_placeholder()),
        json={"operation": "download", "objects": []},
        limits=limits,
    )
    assert response.status_code == answered
    if status == 401:
        assert "reconnect GitHub" in response.json()["message"]
        assert "renamed" in response.json()["message"]
    assert limits.in_flight == 0


async def test_git_lfs_that_outlives_its_turn_gets_a_403_with_the_reason():
    github = _GitHub()
    store = _Store(running=False)
    response = await _send(store, github, "POST", _LFS_BATCH, auth=_basic(_placeholder()), json={})
    assert response.status_code == 403
    assert "no running turn" in response.json()["message"]
    assert github.requests == []


@pytest.mark.parametrize("status", [200, 201, 203])
async def test_a_git_lfs_answer_of_any_success_is_written_out_again(status):
    github = _GitHub(status, {**_lfs_objects(), "note": "x"}, {"x-note": "x"})
    response = await _lfs(github, {"operation": "download", "objects": []})
    assert response.status_code == status
    assert response.json() == _lfs_objects()
    assert "x-note" not in response.headers


@pytest.mark.parametrize("rest", ["objects/batch", "locks/verify"])
@pytest.mark.parametrize("status", [301, 307, 308])
async def test_git_lfs_is_told_that_its_repository_was_renamed(rest, status):
    """It followed the redirect to a name the session has no credential for."""
    location = f"https://github.com/owner/new.git/info/lfs/{rest}"
    github, limits = _GitHub(status, _lfs_objects(), {"location": location}), GitHubLimits()
    response = await _send(
        _Store(),
        github,
        "POST",
        f"https://github.com/owner/repo.git/info/lfs/{rest}",
        auth=_basic(_placeholder()),
        json={"operation": "download", "objects": []},
        limits=limits,
    )
    assert response.status_code == 403
    assert "location" not in response.headers
    assert set(response.json()) == {"message"}
    assert "'owner/repo' was renamed or moved" in response.json()["message"]
    assert "Start a new chat" in response.json()["message"]
    assert len(github.requests) == 1
    assert limits.in_flight == 0


async def test_a_git_lfs_answer_without_end_is_not_held(monkeypatch):
    monkeypatch.setattr(github_relay, "_MAX_LFS_ANSWER", 100)
    response = await _lfs(_GitHub(body=_lfs_objects()), {"operation": "download", "objects": []})
    assert response.status_code == 502
    assert "too large" in response.json()["message"]


async def test_a_git_lfs_answer_that_breaks_off_is_a_502():
    class _BreaksOff(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b'{"objects": ['
            raise httpx.ReadError("gone")

    class _Breaking(_GitHub):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, stream=_BreaksOff())

    limits = GitHubLimits()
    response = await _send(
        _Store(),
        _Breaking(),
        "POST",
        _LFS_BATCH,
        auth=_basic(_placeholder()),
        json={"operation": "download"},
        limits=limits,
    )
    assert response.status_code == 502
    assert "broke off" in response.json()["message"]
    assert limits.in_flight == 0


async def test_a_git_lfs_request_without_a_credential_is_asked_for_one():
    """The first request of ``git lfs`` holds none; it asks its helper once GitHub says so."""
    github = _GitHub(401, {"message": "Requires authentication"})
    response = await _send(_Store(), github, "POST", _LFS_BATCH, json={"operation": "download"})
    assert response.status_code == 401


async def test_an_operation_named_twice_does_not_reach_github():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        _LFS_BATCH,
        auth=_basic(_placeholder()),
        content=b'{"operation": "download", "Operation": "upload", "objects": []}',
        headers={"Content-Type": _LFS_TYPE},
    )
    assert response.status_code == 400
    assert github.requests == []


async def test_a_git_lfs_answer_that_holds_a_credential_is_withheld(caplog):
    github = _GitHub(body=_lfs_objects(header={"Authorization": _basic(_OWNER_TOKEN)}))
    with caplog.at_level(logging.INFO, logger="cloud_agent.github_relay"):
        response = await _lfs(github, {"operation": "download", "objects": []})
    assert response.status_code == 502
    assert _OWNER_TOKEN not in response.text and _basic(_OWNER_TOKEN) not in response.text
    [logged] = _logged(caplog.records, "agent_github_relay_lfs_answer_withheld")
    assert logged.thread_id == "athr_1"


async def test_github_s_own_refusal_of_a_git_lfs_request_is_passed_on():
    github = _GitHub(404, {"message": "Not Found"})
    response = await _lfs(github, {"operation": "download", "objects": []})
    assert response.status_code == 404
    assert response.json() == {"message": "Not Found"}


_RENEWAL_FAILURES = [
    pytest.param(GitHubAppError("could not refresh (502)", status=502), id="refused"),
    pytest.param(httpx.ReadTimeout("timed out"), id="timeout"),
]


@pytest.mark.parametrize("failure", _RENEWAL_FAILURES)
async def test_the_stored_token_is_used_while_it_works_when_its_renewal_fails(failure):
    """A renewal starts minutes before the token ends, so a passing failure costs nothing."""
    github, store = _GitHub(), _Store(expires_in=timedelta(minutes=2))
    response = await _send(
        store,
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder()}",
        renewal_failure=failure,
    )
    assert response.status_code == 200
    (sent,) = github.requests
    assert sent.headers["authorization"] == f"Bearer {_OWNER_TOKEN}"
    assert store.cleared == []


@pytest.mark.parametrize("failure", _RENEWAL_FAILURES)
@pytest.mark.parametrize("url", ["https://api.github.com/repos/owner/repo", _GIT_REFS])
async def test_an_ended_token_that_cannot_be_renewed_now_is_refused_for_now(
    monkeypatch, failure, url
):
    monkeypatch.setattr(github_user_token, "_WAIT_INTERVAL_S", 0)
    github, store = _GitHub(), _Store(expires_in=-timedelta(minutes=1))
    response = await _send(
        store,
        github,
        "GET",
        url,
        auth=f"token {_placeholder()}",
        renewal_failure=failure,
    )
    assert response.status_code == 503
    assert int(response.headers["retry-after"]) > 0
    assert "Try again" in response.text
    assert github.requests == [] and store.cleared == []


@pytest.mark.parametrize("expires_in", [timedelta(hours=1), -timedelta(hours=1)])
async def test_a_stored_token_this_deployment_cannot_read_is_not_said_to_be_renewed(
    caplog, expires_in
):
    """As after the key was replaced: only a new connection ends it, so no retry is offered."""
    github, store = _GitHub(), _Store(expires_in=expires_in)
    with caplog.at_level(logging.INFO, logger="cloud_agent.github_relay"):
        answers = [
            await _send(
                store,
                github,
                "GET",
                "https://api.github.com/repos/owner/repo",
                auth=f"token {_placeholder()}",
                cipher=SourceControlCipher("the key that replaced the token's own"),
            )
            for _ in range(2)
        ]
    for answer in answers:
        assert answer.status_code == 403
        assert "retry-after" not in answer.headers
        assert "must disconnect GitHub in Cloud Agent and connect it again" in answer.text
    assert github.requests == [] and store.cleared == []
    logged = _logged(caplog.records, "agent_github_relay_token_unreadable")
    assert [(record.levelno, record.thread_id) for record in logged] == [
        (logging.ERROR, "athr_1")
    ] * 2


async def test_creating_a_tag_through_the_api_is_refused():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        json={"ref": "refs/tags/v1", "sha": _OID},
    )
    assert response.status_code == 403
    assert github.requests == []


@pytest.mark.parametrize(
    ("url", "body"),
    [
        (
            "https://api.github.com/repos/owner/repo/git/refs?ref=refs/tags/v1",
            {"ref": "refs/heads/x", "sha": _OID},
        ),
        (
            "https://api.github.com/repos/owner/repo/pulls?base=main",
            {"title": "Fix", "head": "fix", "base": "dev"},
        ),
    ],
    ids=["ref-creation", "pull-request"],
)
async def test_a_checked_body_with_a_query_string_never_reaches_github(url, body):
    """GitHub may read a parameter from the query string as from the body the relay checked."""
    github = _GitHub()
    response = await _send(_Store(), github, "POST", url, auth=f"token {_placeholder()}", json=body)
    assert response.status_code == 403
    assert github.requests == []


@pytest.mark.parametrize(
    ("url", "status"),
    [
        ("https://api.github.com/repos/owner/repo/git/refs", 403),
        ("https://api.github.com/repos/owner/repo/pulls", 400),
    ],
    ids=["ref-creation", "pull-request"],
)
async def test_a_checked_body_sent_as_a_form_never_reaches_github(url, status):
    """A form could read as another document than the JSON the relay checked."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        url,
        auth=f"token {_placeholder()}",
        content=json.dumps({"ref": "refs/heads/x", "sha": _OID, "note": "&ref=refs/tags/v1&"}),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    assert response.status_code == status
    assert response.json() == {
        "message": "the request body must be sent as JSON (Content-Type: application/json)"
    }
    assert github.requests == []


@pytest.mark.parametrize(
    "body",
    [
        b'{"ref": "refs/tags/v1", "sha": "' + _OID.encode() + b'", "ref": "refs/heads/x"}',
        b'{"ref": "refs/heads/x", "sha": "' + _OID.encode() + b'", "REF": "refs/tags/v1"}',
    ],
    ids=["twice", "in-another-letter-case"],
)
async def test_a_key_named_twice_never_reaches_github(body):
    """Readers differ on which of the two they keep, so the check might read the other."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        content=body,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    assert response.json() == {"message": "the request body names a key twice"}
    assert github.requests == []


async def test_github_is_sent_the_checked_document_not_the_bytes_it_came_as():
    """Written out again, with the relay's own type and length, and no encoding of the caller's."""
    github = _GitHub()
    body = b'{ "ref" : "refs/heads/x",\n  "sha": "' + _OID.encode() + b'", "note": "caf\\u00e9" }'
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        content=body,
        headers={
            "Content-Type": "application/vnd.github+json; charset=utf-8",
            "Content-Encoding": "identity",
        },
    )
    assert response.status_code == 200
    checked = json.dumps({"ref": "refs/heads/x", "sha": _OID, "note": "café"}).encode()
    assert github.bodies == [checked]
    (sent,) = github.requests
    assert sent.headers["content-type"] == "application/json"
    assert sent.headers["content-length"] == str(len(checked))
    assert "content-encoding" not in sent.headers


async def test_a_branch_push_is_forwarded_byte_for_byte_as_the_owner():
    github = _GitHub()
    body = _pkt(f"{_ZERO} {_OID} refs/heads/fix\0report-status\n") + b"0000PACK-bytes"
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=body,
        headers={"Content-Type": "application/x-git-receive-pack-request"},
    )
    assert response.status_code == 200
    assert github.bodies == [body]
    assert github.requests[0].headers["authorization"] == _basic(_OWNER_TOKEN)


@pytest.mark.parametrize("fate", ["ended", "another", "running"])
@pytest.mark.parametrize(
    ("url", "body"),
    [
        (
            "https://github.com/owner/repo.git/git-receive-pack",
            _pkt(f"{_ZERO} {_OID} refs/heads/fix\0report-status\n") + b"0000PACK-bytes",
        ),
        (
            "https://api.github.com/repos/owner/repo/git/refs",
            json.dumps({"ref": "refs/heads/x", "sha": _OID}).encode(),
        ),
    ],
    ids=["push", "json"],
)
async def test_a_checked_body_slow_to_arrive_goes_on_only_for_the_turn_that_sent_it(
    monkeypatch, url, body, fate
):
    monkeypatch.setattr(live_turn, "TURN_FRESH_S", 0.01)
    store, github, limits = _Store(), _GitHub(), GitHubLimits()
    resolve = store.github_relay.resolve_github_caller

    async def later(**residency):
        caller = await resolve(**residency)
        return None if fate == "ended" else {**caller, "attempt_id": 1 + (fate == "another")}

    async def slowly():
        yield body[:10]
        monkeypatch.setattr(store.github_relay, "resolve_github_caller", later)
        await asyncio.sleep(0.05)
        yield body[10:]

    auth = _basic(_placeholder()) if "receive-pack" in url else f"token {_placeholder()}"
    response = await _send(store, github, "POST", url, auth=auth, content=slowly(), limits=limits)
    assert response.status_code == (200 if fate == "running" else 401)
    assert github.bodies == ([body] if fate == "running" else [])
    assert limits.in_flight == 0


@pytest.mark.parametrize(
    ("command", "encoding", "status"),
    [
        (
            f"{_OID} {_ZERO} refs/heads/dev",
            "identity",
            "ng refs/heads/dev deleting a branch or tag is not allowed from this session\n",
        ),
        (
            f"{_ZERO} {_OID} refs/tags/v1",
            "gzip",
            "ng refs/tags/v1 only branches may be pushed from this session\n",
        ),
    ],
    ids=["delete", "tag-gzip"],
)
async def test_a_push_that_deletes_or_tags_is_refused_as_git_reports_it(command, encoding, status):
    github = _GitHub()
    body = _pkt(f"{command}\0report-status\n") + b"0000PACK"
    headers = {"Content-Type": "application/x-git-receive-pack-request"}
    if encoding == "gzip":
        body = gzip.compress(body)
        headers["Content-Encoding"] = "gzip"
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=body,
        headers=headers,
    )
    assert response.status_code == 200
    assert response.content == _pkt("unpack ok\n") + _pkt(status) + b"0000"
    assert github.requests == []


async def _refused_push(sent: list[int], limits: GitHubLimits, pieces: int):
    """A tag's push, whose pack comes in ``pieces``; what the relay holds is noted at each."""
    yield _pkt(f"{_ZERO} {_OID} refs/tags/v1\0report-status\n") + b"0000"
    for _ in range(pieces):
        await asyncio.sleep(0)
        sent.append(limits.in_flight)
        yield b"P" * 1000


@pytest.mark.parametrize(
    ("bound", "read"), [(2 << 30, 20), (5_000, 6)], ids=["whole", "past-the-bound"]
)
async def test_the_rest_of_a_refused_push_is_read_without_a_place_at_github(
    monkeypatch, bound, read
):
    """git shows the refusal only if its connection lasts until it has sent the pack."""
    monkeypatch.setattr(pushes, "_MAX_REFUSED_PUSH_BYTES", bound)
    github, limits = _GitHub(), GitHubLimits()
    sent: list[int] = []
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=_refused_push(sent, limits, 20),
        headers={"Content-Type": "application/x-git-receive-pack-request"},
        limits=limits,
    )
    assert b"ng refs/tags/v1 " in response.content
    assert sent == [0] * read
    assert github.requests == []


async def _stalled_push(more: asyncio.Event):
    yield _pkt(f"{_ZERO} {_OID} refs/tags/v1\0report-status\n") + b"0000"
    await more.wait()
    yield b"PACK"


async def _send_refused(content: Any, store: _Store | None = None) -> None:
    """Push a tag as ``content`` and expect its refusal, with nothing sent to GitHub."""
    github = _GitHub()
    async with asyncio.timeout(10):
        response = await _send(
            store if store is not None else _Store(),
            github,
            "POST",
            "https://github.com/owner/repo.git/git-receive-pack",
            auth=_basic(_placeholder()),
            content=content,
            headers={"Content-Type": "application/x-git-receive-pack-request"},
        )
    assert b"ng refs/tags/v1 " in response.content
    assert github.requests == []


@pytest.mark.parametrize("bound", ["_REFUSED_PUSH_DEADLINE_S", "_REFUSED_PUSH_IDLE_S"])
async def test_a_refused_push_that_stops_arriving_is_answered(monkeypatch, bound):
    monkeypatch.setattr(pushes, bound, 0.05)
    await _send_refused(_stalled_push(asyncio.Event()))
    assert pushes._REFUSED_PUSHES.in_flight == 0


async def test_a_refused_push_may_take_longer_than_it_may_send_nothing(monkeypatch):
    monkeypatch.setattr(pushes, "_REFUSED_PUSH_IDLE_S", 0.5)
    read: list[int] = []

    async def slow():
        yield _pkt(f"{_ZERO} {_OID} refs/tags/v1\0report-status\n") + b"0000"
        for number in range(8):
            await asyncio.sleep(0.1)
            read.append(number)
            yield b"P"

    await _send_refused(slow())
    assert read == list(range(8))


@pytest.mark.parametrize("bounds", [{"per_residency": 1}, {"total": 1}], ids=["one-chat", "in-all"])
async def test_a_refused_push_past_the_bound_is_answered_at_once(monkeypatch, bounds):
    held = GitHubLimits(**bounds)
    monkeypatch.setattr(pushes, "_REFUSED_PUSHES", held)
    more = asyncio.Event()
    async with asyncio.TaskGroup() as tasks:
        first = tasks.create_task(_send_refused(_stalled_push(more)))
        while held.in_flight == 0:
            assert not first.done()
            await asyncio.sleep(0)
        await _send_refused(_stalled_push(asyncio.Event()))
        assert held.in_flight == 1 and not first.done()
        more.set()
    assert held.in_flight == 0


async def test_a_refused_push_is_answered_when_the_process_is_told_to_stop():
    async with asyncio.TaskGroup() as tasks:
        push = tasks.create_task(_send_refused(_stalled_push(asyncio.Event())))
        while pushes._REFUSED_PUSHES.in_flight == 0:
            assert not push.done()
            await asyncio.sleep(0)
        STOP_NOTICE.give()
    await _send_refused(_stalled_push(asyncio.Event()))


async def test_a_token_github_refuses_is_forgotten_so_the_owner_reconnects():
    github = _GitHub(401, {"message": "Bad credentials"})
    store = _Store()
    response = await _send(
        store,
        github,
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 401
    assert store.cleared == ["user_1"]


async def test_a_401_from_one_endpoint_does_not_cost_the_owner_their_connection():
    """Some endpoints take another kind of credential and answer 401 to any user token."""

    class OneEndpoint(_GitHub):
        async def handle(self, request: httpx.Request) -> httpx.Response:
            self.status = 200 if request.url.path == "/user" else 401
            return await super().handle(request)

    github = OneEndpoint()
    store = _Store()
    response = await _send(
        store,
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/installation",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 401
    assert [request.url.path for request in github.requests][-1] == "/user"
    assert store.cleared == []

    # Asked again within the minute, GitHub is not asked about the token again:
    # the owner's rate limit is not spent twice on each such request.
    await _send(
        store,
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/installation",
        auth=f"token {_placeholder()}",
    )
    assert [request.url.path for request in github.requests].count("/user") == 1
    assert store.cleared == []


async def _pieces(body: bytes, size: int):
    for start in range(0, len(body), size):
        yield body[start : start + size]


async def test_a_push_arriving_in_small_pieces_is_not_read_again_for_each(monkeypatch):
    reads: list[int] = []
    split = pushes.split_push_commands

    def counted(data: bytes):
        reads.append(len(data))
        return split(data)

    monkeypatch.setattr(pushes, "split_push_commands", counted)
    github = _GitHub()
    updates = b"".join(_pkt(f"{_ZERO} {_OID} refs/heads/b{n}\n") for n in range(400))
    body = updates + b"0000PACK-bytes"
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=_pieces(body, 64),
        headers={"Content-Type": "application/x-git-receive-pack-request"},
    )
    assert response.status_code == 200
    assert github.bodies == [body]
    assert len(body) // 64 > 500 and len(reads) < 30


async def test_a_small_gzip_push_is_not_inflated_past_what_ref_updates_may_take(monkeypatch):
    reads: list[int] = []
    split = pushes.split_push_commands

    def counted(data: bytes):
        reads.append(len(data))
        return split(data)

    monkeypatch.setattr(pushes, "split_push_commands", counted)
    github = _GitHub()
    line = _pkt(f"{_ZERO} {_OID} refs/heads/branch\n")
    plain = line * (8 * pushes.MAX_PUSH_COMMAND_BYTES // len(line))  # never flushed
    body = gzip.compress(plain)
    assert len(body) < pushes.MAX_PUSH_COMMAND_BYTES // 8
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=body,
        headers={
            "Content-Type": "application/x-git-receive-pack-request",
            "Content-Encoding": "gzip",
        },
    )
    assert response.status_code == 200 and b"ERR " in response.content
    assert github.requests == []
    assert max(reads) <= pushes.MAX_PUSH_COMMAND_BYTES + 1


_PIECE = 1 << 16


def _gzip_header(flags: int = 0) -> bytes:
    """A gzip member's first ten bytes: magic, deflate, ``flags``, no time, Unix."""
    return b"\x1f\x8b\x08" + bytes([flags]) + b"\x00\x00\x00\x00\x00\x03"


async def _counted(head: bytes, repeated: bytes, total: int, sent: list[int]):
    """``head``, then ``repeated`` in pieces until ``total`` bytes, counting each as it is read."""
    piece = repeated * (_PIECE // len(repeated))
    sent.append(len(head))
    yield head
    while sum(sent) < total:
        sent.append(len(piece))
        yield piece


@pytest.mark.parametrize(
    ("head", "repeated"),
    [
        # A header that says a comment follows, and a comment that never ends.
        (_gzip_header(0x10), b"a"),
        # One empty, not final, stored block after another.
        (_gzip_header(), b"\x00\x00\x00\xff\xff"),
    ],
    ids=["endless-comment", "empty-blocks"],
)
async def test_gzip_that_inflates_to_nothing_is_refused_before_it_piles_up(head, repeated):
    """What arrives is held until the ref updates are whole, so it is bounded as received too."""
    github = _GitHub()
    sent: list[int] = []
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=_counted(head, repeated, 4 * pushes._MAX_PUSH_HEAD_BYTES, sent),
        headers={
            "Content-Type": "application/x-git-receive-pack-request",
            "Content-Encoding": "gzip",
        },
    )
    assert response.status_code == 200
    assert response.content == _pkt(
        "ERR the push names more ref updates than this session may send"
    )
    assert github.requests == []
    # Refused at the bound, not at the end of the body.
    assert sum(sent) <= len(head) + pushes._MAX_PUSH_HEAD_BYTES + _PIECE


async def test_a_gzip_push_with_ref_updates_near_their_bound_is_forwarded_whole():
    """The bound on what arrives refuses no push a client sends."""
    github = _GitHub()
    line = len(_pkt(f"{_ZERO} {_OID} refs/heads/b000000\n"))
    updates = b"".join(
        _pkt(f"{_ZERO} {os.urandom(20).hex()} refs/heads/b{n:06d}\n")
        for n in range(pushes.MAX_PUSH_COMMAND_BYTES // line - 1)
    )
    body = gzip.compress(updates + b"0000" + os.urandom(pushes._MAX_PUSH_HEAD_BYTES))
    assert len(body) > pushes._MAX_PUSH_HEAD_BYTES
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://github.com/owner/repo.git/git-receive-pack",
        auth=_basic(_placeholder()),
        content=_pieces(body, _PIECE),
        headers={
            "Content-Type": "application/x-git-receive-pack-request",
            "Content-Encoding": "gzip",
        },
    )
    assert response.status_code == 200
    assert github.bodies == [body]


async def test_a_push_whose_ref_updates_stop_arriving_is_refused_at_its_deadline(monkeypatch):
    """Until the ref updates are whole, what came is held; a body that stops is ended."""
    monkeypatch.setattr(pushes, "_PUSH_HEAD_DEADLINE_S", 0.05)
    github = _GitHub()
    never = asyncio.Event()

    async def stalled():
        yield _pkt(f"{_ZERO} {_OID} refs/heads/fix\0report-status\n")[:20]
        await never.wait()
        yield b"0000"

    async with asyncio.timeout(10):
        response = await _send(
            _Store(),
            github,
            "POST",
            "https://github.com/owner/repo.git/git-receive-pack",
            auth=_basic(_placeholder()),
            content=stalled(),
            headers={"Content-Type": "application/x-git-receive-pack-request"},
        )
    assert response.status_code == 200
    assert response.content == _pkt("ERR the push's ref updates took too long to arrive")
    assert github.requests == []


async def test_a_json_body_that_stops_arriving_is_refused_at_its_deadline(monkeypatch):
    """What came of a checked body is held until it is whole; a body that stops is ended."""
    monkeypatch.setattr(github_relay, "_JSON_BODY_DEADLINE_S", 0.05)
    limits = GitHubLimits()
    github = _GitHub()
    never = asyncio.Event()

    async def stalled():
        yield b'{"title": "Fix", "head": "fix", '
        await never.wait()
        yield b'"base": "dev"}'

    async with asyncio.timeout(10):
        response = await _send(
            _Store(),
            github,
            "POST",
            "https://api.github.com/repos/owner/repo/pulls",
            auth=f"token {_placeholder()}",
            content=stalled(),
            headers={"Content-Type": "application/json"},
            limits=limits,
        )
    assert response.status_code == 408
    assert response.json() == {"message": "The request body did not arrive in time."}
    assert github.requests == []
    assert limits.in_flight == 0


async def test_a_json_body_past_its_bound_is_refused_while_it_arrives():
    github = _GitHub()
    body = b'{"ref": "refs/heads/x", "pad": "' + b"a" * (2 << 20) + b'"}'
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        content=_pieces(body, 1 << 16),
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    assert github.requests == []


@pytest.mark.parametrize(
    ("url", "status"), [("https://api.github.com/repos/owner/repo/git/refs", 403)]
)
async def test_a_json_body_nested_past_what_python_reads_is_refused_as_not_json(
    url: str, status: int
) -> None:
    """Python's JSON reader gives up near ten thousand levels, with a RecursionError."""
    github = _GitHub()
    depth = 20_000
    response = await _send(
        _Store(),
        github,
        "POST",
        url,
        auth=f"token {_placeholder()}",
        content=b"[" * depth + b"]" * depth,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == status
    assert response.json() == {"message": "the request body is not JSON"}
    assert github.requests == []


async def test_a_json_body_of_too_many_values_is_refused_before_it_is_decoded() -> None:
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        # Not JSON either, which only decoding it would tell.
        content=b"[" + b"," * 25_000,
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    assert response.json() == {"message": "the request body holds more than 25,000 JSON values"}
    assert github.requests == []


@pytest.mark.parametrize("number", [b"NaN", b"1e999"])
async def test_a_json_body_holding_a_number_json_cannot_write_is_refused(number: bytes) -> None:
    """Python reads each as a float that, written out again for GitHub, would not be JSON."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/git/refs",
        auth=f"token {_placeholder()}",
        content=b'{"ref": "refs/heads/x", "sha": "' + _OID.encode() + b'", "n": ' + number + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 403
    assert response.json() == {"message": "the request body is not JSON"}
    assert github.requests == []


async def test_only_github_s_two_names_are_served():
    github = _GitHub()
    response = await _send(
        _Store(), github, "GET", "https://example.com/", auth=f"token {_placeholder()}"
    )
    assert response.status_code == 421
    assert github.requests == []


async def _send_target(
    store: _Store, github: _GitHub, target: bytes, *, auth: str | None = None
) -> tuple[int, bytes]:
    """Send ``target`` as a server that hands the request target on unparsed (h11) would."""
    client_for_github = _upstream(github)
    app = _app(store, client_for_github, None)
    raw_path, _, query = target.partition(b"?")
    headers = [(b"host", b"api.github.com")]
    if auth is not None:
        headers.append((b"authorization", auth.encode()))
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "GET",
        "scheme": "https",
        "path": unquote(raw_path.decode("ascii")),
        "raw_path": raw_path,
        "query_string": query,
        "root_path": "",
        "headers": headers,
        "server": ("api.github.com", 443),
        "client": ("127.0.0.1", 40000),
    }
    sent: list[dict[str, Any]] = []
    asked: list[bool] = []

    async def receive() -> dict[str, Any]:
        if not asked:
            asked.append(True)
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()  # the client stays connected
        raise AssertionError("unreachable")

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    try:
        await app(scope, receive, send)
    finally:
        await client_for_github.aclose()
    (start,) = [message for message in sent if message["type"] == "http.response.start"]
    return start["status"], b"".join(message.get("body", b"") for message in sent[1:])


@pytest.mark.parametrize(
    "target",
    [b"/repos/owner/repo/pulls?state=open#/../hooks"],
)
async def test_a_fragment_in_the_request_target_never_reaches_github(target):
    """The decision would read ``hooks#x``, and GitHub ``hooks``, with the owner's token."""
    github = _GitHub()
    status, body = await _send_target(_Store(), github, target, auth=f"token {_placeholder()}")
    assert status == 400
    assert json.loads(body) == {
        "message": "Encoded or dot path segments, and fragments, are not relayed."
    }
    assert github.requests == []


@pytest.mark.parametrize("with_placeholder", [True])
async def test_a_request_target_a_url_cannot_hold_as_sent_is_refused(with_placeholder):
    """Read as text, a raw byte in the query failed the request with a server error."""
    github = _GitHub()
    auth = f"token {_placeholder()}" if with_placeholder else None
    status, body = await _send_target(
        _Store(), github, b"/repos/owner/repo/pulls?q=\xe9", auth=auth
    )
    assert status == 400
    assert json.loads(body) == {"message": "This request's path is not one the relay forwards."}
    assert github.requests == []


_CALLER = ("athr_1", 2)


async def test_a_chat_with_its_requests_at_github_already_is_told_at_once_to_retry():
    limits = GitHubLimits(per_residency=2)
    held = [limits.admit(_CALLER) for _ in range(2)]
    github = _GitHub()
    url = "https://api.github.com/repos/owner/repo/pulls"

    refused = await _send(
        _Store(), github, "GET", url, auth=f"token {_placeholder()}", limits=limits
    )
    assert refused.status_code == 429
    assert refused.headers["retry-after"] == "5"
    assert refused.json() == {
        "message": "This chat already has 2 requests at GitHub. Try again when one of them ends."
    }
    assert github.requests == []

    # Nobody else is held up by it.
    other = await _send(
        _Store(), github, "GET", "https://api.github.com/repos/other/repo", limits=limits
    )
    assert other.status_code == 200
    for slot in held:
        slot.release()
    allowed = await _send(
        _Store(), github, "GET", url, auth=f"token {_placeholder()}", limits=limits
    )
    assert allowed.status_code == 200
    assert limits.in_flight == 0


@pytest.mark.parametrize(
    ("url", "content_type", "head"),
    [
        (
            "https://api.github.com/repos/owner/repo/pulls",
            "application/json",
            b'{"title": "Fix", "head": "fix", ',
        ),
        (
            "https://github.com/owner/repo.git/git-receive-pack",
            "application/x-git-receive-pack-request",
            _pkt(f"{_ZERO} {_OID} refs/heads/fix\0report-status\n")[:20],
        ),
    ],
    ids=["json", "push"],
)
async def test_a_body_still_arriving_holds_its_chat_s_place_at_github(url, content_type, head):
    """A body the relay holds to check counts toward the chat's share while it arrives."""
    limits = GitHubLimits(per_residency=2)
    github = _GitHub()
    go = asyncio.Event()
    started = [asyncio.Event(), asyncio.Event()]
    auth = f"token {_placeholder()}" if "api." in url else _basic(_placeholder())

    async def stalled(index: int):
        yield head
        started[index].set()
        await go.wait()
        raise OSError("the client gave up")

    async def held(index: int) -> httpx.Response | BaseException:
        try:
            return await _send(
                _Store(),
                github,
                "POST",
                url,
                auth=auth,
                content=stalled(index),
                headers={"Content-Type": content_type},
                limits=limits,
            )
        except Exception as exc:  # the body's own failure, raised through the transport
            return exc

    async with asyncio.timeout(10):
        stalls = [asyncio.ensure_future(held(index)) for index in range(2)]
        await asyncio.wait_for(asyncio.gather(*(event.wait() for event in started)), 30)
        refused = await _send(
            _Store(),
            github,
            "GET",
            "https://api.github.com/repos/owner/repo/pulls",
            auth=f"token {_placeholder()}",
            limits=limits,
        )
        assert refused.status_code == 429
        assert refused.headers["retry-after"] == "5"
        assert limits.in_flight_of(_CALLER) == 2
        go.set()
        await asyncio.gather(*stalls)
    assert github.requests == []
    assert limits.in_flight == 0


async def test_requests_without_a_placeholder_never_take_a_chat_s_connections():
    limits = GitHubLimits(unattributed=1)
    held = limits.admit(None)
    github = _GitHub()

    anonymous = await _send(
        _Store(), github, "GET", "https://github.com/other/repo.git/info/refs", limits=limits
    )
    assert anonymous.status_code == 429
    assert anonymous.headers["retry-after"] == "5"
    assert github.requests == []
    as_the_owner = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        limits=limits,
    )
    assert as_the_owner.status_code == 200
    held.release()


async def test_a_full_pool_is_answered_at_once_rather_than_after_its_wait():
    limits = GitHubLimits(total=1)
    held = limits.admit(("athr_other", 1))
    github = _GitHub()

    response = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        limits=limits,
    )
    assert response.status_code == 429
    assert github.requests == []
    held.release()


async def test_a_request_holds_its_place_until_its_answer_is_relayed():
    """A slow reader keeps its connection, so the place is given back only at the end."""
    limits = GitHubLimits()
    during: list[int] = []

    async def body():
        during.append(limits.in_flight_of(_CALLER))
        yield b"{}"

    async def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/json"}, content=body())

    response = await _send(
        _Store(),
        _GitHub(),
        "GET",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        upstream=github_relay.relay_client(httpx.MockTransport(handle)),
        limits=limits,
    )
    assert response.status_code == 200
    assert during == [1]
    assert limits.in_flight == 0


async def test_a_request_github_could_not_be_reached_for_gives_its_place_back():
    limits = GitHubLimits()

    async def unreachable(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("unreachable", request=request)

    response = await _send(
        _Store(),
        _GitHub(),
        "GET",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        upstream=github_relay.relay_client(httpx.MockTransport(unreachable)),
        limits=limits,
    )
    assert response.status_code == 502
    assert limits.in_flight == 0


async def test_an_answer_github_breaks_off_gives_its_place_back_at_once():
    """Starlette runs no background task once the body raised; the place is given back anyway."""
    limits = GitHubLimits()
    closed = asyncio.Event()

    class _Broken(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"first"
            raise httpx.ReadError("GitHub went away")

        async def aclose(self) -> None:
            closed.set()

    async def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, headers={"content-type": "application/json"}, stream=_Broken())

    gc.disable()
    try:
        with pytest.raises(httpx.ReadError):
            await _send(
                _Store(),
                _GitHub(),
                "GET",
                "https://api.github.com/repos/owner/repo/pulls",
                auth=f"token {_placeholder()}",
                upstream=github_relay.relay_client(httpx.MockTransport(handle)),
                limits=limits,
            )
        assert limits.in_flight == 0
        assert closed.is_set()
    finally:
        gc.enable()


@pytest.mark.parametrize(("host", "made_up"), [("github.com", False), ("api.github.com", True)])
async def test_without_the_signing_key_github_is_refused_for_now(
    monkeypatch, caplog, host, made_up
):
    """A 503: a 401 would have git ask for another credential, and gh call it bad."""
    token = f"{RESIDENCY_GITHUB_CREDENTIAL_PREFIX}e30.e30" if made_up else _placeholder()
    monkeypatch.delenv("AGENT_CONTROL_TOKEN_SECRET")
    store, github = _Store(), _GitHub()

    async def untouched(**_kwargs: Any) -> None:
        pytest.fail("the store was asked about an unverified credential")

    monkeypatch.setattr(store.github_relay, "resolve_github_caller", untouched)
    response = await _send(
        store, github, "GET", f"https://{host}/repos/owner/repo", auth=_basic(token)
    )

    assert response.status_code == 503
    assert response.headers["retry-after"] == "5"
    assert github.requests == []
    assert not [record for record in caplog.records if record.exc_info]
    assert token not in caplog.text


@pytest.mark.parametrize(
    "head", [{"head": "someone:fix"}, {"head": "owner:fix", "head_repo": "private-fork"}]
)
async def test_a_pull_request_from_another_repository_never_reaches_github(head):
    """Its diff would show the session a fork that only the owner may read."""
    github, store = _GitHub(201), _Store()
    response = await _send(
        store,
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "Fix", "base": "dev", **head},
    )
    assert response.status_code == 403
    assert "another repository" in response.json()["message"]
    assert github.requests == [] and store.recorded == []


async def test_a_401_that_cannot_be_recorded_still_closes_github_s_answer():
    """Unclosed, it would keep its connection of the pool for good."""
    limits = GitHubLimits()
    closed: list[str] = []

    class _Answer(httpx.AsyncByteStream):
        def __init__(self, path: str) -> None:
            self.path = path

        async def __aiter__(self):
            yield b"{}"

        async def aclose(self) -> None:
            closed.append(self.path)

    async def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, stream=_Answer(request.url.path))

    async def unreachable(**_row):
        raise RuntimeError("the database went away")

    store = _Store()
    store.source_control.clear_github_tokens = unreachable
    gc.disable()
    try:
        with pytest.raises(RuntimeError, match="went away"):
            await _send(
                store,
                _GitHub(),
                "GET",
                "https://api.github.com/repos/owner/repo",
                auth=f"token {_placeholder()}",
                upstream=github_relay.relay_client(httpx.MockTransport(handle)),
                limits=limits,
            )
        assert closed == ["/user", "/repos/owner/repo"]
        assert limits.in_flight == 0
    finally:
        gc.enable()
