"""What a real git does with the GitHub relay's refusal of a push."""

from __future__ import annotations

import os
import re
import shutil
import socket
import subprocess
import threading
import time
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING

import httpx
import pytest
import uvicorn
from tests.servers import test_github_relay as relay_tests

from cloud_agent.relays.github import relay as github_relay
from cloud_agent_host.turn.source_preparation import prepare_worktree

if TYPE_CHECKING:
    from collections.abc import Iterator

_secret = relay_tests._secret  # the fixture that sets the signing key

_ONLY_BRANCHES = "only branches may be pushed from this session"
_NOT_ALONE = "nothing was pushed, as another ref is not allowed"
_NO_DELETION = "deleting a branch or tag is not allowed from this session"


class _GitHub(ThreadingHTTPServer):
    """GitHub's smart HTTP, served by ``git http-backend`` from the repositories in ``root``.

    It does not offer the capabilities in ``withheld``, and keeps the size of each push it gets.
    """

    daemon_threads = True

    def __init__(self, root: Path, withheld: tuple[str, ...]) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.root = root
        self.withheld = withheld
        self.pushes: list[int] = []


class _Handler(BaseHTTPRequestHandler):
    server: _GitHub

    def log_message(self, *args) -> None:
        del args

    def do_GET(self) -> None:
        if not self.headers.get("authorization"):
            self.send_response(401)
            self.send_header("www-authenticate", 'Basic realm="GitHub"')
            self.end_headers()
            return
        self._answer(b"")

    def do_POST(self) -> None:
        body = b""
        if "chunked" in self.headers.get("transfer-encoding", ""):
            while size := int(self.rfile.readline(), 16):
                body += self.rfile.read(size)
                self.rfile.readline()
        else:
            body = self.rfile.read(int(self.headers["content-length"]))
        self.server.pushes.append(len(body))
        self._answer(body)

    def _answer(self, body: bytes) -> None:
        path, _, query = self.path.partition("?")
        environment = {
            "PATH": os.environ["PATH"],
            "GIT_PROJECT_ROOT": str(self.server.root),
            "GIT_HTTP_EXPORT_ALL": "1",
            "REMOTE_USER": "owner",
            "REQUEST_METHOD": self.command,
            "PATH_INFO": path,
            "QUERY_STRING": query,
            "CONTENT_TYPE": self.headers.get("content-type") or "",
            "CONTENT_LENGTH": str(len(body)),
            "HTTP_CONTENT_ENCODING": self.headers.get("content-encoding") or "",
        }
        answer = subprocess.run(
            ["git", "http-backend"],
            cwd=self.server.root,
            env=environment,
            input=body,
            capture_output=True,
            check=True,
        )
        head, _, content = answer.stdout.partition(b"\r\n\r\n")
        for name in self.server.withheld:
            # The same length, as a packet begins with its own.
            unknown = b"x" * len(name)
            content = re.sub(rf"(?<=[ \0]){name}(?=[ \n])".encode(), unknown, content)
        self.send_response(200)
        for line in head.decode().splitlines():
            self.send_header(*line.split(": ", 1))
        self.end_headers()
        self.wfile.write(content)


class _ToGitHub(httpx.AsyncHTTPTransport):
    def __init__(self, port: int) -> None:
        super().__init__()
        self._port = port

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        request.url = request.url.copy_with(scheme="http", host="127.0.0.1", port=self._port)
        return await super().handle_async_request(request)


@contextmanager
def _serving(server: uvicorn.Server, sock: socket.socket) -> Iterator[None]:
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]})
    thread.start()
    try:
        while not server.started:
            assert thread.is_alive()
            time.sleep(0.01)
        yield
    finally:
        server.should_exit = True
        thread.join(10)


