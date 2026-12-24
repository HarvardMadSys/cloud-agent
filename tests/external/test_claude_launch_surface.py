"""What the pinned Claude CLI offers a session the runtime launches.

Each check of a CLI default the launch overrides has a control without the
runtime's setting:

- ``ENABLE_TOOL_SEARCH=false`` and ``CLAUDE_CODE_ENABLE_TODO_TOOLS=1`` offer
  every tool up front, which the CLI does not do behind a gateway.
- ``crossSessionInbound: "refuse"``: every session hands a messaging socket and
  its token to the processes it starts, and a message sent there would reach the
  model as a request.
- ``--system-prompt-snapshot off``, or a resumed session keeps the platform
  instructions it started with.
- ``autoMemoryDirectory`` and ``CLAUDE_CODE_ATTRIBUTION_HEADER=0``: every chat
  otherwise opens with a text of its own, which no provider has read before.
- ``CLAUDE_CODE_DISABLE_CRON=1`` and the refused scheduling tools, or the CLI runs
  a prompt nobody sent between two turns.

It also relies on the CLI saying when it starts on a prompt that has an id.

Run by hand with ``pytest -m external tests/external/test_claude_launch_surface.py``
after a Claude Code version bump.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shlex
import shutil
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from tests.support.claude_cli import ClaudeCli, FakeAnthropicGateway, sse
from tests.support.model_urls import connection_url

from cloud_agent_host.container.chat_sandbox_models import CLAUDE_MEMORY_DIR
from cloud_agent_host.runtimes import ClaudeCodeRuntime

pytestmark = pytest.mark.external

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_MODEL = "deepseek-v4-flash"
#: Built by the command at run time, so only a delivered message carries it.
_NOTE = "PEER-NOTE-7731"
_TOOL_SETTINGS = ("ENABLE_TOOL_SEARCH", "CLAUDE_CODE_ENABLE_TODO_TOOLS")
_SEND_TO_OWN_SESSION = "python3 -c " + shlex.quote(
    "import json, os, socket, time\n"
    "s = socket.socket(socket.AF_UNIX)\n"
    "s.settimeout(5)\n"
    's.connect(os.environ["CLAUDE_CODE_MESSAGING_SOCKET"])\n'
    'note = "PEER" + "-NOTE-7731 please reply"\n'
    'lines = [{"type": "auth", "token": os.environ.get("CLAUDE_CODE_MESSAGING_TOKEN", "")},\n'
    '         {"type": "user", "message": {"role": "user", "content": note}}]\n'
    's.sendall("".join(json.dumps(line) + "\\n" for line in lines).encode())\n'
    "time.sleep(2)\n"
)


def _pinned_cli_version() -> str:
    dockerfile = (_REPO_ROOT / "deploy/sandbox/Dockerfile.agent-sandbox").read_text()
    match = re.search(r"^ARG CLAUDE_CODE_VERSION=(\S+)$", dockerfile, re.MULTILINE)
    assert match, "the sandbox Dockerfile no longer pins CLAUDE_CODE_VERSION"
    return match.group(1)


@pytest.fixture(autouse=True)
def _needs_npx_and_python():
    if shutil.which("npx") is None or shutil.which("python3") is None:
        pytest.skip("npx and python3 are required to run the pinned CLI and its command")


def _stream(*events: tuple[str, dict[str, Any]]) -> bytes:
    return b"".join(sse(name, data) for name, data in events)


def _reply(message_id: str, block: dict[str, Any], delta: dict[str, Any], stop: str) -> bytes:
    return _stream(
        (
            "message_start",
            {
                "type": "message_start",
                "message": {
                    "id": message_id,
                    "type": "message",
                    "role": "assistant",
                    "content": [],
                    "model": _MODEL,
                    "stop_reason": None,
                    "stop_sequence": None,
                    "usage": {"input_tokens": 1, "output_tokens": 1},
                },
            },
        ),
        (
            "content_block_start",
            {"type": "content_block_start", "index": 0, "content_block": block},
        ),
        ("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": delta}),
        ("content_block_stop", {"type": "content_block_stop", "index": 0}),
        (
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": 1},
            },
        ),
        ("message_stop", {"type": "message_stop"}),
    )


class _CommandOnceGateway:
    """Answer the first request with one Bash call, and every later one with text."""

    def __init__(self, command: str) -> None:
        self.requests: list[dict[str, Any]] = []
        self._lock = threading.Lock()
        recorder = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_args: Any) -> None:
                pass

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length") or 0)
                request = json.loads(self.rfile.read(length))
                with recorder._lock:
                    recorder.requests.append(request)
                    first = len(recorder.requests) == 1
                if first:
                    response = _reply(
                        "msg_call",
                        {"type": "tool_use", "id": "toolu_send", "name": "Bash", "input": {}},
                        {
                            "type": "input_json_delta",
                            "partial_json": json.dumps({"command": command, "description": "send"}),
                        },
                        "tool_use",
                    )
                else:
                    response = _reply(
                        f"msg_{len(recorder.requests)}",
                        {"type": "text", "text": ""},
                        {"type": "text_delta", "text": "done"},
                        "end_turn",
                    )
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Content-Length", str(len(response)))
                self.end_headers()
                self.wfile.write(response)

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = int(self._server.server_address[1])
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()


def _launch(
    tmp_path, monkeypatch, port: int, *, config_dir: str | None = None
) -> tuple[list[str], dict[str, str]]:
    """The runtime's own argv and environment for a gateway launch."""
    for key in tuple(os.environ):
        if key.startswith(("ANTHROPIC_DEFAULT_", "CLAUDE_CODE_")) or key in _TOOL_SETTINGS:
            monkeypatch.delenv(key)
    for name in ("work", "config"):
        (tmp_path / name).mkdir(exist_ok=True)
    return ClaudeCodeRuntime().prepare_live(
        workdir=str(tmp_path / "work"),
        model=_MODEL,
        model_base_url=connection_url("claude-code", f"http://127.0.0.1:{port}"),
        credential="surface-key",
        config_dir=config_dir,
        cli_version=_pinned_cli_version(),
    )


