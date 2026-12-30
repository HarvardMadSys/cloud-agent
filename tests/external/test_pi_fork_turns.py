"""A Fork of a pi chat holds the turns up to the chosen one, with the real CLI and its bridge.

The oldest pi the platform runs and a 1.x release are installed from npm, and answer from a
local model. A plugin adds two commands that end a turn without a message: ``/quiet`` does
nothing, and ``/leave`` moves pi to a session of its own. Another package has an extension
without a command, a skill and a prompt template.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.process_backend import ProcessBackend

from cloud_agent_host.cli_connection import ExactBaseUrl
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_host.drivers import DriverError, LaunchContext, TurnInput
from cloud_agent_host.runtimes import PiRuntime
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.runtimes.pi import adapter, session as pi_session
from cloud_agent_host.runtimes.pi.fork_point import TURNS_COMMAND

if TYPE_CHECKING:
    from collections.abc import Iterator

pytestmark = pytest.mark.external

_SANDBOX = Path(__file__).resolve().parents[2] / "deploy" / "sandbox"
_RELEASES = ("@mariozechner/pi-coding-agent@0.73.1", "@earendil-works/pi-coding-agent@1.2.0")
_PACKAGE_FILES = {
    "extensions": ["./index.ts"],
    "skills": ["./skills"],
    "prompts": ["./prompts"],
}
_PLUGIN = """
export default function (pi) {
  pi.registerCommand("quiet", { description: "", handler: async () => {} });
  pi.registerCommand("leave", {
    description: "",
    handler: async (_args, ctx) => void (await ctx.newSession()),
  });
}
"""
#: Takes the prompt ``skip`` itself, so that pi saves no message of it.
_TAKES_PROMPTS = """
export default (pi) =>
  pi.on("input", (event) => (event.text === "skip" ? { action: "handled" } : undefined));
