"""What the control plane and a host send each other about a chat's session, its turn and its Forks."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.control_plane_wire import ControlPlaneWire
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor
from tests.support.session_requests import (
    GROUP,
    IDENTITY,
    QUESTIONS,
    RUNNING,
    SENT_FORK,
    SOURCE_LAUNCH,
    TARGET_LAUNCH,
    SessionSupervisor,
)
from tests.support.workspace_manager import CHAT, asks

from cloud_agent.sandbox_manager.sandbox_commands import fork_session, register_group
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.manager_api.context import FORK_FAILED, WORKSPACE_UNAVAILABLE
from cloud_agent_host.session_lifecycle import SessionBusy, SessionInTransition
from cloud_agent_host.supervisor.workspace_copy import CopyRequest
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST, SharedResidencyLostRequest
from cloud_agent_shared.contract.manager_sessions import (
    ANSWER_QUESTION,
    END_FORK,
    GIVE_INPUT,
    READ_QUESTIONS,
    STOP_TURN,
    SharedForkCopy,
    SharedForkEndRequest,
    SharedForkPrompt,
    SharedForkRequest,
    SharedInputRequest,
    SharedQuestionAnswerRequest,
    SharedQuestionsRequest,
    SharedStopTurnRequest,
)
from cloud_agent_shared.environment import BoundEnvironment, environment_payload
from cloud_agent_shared.fork_prompt import ForkPrompt
from cloud_agent_shared.interrupted_runs import NumberedTurns

if TYPE_CHECKING:
    from tests.support.workspace_manager import Send

ONE = f"/shared-sandboxes/{CHAT}"
LATER = "attempt:5"
ENVIRONMENT = environment_payload(BoundEnvironment(binding_id="bind-1", setup_script="make"))
FORK = {
    **{"operation_id": "fork-1", "source_native_session_id": "native-source"},
    **{"source_native_turn_no": 2, "target_thread_id": "athr_child", "target_slot_id": 1},
}
PROMPT = {
    **{"length": 9, "sha256": "b" * 64, "nth": 1, "of": 2},
    **{"interrupted_to": 0, "interrupted_after": 1},
}
OWN_FILES = {"sandbox_id": "asbx_own", "start_seq": 1, "point": "c" * 16}
FORKED = {
    **{"operation_id": "fork-1", "sandbox_id": "asbx_shared", "sandbox_generation": 3},
    **{"container_id": "container-shared", "runtime_id": "codex", "runtime_version": "0.145.0"},
    **{"source_thread_id": CHAT, "source_native_session_id": "native-source"},
    **{"target_thread_id": "athr_child", "target_native_session_id": "native-child"},
    **{"target_resident_slot_id": 1, "source_process_generation": 3},
    **{"source_residency_generation": 8, "target_process_generation": 1},
    **{"target_residency_generation": 1, "resident_state": "live", "copy": None},
}
COPIED = {
    **{"sandbox_id": "asbx_own", "container_id": "container-own"},
    **{"container_name": "chat-own", "files": "point"},
}
STATE = {
    **{"thread_id": CHAT, "origin_thread_id": CHAT, "sandbox_id": "asbx_shared", "generation": 3},
    **{
        "container_id": "container-shared",
        "container_name": session_descriptor().container_name,
    },
    **{"docker_status": "running", "running": True, "group_busy": False, "busy": False},
    **{"terminal_count": 0, "operation_count": 0, "snapshotting": False},
    **{"activation_generation": 4, "process_generation": 2, "residency_generation": 7},
    **{"resident_state": "live", "resident_slot_id": 0, "last_settled_job_id": "ajob_source"},
    **{"native_session_id": "native-source", "idle_deadline_monotonic": 1900.0},
    **{"context_status": "live", "resident_action": "unknown"},
    **{"lifecycle_pending": False, "archive_request_id": None},
}


class SessionManager:
    """The app over a supervisor that answers until it has a failure."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.supervisor = SessionSupervisor()
        self.wire = ControlPlaneWire(manager_app(self.supervisor), monkeypatch)


@pytest.fixture
def manager(monkeypatch: pytest.MonkeyPatch) -> SessionManager:
    return SessionManager(monkeypatch)


@dataclass(frozen=True)
class Asked:
    """One request of the client, what each side sends for it, and what the supervisor is asked."""

    send: Send
    method: str
    path: str
    answer: dict[str, Any]
    #: The supervisor's steps for it.
    steps: list[tuple[Any, ...]]
    body: dict[str, Any] | None = None
    timeout_s: float = 30.0


