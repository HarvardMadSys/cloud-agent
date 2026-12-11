"""Native question forwarding stays attached to its resident turn."""

import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
from types import SimpleNamespace

import pytest
from tests.support.member_loopback import HELPER_IN_PLACE
from tests.support.owners import launch_connection

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.drivers import (
    DriverError,
    HarnessTurn,
    InputOutcome,
    JsonResidentTurn,
    NativeProcessInput,
    StaleActivationWrite,
)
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
    changes = iter([True, False])

    def answer(request_id, answers, *, reject=False):
        replies.append((request_id, answers, reject))
        return InputOutcome(True)

    turn = ResidentTurn(
        SimpleNamespace(
            pending_questions=lambda: questions,
            take_question_change=lambda: next(changes),
            answer_question=answer,
        )
    )
    assert turn.pending_questions() is questions
    assert turn.take_question_change() is True
    assert turn.take_question_change() is False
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
            "import os,sys; data=memoryview(b'o'*1048576); "
            "exec('while data:\\n data=data[os.write(1,data):]'); "
            "line=sys.stdin.readline(); "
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


def test_missing_native_question_record_does_not_consume_the_pending_question():
    turn = HarnessTurn(SimpleNamespace(runtime=object()), SimpleNamespace(poll=lambda: None))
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
        lambda answers, reject: None,
    )
    request_id = turn.pending_questions()[0]["request_id"]
    turn._question_records.clear()

    assert turn.claim_question_answer(request_id, {"q": ["accepted"]}) == InputOutcome(
        False, INPUT_REFUSED
    )
    assert [question["request_id"] for question in turn.pending_questions()] == [request_id]


def test_answer_delivery_survives_turn_settlement_without_restoring_the_question():
    turn = HarnessTurn(SimpleNamespace(runtime=object()), SimpleNamespace(poll=lambda: None))

    def settle_after_write(_answers, _reject):
        turn._result = object()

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
        settle_after_write,
    )
    request_id = turn.pending_questions()[0]["request_id"]
    claim = turn.claim_question_answer(request_id, {"q": ["accepted"]})
    assert not isinstance(claim, InputOutcome)

    assert turn.deliver_question_answer(claim) == InputOutcome(True)
    assert turn.pending_questions() == []


def test_process_gone_result_is_not_replaced_by_turn_settlement():
    turn = HarnessTurn(SimpleNamespace(runtime=object()), SimpleNamespace(poll=lambda: None))

    def fail_during_write(_answers, _reject):
        turn._result = object()
        raise OSError("pipe closed before delivery")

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
        fail_during_write,
    )
    request_id = turn.pending_questions()[0]["request_id"]
    claim = turn.claim_question_answer(request_id, {"q": ["accepted"]})
    assert not isinstance(claim, InputOutcome)

    assert turn.deliver_question_answer(claim) == InputOutcome(False, INPUT_PROCESS_GONE)
    assert turn.pending_questions() == []


def test_stale_answer_cannot_enter_a_successor_activation_on_the_same_pipe():
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import sys; [print(line.rstrip(), flush=True) for line in sys.stdin]",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    assert child.stdin is not None and child.stdout is not None
    writer = NativeProcessInput(
        lambda line: (child.stdin.write(line + "\n"), child.stdin.flush()),
        child.kill,
    )
    session = SimpleNamespace(runtime=object(), end_activation=writer.end_activation)

    def new_turn():
        turn = HarnessTurn(session, SimpleNamespace(poll=child.poll))
        writer.write(
            json.dumps({"kind": "prompt", "activation": id(turn)}), activation=turn, activate=True
        )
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
            lambda answers, reject: writer.write(
                json.dumps({"kind": "answer", "answers": answers}), activation=turn
            ),
        )
        return turn

    first = None
    second = None
    try:
        first = new_turn()
        request_id = first.pending_questions()[0]["request_id"]
        claim = first.claim_question_answer(request_id, {"q": ["old"]})
        assert not isinstance(claim, InputOutcome)
        first._clear_questions()

        second = new_turn()
        assert second.deliver_question_answer(claim) == InputOutcome(False, INPUT_TURN_ENDED)
        child.stdin.close()
        observed = [json.loads(line) for line in child.stdout]
        assert [row["kind"] for row in observed] == ["prompt", "prompt"]
        assert observed[0]["activation"] != observed[1]["activation"]
        assert child.wait(timeout=2) == 0
    finally:
        with contextlib.suppress(Exception):
            child.stdin.close()
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)