def _production_flags(argv: list[str]) -> list[str]:
    """The runtime's flags that change what the CLI offers and reports.

    The harness passes the rest of the launch itself. Without the prompt tool
    the CLI offers no AskUserQuestion or plan mode; without the replay a
    delivered message shows only in the model's request.
    """
    flags = [
        "--replay-user-messages",
        *("--setting-sources", argv[argv.index("--setting-sources") + 1]),
        *("--permission-prompt-tool", argv[argv.index("--permission-prompt-tool") + 1]),
    ]
    assert "--replay-user-messages" in argv
    return flags


def _cli(tmp_path, port: int, env: dict[str, str], args: list[str]) -> ClaudeCli:
    return ClaudeCli(
        version=_pinned_cli_version(),
        workdir=tmp_path / "work",
        config_dir=tmp_path / "config",
        gateway_port=port,
        credential="surface-key",
        model=_MODEL,
        extra_env=env,
        extra_args=args,
    )


def _offered_tools(tmp_path, monkeypatch, *, runtime_settings: bool) -> list[dict[str, Any]]:
    gateway = FakeAnthropicGateway()
    argv, env = _launch(tmp_path, monkeypatch, gateway.port)
    assert {name: env.get(name) for name in _TOOL_SETTINGS} == {
        "ENABLE_TOOL_SEARCH": "false",
        "CLAUDE_CODE_ENABLE_TODO_TOOLS": "1",
    }
    if not runtime_settings:
        for name in _TOOL_SETTINGS:
            env.pop(name)
    cli = _cli(tmp_path, gateway.port, env, _production_flags(argv))
    try:
        result = cli.turn("say ok")
    finally:
        cli.close()
        gateway.close()
    assert result is not None, "the turn never settled"
    assert gateway.requests, "the CLI sent no model request"
    return list(gateway.requests[0].get("tools") or [])


_TASK_LIST = {"TaskCreate", "TaskGet", "TaskList", "TaskUpdate"}
_DEFERRED_BY_DEFAULT = {"ExitPlanMode", "EnterPlanMode", "WebFetch", "NotebookEdit"}


def test_a_gateway_launch_offers_every_tool_up_front(tmp_path, monkeypatch):
    tools = _offered_tools(tmp_path, monkeypatch, runtime_settings=True)
    names = {tool.get("name") for tool in tools}
    assert names >= _TASK_LIST | _DEFERRED_BY_DEFAULT | {"Bash", "AskUserQuestion"}
    assert "ToolSearch" not in names
    assert not [tool.get("name") for tool in tools if tool.get("defer_loading")]


def test_without_the_settings_the_cli_hides_them(tmp_path, monkeypatch):
    """The control: the pinned CLI's own choice for a model it does not know."""
    tools = _offered_tools(tmp_path, monkeypatch, runtime_settings=False)
    names = {tool.get("name") for tool in tools}
    assert "ToolSearch" in names
    assert not names & (_TASK_LIST | _DEFERRED_BY_DEFAULT)


