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

import httpx
import pytest
import uvicorn
from tests.servers import test_github_relay as relay_tests
from tests.servers.test_github_relay_real_git import _serving

from cloud_agent.api import github_relay

_secret = relay_tests._secret  # the fixture that sets the signing key

_COMMENTS = "/pulls/5/comments"
_BY_NUMBER = f"https://api.github.com/repositories/77{_COMMENTS}"
_LINK = f'<{_BY_NUMBER}?per_page=100&page=2>; rel="next", <{_BY_NUMBER}?page=2>; rel="last"'


class _Listing:
    """A private repository with 150 comments on a pull request, in pages of 100.

    It keeps the path of each request and whether it came as the owner.
    """

    def __init__(self) -> None:
        self.asked: list[tuple[str, bool]] = []

    async def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        as_owner = request.headers.get("authorization") == f"Bearer {relay_tests._OWNER_TOKEN}"
        self.asked.append((path, as_owner))
        if not as_owner or not path.endswith(_COMMENTS):
            return httpx.Response(404, stream=httpx.ByteStream(b'{"message": "Not Found"}'))
        second = request.url.params.get("page") == "2"
        headers = {"content-type": "application/json"} | ({} if second else {"link": _LINK})
        comments = [{"id": n} for n in (range(100, 150) if second else range(100))]
        content = httpx.ByteStream(json.dumps(comments).encode())
        return httpx.Response(200, headers=headers, stream=content)


@pytest.mark.skipif(shutil.which("gh") is None, reason="needs gh")
def test_gh_reads_every_page_of_the_conversations_private_repository(tmp_path):
    github = _Listing()
    client = github_relay.relay_client(httpx.MockTransport(github.handle))
    app = relay_tests._app(relay_tests._Store(), client, limits=None)
    path = tmp_path / "relay.sock"
    sock = socket.socket(socket.AF_UNIX)
    sock.bind(str(path))
    sock.listen()
    (tmp_path / "config.yml").write_text(f'version: "1"\nhttp_unix_socket: {path}\n')
    server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="error"))
    address = f"repos/owner/repo{_COMMENTS}?per_page=100"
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
    assert github.asked == [(f"/repos/owner/repo{_COMMENTS}", True)] * 2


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


async def test_the_redirect_of_a_renamed_repository_is_passed_on_and_buys_nothing():
    """Under its old name the address would only redirect again."""
    moved = relay_tests._GitHub(status=301, headers={"location": _BY_NUMBER})
    headers = await _headers(f"https://api.github.com/repos/owner/repo{_COMMENTS}", moved)
    assert headers["location"] == _BY_NUMBER

    await _headers(_BY_NUMBER, moved)
    assert "authorization" not in moved.requests[-1].headers
