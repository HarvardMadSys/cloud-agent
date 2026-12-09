"""The GitHub relay, end to end: placeholder in, the owner's token out, or nothing at all."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import gzip
import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient

from cloud_agent.api import github_relay
from cloud_agent.api.deps import get_agent_app_credentials, get_storage
from cloud_agent.tokens import mint_residency_github_token

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

pytestmark = pytest.mark.asyncio

_OID = "a" * 40
_ZERO = "0" * 40
_OWNER_TOKEN = "ghu_owner_token"


@pytest.fixture(autouse=True)
def _secret(monkeypatch):
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "github-relay-test-secret")
    # What one test's GitHub accepted says nothing of the next test's.
    monkeypatch.setattr(github_relay, "_token_accepted", {})


class _Store:
    """A running turn of ``athr_1`` on ``owner/repo``, owned by ``user_1``."""

    def __init__(self, *, running: bool = True, connected: bool = True) -> None:
        self.recorded: list[dict[str, Any]] = []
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
                store.recorded.append(row)

        class SourceControl:
            async def get_github_account(self, *, user_id):
                if not connected:
                    return None
                return {
                    "access_token_ciphertext": "ciphertext",
                    "access_expires_at": datetime.now(UTC) + timedelta(hours=1),
                }

            async def clear_github_tokens(self, *, user_id, access_token_ciphertext):
                store.cleared.append(user_id)
                return True

        self.github_relay = Relay()
        self.source_control = SourceControl()


class _GitHub:
    """GitHub, answering every request with ``status`` and recording what it got."""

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
        # A stream, as from the network: the relay streams it back unread.
        return httpx.Response(
            self.status,
            headers={"content-type": "application/json", **self.headers},
            stream=httpx.ByteStream(json.dumps(self.body).encode()),
        )


def _upstream(github: _GitHub) -> httpx.AsyncClient:
    """The listener's own client, reaching ``github`` in place of the network."""
    return github_relay.relay_client(httpx.MockTransport(github.handle))


def _relay(store: _Store, upstream: httpx.AsyncClient) -> FastAPI:
    """The relay's route over ``store``, forwarding with ``upstream``."""
    app = FastAPI()
    app.include_router(github_relay.router)
    app.dependency_overrides[get_storage] = lambda: store
    app.dependency_overrides[get_agent_app_credentials] = lambda: SimpleNamespace(
        cipher=SimpleNamespace(decrypt=lambda ciphertext: _OWNER_TOKEN)
    )
    app.dependency_overrides[github_relay.get_relay_client] = lambda: upstream
    return app


async def _send(
    store: _Store,
    github: _GitHub,
    method: str,
    url: str,
    *,
    auth: str | None = None,
    upstream: httpx.AsyncClient | None = None,
    **kwargs: Any,
) -> httpx.Response:
    client_for_github = upstream if upstream is not None else _upstream(github)
    app = _relay(store, client_for_github)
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


async def test_an_escaped_environment_name_does_not_reach_its_variables():
    """GitHub reads ``prod%2Feu`` as one environment; the policy reads it decoded."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "GET",
        "https://api.github.com/repos/owner/repo/environments/prod%2Feu/variables",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 403
    assert github.requests == []


@pytest.mark.parametrize(
    ("method", "url"),
    [
        ("GET", "https://api.github.com/repos/owner/repo/x%5C..%5Chooks"),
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


@contextlib.asynccontextmanager
async def _listening(upstream: httpx.AsyncClient, parser: str) -> AsyncIterator[int]:
    """The relay under real uvicorn and its ``parser``, on the loopback port it yields.

    An ASGI transport hands the relay a path httpx has already parsed; only a
    server shows what each of uvicorn's parsers makes of the bytes a sandbox
    sends.
    """
    server = uvicorn.Server(
        uvicorn.Config(
            _relay(_Store(), upstream),
            host="127.0.0.1",
            port=0,
            http=parser,
            lifespan="off",
            log_config=None,
            access_log=False,
        )
    )
    serving = asyncio.create_task(server.serve())
    try:
        async with asyncio.timeout(30):
            while not server.started:
                assert not serving.done(), "the relay stopped before it listened"
                await asyncio.sleep(0.01)
        yield server.servers[0].sockets[0].getsockname()[1]
    finally:
        server.should_exit = True
        await serving


async def _status_of(port: int, target: str, host: str = "api.github.com") -> int:
    """Send ``GET target`` with the placeholder, byte for byte; the answer's status."""
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(
            f"GET {target} HTTP/1.1\r\nHost: {host}\r\n"
            f"Authorization: token {_placeholder()}\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()
        status_line = await asyncio.wait_for(reader.readline(), timeout=30)
    finally:
        writer.close()
        await writer.wait_closed()
    return int(status_line.split()[1])


@pytest.mark.parametrize("parser", ["httptools", "h11"])
async def test_a_path_a_parser_and_github_could_read_apart_never_reaches_github(parser):
    """Refused under both of uvicorn's parsers, while an ordinary request goes as it came.

    h11 leaves a raw ``#`` in the path, where the policy read it as part of a
    name and the upstream URL as a fragment it did not send: GitHub was asked
    for ``hooks`` with the owner's token. Escaped, ``#``, ``?``, ``;`` and a NUL
    are part of a name in the decoded path the policy reads, where a server on
    the way may end the path or a segment.
    """
    github = _GitHub()
    refused = [
        ("/repos/owner/repo/hooks#x", "api.github.com"),
        ("/repos/owner/repo/actions/secrets#", "api.github.com"),
        ("/repos/owner/repo/hooks%23x", "api.github.com"),
        ("/repos/owner/repo/hooks%3Fx", "api.github.com"),
        ("/repos/owner/repo/hooks;x", "api.github.com"),
        ("/repos/owner/repo/hooks%3Bx", "api.github.com"),
        ("/repos/owner/repo/hooks%00", "api.github.com"),
        ("/owner/repo.git/info/refs#?service=git-receive-pack", "github.com"),
    ]
    async with _upstream(github) as upstream, _listening(upstream, parser) as port:
        statuses = {target: await _status_of(port, target, host) for target, host in refused}
        ordinary = await _status_of(port, "/repos/owner/repo/pulls?state=open")
    assert all(status in {400, 403} for status in statuses.values()), statuses
    assert ordinary == 200
    (sent,) = github.requests
    assert sent.url.raw_path == b"/repos/owner/repo/pulls?state=open"
    assert sent.headers["authorization"] == f"Bearer {_OWNER_TOKEN}"


async def test_a_method_override_header_does_not_reach_github():
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "t", "head": "feature", "base": "dev"},
        headers={
            "X-HTTP-Method-Override": "DELETE",
            "X-HTTP-Method": "DELETE",
            "X-Method-Override": "DELETE",
        },
    )
    assert response.status_code == 200
    (sent,) = github.requests
    assert sent.method == "POST"
    assert not {"x-http-method-override", "x-http-method", "x-method-override"} & {
        name.lower() for name in sent.headers
    }


