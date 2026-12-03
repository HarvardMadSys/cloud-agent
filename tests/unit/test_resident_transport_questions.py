"""Native question forwarding stays attached to its resident turn."""

import contextlib
import json
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from tests.support.member_loopback import HELPER_IN_PLACE
from tests.support.owners import launch_connection

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.drivers import HarnessTurn, InputOutcome
from cloud_agent_host.resident_transport import (
    ResidentLaunch,
    ResidentTransportFactory,
    ResidentTurn,
)
from cloud_agent_host.supervisor.member_sessions import MemberSessions
from cloud_agent_shared.shared_protocol import INPUT_PROCESS_GONE, INPUT_REFUSED, INPUT_TURN_ENDED


def test_resident_turn_forwards_native_question_reads_and_replies():
    questions = [{"request_id": "request-one", "questions": []}]
    replies = []

    def answer(request_id, answers, *, reject=False):
        replies.append((request_id, answers, reject))
        return InputOutcome(True)

    turn = ResidentTurn(
        SimpleNamespace(
            pending_questions=lambda: questions,
            answer_question=answer,
        )
    )
    assert turn.pending_questions() is questions
    answers = {"question": ["Selected option"]}
    assert turn.answer_question("request-one", answers) == InputOutcome(True)
    assert turn.answer_question("request-two", {}, reject=True) == InputOutcome(True)
    assert replies == [("request-one", answers, False), ("request-two", {}, True)]
    assert replies[0][1] is answers


def test_answer_pipe_backpressure_does_not_hold_supervisor_or_question_locks():
    """A paused stdout reader cannot deadlock a large answer or lifecycle access."""

    class PipeProcess:
        def __init__(self, child):
            self.child = child
            self.stdin = child.stdin
            self.write_lock = threading.Lock()
            self.write_started = threading.Event()

        def poll(self):
            return self.child.poll()

        def write_line(self, line):
            with self.write_lock:
                self.write_started.set()
                self.stdin.write(line + "\n")
                self.stdin.flush()

    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os,sys; os.write(1,b'o'*1048576); line=sys.stdin.readline(); "
            "print('ANSWER_RECEIVED:'+str(len(line)), flush=True)",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1,
    )
    assert child.stdin is not None and child.stdout is not None
    process = PipeProcess(child)
    harness_turn = HarnessTurn(SimpleNamespace(runtime=object()), process)
    harness_turn.remember_question(
        "native-question",
        [
            {
                "id": "q",
                "question": "Pick values",
                "header": "Answer",
                "multiple": True,
                "options": [],
                "allow_custom": True,
            }
        ],
        lambda answers, reject: process.write_line(
            json.dumps({"answers": answers, "reject": reject})
        ),
    )
    question = harness_turn.pending_questions()[0]
    request_id = question["request_id"]
    turn = ResidentTurn(harness_turn)
    member = SimpleNamespace(
        current_turn=turn,
        lease_token="lease",
        lease_owner="attempt:job-1",
        transport=SimpleNamespace(alive=True),
    )
    group = SimpleNamespace(members={"thread-1": member}, life=SimpleNamespace(stop=None))
    lock = threading.RLock()
    state = SimpleNamespace(lock=lock, members={"thread-1": group})
    sessions = object.__new__(MemberSessions)
    sessions._state = state
    values = [f"{index}:" + "x" * 9_990 for index in range(20)]
    answers = {"q": values}
    outcomes = []
    answer_thread = threading.Thread(
        target=lambda: outcomes.append(
            sessions.answer_question(
                "thread-1",
                owner="attempt:job-1",
                request_id=request_id,
                answers=answers,
            )
        ),
        daemon=True,
    )
    reader_output = []
    reader_thread = None
    try:
        answer_thread.start()
        assert process.write_started.wait(1)
        answer_thread.join(0.1)
        assert answer_thread.is_alive()

        # The runner is paused, but lifecycle operations and duplicate claims
        # must remain responsive while the kernel pipe applies backpressure.
        assert lock.acquire(timeout=0.5)
        lock.release()
        duplicate = sessions.answer_question(
            "thread-1",
            owner="attempt:job-1",
            request_id=request_id,
            answers=answers,
        )
        assert duplicate == InputOutcome(False, INPUT_REFUSED)
        assert harness_turn.pending_questions() == []

        reader_thread = threading.Thread(
            target=lambda: reader_output.append(child.stdout.read()), daemon=True
        )
        reader_thread.start()
        answer_thread.join(timeout=5)
        reader_thread.join(timeout=5)
        assert not answer_thread.is_alive()
        assert not reader_thread.is_alive()
        assert outcomes == [InputOutcome(True)]
        assert "ANSWER_RECEIVED:" in reader_output[0]
        assert child.wait(timeout=2) == 0
    finally:
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)
        if answer_thread.is_alive():
            answer_thread.join(timeout=1)


