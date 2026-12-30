"""What each caller about a chat's session and its turn does when one field of the answer is wrong.

As :mod:`tests.unit.test_wrong_answers`. A wrong field that the caller uses never says that a turn
was interrupted, took a message or has no question, that a Fork is over, or that a process ended.
"""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from fastapi import HTTPException
from tests.support.host_calls import member_state
from tests.support.wrong_answers import (
    Answers,
    Caller,
    Host,
    assert_only_a_used_field_matters,
    assert_whole,
    each,
    every_wrong_field,
)

from cloud_agent.api import turns
from cloud_agent.application import residency
from cloud_agent.application.messages import send_now
from cloud_agent.application.turns import session_fork, turn_stop
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.execution import RUNNING
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_commands import fork_session, register_group
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.messages import AgentQuestionAnswer
from cloud_agent.workers import attempts
from cloud_agent_shared.contract.manager_members import RESIDENCY_LOST
from cloud_agent_shared.contract.manager_sessions import (
    ANSWER_QUESTION,
    END_FORK,
    FORK_SESSION,
    GIVE_INPUT,
    READ_QUESTIONS,
    REGISTER_GROUP,
    STOP_TURN,
    SharedForkRequest,
)
from cloud_agent_shared.shared_protocol import INPUT_TURN_ENDED

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.asyncio

_CHAT = "athr_1"

GOOD: Answers = {
    REGISTER_GROUP: {"ok": True, "sandbox_id": "s", "member_count": 1},
    STOP_TURN: {"interrupted": True},
    GIVE_INPUT: {"accepted": False, "reason": INPUT_TURN_ENDED},
    ANSWER_QUESTION: {"accepted": False, "reason": "ended"},
    READ_QUESTIONS: {
        "questions": [
            {
                "request_id": "q",
                "questions": [{"id": "1", "question": "Which?", "options": [{"label": "A"}]}],
            }
        ]
    },
    RESIDENCY_LOST: member_state(residency_generation=0),
    FORK_SESSION: {
        "operation_id": "fork",
        "sandbox_id": "s",
        "sandbox_generation": 1,
        "container_id": "c",
        "runtime_id": "claude-code",
        "runtime_version": None,
        "source_thread_id": _CHAT,
        "source_native_session_id": "native-1",
        "target_thread_id": "athr_2",
        "target_native_session_id": "native-2",
        "target_resident_slot_id": 1,
        "source_process_generation": 1,
        "source_residency_generation": 1,
        "target_process_generation": 1,
        "target_residency_generation": 1,
        "resident_state": "resident",
        "copy": {
            "sandbox_id": "s2",
            "container_id": "c2",
            "container_name": "chat-2",
            "files": "now",
        },
    },
    END_FORK: {"ended": True},
}


# -- the callers ----------------------------------------------------------------------------------


def _of_attempt(host: Host) -> Callable[..., Any]:
    return AsyncMock(return_value=host.client())