@pytest.mark.parametrize(
    "name",
    ["X_HTTP_Method_Override", "x_http_method", "X_Method_Override", "X-HTTP_Method-Override"],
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
    """Every owner's requests share one client, which keeps nothing between them.

    Kept, the cookie GitHub set on an answer to the owner's token would go out
    with whatever request reached GitHub next, another owner's included.
    """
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
        ("PATCH", "https://api.github.com/repos/owner/repo"),
        ("GET", "https://api.github.com/repos/owner/repo/actions/secrets"),
        ("DELETE", "https://api.github.com/repos/owner/repo/git/refs/heads/dev"),
        ("PUT", "https://api.github.com/repos/owner/repo/pulls/9/reviews/77/dismissals"),
        ("GET", "https://api.github.com/repos/owner/repo/compare/main...someone:fork:secret"),
    ],
)
async def test_refused_requests_never_reach_github(method, url):
    github = _GitHub()
    response = await _send(_Store(), github, method, url, auth=f"token {_placeholder()}")
    assert response.status_code == 403
    assert "message" in response.json()
    assert github.requests == []


@pytest.mark.parametrize(("configured", "app_name"), [(None, "Cloud Agent"), ("Acme", "Acme")])
async def test_an_owner_without_github_is_told_to_connect_it(monkeypatch, configured, app_name):
    """The message names this deployment's application, and links nowhere of its own.

    No settings snapshot is loaded here, so the name is read from the
    environment, as the token secret this file mints placeholders with is.
    """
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


@pytest.mark.parametrize("saved", ["", "   "])
async def test_an_application_name_an_admin_cleared_still_reads_cloud_agent(monkeypatch, saved):
    """An empty saved name shows as the web app shows it, not as a gap in the sentence."""
    monkeypatch.setattr(github_relay, "text_setting", lambda _key: saved)
    response = await _send(
        _Store(connected=False),
        _GitHub(),
        "GET",
        "https://api.github.com/repos/owner/repo",
        auth=f"token {_placeholder()}",
    )
    assert response.status_code == 403
    assert response.json() == {
        "message": "The owner of this chat has not connected GitHub, or must reconnect it, "
        "in Cloud Agent before this chat can act on GitHub as them."
    }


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


async def test_a_created_pull_request_is_recorded_for_the_conversation():
    github = _GitHub(
        201,
        {
            "number": 42,
            "html_url": "https://github.com/owner/repo/pull/42",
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
            "url": "https://github.com/owner/repo/pull/42",
            "head_ref": "fix/model-picker",
            "base_ref": "dev",
            "draft": True,
        }
    ]


async def _create_pull_request(store: _Store, html_url: str) -> httpx.Response:
    github = _GitHub(201, {"number": 42, "html_url": html_url, "head": {"ref": "fix"}})
    return await _send(
        store,
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls",
        auth=f"token {_placeholder()}",
        json={"title": "Fix", "head": "fix", "base": "dev"},
    )


