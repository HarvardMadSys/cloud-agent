"""What the runner and the Sandbox Manager send each other about a member's steps in a turn.

Recorded byte for byte from the code before these routes were one shared ``Call`` each, as
``test_manager_snapshot_wire`` does for installation snapshots.
"""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest
from tests.support.manager_members import POINT, MemberSupervisor
from tests.support.manager_wire import ManagerWire
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor

from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import ActivationUnknown, SessionBusy
from cloud_agent_shared.contract.manager_members import (
    RESUME_UNDER_LEASE,
    SANDBOX_MADE,
    SETTLE,
    SUSPEND_UNDER_LEASE,
    SharedSettleRequest,
    SharedSuspensionRequest,
)

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.sandbox_manager_client import SandboxManagerClient

#: How long the client of a turn waits where a request does not say, and that of a heartbeat.
TURN_S = 180.0
BEAT_S = 10.0

MEMBER = (
    b'{"thread_id":"athr_source","origin_thread_id":"athr_source","sandbox_id":"asbx_shared",'
    b'"generation":3,"container_id":"container-shared","container_name":"%s",'
    b'"docker_status":"running","running":true,"group_busy":false,"busy":false,"terminal_count":0,'
    b'"operation_count":0,"snapshotting":false,"activation_generation":4,"process_generation":2,'
    b'"residency_generation":7,"resident_state":"live","resident_slot_id":0,'
    b'"last_settled_job_id":"ajob_source","native_session_id":"native-source",'
    b'"idle_deadline_monotonic":1900.0,"context_status":"live","resident_action":"unknown",'
    b'"stages":[],"profiling_call_id":null,"profiling_recorded":false,"profiling_truncated":false,'
    b'"lifecycle_pending":false,"archive_request_id":null}'
) % session_descriptor().container_name.encode()
OK = b'{"ok":true}'


class Step(NamedTuple):
    """One request of the client, and what each side sends for it."""

    send: Callable[[SandboxManagerClient], Any]
    route: str
    sent: bytes
    timeout_s: float
    asked: tuple[Any, ...]
    answer: bytes
    #: Whether the client gives its caller the answer.
    returned: bool = True
    waits: float = TURN_S