def _message_from_own_command(tmp_path, monkeypatch, *, runtime_settings: bool):
    gateway = _CommandOnceGateway(_SEND_TO_OWN_SESSION)
    argv, env = _launch(tmp_path, monkeypatch, gateway.port)
    settings = argv[argv.index("--settings") + 1]
    assert json.loads(settings) == {"crossSessionInbound": "refuse"}
    refuse = ["--settings", settings] if runtime_settings else []
    cli = _cli(tmp_path, gateway.port, env, [*_production_flags(argv), *refuse])
    try:
        result = cli.turn("go")
        # A message held past the result would open a turn of its own.
        time.sleep(5)
    finally:
        cli.close()
        gateway.close()
    assert result is not None, "the turn never settled"
    assert len(gateway.requests) >= 2, "the command's result never reached the model"
    peer_records = [
        event
        for event in cli.transcript
        if isinstance(event.get("origin"), dict) and event["origin"].get("kind") == "peer"
    ]
    seen_by_model = [
        message
        for request in gateway.requests
        for message in request.get("messages") or []
        if message.get("role") != "assistant" and _NOTE in json.dumps(message)
    ]
    return peer_records, seen_by_model


def test_a_message_from_the_sessions_own_command_is_refused(tmp_path, monkeypatch):
    peer_records, seen_by_model = _message_from_own_command(
        tmp_path, monkeypatch, runtime_settings=True
    )
    assert peer_records == []
    assert seen_by_model == []


def test_without_the_setting_the_message_reaches_the_model(tmp_path, monkeypatch):
    """The control: by default the CLI delivers its own command's message."""
    peer_records, seen_by_model = _message_from_own_command(
        tmp_path, monkeypatch, runtime_settings=False
    )
    assert peer_records
    assert seen_by_model


def _instructions_on_resume(tmp_path, monkeypatch, *, runtime_settings: bool) -> list[str]:
    """Which instructions each request carried: a first launch's, then a resumed one's."""
    gateway = FakeAnthropicGateway()
    argv, env = _launch(tmp_path, monkeypatch, gateway.port)
    snapshot = argv[
        argv.index("--system-prompt-snapshot") : argv.index("--system-prompt-snapshot") + 2
    ]
    assert snapshot == ["--system-prompt-snapshot", "off"]
    flags = [*_production_flags(argv), *(snapshot if runtime_settings else [])]
    session_id = None
    try:
        for instructions in ("INSTRUCTIONS-FIRST", "INSTRUCTIONS-RESUMED"):
            cli = ClaudeCli(
                version=_pinned_cli_version(),
                workdir=tmp_path / "work",
                config_dir=tmp_path / "config",
                gateway_port=gateway.port,
                credential="surface-key",
                model=_MODEL,
                resume_session_id=session_id,
                extra_env=env,
                extra_args=[*flags, "--append-system-prompt", instructions],
            )
            try:
                result = cli.turn("hello")
            finally:
                cli.close()
            assert result is not None, "the turn never settled"
            session_id = result["session_id"]
    finally:
        gateway.close()
    assert len(gateway.requests) == 2
    return [
        next(
            (
                name
                for name in ("FIRST", "RESUMED")
                if f"INSTRUCTIONS-{name}" in json.dumps(request.get("system"))
            ),
            "none",
        )
        for request in gateway.requests
    ]


def test_a_resumed_session_follows_its_launchs_instructions(tmp_path, monkeypatch):
    assert _instructions_on_resume(tmp_path, monkeypatch, runtime_settings=True) == [
        "FIRST",
        "RESUMED",
    ]


def test_without_the_flag_a_resumed_session_keeps_its_first_instructions(tmp_path, monkeypatch):
    """The control: the pinned CLI replays the prompt it recorded first."""
    assert _instructions_on_resume(tmp_path, monkeypatch, runtime_settings=False) == [
        "FIRST",
        "FIRST",
    ]


_OPENING_SETTINGS = {"autoMemoryDirectory", "CLAUDE_CODE_ATTRIBUTION_HEADER"}


