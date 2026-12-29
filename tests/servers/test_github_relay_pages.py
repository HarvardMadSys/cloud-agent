"""The pages of a list through the GitHub relay, read with the real ``gh``.

GitHub names a repository by number in the ``Link`` header of a list, and in the redirect of a
repository that was renamed: ``https://api.github.com/repositories/77/issues?page=2``.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import tempfile
from pathlib import Path

import httpx
import pytest
import uvicorn
from tests.servers import test_github_relay as relay_tests
from tests.servers.test_github_relay_real_git import _serving

from cloud_agent.relays.github import relay as github_relay

_secret = relay_tests._secret  # the fixture that sets the signing key

_COMMENTS = "/pulls/5/comments"
_COMMIT = "19a8e684264c8e5c7e89949c0363c4b9b86fbf06"
_BY_NUMBER = f"https://api.github.com/repositories/77{_COMMENTS}"
_LINK = f'<{_BY_NUMBER}?per_page=100&page=2>; rel="next", <{_BY_NUMBER}?page=2>; rel="last"'


class _Listing:
    """A private repository with a list of 150 entries in pages of 100.

    The list is at ``first``, and GitHub gives its second page at ``later``. It keeps the path of
    each request and whether it came as the owner.
    """

    def __init__(self, first: str, later: str) -> None:
        self.first = f"/repos/owner/repo{first}"
        self.later = later
        self.asked: list[tuple[str, bool]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        as_owner = request.headers.get("authorization") == f"Bearer {relay_tests._OWNER_TOKEN}"
        self.asked.append((path, as_owner))
        second = request.url.params.get("page") == "2"
        if not as_owner or path != (f"/repos/owner/repo{self.later}" if second else self.first):
            return httpx.Response(404, stream=httpx.ByteStream(b'{"message": "Not Found"}'))
        address = f"https://api.github.com/repositories/77{self.later}?per_page=100&page=2"
        link = f'<{address}>; rel="next", <{address}>; rel="last"'
        headers = {"content-type": "application/json"} | ({} if second else {"link": link})
        comments = [{"id": n} for n in (range(100, 150) if second else range(100))]
        content = httpx.ByteStream(json.dumps(comments).encode())
        return httpx.Response(200, headers=headers, stream=content)


@pytest.fixture
def socket_dir():
    """A folder with a short name: the path of a socket has room for 107 bytes."""
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        yield Path(folder)


@pytest.mark.skipif(shutil.which("gh") is None, reason="needs gh")
@pytest.mark.parametrize(
    ("first", "later"),
    [
        (_COMMENTS, _COMMENTS),
        ("/commits/main/check-runs", f"/commits/{_COMMIT}/check-runs"),
        ("/commits/main/statuses", "/statuses/main"),
    ],
)
def test_gh_reads_every_page_of_the_conversations_private_repository(
    tmp_path, socket_dir, first, later
):
    github = _Listing(first, later)
    client = github_relay.relay_client(httpx.MockTransport(github.handle))
    app = relay_tests._app(relay_tests._Store(), client, limits=None)
    path = socket_dir / "relay.sock"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(path))
    sock.listen()
    (tmp_path / "config.yml").write_text(f'version: "1"\nhttp_unix_socket: {path}\n')
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    address = f"repos/owner/repo{first}?per_page=100"
    with _serving(server, sock):
        done = subprocess.run(
            ["gh", "api", "--paginate", address, "--jq", ".[].id"],
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(tmp_path),
                "GH_CONFIG_DIR": str(tmp_path),
                "GH_TOKEN": relay_tests._placeholder(),
                "GH_NO_UPDATE_NOTIFIER": "1",
                "GH_TELEMETRY": "false",
            },
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
        )
    assert done.returncode == 0, (done.stderr, github.asked)
    assert done.stdout.split() == [str(n) for n in range(150)]
    assert github.asked == [(github.first, True), (f"/repos/owner/repo{later}", True)]


async def _headers(url: str, github: relay_tests._GitHub, *, own: str | None = None):
    auth = f"token {own or relay_tests._placeholder()}"
    return (await relay_tests._send(relay_tests._Store(), github, "GET", url, auth=auth)).headers


async def test_only_an_answer_the_owner_s_token_was_given_is_changed():
    """Another repository, or a credential of the sandbox's own, is answered as GitHub does."""
    github = relay_tests._GitHub(headers={"link": _LINK})
    ours = f"https://api.github.com/repos/owner/repo{_COMMENTS}"
    other = f"https://api.github.com/repos/other/repo{_COMMENTS}"
    assert "/repositories/" not in (await _headers(ours, github))["link"]
    assert (await _headers(other, github))["link"] == _LINK
    assert (await _headers(ours, github, own="ghp_own"))["link"] == _LINK
    assert (await _headers("https://api.github.com/user", github))["link"] == _LINK


async def test_every_link_field_of_an_answer_is_changed_and_none_is_lost():
    async def handle(_request: httpx.Request) -> httpx.Response:
        fields = [("link", part) for part in _LINK.split(", ")]
        return httpx.Response(200, headers=fields, stream=httpx.ByteStream(b"[]"))

    async with github_relay.relay_client(httpx.MockTransport(handle)) as upstream:
        answer = await relay_tests._send(
            relay_tests._Store(),
            relay_tests._GitHub(),
            "GET",
            f"https://api.github.com/repos/owner/repo{_COMMENTS}",
            auth=f"token {relay_tests._placeholder()}",
            upstream=upstream,
        )
    assert answer.headers["link"] == _LINK.replace("/repositories/77/", "/repos/owner/repo/")


async def test_the_redirect_of_a_renamed_repository_is_passed_on_and_buys_nothing():
    """Under its old name the address would only redirect again."""
    moved = relay_tests._GitHub(status=301, headers={"location": _BY_NUMBER})
    headers = await _headers(f"https://api.github.com/repos/owner/repo{_COMMENTS}", moved)
    assert headers["location"] == _BY_NUMBER

    await _headers(_BY_NUMBER, moved)
    assert "authorization" not in moved.requests[-1].headers
