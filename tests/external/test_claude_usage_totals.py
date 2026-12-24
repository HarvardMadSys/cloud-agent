"""Does a Claude turn count what the pinned CLI asked the model for?

The production driver reads the CLI (as a plain process, against a fake Messages endpoint that
gives every call counts of its own) and the production reducer adds the events up. The sum is
compared with what the endpoint served, so these also hold what the driver assumes of
``modelUsage``: it covers subagents and compactions, and a process that resumes a session goes on
from the earlier processes' totals.

Run by hand with ``pytest -m external tests/external/test_claude_usage_totals.py`` after a Claude
Code version bump.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.claude_cli import sse
from tests.support.model_urls import connection_url

from cloud_agent.domain.thread_stats import AttemptStatsAccumulator
from cloud_agent_host.container.sandbox import _PopenProcess
from cloud_agent_host.drivers import LaunchContext, TurnInput
from cloud_agent_host.runtimes.live import get_driver

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.external

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]

#: Uncached input, cache reads, cache writes and output.
type Counts = tuple[int, int, int, int]
ASK: Counts = (100, 10, 5, 7)
ANSWER: Counts = (200, 20, 6, 9)
AGENT: Counts = (5000, 300, 40, 500)
AFTER_AGENT: Counts = (300, 30, 7, 11)
REPORT: Counts = (3000, 50, 8, 21)

_CHILD_PROMPT = "Reply with inspected."


def _pinned_cli_version() -> str:
    dockerfile = (_REPO_ROOT / "deploy/sandbox/Dockerfile.agent-sandbox").read_text()
    match = re.search(r"^ARG CLAUDE_CODE_VERSION=(\S+)$", dockerfile, re.MULTILINE)
    assert match, "the sandbox Dockerfile no longer pins CLAUDE_CODE_VERSION"
    return match.group(1)


def _text(value: str, usage: Counts, *, hold: threading.Event | None = None) -> dict[str, Any]:
    """An answer; with ``hold``, one that does not end before it is set."""
    return {
        "block": {"type": "text", "text": ""},
        "delta": {"type": "text_delta", "text": value},
        "stop": "end_turn",
        "usage": usage,
        "hold": hold,
    }


def _tool(
    name: str, arguments: dict[str, Any], usage: Counts, *, call_id: str = "toolu_1"
) -> dict[str, Any]:
    return {
        "block": {"type": "tool_use", "id": call_id, "name": name, "input": {}},
        "delta": {"type": "input_json_delta", "partial_json": json.dumps(arguments)},
        "stop": "tool_use",
        "usage": usage,
        "hold": None,
    }


def _agent(*, background: bool, number: int = 0) -> dict[str, Any]:
    arguments = {
        "description": "Inspect",
        "prompt": f"You are agent {number}. {_CHILD_PROMPT}",
        "subagent_type": "general-purpose",
        "run_in_background": background,
    }
    return _tool("Agent", arguments, ASK, call_id=f"toolu_agent_{number}")


def _is_child(body: dict[str, Any]) -> bool:
    return _CHILD_PROMPT in json.dumps(body["messages"][0])


class _Model:
    """Answers each call as ``script(number, body)`` says, and keeps the counts it served."""

    def __init__(self, script: Callable[[int, dict[str, Any]], dict[str, Any]]) -> None:
        self.served: list[Counts] = []
        self._calls = 0
        self._lock = threading.Lock()
        model = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: Any) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)))
                with model._lock:
                    model._calls += 1
                    number = model._calls
                answer = script(number, body)
                with model._lock:
                    model.served.append(answer["usage"])
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                try:
                    self.wfile.write(_opening(f"msg_{number}", body["model"], answer))
                    self.wfile.flush()
                    if answer["hold"] is not None:
                        answer["hold"].wait(60)
                    self.wfile.write(_ending(answer))
                except OSError:
                    pass  # The CLI broke the call off.

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self.port = self._server.server_port
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def close(self) -> None:
        self._server.shutdown()


def _opening(message_id: str, model: str, answer: dict[str, Any]) -> bytes:
    uncached, read, written, _output = answer["usage"]
    message = {
        "id": message_id,
        "type": "message",
        "role": "assistant",
        "content": [],
        "model": model,
        "stop_reason": None,
        "stop_sequence": None,
        "usage": {
            "input_tokens": uncached,
            "cache_read_input_tokens": read,
            "cache_creation_input_tokens": written,
            "output_tokens": 1,
        },
    }
    return _frames(
        ("message_start", {"message": message}),
        ("content_block_start", {"index": 0, "content_block": answer["block"]}),
        ("content_block_delta", {"index": 0, "delta": answer["delta"]}),
    )


def _ending(answer: dict[str, Any]) -> bytes:
    delta = {"stop_reason": answer["stop"], "stop_sequence": None}
    return _frames(
        ("content_block_stop", {"index": 0}),
        ("message_delta", {"delta": delta, "usage": {"output_tokens": answer["usage"][3]}}),
        ("message_stop", {}),
    )


def _frames(*events: tuple[str, dict[str, Any]]) -> bytes:
    return b"".join(sse(kind, {"type": kind, **data}) for kind, data in events)


class _Chat:
    """The pinned CLI under the production driver, as plain processes in ``tmp_path``."""

    def __init__(self, tmp_path: pathlib.Path, model: _Model) -> None:
        self.work = tmp_path / "work"
        self._home = tmp_path / "home"
        self.work.mkdir()
        self._home.mkdir()
        subprocess.run(["git", "init", "-q", str(self.work)], check=True)
        self._processes: list[subprocess.Popen[str]] = []
        self._context = LaunchContext(
            workdir=str(self.work),
            model_base_url=connection_url("claude-code", f"http://127.0.0.1:{model.port}"),
            credential="test-model-key",
            member_config_dir=str(self._home / "config"),
            state_dir=str(tmp_path / "state"),
            session_state_dir=str(tmp_path / "state"),
            spawn_live=self._spawn,
        )
        self.session = get_driver("claude-code").launch_live(self._context)

    def _spawn(self, argv: list[str], env: dict[str, str]) -> _PopenProcess:
        assert argv[0] == "claude"
        process = subprocess.Popen(
            ["npx", "--yes", f"@anthropic-ai/claude-code@{_pinned_cli_version()}", *argv[1:]],
            cwd=self.work,
            env={
                "PATH": os.environ["PATH"],
                "HOME": str(self._home),
                **{name: os.environ[name] for name in os.environ if "npm_config" in name.lower()},
                "DISABLE_TELEMETRY": "1",
                "DISABLE_AUTOUPDATER": "1",
                "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
                **env,
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._processes.append(process)
        return _PopenProcess(process)

    def turn(self, prompt: str, on_event: Callable[[Any, Any], None] | None = None) -> Counts:
        """Run one turn; what the platform counts it for."""
        turn = self.session.start_turn(TurnInput(prompt=prompt, model="test-model"))
        stats = AttemptStatsAccumulator(attempt_id=1, job_id="job")
        for event in turn.iter_events():
            stats.add({"event_type": event.event_type, "payload": dict(event.payload)})
            if on_event is not None:
                on_event(turn, event)
        turn.wait()
        rollup = stats.finish()
        return (
            rollup.input_tokens or 0,
            rollup.cache_read_tokens or 0,
            rollup.cache_write_tokens or 0,
            rollup.output_tokens or 0,
        )

    def resume(self) -> None:
        """Go on with the session in another process."""
        native_session = self.session.runtime.session_id
        assert native_session
        self.session.close()
        self.session = get_driver("claude-code").launch_resident_live(
            self._context, session_id=native_session
        )

    def close(self) -> None:
        self.session.close()
        for process in self._processes:
            if process.poll() is None:
                process.kill()
            process.wait()


@pytest.fixture
def chat(tmp_path):
    if shutil.which("npx") is None:
        pytest.skip("npx is required to run the pinned CLI")
    closing: list[_Model | _Chat] = []

    def start(script: Callable[[int, dict[str, Any]], dict[str, Any]]) -> tuple[_Chat, _Model]:
        model = _Model(script)
        closing.append(model)
        made = _Chat(tmp_path, model)
        closing.append(made)
        return made, model

    yield start
    for item in reversed(closing):
        item.close()


def _sum(served: list[Counts]) -> Counts:
    a, b, c, d = (sum(column) for column in zip(*served, strict=True))
    return a, b, c, d


def test_a_subagents_calls(chat):
    def script(number, body):
        if _is_child(body):
            return _text("inspected", AGENT)
        return _agent(background=False) if number == 1 else _text("done", ANSWER)

    talk, model = chat(script)
    assert talk.turn("go") == _sum(model.served) == _sum([ASK, AGENT, ANSWER])


def test_a_background_agent_the_turn_waits_for(chat):
    first_result = threading.Event()
    answers = [_agent(background=True), _text("waiting", ANSWER), _text("done", AFTER_AGENT)]

    def script(_number, body):
        if _is_child(body):
            assert first_result.wait(60)
            return _text("inspected", AGENT)
        return answers.pop(0)

    def on_event(_turn, event):
        if event.payload.get("settles_turn") is False:
            first_result.set()

    talk, model = chat(script)
    counted = talk.turn("go", on_event)
    assert first_result.is_set()
    assert counted == _sum(model.served) == _sum([ASK, ANSWER, AGENT, AFTER_AGENT])


def test_a_compaction(chat):
    def script(number, _body):
        return _text("<summary>all good</summary>", AGENT) if number == 2 else _text("ok", ANSWER)

    talk, _model = chat(script)
    assert (talk.turn("go"), talk.turn("/compact")) == (ANSWER, AGENT)


def test_a_stopped_turn_and_the_one_after_it(chat):
    """The output of the call that was broken off is only an estimate."""
    hold = threading.Event()

    def script(number, _body):
        if number == 1:
            return _tool("Bash", {"command": "true", "description": "x"}, ASK)
        return _text("a long answer", ANSWER, hold=hold if number == 2 else None)

    def stop(turn, event):
        if event.event_type == "raw" and "a long" in json.dumps(event.payload):
            threading.Thread(target=turn.interrupt).start()

    talk, _model = chat(script)
    stopped = talk.turn("go", stop)
    hold.set()
    assert stopped[:3] == _sum([ASK, ANSWER])[:3]
    assert ASK[3] <= stopped[3] <= ASK[3] + ANSWER[3]
    assert talk.turn("again") == ANSWER


@pytest.mark.parametrize(
    ("agents", "then"), [(1, "another turn"), (2, "another turn"), (1, "a stop"), (1, "a resume")]
)
def test_a_stop_while_claude_reports_on_the_last_of_its_background_agents(chat, agents, then):
    """The turn ends before the interrupted report's result, which the next turn reads.

    The report has made one call by then, and its second is broken off.
    """
    released = [threading.Event() for _ in range(agents)]
    hold, streaming, stopped = threading.Event(), threading.Event(), threading.Event()
    again = threading.Event()
    again.set()
    started: list[int] = []
    reported: list[int] = []

    def script(_number, body):
        if _is_child(body):
            agent = next(n for n in range(agents) if f"agent {n}" in json.dumps(body["messages"]))
            assert released[agent].wait(60)
            return _text("inspected", AGENT)
        if stopped.is_set():
            return _text("ok", ANSWER, hold=None if again.is_set() else again)
        if len(started) < agents:
            started.append(len(started))
            return _agent(background=True, number=started[-1])
        last = json.dumps(body["messages"][-1])
        if "toolu_report" in last:
            streaming.set()
            return _text("a broken off report", AFTER_AGENT, hold=hold)
        if "task-notification" not in last:
            return _text("waiting", ANSWER)
        reported.append(len(reported))
        if len(reported) < agents:
            return _text("the first is done", AFTER_AGENT)
        command = {"command": "true", "description": "x"}
        return _tool("Bash", command, REPORT, call_id="toolu_report")

    results: list[int] = []

    def on_event(turn, event):
        if event.payload.get("settles_turn") is False:
            released[len(results)].set()
            results.append(len(results))
        if streaming.is_set() and not stopped.is_set() and "a broken" in json.dumps(event.payload):
            stopped.set()
            threading.Thread(target=turn.interrupt).start()

    talk, _model = chat(script)
    first = talk.turn("go", on_event)
    hold.set()
    assert len(results) == agents and stopped.is_set()
    counted = [*[ASK] * agents, ANSWER, *[AGENT] * agents, *[AFTER_AGENT] * (agents - 1), REPORT]
    assert first[:3] == _sum(counted)[:3]
    if then == "a stop":
        again.clear()

        def stop(turn, event):
            if event.event_type == "raw" and '"ok"' in json.dumps(event.payload):
                threading.Thread(target=turn.interrupt).start()

        cut = talk.turn("again", stop)
        again.set()
        assert cut[:3] in (ANSWER[:3], (0, 0, 0))
    elif then == "a resume":
        talk.resume()
    assert (talk.turn("again"), talk.turn("once more")) == (ANSWER, ANSWER)


def test_a_stop_while_a_background_agent_runs_a_command(chat):
    """Claude writes how the command ended after it answered the Stop: no call counts twice."""
    seen: set[str] = set()
    stopped = threading.Event()

    def script(_number, body):
        if _is_child(body):
            command = {"command": "touch started; sleep 60", "description": "x"}
            return _tool("Bash", command, AGENT, call_id="toolu_sleep")
        if stopped.is_set():
            return _text("ok", ANSWER)
        if "toolu_" in json.dumps(body["messages"][-1]):
            return _text("waiting", ANSWER)
        return _agent(background=True)

    ended: list[str] = []

    def on_event(turn, event):
        if event.payload.get("settles_turn") is False:
            seen.add("result")
        if "toolu_sleep" in json.dumps(event.payload):
            seen.add("call")
        if event.event_type == "tool_result":
            ended.append(event.payload["tool_use_id"])
        if seen == {"result", "call"} and not stopped.is_set():
            stopped.set()
            threading.Thread(target=stop, args=(turn,)).start()

    def stop(turn):
        # A call stopped before its command runs is answered before the Stop is.
        while not (talk.work / "started").exists():
            time.sleep(0.05)
        time.sleep(0.5)
        turn.interrupt()

    talk, _model = chat(script)
    first = talk.turn("go", on_event)
    assert "toolu_sleep" in ended
    assert first[:3] == _sum([ASK, ANSWER, AGENT])[:3]
    assert (talk.turn("again"), talk.turn("once more")) == (ANSWER, ANSWER)


def test_a_session_resumed_in_another_process(chat):
    talk, _model = chat(lambda number, _body: _text("ok", (100 * number, 10, 5, 7)))
    assert talk.turn("one") == (100, 10, 5, 7)
    talk.resume()
    assert talk.turn("two") == (200, 10, 5, 7)
    assert talk.turn("three") == (300, 10, 5, 7)