def test_terminal_interrupt_admission_cannot_cross_successor_activation():
    writes: list[str] = []
    writer = NativeProcessInput(writes.append, lambda: None)
    first, successor = object(), object()
    writer.write("prompt A", activation=first, activate=True)
    writer.end_activation(first)
    writer.write("prompt B", activation=successor, activate=True)

    with pytest.raises(StaleActivationWrite):
        writer.write(
            "interrupt A",
            activation=first,
            end_activation=True,
            allow_ended_activation=True,
        )

    assert writes == ["prompt A", "prompt B"]


def test_stale_writer_timeout_does_not_retire_the_successor_process():
    entered = threading.Event()
    release = threading.Event()
    writes: list[str] = []

    def write_line(line: str) -> None:
        if line == "prompt B":
            entered.set()
            assert release.wait(timeout=2)
        writes.append(line)

    writer = NativeProcessInput(write_line, lambda: None, lock_timeout_s=0.05)
    first, successor = object(), object()
    writer.write("prompt A", activation=first, activate=True)
    writer.end_activation(first)

    successor_errors: list[BaseException] = []
    successor_thread = threading.Thread(
        target=lambda: _write_capturing_error(
            successor_errors,
            lambda: writer.write("prompt B", activation=successor, activate=True),
        )
    )
    successor_thread.start()
    assert entered.wait(timeout=1)

    stale_errors: list[BaseException] = []
    stale_thread = threading.Thread(
        target=lambda: _write_capturing_error(
            stale_errors, lambda: writer.write("answer A", activation=first)
        )
    )
    stale_thread.start()
    stale_thread.join(timeout=1)
    assert not stale_thread.is_alive()
    assert len(stale_errors) == 1 and isinstance(stale_errors[0], StaleActivationWrite)
    assert not writer.retired

    release.set()
    successor_thread.join(timeout=1)
    assert not successor_thread.is_alive()
    assert successor_errors == []
    writer.write("control B", activation=successor)
    assert writes == ["prompt A", "prompt B", "control B"]
    assert not writer.retired


def _write_capturing_error(errors: list[BaseException], write) -> None:
    try:
        write()
    except BaseException as exc:
        errors.append(exc)


def test_activation_handoff_timeout_retires_a_process_with_an_admitted_writer():
    entered = threading.Event()
    release = threading.Event()
    retired = threading.Event()
    writes: list[str] = []

    def write_line(line: str) -> None:
        if line == "answer A":
            entered.set()
            assert release.wait(timeout=2)
        writes.append(line)

    writer = NativeProcessInput(write_line, retired.set, lock_timeout_s=0.05)
    first, successor = object(), object()
    writer.write("prompt A", activation=first, activate=True)
    answer_errors: list[BaseException] = []
    answer_thread = threading.Thread(
        target=lambda: _write_capturing_error(
            answer_errors, lambda: writer.write("answer A", activation=first)
        )
    )
    answer_thread.start()
    assert entered.wait(timeout=1)

    with pytest.raises(DriverError, match="process was retired"):
        writer.write("prompt B", activation=successor, activate=True)
    assert retired.is_set()
    assert writer.retired

    release.set()
    answer_thread.join(timeout=1)
    assert not answer_thread.is_alive()
    assert answer_errors == []
    assert writes == ["prompt A", "answer A"]
    with pytest.raises(DriverError, match="retired"):
        writer.write("later B", activation=successor, activate=True)


