"""A Stop just after a prompt ends the turn, and the chat goes on, with the real CLIs.

The pinned OpenCode and Kilo are installed from npm and run behind the product's wrapper and
bridge. The model is a local server. ``tests/unit/test_http_bridge_early_stop.py`` has the
cases one by one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes import KiloRuntime, OpencodeRuntime
from cloud_agent_host.runtimes.live import get_driver

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external

_SANDBOX = Path(__file__).resolve().parents[2] / "deploy" / "sandbox"
_DOCKERFILE = (_SANDBOX / "Dockerfile.agent-sandbox").read_text()
_RUNTIMES = {"opencode": OpencodeRuntime, "kilo": KiloRuntime}
_NOTE = "The previous message was stopped before it was answered."
_PACKAGES = {"opencode": "opencode-ai", "kilo": "@kilocode/cli"}


class _Model(BaseHTTPRequestHandler):
    """Writes for ten seconds when asked for the long text, and answers "Done." otherwise."""

    #: The user messages of the last request that it answered with "Done."
    asked: ClassVar[list[str]] = []

    def log_message(self, *args: Any) -> None:
        del args

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        last = json.dumps([m for m in body["messages"] if m["role"] == "user"][-1])
        long = "the long text" in last and "tools" in body
        if "And now?" in last and "tools" in body:
            users = [m for m in body["messages"] if m["role"] == "user"]
            type(self).asked = [json.dumps(m["content"]) for m in users]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for piece in ["word "] * 100 if long else ["Done."]:
                self._chunk({"index": 0, "delta": {"content": piece}, "finish_reason": None})
                time.sleep(0.1 if long else 0)
            self._chunk({"index": 0, "delta": {}, "finish_reason": "stop"})
            self.wfile.write(b"data: [DONE]\n\n")
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _chunk(self, choice: dict[str, Any]) -> None:
        chunk = {"id": "c", "object": "chat.completion.chunk", "choices": [choice]}
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.flush()


@pytest.fixture(scope="module")
def model_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Model)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}/v1"
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module", params=list(_PACKAGES))
def cli(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Any:
    """A runtime's name and the directory of its installed CLI."""
    if shutil.which("npm") is None:
        pytest.skip("npm is not on PATH, so the CLI cannot be installed")
    pinned = re.search(rf"^ARG {request.param.upper()}_VERSION=(\S+)$", _DOCKERFILE, re.MULTILINE)
    assert pinned is not None
    package = f"{_PACKAGES[request.param]}@{pinned[1]}"
    root = tmp_path_factory.mktemp(request.param)
    result = subprocess.run(
        ["npm", "install", "--no-audit", "--no-fund", "--prefix", str(root), package],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        pytest.skip(f"could not install {package}: {result.stderr[-400:]}")
    return request.param, root / "node_modules" / ".bin"


@pytest.fixture
def launch(tmp_path: Path, cli: Any, model_url: str) -> Iterator[Any]:
    """Starts the chat's process, new or for a session it has, as the host does."""
    runtime, cli_bin = cli
    tools, work = tmp_path / "bin", tmp_path / "work"
    tools.mkdir()
    work.mkdir()
    for name in (_RUNTIMES[runtime].binary, "http-agent-live-bridge"):
        shutil.copy(_SANDBOX / name, tools / name)
        (tools / name).chmod(0o755)

    def spawn(argv: list[str], env: dict[str, str]) -> Any:
        spec = SandboxSpec(argv=argv, workdir=str(work), env=env, live_input=True)
        return ProcessBackend(acknowledged_unsafe=True).spawn(spec)

    context = LaunchContext(
        workdir=str(work),
        model_base_url=ExactBaseUrl(model_url),
        credential="test-key",
        base_env={"PATH": f"{tools}:{cli_bin}:{os.environ['PATH']}", "HOME": str(tmp_path)},
        state_dir=str(tmp_path / "sessions"),
        session_state_dir=str(tmp_path / "sessions"),
        activation_dir=str(tmp_path / "activation"),
        spawn_live=spawn,
    )
    started: list[Any] = []

    def launch(session_id: str | None = None) -> Any:
        driver = get_driver(runtime)
        if session_id is None:
            session = driver.launch_live(context)
        else:
            session = driver.launch_resident_live(context, session_id=session_id)
        started.append(session)
        session.ensure_started(model="m", reasoning_effort=None)
        return session

    yield launch
    for session in started:
        session.close()


def _stop_after(session: Any, delay: float) -> None:
    turn = session.start_turn(TurnInput(prompt="Write the long text.", model="m"))
    stop = threading.Timer(delay, turn.interrupt)
    stop.start()
    started = time.monotonic()
    list(turn.iter_events())
    assert turn.wait().status == "cancelled"
    assert turn.wait().native_turn_settled
    assert time.monotonic() - started < delay + 8


def _goes_on(session: Any, launch: Any) -> Any:
    """The chat answers the next message, in a new process where the host would start one."""
    if session.retire_after_turn:
        session.close()
        session = launch(session.runtime.session_id)
    turn = session.start_turn(TurnInput(prompt="And now?", model="m"))
    list(turn.iter_events())
    assert turn.wait().final_output == "Done."
    *_, stopped, last = _Model.asked
    assert "Write the long text." in stopped
    assert stopped.count(_NOTE) == 1
    assert _NOTE not in last
    return session


@pytest.mark.parametrize("delay", [0.0, 0.5, 1.0, 2.5])
def test_a_stop_at_any_time_ends_the_turn_and_the_chat_goes_on(launch, delay):
    session = launch()
    _stop_after(session, delay)
    session = _goes_on(session, launch)
    session.close()

    session = launch(session.runtime.session_id)
    _stop_after(session, delay)
    session = _goes_on(session, launch)
    _stop_after(session, delay)
    _goes_on(session, launch)