"""
#: A bridge that writes no number, as before turns were numbered, or fails at one.
_WRITES = 'if (action === "new" || (action === "next" && turns > 0)) {'
_OLDER = "if (false) {"
_FAILS = f'if (turns === 1) throw new Error("disk full");\n      {_WRITES}'
_FAILS_AT_FIRST = f'if (action === "new") throw new Error("disk full");\n      {_WRITES}'


def _package(root: Path) -> Path:
    """A package that brings no command of its own code."""
    skill = root / "skills" / "notes" / "SKILL.md"
    template = root / "prompts" / "greet.md"
    for file, text in (
        (root / "package.json", json.dumps({"name": "words", "pi": _PACKAGE_FILES})),
        (root / "index.ts", 'export default (pi) => pi.on("agent_start", () => {});'),
        (skill, "---\nname: notes\ndescription: Takes notes.\n---\nTake notes."),
        (template, "---\ndescription: Greets.\n---\nSay hello."),
    ):
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)
    return root


class _Model(ThreadingHTTPServer):
    """A Chat Completions endpoint that answers every request with one word.

    It does not finish an answer to ``LONG``, breaks off one to ``BROKEN``, and fails for
    ``BUSY``.
    """

    def __init__(self) -> None:
        self.asked: list[str] = []
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                del args

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                model.asked.append(json.dumps(body["messages"]))
                last = json.dumps(body["messages"][-1])
                if "BUSY" in last:
                    self.send_response(500)
                    self.send_header("x-should-retry", "false")  # Not by pi's own client.
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if "BROKEN" in last:
                    self._send({"content": "The first half"}, None)
                    error = {"message": "overloaded_error", "type": "server_error"}
                    self.wfile.write(f"data: {json.dumps({'error': error})}\n\n".encode())
                    return
                if "LONG" in last:
                    self._send({"content": "The first half"}, None)
                    self.connection.settimeout(30)
                    with contextlib.suppress(OSError):
                        self.connection.recv(1)  # Until pi closes the connection.
                    return
                self._send({"content": "Done."}, None)
                self._send({}, "stop")
                self.wfile.write(b"data: [DONE]\n\n")

            def _send(self, delta: dict[str, str], finish: str | None) -> None:
                choice = {"index": 0, "delta": delta, "finish_reason": finish}
                chunk = {"id": "c", "object": "chat.completion.chunk", "choices": [choice]}
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()

        super().__init__(("127.0.0.1", 0), Handler)


@pytest.fixture
def model() -> Iterator[_Model]:
    server = _Model()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture(scope="module", params=_RELEASES)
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


class _Chat:
    """One chat's directories, and the pi process that serves it now."""

    def __init__(self, root: Path, pi_bin: Path, port: int) -> None:
        self._root = root
        tools = root / "bin"
        tools.mkdir()
        wrapper = PiRuntime().binary
        (tools / wrapper).symlink_to(_SANDBOX / wrapper)
        plugin = root / "plugin.ts"
        plugin.write_text(_PLUGIN)
        self._env = {
            "PATH": f"{tools}:{pi_bin}:{os.environ['PATH']}",
            "HOME": str(root),
            "AGENT_PLUGIN_PATHS": json.dumps([str(plugin)]),
        }
        self._url = ExactBaseUrl(f"http://127.0.0.1:{port}/v1")
        self.session: Any = None

    def use(self, *plugins: Path) -> None:
        """Load ``plugins`` alone from the next start on; the host names none if there are none."""
        self._env.pop("AGENT_PLUGIN_PATHS")
        if plugins:
            self._env["AGENT_PLUGIN_PATHS"] = json.dumps([str(plugin) for plugin in plugins])

    def saved(self) -> str:
        """All that pi has written to its sessions."""
        return "".join(path.read_text() for path in (self._root / "sessions").rglob("*.jsonl"))

    def open(self, session_id: str | None = None) -> None:
        """Start pi, on a new session or on ``session_id``."""
        self.close()
        context = LaunchContext(
            workdir=str(self._root),
            model_base_url=self._url,
            credential="test-key",
            base_env=self._env,
            state_dir=str(self._root / "sessions"),
            session_state_dir=str(self._root / "sessions"),
            activation_dir=str(self._root / "activation"),
            spawn_live=self._spawn,
        )
        driver = get_driver("pi")
        self.session = (
            driver.launch_live(context)
            if session_id is None
            else driver.launch_resident_live(context, session_id=session_id)
        )
        self.session.ensure_started(model="m", reasoning_effort=None)

    def _spawn(self, argv: list[str], env: dict[str, str]) -> Any:
        spec = SandboxSpec(argv=argv, workdir=str(self._root), env=env, live_input=True)
        return ProcessBackend(acknowledged_unsafe=True).spawn(spec)

    def close(self) -> None:
        if self.session is not None:
            self.session.close()

    def turn(self, prompt: str) -> None:
        turn = self.session.start_turn(TurnInput(prompt=prompt, model="m"))
        for _event in turn.iter_events():
            pass
        assert turn.wait().native_turn_settled

    def stop(self, prompt: str, sign: str) -> None:
        """Send ``prompt``, and stop it once pi has written ``sign``."""
        turn = self.session.start_turn(TurnInput(prompt=prompt, model="m"))
        stopped = False
        for event in turn.iter_events():
            if not stopped and sign in (event.raw_line or ""):
                stopped = True
                turn.interrupt()
        assert stopped
        assert turn.wait().status == "cancelled"

    def fork(self, turn_no: int) -> str:
        source = self.session.runtime.session_id
        child = self.session.fork_native(
            source_session_id=source, operation_id="op", source_native_turn_no=turn_no
        )
        assert child != source
        return str(child)


@pytest.fixture
def new_chat(
    tmp_path: Path, pi_bin: Path, model: _Model, monkeypatch: pytest.MonkeyPatch
) -> Iterator[_Chat]:
    """A chat without a turn, whose pi is not started yet."""
    monkeypatch.setattr(adapter, "PI_MCP_BRIDGE", str(_SANDBOX / "pi-mcp-bridge.ts"))
    chat = _Chat(tmp_path, pi_bin, model.server_address[1])
    try:
        yield chat
    finally:
        chat.close()


@pytest.fixture
def chat(new_chat: _Chat) -> _Chat:
    """A chat of a message, a plugin's command and two more messages."""
    new_chat.open()
    for prompt in ("ALPHA", "/quiet", "BRAVO", "CHARLIE"):
        new_chat.turn(prompt)
    return new_chat