STEPS = {
    "settle": Step(
        lambda client: client.send_step(
            SETTLE,
            "athr_source",
            SharedSettleRequest(token="lease", job_id="ajob_1", context_status="live"),
        ),
        "settle",
        b'{"token":"lease","job_id":"ajob_1","context_status":"live"}',
        10.0,
        ("settle", "athr_source", "lease", "ajob_1", "live"),
        MEMBER,
    ),
    "abandon": Step(
        lambda client: client.abandon_shared("athr_source", token="lease", lost=True),
        "abandon",
        b'{"token":"lease","lost":true,"interrupted_job_id":null}',
        TURN_S,
        ("abandon", "athr_source", "lease", True, None),
        MEMBER,
    ),
    "abandon an interrupted run": Step(
        lambda client: client.abandon_shared(
            "athr_source", token="lease", lost=False, interrupted_job_id="ajob_1"
        ),
        "abandon",
        b'{"token":"lease","lost":false,"interrupted_job_id":"ajob_1"}',
        TURN_S,
        ("abandon", "athr_source", "lease", False, "ajob_1"),
        MEMBER,
    ),
    "suspend the terminals": Step(
        lambda client: client.send_step(
            SUSPEND_UNDER_LEASE,
            "athr_source",
            SharedSuspensionRequest(token="lease", job_id="ajob_1"),
        ),
        "suspend-terminals",
        b'{"token":"lease","job_id":"ajob_1"}',
        60.0,
        ("turn_leases.origin", "athr_source", "lease"),
        OK,
    ),
    "resume the terminals": Step(
        lambda client: client.send_step(
            RESUME_UNDER_LEASE,
            "athr_source",
            SharedSuspensionRequest(token="lease", job_id="ajob_1"),
        ),
        "resume-terminals",
        b'{"token":"lease","job_id":"ajob_1"}',
        60.0,
        ("turn_leases.origin", "athr_source", "lease"),
        OK,
    ),
    "interrupt": Step(
        lambda client: client.interrupt_shared("athr_source", token="lease"),
        "interrupt",
        b'{"token":"lease"}',
        TURN_S,
        ("interrupt", "athr_source", "lease"),
        OK,
        returned=False,
    ),
    "forget the installation": Step(
        lambda client: client.forget_installation("athr_source", token="lease"),
        "forget-installation",
        b'{"token":"lease"}',
        TURN_S,
        ("forget_installation", "athr_source", "lease"),
        OK,
        returned=False,
    ),
    "sign-in wait": Step(
        lambda client: client.sign_in_wait("athr_source", token="lease"),
        "sign-in-wait",
        b'{"token":"lease"}',
        10.0,
        ("sign_in_wait", "athr_source", "lease"),
        b'{"sign_ins":2,"stopped":false}',
    ),
    "restore point": Step(
        lambda client: client.restore_point(
            "athr_source",
            token="lease",
            changed=True,
            most_points=20,
            asked_until=0,
            unanswered=False,
        ),
        "restore-point",
        b'{"token":"lease","changed":true,"most_points":20,"asked_until":0,"unanswered":false}',
        120.0,
        (
            "point_for_run",
            "athr_source",
            "lease",
            {"changed": True, "most_points": 20, "asked_until": 0, "unanswered": False},
        ),
        b'{"point":null,"reason":"busy"}',
    ),
    "restore point after an unanswered restore": Step(
        lambda client: client.restore_point(
            "athr_source",
            token="lease",
            changed=False,
            most_points=20,
            asked_until=9,
            unanswered=True,
        ),
        "restore-point",
        b'{"token":"lease","changed":false,"most_points":20,"asked_until":9,"unanswered":true}',
        120.0,
        (
            "point_for_run",
            "athr_source",
            "lease",
            {"changed": False, "most_points": 20, "asked_until": 9, "unanswered": True},
        ),
        json.dumps(POINT, separators=(",", ":")).encode(),
    ),
    "kept login": Step(
        lambda client: client.capture_kept_login("athr_source", token="lease", timeout_s=4.5),
        "kept-login",
        b'{"token":"lease","mark":null,"over":""}',
        4.5,
        ("kept_login", "athr_source", "lease", None, ""),
        (
            f'{{"changed":true,"content":"dGhlLWxvZ2lu","digest":"{"d" * 64}","base":null,'
            f'"signed_in_at":1700000000,"marker":"new{"d" * 64}"}}'
        ).encode(),
    ),
    "mark a kept login": Step(
        lambda client: client.mark_kept_login(
            "athr_source", token="lease", digest="d" * 64, over="new" + "d" * 64
        ),
        "kept-login",
        f'{{"token":"lease","mark":"{"d" * 64}","over":"new{"d" * 64}"}}'.encode(),
        30.0,
        ("kept_login", "athr_source", "lease", "d" * 64, "new" + "d" * 64),
        b'{"changed":false}',
        returned=False,
    ),
    "native memories": Step(
        lambda client: client.capture_native_memories("athr_source", token="lease"),
        "native-memories",
        b'{"token":"lease"}',
        10.0,
        ("native_memories", "athr_source", "lease"),
        '{"notes":[{"name":"MEMORY.md","content":"Tests run with “make”."}]}'.encode(),
    ),
    "residency lost": Step(
        lambda client: client.shared_residency_lost("athr_source", generation=7),
        "residency-lost",
        b'{"generation":7}',
        BEAT_S,
        ("residency_lost", "athr_source", 7),
        MEMBER,
        waits=BEAT_S,
    ),
    "idle stop": Step(
        lambda client: client.stop_shared_idle(
            "athr_source",
            generation=3,
            activation_generation=0,
            reason="lost",
            member_activation_generations={"athr_source": 4},
        ),
        "stop-idle",
        b'{"generation":3,"activation_generation":0,"reason":"lost",'
        b'"member_activation_generations":{"athr_source":4}}',
        1800.0,
        (
            "stop_in_turn",
            "athr_source",
            {
                "generation": 3,
                "activation_generation": 0,
                "reason": "lost",
                "member_activation_generations": {"athr_source": 4},
            },
        ),
        MEMBER,
    ),
    "stop of a full sandbox": Step(
        lambda client: client.stop_full_sandbox(
            "athr_source", generation=3, activation_generation=4
        ),
        "stop-idle",
        b'{"generation":3,"activation_generation":4,"reason":"full",'
        b'"member_activation_generations":null}',
        60.0,
        (
            "stop_in_turn",
            "athr_source",
            {
                "generation": 3,
                "activation_generation": 4,
                "reason": "full",
                "member_activation_generations": None,
            },
        ),
        MEMBER,
    ),
    "unmade sandbox": Step(
        lambda client: client.require_unmade_sandbox("athr_source", sandbox_id="asbx_new"),
        "unused",
        b'{"sandbox_id":"asbx_new"}',
        60.0,
        (
            "admin_deletion_target_absent",
            "athr_source",
            {"sandbox_id": "asbx_new", "container_id": None},
        ),
        OK,
        returned=False,
    ),
}