@pytest.mark.parametrize(
    "html_url",
    [
        "https://evil.example/owner/repo/pull/42",
        "https://github.com.evil.example/owner/repo/pull/42",
        "http://github.com/owner/repo/pull/42",
        "javascript:alert(1)//https://github.com/owner/repo/pull/42",
        "https://github.com/other/repo/pull/42",
        "https://github.com/owner/repo/pull/43",
        "https://github.com/owner/repo/pull/42/files",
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


async def test_a_pull_request_page_in_github_s_letter_case_is_recorded():
    """GitHub names a repository in its own letter case, whatever the conversation's."""
    store = _Store()
    await _create_pull_request(store, "https://github.com/Owner/Repo/pull/42")
    assert [row["url"] for row in store.recorded] == ["https://github.com/Owner/Repo/pull/42"]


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


@pytest.mark.parametrize("event", ["APPROVE", "approve", "Approve"])
@pytest.mark.parametrize(
    "path",
    ["/repos/owner/repo/pulls/9/reviews", "/repos/owner/repo/pulls/9/reviews/77/events"],
    ids=["review", "pending-review"],
)
async def test_an_approving_review_never_reaches_github(path, event):
    """GitHub would count it, as the owner's, toward the reviews the branch requires."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        f"https://api.github.com{path}",
        auth=f"token {_placeholder()}",
        json={"event": event, "body": "LGTM"},
    )
    assert response.status_code == 403
    assert response.json() == {
        "message": "a review from this session may comment or request changes, not approve"
    }
    assert github.requests == []


@pytest.mark.parametrize(
    "review",
    [
        {"event": "COMMENT", "body": "One question."},
        {"event": "REQUEST_CHANGES", "body": "This breaks the build."},
        {"body": "Pending until submitted."},
    ],
    ids=["comment", "request-changes", "pending"],
)
async def test_a_review_that_comments_requests_changes_or_waits_reaches_github(review):
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls/9/reviews",
        auth=f"token {_placeholder()}",
        json=review,
    )
    assert response.status_code == 200
    (sent,) = github.requests
    assert sent.headers["authorization"] == f"Bearer {_OWNER_TOKEN}"
    assert json.loads(github.bodies[0]) == review


@pytest.mark.parametrize(
    ("url", "body"),
    [
        (
            "https://api.github.com/repos/owner/repo/pulls/9/reviews?event=APPROVE",
            {"body": "LGTM"},
        ),
        (
            "https://api.github.com/repos/owner/repo/git/refs?ref=refs/tags/v1",
            {"ref": "refs/heads/x", "sha": _OID},
        ),
    ],
    ids=["review", "ref-creation"],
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
        ("https://api.github.com/repos/owner/repo/pulls/9/reviews", 403),
    ],
    ids=["ref-creation", "pull-request", "review"],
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
        content=json.dumps({"ref": "refs/heads/x", "sha": _OID, "body": "&event=APPROVE&"}),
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


@pytest.mark.parametrize(
    "command",
    [f"{_OID} {_ZERO} refs/heads/dev", f"{_ZERO} {_OID} refs/tags/v1"],
    ids=["delete", "tag"],
)
@pytest.mark.parametrize("encoding", ["identity", "gzip"])
async def test_a_push_that_deletes_or_tags_is_refused_as_git_reports_it(command, encoding):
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
    assert response.content.startswith(b"00") and b"ERR " in response.content
    assert github.requests == []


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
    split = github_relay.split_push_commands

    def counted(data: bytes):
        reads.append(len(data))
        return split(data)

    monkeypatch.setattr(github_relay, "split_push_commands", counted)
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
    split = github_relay.split_push_commands

    def counted(data: bytes):
        reads.append(len(data))
        return split(data)

    monkeypatch.setattr(github_relay, "split_push_commands", counted)
    github = _GitHub()
    line = _pkt(f"{_ZERO} {_OID} refs/heads/branch\n")
    plain = line * (8 * github_relay.MAX_PUSH_COMMAND_BYTES // len(line))  # never flushed
    body = gzip.compress(plain)
    assert len(body) < github_relay.MAX_PUSH_COMMAND_BYTES // 8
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
    assert max(reads) <= github_relay.MAX_PUSH_COMMAND_BYTES + 1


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
    ("url", "status"),
    [
        ("https://api.github.com/repos/owner/repo/git/refs", 403),
        ("https://api.github.com/repos/owner/repo/pulls", 400),
    ],
    ids=["ref-creation", "pull-request"],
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


@pytest.mark.parametrize("number", [b"NaN", b"-Infinity", b"1e999"])
async def test_a_json_body_holding_a_number_json_cannot_write_is_refused(number: bytes) -> None:
    """Python reads each as a float that, written out again for GitHub, would not be JSON."""
    github = _GitHub()
    response = await _send(
        _Store(),
        github,
        "POST",
        "https://api.github.com/repos/owner/repo/pulls/9/reviews",
        auth=f"token {_placeholder()}",
        content=b'{"event": "COMMENT", "body": "x", "line": ' + number + b"}",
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
