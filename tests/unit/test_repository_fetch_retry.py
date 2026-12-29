"""The first checkout of a chat when the Git server is slow or fails for a moment.

The real git fetches over smart HTTP, as from GitHub, from a server that can answer badly first.
"""

from __future__ import annotations

import os
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING

import pytest

from cloud_agent_host.turn import source_preparation
from cloud_agent_host.turn.run_failure import owner_text
from cloud_agent_host.turn.shared_live_attempt import _TurnOver
from cloud_agent_host.turn.source_preparation import (
    CheckoutTooLarge,
    RepositoryNotFetched,
    prepare_worktree,
)
from cloud_agent_shared.git.source_cancellation import SourcePreparationCancelled

if TYPE_CHECKING:
    from pathlib import Path

_IDENTITY = ("-c", "user.name=T", "-c", "user.email=t@example.com")


class _GitServer(ThreadingHTTPServer):
    """``git http-backend`` over ``root``.

    ``trouble`` may answer a request in its place. The answers to the requests numbered in
    ``cut`` end after 800 KB.
    """

    daemon_threads = True

    def __init__(self, root: Path) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.root = root
        self.asked: list[str] = []
        self.trouble = lambda _handler: False
        self.cut: tuple[int, ...] = ()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}"


class _Handler(BaseHTTPRequestHandler):
    server: _GitServer

    def log_message(self, *args) -> None:
        del args

    def _answer(self) -> None:
        self.server.asked.append(self.path)
        number = len(self.server.asked)
        if self.server.trouble(self):
            return
        path, _, query = self.path.partition("?")
        size = int(self.headers.get("content-length") or 0)
        done = subprocess.run(
            ["git", "http-backend"],
            cwd=self.server.root,
            env={
                "PATH": os.environ["PATH"],
                "GIT_PROJECT_ROOT": str(self.server.root),
                "GIT_HTTP_EXPORT_ALL": "1",
                "REQUEST_METHOD": self.command,
                "PATH_INFO": path,
                "QUERY_STRING": query,
                "CONTENT_TYPE": self.headers.get("content-type") or "",
                "CONTENT_LENGTH": str(size),
                "HTTP_CONTENT_ENCODING": self.headers.get("content-encoding") or "",
                "GIT_PROTOCOL": self.headers.get("git-protocol") or "",
            },
            input=self.rfile.read(size),
            capture_output=True,
            check=True,
            timeout=30,
        )
        head, _, content = done.stdout.partition(b"\r\n\r\n")
        self.send_response(200)
        for line in head.decode().splitlines():
            self.send_header(*line.split(": ", 1))
        self.end_headers()
        self.wfile.write(content[: 800_000 if number in self.server.cut else None])

    do_GET = do_POST = _answer


@pytest.fixture()
def server(tmp_path, monkeypatch):
    """A server of ``owner/repo``, whose one commit holds a megabyte in one file.

    Its other files make git keep the pack it receives, as it does from 100 objects on.
    """
    monkeypatch.setattr(source_preparation, "_FETCH_RETRY_WAITS_S", (0.1, 0.1))
    work = tmp_path / "origin"
    work.mkdir()
    (work / "data").write_bytes(os.urandom(1 << 20))
    for number in range(100):
        (work / f"{number}.txt").write_text(f"{number}")
    for args in (
        ("init", "-q", "-b", "main", str(work)),
        ("-C", str(work), "add", "."),
        ("-C", str(work), *_IDENTITY, "commit", "-q", "-m", "one"),
        ("clone", "-q", "--bare", str(work), str(tmp_path / "srv" / "owner" / "repo.git")),
    ):
        subprocess.run(["git", *args], check=True, capture_output=True, timeout=30)
    serving = _GitServer(tmp_path / "srv")
    threading.Thread(target=serving.serve_forever, daemon=True).start()
    yield serving
    serving.shutdown()
    serving.server_close()


def _checkout(server: _GitServer, tmp_path: Path, repo: str = "owner/repo", **bounds) -> str:
    workdir = tmp_path / "work"
    workdir.mkdir()
    return prepare_worktree(
        workdir=str(workdir), repo=repo, base_sha=None, remote_base=server.url, **bounds
    )