def _open_with_bridge(chat: _Chat, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, does: str):
    """Start a new session with a bridge that numbers turns in another way."""
    source = (_SANDBOX / "pi-mcp-bridge.ts").read_text()
    assert _WRITES in source
    bridge = tmp_path / "bridge.ts"
    bridge.write_text(source.replace(_WRITES, does))
    with monkeypatch.context() as patched:
        patched.setattr(adapter, "PI_MCP_BRIDGE", str(bridge))
        chat.open()


@pytest.mark.parametrize(
    ("turn_no", "held"),
    [(1, {"ALPHA"}), (2, {"ALPHA"}), (3, {"ALPHA", "BRAVO"}), (4, {"ALPHA", "BRAVO", "CHARLIE"})],
)
def test_a_fork_holds_its_turn_and_nothing_later(chat, model, turn_no, held):
    chat.open(chat.fork(turn_no))

    chat.turn("DELTA")

    messages = {name for name in ("ALPHA", "BRAVO", "CHARLIE") if name in model.asked[-1]}
    assert messages == held


def test_a_fork_can_be_forked_at_the_same_command(chat, model):
    chat.open(chat.fork(2))
    chat.turn("DELTA")

    chat.open(chat.fork(2))
    chat.turn("ECHO")

    assert "ALPHA" in model.asked[-1]
    assert "DELTA" not in model.asked[-1]


def test_a_turn_the_chat_does_not_have_is_refused(chat):
    with pytest.raises(DriverError, match="does not contain the requested fork turn"):
        chat.fork(5)

    chat.turn("DELTA")


@pytest.mark.parametrize("back", [False, True])
def test_turns_after_a_plugin_left_the_session_are_refused(chat, model, back):
    session_id = chat.session.runtime.session_id
    chat.turn("/leave")
    chat.turn("DELTA")
    if back:
        chat.open(session_id)
        chat.turn("ECHO")

    for turn_no in (5, 6, 7):
        with pytest.raises(DriverError, match="does not contain the requested fork turn"):
            chat.fork(turn_no)

    chat.open(session_id)
    chat.open(chat.fork(3))
    chat.turn("FOXTROT")
    assert "BRAVO" in model.asked[-1]
    assert "CHARLIE" not in model.asked[-1]


@pytest.mark.parametrize(
    ("turn_no", "held"),
    [(1, {"ALPHA"}), (2, {"ALPHA", "Say hello"}), (3, {"ALPHA", "Say hello", "BRAVO"})],
)
def test_an_older_chat_whose_plugins_have_no_command_is_forked(
    new_chat, model, monkeypatch, tmp_path, turn_no, held
):
    new_chat.use(_package(tmp_path / "words"))
    _open_with_bridge(new_chat, monkeypatch, tmp_path, _OLDER)
    for prompt in ("ALPHA", "/greet"):
        new_chat.turn(prompt)
    new_chat.open(new_chat.session.runtime.session_id)
    new_chat.turn("BRAVO")

    new_chat.open(new_chat.fork(turn_no))
    new_chat.turn("DELTA")

    messages = {name for name in ("ALPHA", "Say hello", "BRAVO") if name in model.asked[-1]}
    assert messages == held


@pytest.mark.parametrize("package", [True, False], ids=["older-with-package", "no-plugins"])
@pytest.mark.parametrize("second", [1, 3])
def test_a_chat_without_numbers_is_forked_again(
    new_chat, model, monkeypatch, tmp_path, package, second
):
    new_chat.use(*([_package(tmp_path / "words")] if package else []))
    if package:
        _open_with_bridge(new_chat, monkeypatch, tmp_path, _OLDER)
    else:
        new_chat.open()
    source = new_chat.session.runtime.session_id
    for prompt in ("ALPHA", "BRAVO"):
        new_chat.turn(prompt)

    new_chat.open(source)
    new_chat.fork(1)
    new_chat.open(source)
    new_chat.turn("CHARLIE")
    new_chat.open(new_chat.fork(second))
    new_chat.turn("DELTA")

    held = [name for name in ("ALPHA", "BRAVO", "CHARLIE") if name in model.asked[-1]]
    assert held == ["ALPHA", "BRAVO", "CHARLIE"][:second]
    assert '"DELTA' in new_chat.saved()
    assert TURNS_COMMAND not in new_chat.saved()