@pytest.mark.parametrize(
    ("waiting_line", "end_activation"),
    [
        ("answer B", False),
        ("injected input", False),
        ("interrupt", True),
    ],
    ids=["second-answer", "inject", "cancel"],
)
def test_nonstale_writer_timeout_retires_the_stalled_process(
    waiting_line: str, end_activation: bool
):
    entered = threading.Event()
    release = threading.Event()
    retired = threading.Event()
    writes: list[str] = []

    def write_line(line: str) -> None:
        if line == "answer A":
            entered.set()
            assert release.wait(timeout=2)
        writes.append(line)

    writer = NativeProcessInput(write_line, retired.set, lock_timeout_s=0.05)
    activation = object()
    writer.write("prompt A", activation=activation, activate=True)
    active_errors: list[BaseException] = []
    active = threading.Thread(
        target=lambda: _write_capturing_error(
            active_errors, lambda: writer.write("answer A", activation=activation)
        )
    )
    active.start()
    assert entered.wait(timeout=1)

    with pytest.raises(DriverError, match="process was retired"):
        writer.write(
            waiting_line,
            activation=activation,
            end_activation=end_activation,
        )
    assert retired.is_set()
    assert writer.retired

    release.set()
    active.join(timeout=1)
    assert not active.is_alive()
    assert active_errors == []
    assert writes == ["prompt A", "answer A"]


def test_blocked_answer_retires_process_before_replacement_activation_can_reuse_it():
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import os,sys; data=memoryview(b'o'*1048576); "
            "exec('while data:\\n data=data[os.write(1,data):]'); "
            "line=sys.stdin.readline(); "
            "print('ANSWER:'+str(len(line)), flush=True)",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        bufsize=1,
    )
    assert child.stdin is not None
    entered = threading.Event()

    def write_line(line):
        if json.loads(line).get("kind") == "answer":
            entered.set()
        child.stdin.write(line + "\n")
        child.stdin.flush()

    writer = NativeProcessInput(write_line, child.kill, lock_timeout_s=0.25)
    session = SimpleNamespace(runtime=object(), end_activation=writer.end_activation)

    def interrupt(turn):
        writer.write('{"kind":"interrupt"}', activation=turn, end_activation=True)

    session.interrupt_turn = interrupt
    first = JsonResidentTurn(session, SimpleNamespace(poll=child.poll))
    writer.write('{"kind":"prompt","id":"A"}', activation=first, activate=True)
    first.remember_question(
        "native-question",
        [
            {
                "id": "q",
                "question": "Pick one",
                "header": "Answer",
                "multiple": True,
                "options": [],
                "allow_custom": True,
            }
        ],
        lambda answers, reject: writer.write(
            json.dumps({"kind": "answer", "answers": answers}), activation=first
        ),
    )
    request_id = first.pending_questions()[0]["request_id"]
    values = [f"{index}:" + "x" * 9_990 for index in range(20)]
    outcomes = []
    answer_thread = threading.Thread(
        target=lambda: outcomes.append(first.answer_question(request_id, {"q": values})),
        daemon=True,
    )
    recovery = None
    try:
        answer_thread.start()
        assert entered.wait(timeout=1)
        with pytest.raises(DriverError, match="input stayed blocked"):
            first.cancel()
        with pytest.raises(DriverError, match="input is retired"):
            writer.write('{"kind":"prompt","id":"B"}', activation=object(), activate=True)
        answer_thread.join(timeout=3)
        assert not answer_thread.is_alive()
        # The answer's write fails once the killed child has closed its
        # stdin, which can be a moment before the child can be reaped.
        assert child.wait(timeout=3) == -signal.SIGKILL
        assert writer.retired
        assert outcomes == [InputOutcome(False, INPUT_PROCESS_GONE)]

        # The successor is admitted only on a new process; the ambiguous old
        # answer stream has no path into that process's stdin.
        recovery = subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                "import sys; [print(v.rstrip(), flush=True) for v in sys.stdin]",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            bufsize=1,
        )
        assert recovery.stdin is not None and recovery.stdout is not None
        recovery_writer = NativeProcessInput(
            lambda line: (recovery.stdin.write(line + "\n"), recovery.stdin.flush()),
            recovery.kill,
        )
        successor = object()
        recovery_writer.write('{"kind":"prompt","id":"B"}', activation=successor, activate=True)
        recovery.stdin.close()
        assert [json.loads(line) for line in recovery.stdout] == [{"kind": "prompt", "id": "B"}]
        assert recovery.wait(timeout=2) == 0
    finally:
        if child.poll() is None:
            child.kill()
        with contextlib.suppress(Exception):
            child.wait(timeout=2)
        if answer_thread.is_alive():
            answer_thread.join(timeout=2)
        if recovery is not None and recovery.poll() is None:
            recovery.kill()
            recovery.wait(timeout=2)