def _unavailable(handler: _Handler) -> bool:
    handler.send_error(503)
    return True


def _reset(handler: _Handler) -> bool:
    handler.connection.close()
    return True


@pytest.mark.parametrize("failure", [_unavailable, _reset])
def test_a_fetch_that_failed_for_a_moment_is_tried_again(server, tmp_path, failure):
    server.trouble = lambda handler: len(server.asked) <= 2 and failure(handler)
    assert len(_checkout(server, tmp_path)) == 40
    assert (tmp_path / "work" / "data").stat().st_size == 1 << 20


def test_what_a_broken_fetch_left_does_not_count_toward_the_size_limit(server, tmp_path):
    """The pack comes with the third request of each try, after the refs."""
    server.cut = (3, 6)
    assert len(_checkout(server, tmp_path, max_bytes=5 << 19)) == 40
    assert len(server.asked) == 9


def test_a_server_that_goes_on_failing_ends_the_checkout_after_three_tries(server, tmp_path):
    server.trouble = _unavailable
    with pytest.raises(RepositoryNotFetched, match=r"could not fetch owner/repo@HEAD$"):
        _checkout(server, tmp_path)
    assert len(server.asked) == 3


def test_a_lasting_refusal_is_not_tried_again(server, tmp_path):
    def trouble(handler: _Handler) -> bool:
        handler.send_error(403)
        return True

    server.trouble = trouble
    with pytest.raises(RepositoryNotFetched, match="does not exist, or this chat may not read it"):
        _checkout(server, tmp_path)
    assert len(server.asked) == 1


def test_a_repository_past_the_size_limit_is_not_tried_again(server, tmp_path):
    with pytest.raises(CheckoutTooLarge):
        _checkout(server, tmp_path, max_bytes=1 << 19)
    assert sum("info/refs" in path for path in server.asked) == 1


def test_a_checkout_that_takes_too_long_tells_the_owner(server, tmp_path, monkeypatch):
    """A first try that failed at once leaves the second one only what is left of the limit."""
    monkeypatch.setattr(source_preparation, "_GIT_TIMEOUT_S", 2.0)
    monkeypatch.setattr(source_preparation, "_FETCH_RETRY_MIN_S", 0.0)
    hold = threading.Event()

    def trouble(handler: _Handler) -> bool:
        return _unavailable(handler) if len(server.asked) == 1 else hold.wait(20)

    server.trouble = trouble
    started = time.monotonic()
    try:
        with pytest.raises(RepositoryNotFetched) as failed:
            _checkout(server, tmp_path)
    finally:
        hold.set()
    assert time.monotonic() - started < 10
    assert "could not fetch owner/repo@HEAD: it did not arrive within" in owner_text(failed.value)


def test_no_try_begins_with_too_little_time_left(server, tmp_path, monkeypatch):
    """It would end as a fetch that took too long, and hide the failure before it."""
    monkeypatch.setattr(source_preparation, "_GIT_TIMEOUT_S", 25.0)
    server.trouble = _unavailable
    with pytest.raises(RepositoryNotFetched, match=r"could not fetch owner/repo@HEAD$"):
        _checkout(server, tmp_path)
    assert len(server.asked) == 1


@pytest.mark.parametrize("asked", ["event", "turn"])
def test_a_stop_ends_the_wait_for_the_next_try(server, tmp_path, monkeypatch, asked):
    """Asked of the event itself, or found by an event that looks whether the turn is over."""
    monkeypatch.setattr(source_preparation, "_FETCH_RETRY_WAITS_S", (60.0, 60.0))
    stopped = threading.Event()
    stop = stopped if asked == "event" else _TurnOver(stopped.is_set)

    def trouble(handler: _Handler) -> bool:
        # After git has ended, so that the Stop comes during the wait.
        threading.Timer(1.0, stopped.set).start()
        return _unavailable(handler)

    server.trouble = trouble
    started = time.monotonic()
    with pytest.raises(SourcePreparationCancelled):
        _checkout(server, tmp_path, stop=stop)
    assert time.monotonic() - started < 15
    assert len(server.asked) == 1
