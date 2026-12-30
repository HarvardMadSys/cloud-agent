"""The pinned Codex trusts the platform's tool hooks and runs them around each command.

Codex skips a hook whose trusted hash is wrong without a word, and the hash is this
repository's own computation of what Codex computes. Only the CLI can say that they agree, so
run this after a Codex version bump, with ``CLOUD_AGENT_PINNED_CLI_DIR`` naming an npm prefix
that holds the pin::

    pytest -m external tests/external/test_codex_tool_windows_cli.py

The turn runs through the production driver against a fake provider. A script stands in for the
image's mark helper, which only the sandbox image has.
"""

from __future__ import annotations

import copy
import dataclasses
import json
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest
from tests.external.test_model_protocol_compat_cli import _pinned

from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.container.sandbox import _PopenProcess
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.observe import tool_windows
from cloud_agent_host.observe.tool_windows import ToolMarkReader, ToolWindowTracker
from cloud_agent_host.runtimes.codex.adapter import NATIVE_LAUNCHER
from cloud_agent_host.runtimes.live import get_driver

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.external

_HELPER = """\
#!{python}
import json, sys, time
now = "%d.%09d" % divmod(time.time_ns(), 10**9)
call = json.load(sys.stdin)["tool_use_id"]
with open(sys.argv[2], "a") as marks:
    print(now, sys.argv[1], call, file=marks)
"""


class _Provider:
    """A Responses provider that asks for each command in turn, then answers."""

    def __init__(self, commands: list[str]) -> None:
        self._commands = list(enumerate(commands))
        provider = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                del args

            def do_GET(self) -> None:
                self.send_error(404)

            def do_POST(self) -> None:
                self.rfile.read(int(self.headers.get("content-length") or 0))
                self.send_response(200)
                self.send_header("content-type", "text/event-stream")
                self.end_headers()
                for event in provider._answer():
                    self.wfile.write(
                        f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode()
                    )

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}/v1"
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _answer(self) -> list[dict[str, Any]]:
        if self._commands:
            number, command = self._commands.pop(0)
            item: dict[str, Any] = {
                "type": "function_call",
                "id": f"fc_{number}",
                "call_id": f"call_{number}",
                "name": "exec_command",
                "arguments": json.dumps({"cmd": command}),
            }
        else:
            item = {
                "type": "message",
                "role": "assistant",
                "id": "msg_done",
                "content": [{"type": "output_text", "text": "done"}],
            }
        usage = {"input_tokens": 1, "output_tokens": 1, "total_tokens": 2}
        return [
            {"type": "response.created", "response": {"id": "resp"}},
            {"type": "response.output_item.done", "output_index": 0, "item": item},
            {"type": "response.completed", "response": {"id": "resp", "usage": usage}},
        ]

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()


def test_the_pinned_codex_marks_each_command_from_before_it_starts(tmp_path: Path, monkeypatch):
    binary = _pinned("codex")
    helper, marks, ran = tmp_path / "helper", tmp_path / "marks", tmp_path / "ran"
    helper.write_text(_HELPER.format(python=sys.executable))
    helper.chmod(0o755)
    monkeypatch.setattr(tool_windows, "TOOL_MARK_HELPER", str(helper))
    monkeypatch.setattr(tool_windows, "TOOL_MARK_SANDBOX_PATH", str(marks))
    home, work = tmp_path / "home", tmp_path / "work"
    home.mkdir()
    work.mkdir()
    # Linux's monotonic clock is one for every process, so a command can say when it ran.
    stamp = f"{sys.executable} -c 'import time; print(time.monotonic())' >> {ran}"
    provider = _Provider([stamp, f"{stamp}; sleep 1"])

    def spawn(argv: list[str], env: dict[str, str]) -> _PopenProcess:
        assert argv[: len(NATIVE_LAUNCHER)] == list(NATIVE_LAUNCHER)
        return _PopenProcess(
            subprocess.Popen(
                [binary, *argv[len(NATIVE_LAUNCHER) + 1 :]],
                env={"PATH": "/usr/local/bin:/usr/bin:/bin", **env, "HOME": str(home)},
                cwd=work,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        )

    session = get_driver("codex").launch_live(
        LaunchContext(
            workdir=str(work),
            model_base_url=ExactBaseUrl(provider.url),
            credential="test-model-key",
            state_dir=str(home),
            session_state_dir=str(home),
            activation_dir=str(home),
            spawn_live=spawn,
        )
    )
    tracker = ToolWindowTracker()
    marks.touch()
    reader = ToolMarkReader(
        size=lambda: marks.stat().st_size, read=lambda at, count: marks.read_bytes()[at:][:count]
    )
    events = []
    try:
        session.ensure_started(model="gpt-test", reasoning_effort=None)
        turn = session.start_turn(TurnInput(prompt="go", model="gpt-test"))
        for event in turn.iter_events():
            tracker.observe(event.event_type, event.payload, mono=time.monotonic())
            events.append(event)
        assert turn.wait().status == "completed"
    finally:
        session.close()
        provider.close()

    started = [float(line) for line in ran.read_text().split()]
    before_marks = tracker.windows()
    assert [window.tool_use_id for window in before_marks] == ["call_0", "call_1"]
    for window, at in zip(before_marks, started, strict=True):
        assert window.closed_mono is not None
        assert window.opened_mono < at < window.closed_mono
    # The hooks ran, so Codex trusted them, and left nothing in the turn's record.
    assert not [
        event for event in events if event.event_type == "raw" and "hook/" in event.raw_line
    ]
    file_marks = reader.read()
    assert [(mark.phase, mark.tool_use_id) for mark in file_marks] == [
        ("pre", "call_0"),
        ("post", "call_0"),
        ("pre", "call_1"),
        ("post", "call_1"),
    ]

    # As a sandbox outside Kata records them, then as Kata's guest observer does.
    guest_marks = [
        dataclasses.replace(mark, guest_mono_ns=round(mark.host_mono * 1e9)) for mark in file_marks
    ]
    for recorded in (file_marks, guest_marks):
        exact = copy.deepcopy(tracker)
        report = exact.apply_marks(recorded)
        assert [outcome.status for outcome in report.outcomes] == ["applied", "applied"]
        for window, at in zip(exact.windows(), started, strict=True):
            assert window.closed_mono is not None
            assert window.opened_mono < at < window.closed_mono
        assert (exact.windows()[1].duration_ms or 0) >= 1000