@pytest.mark.parametrize(
    "frames",
    [
        (("answer", "question-a"), ("answer", "question-b")),
        (("answer", "question-a"), ("injected_input", "user-input")),
    ],
    ids=["two-question-answers", "answer-and-injected-input"],
)
def test_pipe_writer_serializes_large_protocol_frames_under_backpressure(frames):
    child = subprocess.Popen(
        [
            sys.executable,
            "-u",
            "-c",
            "import json,os,sys; data=memoryview(b'x'*1048576+b'\\n'); "
            "exec('while data:\\n data=data[os.write(1,data):]'); "
            "[print(json.dumps({'kind': (v:=json.loads(line))['kind'], 'id': v['id'], "
            "'size': len(v['payload'])}), flush=True) for line in sys.stdin]",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    assert child.stdin is not None and child.stdout is not None
    write_started = threading.Event()

    def write_line(line):
        write_started.set()
        _write_all(child.stdin.fileno(), (line + "\n").encode())

    writer = NativeProcessInput(
        write_line,
        child.kill,
        # The first complete frame is intentionally stalled behind stdout
        # backpressure until the reader thread starts. Keep a generous bounded
        # handoff deadline so a loaded test worker cannot retire that healthy
        # process before the deterministic reader release below.
        lock_timeout_s=10,
    )
    barrier = threading.Barrier(3)
    errors = []

    def send(kind, request_id):
        try:
            barrier.wait(timeout=2)
            writer.write(
                json.dumps({"kind": kind, "id": request_id, "payload": request_id + "z" * 100_000})
            )
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=send, args=frame) for frame in frames]
    output = []
    reader = threading.Thread(target=lambda: output.extend(child.stdout.readlines()), daemon=True)
    try:
        for thread in threads:
            thread.start()
        barrier.wait(timeout=2)
        assert write_started.wait(timeout=1)
        unblocked = writer._write_lock.acquire(timeout=0.2)
        if unblocked:
            writer._write_lock.release()
        assert not unblocked
        reader.start()
        for thread in threads:
            thread.join(timeout=15)
        assert all(not thread.is_alive() for thread in threads)
        child.stdin.close()
        reader.join(timeout=15)
        assert not reader.is_alive()
        assert errors == []
        decoded = [json.loads(line) for line in output if line.startswith(b"{")]
        assert {(row["kind"], row["id"], row["size"]) for row in decoded} == {
            (kind, request_id, 100_000 + len(request_id)) for kind, request_id in frames
        }
        assert child.wait(timeout=2) == 0
    finally:
        for thread in threads:
            if thread.is_alive():
                thread.join(timeout=1)
        if child.poll() is None:
            child.kill()
            child.wait(timeout=2)


def _write_all(fd: int, data: bytes) -> None:
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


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