def _fork(*, plugins: bool = False, **changed: Any) -> Send:
    asked = SharedForkRequest.model_construct(**{**SENT_FORK, **changed})
    return lambda host: fork_session(host, CHAT, asked, plugins=plugins)


def _end(operation_id: str) -> Send:
    ended = SharedForkEndRequest(operation_id=operation_id, target_thread_id="athr_child")
    return asks(END_FORK, ended)


def _stop(owner: str) -> Send:
    return asks(STOP_TURN, SharedStopTurnRequest(owner=owner))


def _say(owner: str) -> Send:
    said = SharedInputRequest(owner=owner, message_id="msg-1", text="Now „this“.")
    return asks(GIVE_INPUT, said)


def _reply(**reply: Any) -> Send:
    return asks(ANSWER_QUESTION, SharedQuestionAnswerRequest(request_id="request-one", **reply))


CLOSE = asks(RESIDENCY_LOST, SharedResidencyLostRequest(generation=7))
READ = asks(READ_QUESTIONS, SharedQuestionsRequest(owner=RUNNING))
REGISTERED = ("register_manifest", CHAT, "container-shared")
SAID = {"message_id": "msg-1", "text": "Now „this“."}
ASKED = {
    "register the group": Asked(
        lambda host: register_group(host, GROUP),
        "POST",
        f"{ONE}/register",
        {"ok": True, "sandbox_id": "asbx_shared", "member_count": 2},
        [REGISTERED],
        body=IDENTITY,
        timeout_s=60,
    ),
    "end a Fork": Asked(
        _end("fork-1"),
        "POST",
        f"{ONE}/fork/end",
        {"ended": True},
        [("end_fork", CHAT, "fork-1", "athr_child")],
        body={"operation_id": "fork-1", "target_thread_id": "athr_child"},
        timeout_s=20,
    ),
    "end a Fork that a request still works on": Asked(
        _end("fork-busy"),
        "POST",
        f"{ONE}/fork/end",
        {"ended": False},
        [("end_fork", CHAT, "fork-busy", "athr_child")],
        body={"operation_id": "fork-busy", "target_thread_id": "athr_child"},
        timeout_s=20,
    ),
    "close a member's process": Asked(
        CLOSE,
        "POST",
        f"{ONE}/residency-lost",
        STATE,
        [("residency_lost", CHAT, 7)],
        body={"generation": 7},
        timeout_s=10,
    ),
    "stop the turn": Asked(
        _stop(RUNNING),
        "POST",
        f"{ONE}/stop-turn",
        {"interrupted": True},
        [("stop_turn", CHAT, RUNNING)],
        body={"owner": RUNNING},
        timeout_s=5,
    ),
    "stop a turn that does not run": Asked(
        _stop(LATER),
        "POST",
        f"{ONE}/stop-turn",
        {"interrupted": False},
        [("stop_turn", CHAT, LATER)],
        body={"owner": LATER},
        timeout_s=5,
    ),
    "give the turn a message": Asked(
        _say(RUNNING),
        "POST",
        f"{ONE}/input",
        {"accepted": True, "reason": None},
        [("inject_input", CHAT, RUNNING, SAID)],
        body={"owner": RUNNING, **SAID},
    ),
    "give one that ended a message": Asked(
        _say(LATER),
        "POST",
        f"{ONE}/input",
        {"accepted": False, "reason": "turn_ended"},
        [("inject_input", CHAT, LATER, SAID)],
        body={"owner": LATER, **SAID},
    ),
    "read the questions": Asked(
        READ,
        "GET",
        f"{ONE}/questions?owner=attempt%3A4",
        {"questions": QUESTIONS},
        [("pending_questions", CHAT, RUNNING)],
    ),
    "answer a question": Asked(
        _reply(owner=RUNNING, answers={"approach": ["First", "Grün"]}),
        "POST",
        f"{ONE}/questions",
        {"accepted": True, "reason": None},
        [
            (
                *("answer_question", CHAT, RUNNING),
                {
                    **{"request_id": "request-one", "answers": {"approach": ["First", "Grün"]}},
                    "reject": False,
                },
            )
        ],
        body={
            **{"owner": RUNNING, "request_id": "request-one"},
            **{"answers": {"approach": ["First", "Grün"]}, "reject": False},
        },
    ),
    "decline a question too late": Asked(
        _reply(owner=LATER, answers={}, reject=True),
        "POST",
        f"{ONE}/questions",
        {"accepted": False, "reason": "turn_ended"},
        [
            (
                *("answer_question", CHAT, LATER),
                {"request_id": "request-one", "answers": {}, "reject": True},
            )
        ],
        body={"owner": LATER, "request_id": "request-one", "answers": {}, "reject": True},
    ),
}