every_step = pytest.mark.parametrize("step", STEPS.values(), ids=STEPS.keys())


@pytest.fixture
def supervisor() -> MemberSupervisor:
    return MemberSupervisor()


def _refused(call: Callable[[], Any]) -> SandboxManagerError:
    with pytest.raises(SandboxManagerError) as refusal:
        call()
    return refusal.value


@every_step
def test_a_step_and_its_answer(supervisor, step):
    wire = ManagerWire(manager_app(supervisor), timeout=step.waits)

    returned = step.send(wire.client)

    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == (
        "POST",
        f"/shared-sandboxes/athr_source/{step.route}",
    )
    assert (exchange.body, exchange.sent_as) == (step.sent, "application/json")
    assert exchange.timeout_s == step.timeout_s
    assert supervisor.calls == [step.asked]
    assert (exchange.status, exchange.answer) == (200, step.answer)
    assert exchange.answered_as == {"content-type": "application/json"}
    assert returned == (json.loads(step.answer) if step.returned else None)


def test_a_login_that_did_not_change(supervisor):
    supervisor.login = None
    wire = ManagerWire(manager_app(supervisor))

    assert wire.client.capture_kept_login("athr_source", token="lease") == {"changed": False}
    assert wire.last().answer == b'{"changed":false}'
    assert wire.last().timeout_s == 30.0


@every_step
@pytest.mark.parametrize(
    ("failure", "status", "headers"),
    [
        (
            SessionBusy("another turn is active"),
            409,
            {"x-refusal": "busy", "x-sandbox-owner-readable": "1"},
        ),
        (
            ActivationUnknown(),
            409,
            {"x-refusal": "activation_unknown", "x-sandbox-owner-readable": "1"},
        ),
        (
            RetainedChatLost("the chat is gone"),
            410,
            {"x-refusal": "gone", "x-sandbox-owner-readable": "1"},
        ),
        (SandboxError("docker did not answer"), 503, {"x-refusal": "unavailable"}),
    ],
    ids=["busy", "activation unknown", "gone", "failed"],
)
def test_a_step_that_is_refused(supervisor, step, failure, status, headers):
    supervisor.failure = failure
    wire = ManagerWire(manager_app(supervisor))

    refusal = _refused(lambda: step.send(wire.client))

    assert (refusal.status_code, refusal.message) == (status, str(failure))
    assert refusal.owner_readable is ("x-sandbox-owner-readable" in headers)
    assert refusal.activation_unknown is isinstance(failure, ActivationUnknown)
    assert not refusal.not_served
    assert refusal.refusal is not None
    assert refusal.refusal.code == headers["x-refusal"]
    assert wire.last().status == status
    assert (
        wire.last().answer == json.dumps({"detail": str(failure)}, separators=(",", ":")).encode()
    )
    assert wire.last().answered_as == {"content-type": "application/json", **headers}