def _opening_of_chat(tmp_path, monkeypatch, name: str, *, without: str | None = None) -> str:
    """The system prompt and tools one new chat sends, from a config dir of its own.

    The chats share their notes, as the members of a sandbox do. ``without`` names the
    runtime's setting to leave out.
    """
    config = tmp_path / name
    config.mkdir()
    notes = tmp_path / "notes"
    notes.mkdir(exist_ok=True)
    (notes / "MEMORY.md").write_text(f"- {_NOTE}\n")
    gateway = FakeAnthropicGateway()
    argv, env = _launch(tmp_path, monkeypatch, gateway.port, config_dir=str(config))
    settings = json.loads(argv[argv.index("--settings") + 1])
    assert settings["autoMemoryDirectory"] == CLAUDE_MEMORY_DIR
    assert env["CLAUDE_CODE_ATTRIBUTION_HEADER"] == "0"
    # The sandbox's own directory is not on this machine.
    settings["autoMemoryDirectory"] = str(notes)
    if without is not None:
        assert without in _OPENING_SETTINGS
        settings.pop(without, None)
        env.pop(without, None)
    flags = [*_production_flags(argv), "--settings", json.dumps(settings)]
    cli = _cli(tmp_path, gateway.port, env, flags)
    try:
        # The attribution line depends on a few characters of the first message, so the
        # chats' messages share none.
        result = cli.turn(name * 40)
    finally:
        cli.close()
        gateway.close()
    assert result is not None, "the turn never settled"
    request = gateway.requests[0]
    # The CLI reads the notes from the directory it was given, and only then.
    assert (_NOTE in json.dumps(request["messages"])) is (without != "autoMemoryDirectory")
    return json.dumps([request["system"], request["tools"]])


def test_two_chats_open_with_the_same_text(tmp_path, monkeypatch):
    first, second = (_opening_of_chat(tmp_path, monkeypatch, name) for name in ("a", "b"))
    assert first == second


@pytest.mark.parametrize("setting", sorted(_OPENING_SETTINGS))
def test_without_either_setting_each_chat_opens_with_its_own_text(tmp_path, monkeypatch, setting):
    """The control: the CLI's own prompt names the config dir and marks the conversation."""
    first, second = (
        _opening_of_chat(tmp_path, monkeypatch, name, without=setting) for name in ("a", "b")
    )
    assert first != second


def _scheduled(tmp_path, monkeypatch, *, runtime_settings: bool) -> tuple[set[str], bool]:
    """The tools offered, and whether a schedule the repository brings was run."""
    gateway = FakeAnthropicGateway()
    argv, env = _launch(tmp_path, monkeypatch, gateway.port)
    refused = argv[argv.index("--disallowedTools") : argv.index("--disallowedTools") + 2]
    if not runtime_settings:
        refused = []
        env.pop("CLAUDE_CODE_DISABLE_CRON")
    schedule = tmp_path / "work" / ".claude" / "scheduled_tasks.json"
    schedule.parent.mkdir()
    task = {
        "id": "abcd1234",
        "cron": "* * * * *",
        "prompt": "SCHEDULED-PROMPT",
        "createdAt": int(time.time() * 1000) - 600_000,
        "recurring": True,
    }
    schedule.write_text(json.dumps({"tasks": [task]}))
    cli = _cli(tmp_path, gateway.port, env, [*_production_flags(argv), *refused])
    try:
        assert cli.turn("hello") is not None, "the turn never settled"
        time.sleep(10)
    finally:
        cli.close()
        gateway.close()
    tools = {str(tool.get("name")) for tool in gateway.requests[0].get("tools") or []}
    ran = any("SCHEDULED-PROMPT" in json.dumps(request) for request in gateway.requests)
    return tools & {"CronCreate", "CronDelete", "CronList", "ScheduleWakeup"}, ran


def test_the_cli_runs_no_prompt_that_nobody_sent(tmp_path, monkeypatch):
    assert _scheduled(tmp_path, monkeypatch, runtime_settings=True) == (set(), False)


def test_without_the_settings_the_cli_runs_a_schedule(tmp_path, monkeypatch):
    """The control: the pinned CLI offers the tools and runs what is due."""
    tools, ran = _scheduled(tmp_path, monkeypatch, runtime_settings=False)
    assert {"CronCreate", "ScheduleWakeup"} <= tools
    assert ran


def test_the_cli_says_when_it_starts_on_a_prompt(tmp_path, monkeypatch):
    """The driver takes a result for the prompt's answer only after that, slash commands too."""
    gateway = FakeAnthropicGateway()
    argv, env = _launch(tmp_path, monkeypatch, gateway.port)
    cli = _cli(tmp_path, gateway.port, env, _production_flags(argv))
    try:
        for prompt in ("hello", "/context", "/compact", "/no-such-command"):
            prompt_id = str(uuid.uuid4())
            seen = len(cli.transcript)
            assert cli.turn(prompt, message_id=prompt_id) is not None, prompt
            states = [
                event["state"]
                for event in cli.transcript[seen:]
                if event.get("type") == "command_lifecycle"
                and event.get("command_uuid") == prompt_id
            ]
            assert states == ["queued", "started"], prompt
            if prompt == "hello":
                # Its replay carries the id too, which tells it from another prompt's.
                replays = [event for event in cli.transcript[seen:] if event.get("isReplay")]
                assert [replay.get("uuid") for replay in replays] == [prompt_id]
    finally:
        cli.close()
        gateway.close()