def _json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


@pytest.mark.asyncio
@pytest.mark.parametrize("asked", ASKED.values(), ids=ASKED.keys())
async def test_a_request_and_its_answer(manager, asked):
    returned = await asked.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    if asked.steps == [REGISTERED]:
        # Its caller needs no more than that it was done.
        assert returned is None
    else:
        assert returned.model_dump(exclude_unset=True) == asked.answer
    typed = {} if asked.body is None else {"content-type": "application/json"}
    assert (exchange.method, exchange.path) == (asked.method, asked.path)
    assert exchange.body.decode() == ("" if asked.body is None else _json(asked.body))
    assert exchange.sent_with == typed
    assert exchange.timeout_s == asked.timeout_s
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert exchange.answer.decode() == _json(asked.answer)
    assert manager.supervisor.calls == asked.steps


@dataclass(frozen=True)
class Forked:
    """One Fork, and what each side sends for it."""

    send: Send
    #: What the request has in place of, or besides, that of the plainest Fork.
    body: dict[str, Any] = field(default_factory=dict)
    copied: dict[str, Any] | None = None
    timeout_s: float = 180.0
    #: What the supervisor is asked besides.
    copy: CopyRequest | None = None
    numbered: NumberedTurns | None = None
    prompt: ForkPrompt | None = None