def test_an_older_chat_whose_plugin_has_a_command_is_refused(new_chat, monkeypatch, tmp_path):
    _open_with_bridge(new_chat, monkeypatch, tmp_path, _OLDER)
    new_chat.turn("ALPHA")
    new_chat.open(new_chat.session.runtime.session_id)
    new_chat.turn("BRAVO")

    with pytest.raises(DriverError, match="does not contain the requested fork turn"):
        new_chat.fork(1)


def test_a_turn_whose_number_fails_is_answered_and_costs_the_chat_its_forks(
    new_chat, model, monkeypatch, tmp_path
):
    new_chat.use(_package(tmp_path / "words"))
    _open_with_bridge(new_chat, monkeypatch, tmp_path, _FAILS)
    monkeypatch.setattr(adapter, "PI_MCP_BRIDGE", str(tmp_path / "bridge.ts"))
    for prompt in ("ALPHA", "BRAVO", "CHARLIE"):
        new_chat.turn(prompt)
        assert prompt in model.asked[-1]

    for turn_no in (2, 3):
        with pytest.raises(DriverError, match="does not contain the requested fork turn"):
            new_chat.fork(turn_no)


@pytest.mark.parametrize("restarts", [False, True])
def test_a_chat_whose_first_number_fails_is_not_forked_by_its_messages(
    new_chat, model, monkeypatch, tmp_path, restarts
):
    plugin = tmp_path / "takes-prompts.ts"
    plugin.write_text(_TAKES_PROMPTS)
    new_chat.use(plugin)
    _open_with_bridge(new_chat, monkeypatch, tmp_path, _FAILS_AT_FIRST)
    monkeypatch.setattr(adapter, "PI_MCP_BRIDGE", str(tmp_path / "bridge.ts"))
    for prompt in ("skip", "ALPHA", "BRAVO", "CHARLIE"):
        new_chat.turn(prompt)
    assert len(model.asked) == 3

    if restarts:  # Only what pi has saved is left.
        monkeypatch.setattr(pi_session, "_LOST_NUMBERS", {})
        new_chat.open(new_chat.session.runtime.session_id)
    for turn_no in (1, 2, 4):
        with pytest.raises(DriverError, match="does not contain the requested fork turn"):
            new_chat.fork(turn_no)


@pytest.mark.parametrize(
    ("prompt", "sign", "written"),
    [
        ("LONG", "The first half", "> The first half"),
        # pi has given up this request and waits to send it again.
        ("BUSY", "auto_retry_start", None),
        ("BROKEN", "auto_retry_start", "> The first half"),
    ],
)
def test_the_model_is_told_of_a_stopped_message_and_of_what_it_had_written(
    new_chat, model, prompt, sign, written
):
    """Also in a new process right after the Stop, and in a Fork, where the note is no turn."""
    note = "The previous message was stopped before it was answered."
    new_chat.open()
    new_chat.turn("ALPHA")
    new_chat.stop(prompt, sign)
    source = new_chat.session.runtime.session_id
    new_chat.open(source)
    for later in ("BRAVO", "CHARLIE"):
        new_chat.turn(later)
        asked = model.asked[-1]
        assert asked.count(note) == 1
        assert asked.index(prompt) < asked.index(note) < asked.index("BRAVO")
        assert asked.count("The first half") == (written is not None)
        assert written is None or written in asked

    new_chat.open(new_chat.fork(2))
    new_chat.turn("DELTA")
    assert note in model.asked[-1]
    assert "BRAVO" not in model.asked[-1]


def test_a_stop_with_an_older_bridge_sends_the_model_nothing(
    new_chat, model, monkeypatch, tmp_path
):
    """The bridge of a container that is still running may lack the host's command."""
    source = (_SANDBOX / "pi-mcp-bridge.ts").read_text()
    name = f'TURNS_COMMAND = "{TURNS_COMMAND}"'
    assert name in source
    (tmp_path / "bridge.ts").write_text(source.replace(name, 'TURNS_COMMAND = "other"'))
    monkeypatch.setattr(adapter, "PI_MCP_BRIDGE", str(tmp_path / "bridge.ts"))
    new_chat.open()
    new_chat.stop("LONG", "The first half")
    new_chat.turn("BRAVO")

    assert len(model.asked) == 2
    assert TURNS_COMMAND not in model.asked[-1]
