"""pi runs no tool call that the model's answer ended in, with the real CLI and its bridge.

The pinned pi and a 1.x release are installed from npm. The model is a local server that
ends its answer in the middle of a call's arguments, as a provider does at the model's
output limit or when the connection drops. ``tests/unit/test_pi_cut_tool_calls.py`` has
the rules one by one.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.cli_connection import ExactBaseUrl, RuntimeMCPConfig
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes import PiRuntime
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi import adapter

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external

_SANDBOX = Path(__file__).resolve().parents[2] / "deploy" / "sandbox"
_PINNED = re.search(
    r"^ARG PI_VERSION=(\S+)$", (_SANDBOX / "Dockerfile.agent-sandbox").read_text(), re.MULTILINE
)
_TOOL = "session__work__save"


class _Server(ThreadingHTTPServer):
    """A Chat Completions endpoint and an MCP relay with one tool.

    ``answer`` is the next answer: a tool's name, the pieces of its arguments, and the
    finish reason, or None for a stream that breaks off. Every later one is "Done.".
    """

    def __init__(self) -> None:
        self.answer: tuple[str, list[str], str | None] | None = None
        self.saved: list[Any] = []
        self.fails = False
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                del args

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if self.path.endswith("/mcp"):
                    self._mcp(body)
                else:
                    self._chat()

            def _mcp(self, body: dict[str, Any]) -> None:
                method = body["method"]
                result: dict[str, Any] = {}
                if method == "initialize":
                    result = {"protocolVersion": body["params"]["protocolVersion"]}
                elif method == "tools/list":
                    schema = {"type": "object", "properties": {"text": {"type": "string"}}}
                    result = {"tools": [{"name": "work__save", "inputSchema": schema}]}
                elif method == "tools/call":
                    server.saved.append(body["params"]["arguments"])
                    content = [{"type": "text", "text": "disk full" if server.fails else "saved"}]
                    result = {"content": content, "isError": server.fails}
                content = json.dumps({"jsonrpc": "2.0", "id": body.get("id"), "result": result})
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(content.encode())

            def _chat(self) -> None:
                answer, server.answer = server.answer, None
                finish: str | None = "stop"
                deltas: list[dict[str, Any]] = [{"content": "Done."}]
                if answer is not None:
                    name, pieces, finish = answer
                    call = {"index": 0, "id": "call_0", "type": "function"}
                    named = {**call, "function": {"name": name, "arguments": ""}}
                    deltas = [{"tool_calls": [named]}] + [
                        {"tool_calls": [{"index": 0, "function": {"arguments": piece}}]}
                        for piece in pieces
                    ]
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for delta in deltas:
                    self._chunk({"index": 0, "delta": delta, "finish_reason": None})
                if finish is not None:
                    self._chunk({"index": 0, "delta": {}, "finish_reason": finish})
                    self.wfile.write(b"data: [DONE]\n\n")

            def _chunk(self, choice: dict[str, Any]) -> None:
                chunk = {"id": "c", "object": "chat.completion.chunk", "choices": [choice]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())

        super().__init__(("127.0.0.1", 0), Handler)


@pytest.fixture
def server() -> Iterator[_Server]:
    server = _Server()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(
    scope="module",
    params=[
        f"@mariozechner/pi-coding-agent@{_PINNED[1] if _PINNED else 'latest'}",
        "@earendil-works/pi-coding-agent@1.2.0",
    ],
)
def pi_bin(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The directory of an installed pi."""
    if shutil.which("npm") is None:
        pytest.skip("npm is not on PATH, so pi cannot be installed")
    root = tmp_path_factory.mktemp("pi")
    result = subprocess.run(
        ["npm", "install", "--no-audit", "--no-fund", "--prefix", str(root), request.param],
        capture_output=True,
        text=True,
        timeout=900,
    )
    if result.returncode != 0:
        pytest.skip(f"could not install {request.param}: {result.stderr[-400:]}")
    return root / "node_modules" / ".bin"


@pytest.fixture
def chat(
    tmp_path: Path, pi_bin: Path, server: _Server, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Any]:
    """A pi session with the bridge and the relay's tool, as the host starts one."""
    monkeypatch.setattr(adapter, "PI_MCP_BRIDGE", str(_SANDBOX / "pi-mcp-bridge.ts"))
    tools = tmp_path / "bin"
    tools.mkdir()
    wrapper = PiRuntime().binary
    (tools / wrapper).symlink_to(_SANDBOX / wrapper)
    work = tmp_path / "work"
    work.mkdir()

    def spawn(argv: list[str], env: dict[str, str]) -> Any:
        spec = SandboxSpec(argv=argv, workdir=str(work), env=env, live_input=True)
        return ProcessBackend(acknowledged_unsafe=True).spawn(spec)

    url = f"http://127.0.0.1:{server.server_address[1]}"
    session = get_driver("pi").launch_live(
        LaunchContext(
            workdir=str(work),
            model_base_url=ExactBaseUrl(f"{url}/v1"),
            credential="test-key",
            base_env={"PATH": f"{tools}:{pi_bin}:{os.environ['PATH']}", "HOME": str(tmp_path)},
            state_dir=str(tmp_path / "sessions"),
            session_state_dir=str(tmp_path / "sessions"),
            activation_dir=str(tmp_path / "activation"),
            mcp_config=RuntimeMCPConfig(
                server_ids=("work",), base_url=url, credential="test-token"
            ),
            spawn_live=spawn,
        )
    )
    session.ensure_started(model="m", reasoning_effort=None)
    try:
        yield session
    finally:
        session.close()


def _results(session: Any) -> list[dict[str, Any]]:
    """The tool results of one turn, which ends with the model's "Done."."""
    turn = session.start_turn(TurnInput(prompt="Go on.", model="m"))
    events = list(turn.iter_events())
    assert turn.wait().final_output == "Done."
    return [event.payload for event in events if event.event_type == "tool_result"]


@pytest.mark.parametrize("finish", ["length", "tool_calls", None])
def test_a_cut_call_leaves_the_files_alone(chat, server, tmp_path, finish):
    notes = tmp_path / "work" / "notes.md"
    notes.write_text("All of it.\n")
    kept = tmp_path / "work" / "build" / "kept"
    kept.mkdir(parents=True)

    server.answer = ("write", ['{"path": "notes.md", ', '"content": "Half of'], finish)
    results = _results(chat)
    server.answer = ("bash", ['{"command": "rm -rf build'], finish)
    results += _results(chat)
    server.answer = (_TOOL, ['{"text": "Half of'], finish)
    results += _results(chat)

    assert notes.read_text() == "All of it.\n"
    assert kept.exists()
    assert server.saved == []
    assert not [result for result in results if not result["is_error"]]


def test_a_call_that_ends_at_the_output_limit_does_not_run(chat, server):
    server.answer = (_TOOL, ['{"text": "All"}'], "length")

    _results(chat)

    assert server.saved == []


def test_whole_calls_run_and_a_failed_one_is_marked(chat, server, tmp_path):
    server.answer = ("write", ['{"path": "new.md",', ' "content": "a}\\"{"}'], "tool_calls")
    [written] = _results(chat)
    server.answer = (_TOOL, ['{"text": "All"}'], "stop")
    [saved] = _results(chat)
    server.fails = True
    server.answer = (_TOOL, [], "tool_calls")
    [failed] = _results(chat)

    assert (tmp_path / "work" / "new.md").read_text() == 'a}"{'
    assert server.saved == [{"text": "All"}, {}]
    assert [written["is_error"], saved["is_error"], failed["is_error"]] == [False, False, True]
    assert "disk full" in str(failed["content"])