def test_cancelled_question_claim_is_not_written_after_the_turn_closes():
    writes = []
    process = SimpleNamespace(
        poll=lambda: 0,
        write_line=lambda line: writes.append(line),
    )
    turn = HarnessTurn(SimpleNamespace(runtime=object()), process)
    turn.remember_question(
        "native-question",
        [
            {
                "id": "q",
                "question": "Pick one",
                "header": "Answer",
                "multiple": False,
                "options": [],
                "allow_custom": True,
            }
        ],
        lambda answers, reject: writes.append((answers, reject)),
    )
    request_id = turn.pending_questions()[0]["request_id"]
    claim = turn.claim_question_answer(request_id, {"q": ["accepted"]})
    assert not isinstance(claim, InputOutcome)

    turn._clear_questions()
    assert turn.deliver_question_answer(claim) == InputOutcome(False, INPUT_TURN_ENDED)
    assert writes == []


def test_cancelled_native_question_claim_is_not_written_after_question_withdrawal():
    writes = []
    process = SimpleNamespace(poll=lambda: 0, write_line=lambda line: writes.append(line))
    turn = HarnessTurn(SimpleNamespace(runtime=object()), process)
    turn.remember_question(
        "native-question",
        [
            {
                "id": "q",
                "question": "Pick one",
                "header": "Answer",
                "multiple": False,
                "options": [],
                "allow_custom": True,
            }
        ],
        lambda answers, reject: writes.append((answers, reject)),
    )
    request_id = turn.pending_questions()[0]["request_id"]
    claim = turn.claim_question_answer(request_id, {"q": ["accepted"]})
    assert not isinstance(claim, InputOutcome)

    turn.forget_question("native-question")
    assert turn.deliver_question_answer(claim) == InputOutcome(False, INPUT_REFUSED)
    assert writes == []


def test_failed_transport_write_consumes_an_ambiguous_answer_without_reoffering_it():
    child = subprocess.Popen(
        [sys.executable, "-c", "pass"],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        text=True,
    )
    child.wait(timeout=2)
    assert child.stdin is not None

    def failed_write(line):
        child.stdin.write(line + "\n")
        child.stdin.flush()

    turn = HarnessTurn(SimpleNamespace(runtime=object()), SimpleNamespace(poll=child.poll))
    turn.remember_question(
        "native-question",
        [
            {
                "id": "q",
                "question": "Pick one",
                "header": "Answer",
                "multiple": False,
                "options": [],
                "allow_custom": True,
            }
        ],
        lambda answers, reject: failed_write(json.dumps({"answers": answers})),
    )
    request_id = turn.pending_questions()[0]["request_id"]

    assert turn.answer_question(request_id, {"q": ["accepted"]}) == InputOutcome(
        False, INPUT_PROCESS_GONE
    )
    assert turn.pending_questions() == []
    with contextlib.suppress(BrokenPipeError):
        child.stdin.close()


@pytest.mark.parametrize(
    "runtime_id,has_mcp,requires_helpers",
    [
        ("opencode", False, True),
        ("kilo", False, True),
        ("claude-code", False, False),
        ("codex", False, False),
        # pi always runs through its wrapper and the reviewed bridge.
        ("pi", False, True),
        ("claude-code", True, True),
        ("codex", True, True),
        ("pi", True, True),
    ],
)
def test_retained_http_launch_refreshes_the_trusted_bridge_without_mcp(
    runtime_id, has_mcp, requires_helpers
):
    events = []
    process = object()

    def spawn(spec, argv, **kwargs):
        events.append(("spawn", spec, argv))
        return process

    manager = SimpleNamespace(
        backend=SimpleNamespace(gid=10001, base_env=lambda: {}),
        reap_member_processes=lambda spec, **kwargs: events.append(("reap", spec)),
        # The sandbox's shared browser service, started before every CLI.
        exec_capture=lambda spec, argv, **kwargs: subprocess.CompletedProcess(argv, 0, b"", b""),
        ensure_mcp_helpers=lambda spec, runtime: events.append(("helpers", spec, runtime)),
        ensure_kilo_mcp_runtime=lambda spec, version: events.append(("kilo", spec, version)),
        ensure_codex_mcp_policy=lambda spec, base_url: events.append(("policy", spec, base_url)),
        spawn=spawn,
        await_member_launch=lambda spec, **kwargs: None,
        exact=HELPER_IN_PLACE,
    )
    spec = ChatSandboxSpec(
        thread_id="athr_retained",
        sandbox_id="asbx_retained",
        generation=1,
        runtime_id=runtime_id,
    )
    launch = ResidentLaunch(
        thread_id="athr_retained",
        runtime_id=runtime_id,
        runtime_version=None,
        native_session_id="native-retained",
        model="model",
        reasoning_effort=None,
        credential="grant",
        mcp_server_ids=("tool",) if has_mcp else (),
        mcp_base_url="http://mcp" if has_mcp else "",
        **launch_connection(runtime_id),
    )
    context = ResidentTransportFactory(manager)._launch_context(
        spec, launch, credential="grant", state_dir="/agent-state/persisted-member"
    )
    assert context.spawn_live(["agent", "resume", "native-retained"], {}) is process
    assert context.spawn_live(["agent", "probe"], {}) is process

    helper_calls = [event for event in events if event[0] == "helpers"]
    assert helper_calls == ([("helpers", spec, runtime_id)] if requires_helpers else [])
    assert [event[0] for event in events].count("reap") == 1
    if requires_helpers:
        assert events.index(helper_calls[0]) < next(
            index for index, event in enumerate(events) if event[0] == "spawn"
        )
    assert context.session_state_dir == "/agent-state/persisted-member"
    assert launch.native_session_id == "native-retained"