class _Session:
    """A repository at GitHub with a branch ``old``, and a sandbox's checkout of it.

    The checkout is the one the host makes for a chat, which holds only the last commits of the
    repository, or with ``full`` a clone of all of it. It has a branch ``main`` and a tag ``v1``.
    """

    def __init__(self, tmp_path: Path, *, full: bool = False) -> None:
        self.home = tmp_path
        self.environment = {
            "PATH": os.environ["PATH"],
            "HOME": str(self.home),
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0",
            "LANG": "C",
        }
        self.remote, self.work = tmp_path / "srv" / "owner" / "repo.git", tmp_path / "work"
        self.git("init", "-q", "--bare", "-b", "old", str(self.remote), cwd=tmp_path)
        self.git("config", "http.receivepack", "true", cwd=self.remote)
        self.git("config", "receive.advertisePushOptions", "true", cwd=self.remote)
        origin = tmp_path / "origin"
        self.git("init", "-q", "-b", "main", str(origin), cwd=tmp_path)
        for number in range(5):
            self.git("commit", "-q", "--allow-empty", "-m", f"commit {number}", cwd=origin)
        self.git("push", "-q", str(self.remote), "main:old", cwd=origin)
        if full:
            self.git("clone", "-q", str(self.remote), str(self.work), cwd=tmp_path)
        else:
            prepare_worktree(
                workdir=str(self.work),
                repo="owner/repo",
                base_sha=None,
                remote_base=f"file://{tmp_path / 'srv'}",
            )
        assert (self.work / ".git" / "shallow").exists() is not full
        self.git("switch", "-q", "-c", "main")
        if full:
            self.git("branch", "-q", "-D", "old")
            self.git("remote", "remove", "origin")  # and its tracking branches, for --mirror
        self.git("commit", "-q", "--allow-empty", "-m", "the agent's")
        self.git("tag", "v1")
        self.refs = self.git("for-each-ref", cwd=self.remote)

    def slow_packing(self, *, seconds: int) -> None:
        """Have git take ``seconds`` longer to pack what it pushes."""
        programs = self.home / "git-core"
        programs.mkdir()
        for program in Path(self.git("--exec-path").strip()).iterdir():
            if program.name != "git":
                (programs / program.name).symlink_to(program)
        script = f'#!/bin/sh\n[ "$1" != pack-objects ] || sleep {seconds}\n'
        (programs / "git").write_text(f'{script}exec {shutil.which("git")} "$@"\n')
        (programs / "git").chmod(0o755)
        self.environment["GIT_EXEC_PATH"] = str(programs)

    def git(self, *args: str, cwd: Path | None = None) -> str:
        done = self._run(args, cwd or self.work)
        assert done.returncode == 0, done.stderr
        return done.stdout

    def _run(self, args: tuple[str, ...], cwd: Path) -> subprocess.CompletedProcess[str]:
        identity = ("-c", "user.name=a", "-c", "user.email=a@example.com")
        return subprocess.run(
            ["git", *identity, *args],
            cwd=cwd,
            env=self.environment,
            capture_output=True,
            text=True,
            timeout=60,
        )

    def push(
        self,
        *args: str,
        withheld: tuple[str, ...] = (),
        config: tuple[str, ...] = (),
        keep_alive_s: int = 5,
    ) -> tuple[subprocess.CompletedProcess[str], list[int]]:
        """``git push`` through the relay, and the sizes of the pushes GitHub got."""
        github = _GitHub(self.home / "srv", withheld)
        threading.Thread(target=github.serve_forever, daemon=True).start()
        client = github_relay.relay_client(_ToGitHub(github.server_address[1]))
        app = relay_tests._app(relay_tests._Store(), client, limits=None)
        sock = socket.create_server(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(
            uvicorn.Config(app, lifespan="off", log_level="error", timeout_keep_alive=keep_alive_s)
        )
        login = f"echo username=x-access-token; echo password={relay_tests._placeholder()}"
        settings = (
            f"http.curloptResolve=github.com:{port}:127.0.0.1",
            f"credential.helper=!f() {{ {login}; }}; f",
            *config,
        )
        options = [part for setting in settings for part in ("-c", setting)]
        url = f"http://github.com:{port}/owner/repo.git"
        flags = [arg for arg in args if arg.startswith("-")]
        refs = [arg for arg in args if not arg.startswith("-")]
        try:
            with _serving(server, sock):
                push = self._run((*options, "push", *flags, url, *refs), self.work)
        finally:
            github.shutdown()
            github.server_close()
        return push, github.pushes


@pytest.fixture(params=["as-the-host-makes-it", "full-clone"])
def session(tmp_path, request) -> _Session:
    return _Session(tmp_path, full=request.param == "full-clone")


def _rejected(push: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """The reason git shows for each ref, by ``source -> destination``."""
    found = re.findall(r"^ ! \[remote rejected\] (.+?) +\((.+)\)$", push.stderr, re.MULTILINE)
    return {re.sub(" +", " ", ref): reason for ref, reason in found}


def test_an_allowed_push_reaches_github(session):
    push, pushes = session.push("main:fix")
    assert push.returncode == 0, push.stderr
    assert len(pushes) == 1
    assert "refs/heads/fix" in session.git("for-each-ref", cwd=session.remote)


@pytest.mark.parametrize("side_band", [True, False], ids=["side-band", "no-side-band"])
@pytest.mark.parametrize("atomic", [True, False], ids=["atomic-offered", "no-atomic"])
@pytest.mark.parametrize(
    ("args", "reasons"),
    [
        (["v1"], {"v1 -> v1": _ONLY_BRANCHES}),
        (["main:fix", "v1"], {"main -> fix": _NOT_ALONE, "v1 -> v1": _ONLY_BRANCHES}),
        (["--delete", "old"], {"old": _NO_DELETION}),
        (
            ["--mirror"],
            {"old": _NO_DELETION, "main -> main": _NOT_ALONE, "v1 -> v1": _ONLY_BRANCHES},
        ),
        (["--push-option=ci.skip", "v1"], {"v1 -> v1": _ONLY_BRANCHES}),
    ],
    ids=["tag", "branch-and-tag", "delete", "mirror", "push-option"],
)
def test_git_shows_why_each_ref_of_a_push_was_refused(session, args, reasons, side_band, atomic):
    withheld = (() if side_band else ("side-band-64k",)) + (() if atomic else ("atomic",))
    push, pushes = session.push(*args, withheld=withheld)
    assert push.returncode == 1, push.stderr
    assert _rejected(push) == reasons
    assert "protocol error" not in push.stderr and "hung up" not in push.stderr
    assert pushes == []
    assert session.git("for-each-ref", cwd=session.remote) == session.refs


def test_an_atomic_push_is_refused_for_each_ref(session):
    push, pushes = session.push("--atomic", "main:fix", "v1")
    assert push.returncode == 1
    assert _rejected(push) == {"main -> fix": _NOT_ALONE, "v1 -> v1": _ONLY_BRANCHES}
    assert pushes == []


def test_a_push_of_more_refs_than_an_answer_names_shows_the_reason(session):
    session.git("tag", "-d", "v1")
    tip = session.git("rev-parse", "main").strip()
    refs = "".join(f"create refs/tags/v{number:04} {tip}\n" for number in range(1_000))
    (session.home / "refs").write_text(refs)
    with (session.home / "refs").open() as stdin:
        subprocess.run(
            ["git", "update-ref", "--stdin"],
            cwd=session.work,
            env=session.environment,
            stdin=stdin,
            check=True,
        )
    push, pushes = session.push("--tags")
    assert push.returncode == 1
    reasons = list(_rejected(push).values())
    assert len(reasons) > 300 and set(reasons[:-1]) == {_ONLY_BRANCHES}
    assert reasons[-1] == f"{_ONLY_BRANCHES} (and {1_000 - len(reasons)} more)"
    assert push.stderr.count("remote failed to report status") == 1_000 - len(reasons)
    assert pushes == []


def test_a_large_push_sent_in_chunks_is_refused_with_its_reason(session):
    """git sends the refs before it has packed what it pushes.

    The server closes a connection that stays idle after an answer, which this one would be
    while git packs: it takes twice that long here.
    """
    (session.work / "data").write_bytes(os.urandom(5_000_000))
    session.git("add", "data")
    session.git("commit", "-q", "-m", "large")
    session.slow_packing(seconds=2)
    push, pushes = session.push("main:fix", "v1", config=("http.postBuffer=65536",), keep_alive_s=1)
    assert push.returncode == 1
    assert _rejected(push) == {"main -> fix": _NOT_ALONE, "v1 -> v1": _ONLY_BRANCHES}, push.stderr
    assert pushes == []


def test_git_without_a_status_report_shows_the_reason_as_an_error(session):
    withheld = ("report-status", "report-status-v2")
    push, pushes = session.push("v1", withheld=withheld)
    assert push.returncode != 0
    assert f"remote: {_ONLY_BRANCHES}" in push.stderr
    assert pushes == []