async def _register(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    group = {
        **{"sandbox_id": "s", "generation": 1, "origin_thread_id": _CHAT, "runtime_id": "codex"},
        **{"resident_slot_capacity": 8, "memory_limit": "6g", "cpu_limit": "3"},
        **{"disk_limit_mib": 1024, "stop_timeout_seconds": 10},
        "group_members": [{"thread_id": _CHAT, "resident_slot_id": 0}],
    }
    await register_group(host.client(), group)
    return "registered"


async def _fork(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    request = SharedForkRequest.model_construct(operation_id="fork", copy_to=None)
    receipt = await fork_session(host.client(), _CHAT, request, plugins=False)
    if receipt is not None:
        # These are only stored.
        del receipt["resident_state"], receipt["copy"]["container_name"], receipt["copy"]["files"]
    return receipt


async def _end_a_fork(host: Host, _patched: pytest.MonkeyPatch) -> Any:
    fork = SimpleNamespace(
        claim_session_fork_materialization=AsyncMock(return_value=True),
        fail_ended_session_fork=AsyncMock(return_value=True),
        note_session_fork_failure=AsyncMock(),
    )
    store: Any = SimpleNamespace(session_fork=fork)
    operation = {"id": "fork", "source_thread_id": _CHAT, "target_thread_id": "athr_2"}
    try:
        await session_fork._end_on_host(store, host.client(), operation, "token", ValueError("no"))
    except Refused:
        return "over", fork.fail_ended_session_fork.await_count
    return "in progress", fork.fail_ended_session_fork.await_count


async def _stop_a_turn(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(turn_stop, "sandbox_manager_for_attempt", _of_attempt(host))
    job: Any = {"id": "j", "state": RUNNING, "cancel_requested": True, "current_attempt_id": 4}
    store: Any = SimpleNamespace(host_pool=None)
    return await turn_stop.interrupt_stopped_turn(store, {**job, "thread_id": _CHAT})


async def _interrupt_and_release(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(sandbox_manager_routing, "sandbox_manager_for_host", lambda _row: host.client())
    warned: list[str] = []
    patched.setattr(residency.logger, "warning", lambda event, **_said: warned.append(event))
    pool = SimpleNamespace(get_host=AsyncMock(return_value={}))
    store: Any = SimpleNamespace(host_pool=pool)
    member = {"host": "h", "thread_id": _CHAT, "generation": 2, "attempt_id": 4}
    await residency.close_released_residencies(store, [member], [member])
    return warned


async def _clean_a_failed_fork(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(sandbox_manager_routing, "sandbox_manager_for_job", _of_attempt(host))
    left = [{"thread_id": name, "generation": 2} for name in (_CHAT, "athr_2")]
    operation = {"source_job_id": "j", "cleanup_residencies": left}
    store: Any = SimpleNamespace(host_pool=None)
    await attempts._cleanup_failed_session_fork(store, operation)
    return len(host.asked)


async def _free_a_deleted_place(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(sandbox_manager_routing, "sandbox_manager_for_host", lambda _row: host.client())
    closed = AsyncMock()
    member = {"host": "h", "thread_id": _CHAT, "generation": 2}
    store: Any = SimpleNamespace(
        host_pool=SimpleNamespace(get_host=AsyncMock(return_value={})),
        residency=SimpleNamespace(
            deleted_members=AsyncMock(return_value=[member]), deleted_member_closed=closed
        ),
    )
    return await residency.free_deleted_places(store, job_id="j"), closed.await_count


async def _send_now(host: Host, patched: pytest.MonkeyPatch) -> Any:
    patched.setattr(send_now, "sandbox_manager_for_attempt", _of_attempt(host))
    store: Any = SimpleNamespace(host_pool=None)
    message = {"id": "m", "prompt": "and the docs"}
    try:
        return await send_now.hand_over(store, thread_id=_CHAT, attempt_id=4, message=message)
    except SandboxManagerError as exc:
        return exc.status_code


def _asking(host: Host, patched: pytest.MonkeyPatch) -> Any:
    latest = {"id": "j", "state": RUNNING, "current_attempt_id": 4, "cancel_requested": False}
    patched.setattr(turns, "sandbox_manager_for_attempt", _of_attempt(host))
    patched.setattr(turns, "_owned_latest_turn", AsyncMock(return_value=latest))
    return SimpleNamespace(host_pool=None)


async def _read_the_questions(host: Host, patched: pytest.MonkeyPatch) -> Any:
    try:
        asked = await turns.get_thread_questions(_CHAT, {"user_id": "u"}, _asking(host, patched))
    except HTTPException as refused:
        return refused.status_code
    return asked.model_dump()


async def _answer_a_question(host: Host, patched: pytest.MonkeyPatch) -> Any:
    body = AgentQuestionAnswer(job_id="j", attempt_id=4, request_id="q")
    store = _asking(host, patched)
    said = await turns.answer_thread_question(_CHAT, body, {"user_id": "u"}, store)
    return said.accepted, said.reason


_COMPARED = " ".join(name for name in GOOD[FORK_SESSION] if name not in {"resident_state", "copy"})

CALLERS = [
    Caller(_register, REGISTER_GROUP, {}),
    # The Fork stays as it is, and the same request later finds the child.
    Caller(
        _fork,
        FORK_SESSION,
        each(f"{_COMPARED} copy copy.sandbox_id copy.container_id", None),
    ),
    Caller(_end_a_fork, END_FORK, {"ended": ("in progress", 0)}),
    Caller(_stop_a_turn, STOP_TURN, {"interrupted": False}),
    Caller(_interrupt_and_release, STOP_TURN, {}),
    Caller(_interrupt_and_release, RESIDENCY_LOST, {}),
    Caller(_clean_a_failed_fork, RESIDENCY_LOST, {}),
    Caller(
        _free_a_deleted_place,
        RESIDENCY_LOST,
        each("residency_generation busy terminal_count", (False, 0)),
    ),
    # The message is offered again.
    Caller(_send_now, GIVE_INPUT, each("accepted reason", 502)),
    Caller(
        _read_the_questions,
        READ_QUESTIONS,
        each(
            "questions questions.request_id questions.questions questions.questions.id "
            "questions.questions.question questions.questions.options "
            "questions.questions.options.label",
            502,
        ),
    ),
    Caller(
        _answer_a_question,
        ANSWER_QUESTION,
        {"accepted": (False, "ended"), "reason": (False, None)},
    ),
]


@every_wrong_field(CALLERS, GOOD)
async def test_a_wrong_field_never_says_that_something_ended(caller: Caller, wrong: str) -> None:
    await assert_only_a_used_field_matters(caller, wrong, GOOD)


async def test_every_field_of_an_answer_is_made_wrong() -> None:
    assert_whole(CALLERS, GOOD)


async def test_an_accepted_message_and_answer_need_no_reason(monkeypatch) -> None:
    host = Host(GOOD)
    host.answers[GIVE_INPUT] = {"accepted": True, "reason": ["nobody reads this"]}
    host.answers[ANSWER_QUESTION] = {"accepted": True, "reason": "left over"}
    assert await _send_now(host, monkeypatch) is None
    assert await _answer_a_question(host, monkeypatch) == (True, None)


async def test_a_fork_without_files_of_its_own_has_a_receipt_that_names_none(monkeypatch) -> None:
    """The receipt is stored, and a repeated request has to bring the same."""
    host = Host(GOOD)
    said = host.answers[FORK_SESSION]
    del said["copy"]
    fork = SharedForkRequest.model_construct(operation_id="fork", copy_to=None)
    assert await fork_session(host.client(), _CHAT, fork, plugins=False) == said


@pytest.mark.parametrize("said", [1, "true"])
@pytest.mark.parametrize(
    ("does", "call", "field", "outcome"),
    [
        (_end_a_fork, END_FORK, "ended", ("in progress", 0)),
        (_stop_a_turn, STOP_TURN, "interrupted", False),
        (_send_now, GIVE_INPUT, "accepted", 502),
        (_answer_a_question, ANSWER_QUESTION, "accepted", (False, "ended")),
    ],
)
async def test_only_true_itself_says_yes(
    does: Any, call: Any, field: str, outcome: Any, said: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    host = Host(GOOD)
    host.answers[call][field] = said
    assert await does(host, monkeypatch) == outcome