@every_step
def test_a_step_the_manager_cannot_carry_out(supervisor, step):
    """What the client says of a manager that stops, fails, or answers something else."""
    wire = ManagerWire(manager_app(supervisor))
    supervisor.failure = RuntimeError("a-value-to-keep")
    route = f"POST /shared-sandboxes/{{thread_id}}/{step.route}"

    refusal = _refused(lambda: step.send(wire.client))
    assert (refusal.status_code, refusal.message) == (
        500,
        f"sandbox manager failed unexpectedly (RuntimeError in {route})",
    )

    asyncio.run(wire.app.state.context.endpoint_calls.seal_and_wait())
    refusal = _refused(lambda: step.send(wire.client))
    assert (refusal.status_code, refusal.not_served) == (503, True)
    assert wire.last().answer == b'{"detail":"sandbox manager is shutting down"}'


def test_a_step_that_breaks_a_rule_names_the_field(supervisor):
    wire = ManagerWire(manager_app(supervisor))

    refusal = _refused(
        lambda: wire.client.send_step(
            SETTLE,
            "athr_source",
            SharedSettleRequest.model_construct(token="lease", job_id="", context_status="live"),
        )
    )
    assert (refusal.status_code, refusal.message) == (
        422,
        "shared Session Supervisor rejected the lifecycle transition (settle): "
        "HTTP 422 Unprocessable Entity (job_id: String should have at least 1 character)",
    )
    refusal = _refused(
        lambda: wire.client.stop_shared_idle(
            "athr_source",
            generation=3,
            activation_generation=0,
            reason="idle",
            member_activation_generations=None,
        )
    )
    assert (refusal.status_code, refusal.message) == (
        422,
        "Invalid sandbox manager request fields or environment limits",
    )
    assert supervisor.calls == []


@pytest.mark.parametrize("name", ["settle", "native memories", "kept login", "idle stop"])
def test_a_value_the_supervisor_refuses(supervisor, name):
    supervisor.failure = ValueError("the notes are too large")
    wire = ManagerWire(manager_app(supervisor))

    refusal = _refused(lambda: STEPS[name].send(wire.client))

    assert (refusal.status_code, refusal.message) == (422, "the notes are too large")
    assert not refusal.owner_readable


def test_the_residency_of_a_chat_that_is_not_here(supervisor):
    wire = ManagerWire(manager_app(supervisor))

    refusal = _refused(lambda: wire.client.shared_residency_lost("athr_other", generation=7))

    assert (refusal.status_code, refusal.message) == (
        404,
        "shared chat workspace is not materialized",
    )


def test_a_sandbox_that_was_made_or_still_may_be(supervisor):
    supervisor.unmade = False
    wire = ManagerWire(manager_app(supervisor))

    refusal = _refused(lambda: STEPS["unmade sandbox"].send(wire.client))

    assert (refusal.status_code, refusal.message) == (
        409,
        "the sandbox was made, or still may be",
    )
    assert (refusal.refusal, refusal.conflict) == (SANDBOX_MADE, None)
    assert not refusal.owner_readable
    assert wire.last().answered_as == {
        "content-type": "application/json",
        "x-refusal": "sandbox_made",
    }


def test_a_manager_that_cannot_say_if_a_sandbox_was_made(supervisor):
    """One of an older build has no such route. It says nothing of the sandbox."""
    app = manager_app(supervisor)
    app.router.routes[:] = [
        route for route in app.router.routes if not getattr(route, "path", "").endswith("/unused")
    ]

    refusal = _refused(lambda: STEPS["unmade sandbox"].send(ManagerWire(app).client))

    assert (refusal.status_code, refusal.message) == (404, "Not Found")
    assert (refusal.refusal, refusal.not_begun) == (None, False)
    assert supervisor.calls == []