PLUGINS = [{"plugin": "tidy@tools", "marketplace": "example/tools"}]
WITH_PLUGINS = {
    "source_launch": {**SOURCE_LAUNCH, "plugins": PLUGINS, "environment": ENVIRONMENT},
    "target_launch": {**TARGET_LAUNCH, "plugins": PLUGINS, "environment": ENVIRONMENT},
}
COUNTED = {"latest_native_turn_no": 6, "interrupted_to": 1, "interrupted_after": 2}
FORKS = {
    "in the same sandbox": Forked(_fork()),
    "of a chat whose turns are counted": Forked(
        _fork(**COUNTED), body=COUNTED, numbered=NumberedTurns(6, 1, 2)
    ),
    "found by its prompt": Forked(
        _fork(prompt=SharedForkPrompt(**PROMPT)),
        body={"prompt": PROMPT},
        prompt=ForkPrompt(**PROMPT),
    ),
    "with files of its own": Forked(
        _fork(copy_to=SharedForkCopy(**OWN_FILES)),
        body={"copy_to": OWN_FILES},
        copied=COPIED,
        timeout_s=600,
        copy=CopyRequest(**OWN_FILES),
    ),
    "with plugins and an environment": Forked(
        _fork(plugins=True, **WITH_PLUGINS), body=WITH_PLUGINS, timeout_s=960
    ),
    "with all of these": Forked(
        _fork(plugins=True, copy_to=SharedForkCopy(**OWN_FILES), **WITH_PLUGINS),
        body={**WITH_PLUGINS, "copy_to": OWN_FILES},
        copied=COPIED,
        timeout_s=1380,
        copy=CopyRequest(**OWN_FILES),
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("forked", FORKS.values(), ids=FORKS.keys())
async def test_a_fork_and_its_receipt(manager, forked):
    returned = await forked.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    receipt = {**FORKED, "copy": forked.copied}
    assert (exchange.method, exchange.path) == ("POST", f"{ONE}/fork")
    assert exchange.body.decode() == _json({**SENT_FORK, **forked.body})
    assert exchange.sent_with == {"content-type": "application/json"}
    assert exchange.timeout_s == forked.timeout_s
    assert (exchange.status, exchange.answered_as) == (200, {"content-type": "application/json"})
    assert exchange.answer.decode() == _json(receipt)
    assert returned == receipt

    registered, (step, chat, copy, asked) = manager.supervisor.calls
    assert registered == REGISTERED
    assert (step, chat, copy) == ("fork_native", CHAT, forked.copy)
    source, target = asked.pop("source_launch"), asked.pop("target_launch")
    assert asked == {
        **FORK,
        **{"start_seq": 27, "numbered": forked.numbered, "prompt": forked.prompt},
    }
    assert [launch.thread_id for launch in (source, target)] == [CHAT, "athr_child"]
    assert [launch.native_session_id for launch in (source, target)] == ["native-source", None]
    assert {launch.credential for launch in (source, target)} == {"the-key"}
    assert {len(launch.plugins) for launch in (source, target)} == {
        len(forked.body.get("source_launch", {}).get("plugins", []))
    }


@dataclass(frozen=True)
class Declined:
    """One request that the host refuses, and what the client's caller learns of it."""

    send: Send
    failure: Exception
    status: int
    sentence: str
    #: The headers of the answer besides its type.
    named: dict[str, str] = field(default_factory=lambda: {"x-refusal": "unavailable"})


def _named(code: str) -> dict[str, str]:
    """The headers of a refusal whose sentence an owner may read."""
    return {"x-refusal": code, "x-sandbox-owner-readable": "1"}


STOPPING = SessionInTransition("it is stopping")
DECLINED = {
    "a group that stops": Declined(
        lambda host: register_group(host, GROUP),
        *(STOPPING, 409, "it is stopping"),
        named=_named("transition"),
    ),
    "a group that another chat's container is": Declined(
        lambda host: register_group(host, GROUP),
        *(ValueError("another container"), 422, WORKSPACE_UNAVAILABLE),
        named={"x-refusal": "invalid"},
    ),
    "a Fork while the source works": Declined(
        _fork(),
        *(SessionBusy("it is busy"), 409, "it is busy"),
        named=_named("busy"),
    ),
    "a Fork of a session that is gone": Declined(
        _fork(), RetainedChatLost("it is lost"), 410, "it is lost", named=_named("gone")
    ),
    "a Fork that the agent fails": Declined(
        _fork(), DriverError("the-key is wrong"), 503, FORK_FAILED
    ),
    "a Fork that is not ended": Declined(
        _end("fork-1"), SandboxError("docker no"), 503, "docker no"
    ),
    "a process that is not closed": Declined(
        CLOSE,
        *(SandboxError("docker no"), 503, "docker no"),
    ),
    "a stop that the agent does not take": Declined(
        _stop(RUNNING),
        *(DriverError("no pipe"), 503, "no pipe"),
    ),
    "a message to a group that stops": Declined(
        _say(RUNNING), STOPPING, 409, "it is stopping", named=_named("transition")
    ),
    "questions that the agent does not tell": Declined(
        READ,
        *(DriverError("no pipe"), 503, "no pipe"),
    ),
    "an answer that the agent does not take": Declined(
        _reply(owner=RUNNING, answers={}), DriverError("no pipe"), 503, "no pipe"
    ),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("declined", DECLINED.values(), ids=DECLINED.keys())
async def test_a_request_that_is_refused(manager, declined):
    manager.supervisor.failure = declined.failure

    with pytest.raises(SandboxManagerError) as refused:
        await declined.send(manager.wire.client)

    (exchange,) = manager.wire.exchanges
    assert (refused.value.status_code, refused.value.message) == (
        declined.status,
        declined.sentence,
    )
    assert exchange.status == declined.status
    assert json.loads(exchange.answer) == {"detail": declined.sentence}
    assert exchange.answered_as == {"content-type": "application/json", **declined.named}


@pytest.mark.asyncio
async def test_a_group_without_a_member_is_not_registered(manager):
    for row in ({**GROUP, "group_members": []}, {**GROUP, "origin_thread_id": None}):
        with pytest.raises(SandboxManagerError) as refused:
            await register_group(manager.wire.client, row)
        assert (refused.value.status_code, refused.value.message) == (
            502,
            "The shared sandbox manifest is incomplete.",
        )
    assert manager.wire.exchanges == []


@pytest.mark.asyncio
async def test_a_group_is_registered_under_the_chat_that_it_was_made_for(manager):
    await manager.wire.raw("POST", "/shared-sandboxes/athr_child/register", IDENTITY)

    exchange = manager.wire.last()
    assert exchange.status == 422
    assert json.loads(exchange.answer) == {"detail": "shared registration must name the origin"}
    assert exchange.answered_as == {"content-type": "application/json"}
    assert manager.supervisor.calls == []
