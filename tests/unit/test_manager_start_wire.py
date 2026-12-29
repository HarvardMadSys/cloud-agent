"""What the runner and the Sandbox Manager send each other to start a member and its agent's CLI.

Recorded from the code before these two routes were one shared ``Call`` each, as
``test_manager_member_wire`` does for a member's other steps.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, NamedTuple

import httpx
import pytest
from tests.support.manager_starts import (
    CHECKPOINT,
    LAUNCH,
    MEMBER,
    PLUGIN_LAUNCH,
    PROFILING,
    SIGNED_IN_LAUNCH,
    SNAPSHOT,
    SPEC,
    StageClock,
    StartingSupervisor,
)
from tests.support.manager_wire import ManagerWire, client_over
from tests.support.sandbox_manager_stand_ins import manager_app
from tests.unit.test_manager_member_wire import MEMBER as DESCRIBED

from cloud_agent_host.container.chat_sandbox import RetainedChatLost
from cloud_agent_host.container.chat_sandbox_models import SandboxRestoreFailed
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.driver_errors import AgentChoiceRefused, DriverError, NativeSessionGone
from cloud_agent_host.manager_api import shared_sessions
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient, SandboxManagerError
from cloud_agent_host.session_lifecycle import (
    ActivationUnknown,
    SessionBusy,
    SessionChanged,
    SessionInTransition,
    SessionLeaseLost,
)
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired
from cloud_agent_host.turn.startup_stages import StartupStages
from cloud_agent_shared.contract.manager_start import StagesHad
from cloud_agent_shared.sandbox_manager_wire import SharedMember
from cloud_agent_shared.subscriptions import subscription_vendor
from cloud_agent_shared.trajectory.stages import MAX_STAGES, StageLog

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

#: How long the client of a turn waits where a request does not say.
TURN_S = 180.0

IDENTITY = {
    "sandbox_id": "asbx_shared",
    "generation": 3,
    "origin_thread_id": "athr_source",
    "runtime_id": "claude-code",
    "runtime_version": "2.1.220",
    "sandbox_image_digest": "sha256:image",
    "expected_container_id": "container-shared",
    "resident_slot_capacity": 8,
    "memory_limit": "6g",
    "cpu_limit": "3",
    "disk_limit_mib": 16384,
    "stop_timeout_s": 20,
    "members": [MEMBER],
}
ACQUIRE = {
    **IDENTITY,
    "owner": "attempt:1",
    "activation_generation": 4,
    "has_settled_context": True,
    "profiling": None,
    "start_seq": None,
    "restore": None,
    "environment_snapshot": None,
}
LEASE = (
    b'{"thread_id":"athr_source","origin_thread_id":"athr_source","sandbox_id":"asbx_shared",'
    b'"container_id":"container-shared","container_name":"%s","token":"lease",'
    b'"activation_generation":4,"process_generation":1,"context_status":"live",'
    b'"resident_state":"live","resident_slot_id":0,"container_action":"reuse","stages":[],'
    b'"profiling_call_id":null,"profiling_recorded":false,"profiling_truncated":false,'
    b'"network_verified":false,"environment_snapshot_id":null,"environment_snapshot_failure":null}'
) % SPEC.container_name.encode()
#: The stages of the two starts, as an answer has them.
ACQUIRE_STAGES = (
    b'[{"name":"network_ensure","started_at":"2026-12-29T12:00:00.250+00:00","duration_ms":750},'
    b'{"name":"guest_network_read","started_at":"2026-12-29T12:00:00.500+00:00","duration_ms":250,'
    b'"within":0}]'
)
RESIDENT_STAGES = (
    b'[{"name":"cli_spawn","started_at":"2026-12-29T12:00:00.250+00:00","duration_ms":250}]'
)
#: The same of starts that failed, as the ``X-Sandbox-Stages`` of a refusal has them.
ACQUIRE_STAGES_FAILED = (
    '[{"name":"network_ensure","started_at":"2026-12-29T12:00:00.250+00:00","duration_ms":750,'
    '"state":"failed"},'
    '{"name":"guest_network_read","started_at":"2026-12-29T12:00:00.500+00:00","duration_ms":250,'
    '"within":0,"state":"failed"}]'
)
RESIDENT_STAGES_FAILED = (
    '[{"name":"cli_spawn","started_at":"2026-12-29T12:00:00.250+00:00","duration_ms":250,'
    '"state":"failed"}]'
)


def _with(answer: bytes, name: str, value: bytes) -> bytes:
    """The JSON object ``answer`` with one more field at its end."""
    return b'%s,"%s":%s}' % (answer[:-1], name.encode(), value)


LAUNCHED = {
    "thread_id": "athr_source",
    "runtime_id": "claude-code",
    "runtime_version": "2.1.220",
    "native_session_id": "native-source",
    "model": "glm-5.1",
    "reasoning_effort": "high",
    "credential": "owner-key",
    "mcp_server_ids": ["deepwiki"],
    "mcp_base_url": "http://agent-mcp:8000",
    "mcp_credential": "mcp-key",
    "sandbox_mcp_servers": [
        {
            "alias": "docs",
            "command": "npx",
            "args": ["-y", "docs-mcp"],
            "env": {"DOCS_KEY": "secret://DOCS_KEY"},
            "secret_env": {"DOCS_KEY": "docs-key-value"},
        }
    ],
    "slot_id": 2,
    "residency_generation": 7,
    "plugins": [],
    "github_credential": "github-key",
    "github_repo": "owner/repo",
    "github_repositories": [["repo", "owner/repo"], ["lib", "owner/lib"]],
    "git_author_name": "Owner “O”",
    "git_author_email": "owner@example.com",
    "git_coauthor": "Agent <agent@example.com>",
    "environment": {
        "setup_script": "",
        "start_script": "",
        "verify_script": "",
        "update_script": "",
        "actions": [],
        "binding_id": "binding-1",
        "environment_id": "env-1",
        "revision": 4,
        "global_revision": 0,
        "variables": [
            {
                "name": "TOKEN",
                "value": "variable-value",
                "secret": True,
                "phase": "both",
                "source": None,
            }
        ],
        "runtime_revision": 0,
        "runtime_variables": None,
        "previous_secrets": {"TOKEN": "previous-value"},
        "skip_start": False,
        "setup_fingerprint": "",
    },
    "inference_base_url": "https://gateway.example/v1",
    "inference_protocol": "chat_completions",
    "inference_source": "mconn_" + "0" * 32 + "@1",
    "inference_client_protocol": "anthropic_messages",
    "inference_local_token": "a" * 64,
    "inference_relayed": "",
    "inference_subscription": "",
    "inference_context_length": 200_000,
    "kept_login": None,
    "keeps_sign_in": False,
    "only_forks": False,
}
SIGNED_IN = {
    **dict.fromkeys(LAUNCHED, ""),
    "thread_id": "athr_source",
    "runtime_id": "codex",
    "runtime_version": None,
    "native_session_id": None,
    "model": "gpt-5.1",
    "reasoning_effort": None,
    "mcp_server_ids": [],
    "sandbox_mcp_servers": [],
    "slot_id": 0,
    "residency_generation": 0,
    "plugins": [],
    "github_repositories": [],
    "environment": None,
    "inference_base_url": "https://chatgpt.com",
    "inference_protocol": "responses",
    "inference_source": "sub_codex@1",
    "inference_subscription": "1",
    "inference_context_length": None,
    # Without the fields that a kept sign-in leaves out while they are empty.
    "kept_login": {
        "runtime": "codex",
        "state": "kept",
        "content": "eyJ0b2tlbnMiOiJsb2dpbiJ9",
        "digest": "1706bd911d7f29b1d85844a72ba9bbba9395aab95ddebb23d0bf846c2339ba1f",
        "signed_in_at": 1_700_000_000,
    },
    "keeps_sign_in": True,
    "only_forks": False,
}


@pytest.fixture
def supervisor() -> StartingSupervisor:
    return StartingSupervisor()


@pytest.fixture
def wire(supervisor: StartingSupervisor, monkeypatch: pytest.MonkeyPatch) -> ManagerWire:
    monkeypatch.setattr(shared_sessions, "StageLog", lambda: StageLog(StageClock()))
    return ManagerWire(manager_app(supervisor), timeout=TURN_S)


def _acquire(client: SandboxManagerClient, **asked: Any) -> dict[str, Any]:
    return client.acquire_shared(
        SPEC,
        thread_id="athr_source",
        activation_generation=4,
        owner="attempt:1",
        has_settled_context=True,
        members=[MEMBER],
        expected_container_id="container-shared",
        **asked,
    )


def _refused(call: Callable[[], Any]) -> SandboxManagerError:
    with pytest.raises(SandboxManagerError) as refusal:
        call()
    return refusal.value


@pytest.mark.parametrize(
    ("asked", "sent", "timeout_s"),
    [
        ({}, {}, TURN_S),
        (
            {"conflict_wait_s": 2.5, "profiling": PROFILING, "start_seq": 9},
            {"conflict_wait_s": 2.5, "profiling": PROFILING, "start_seq": 9},
            TURN_S,
        ),
        ({"conflict_wait_s": 0.0}, {"conflict_wait_s": 0.0}, TURN_S),
        # The checkpoint as the claim brought it, with what this build does not know of it.
        ({"restore": CHECKPOINT}, {"restore": CHECKPOINT}, 900.0),
        ({"environment_snapshot": SNAPSHOT}, {"environment_snapshot": SNAPSHOT}, 900.0),
    ],
    ids=["plain", "asked again", "no wait left", "checkpoint", "snapshot"],
)
def test_an_acquire_and_its_answer(wire, supervisor, asked, sent, timeout_s):
    lease = _acquire(wire.client, **asked)

    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == ("POST", "/shared-sandboxes/athr_source/acquire")
    assert json.loads(exchange.body) == {**ACQUIRE, **sent}
    assert (exchange.sent_as, exchange.timeout_s) == ("application/json", timeout_s)
    answered = _with(LEASE, "startup_stages", ACQUIRE_STAGES)
    assert (exchange.status, exchange.answer) == (200, answered)
    assert exchange.answered_as == {"content-type": "application/json"}
    assert lease == json.loads(answered)

    ((step, thread_id, spec, handed),) = supervisor.calls
    assert (step, thread_id, spec) == ("acquire", "athr_source", SPEC)
    assert (handed.pop("wait_until") is None) is ("conflict_wait_s" not in asked)
    assert [SharedMember(**vars(member)).model_dump() for member in handed.pop("manifest")] == [
        MEMBER
    ]
    loaded = {name: handed.pop(name) for name in ("restore", "environment_snapshot")}
    for name, record in loaded.items():
        known = {
            key: value for key, value in (sent.get(name) or {}).items() if key != "added_later"
        }
        assert (record and record.model_dump(mode="json")) == (known or None)
    assert handed == {
        "owner": "attempt:1",
        "activation_generation": 4,
        "has_settled_context": True,
        "expected_container_id": "container-shared",
        "profiling": sent.get("profiling"),
        "start_seq": sent.get("start_seq"),
    }


@pytest.mark.parametrize(
    ("launch", "sent", "timeout_s"),
    [
        (LAUNCH, LAUNCHED, 180.0),
        (
            PLUGIN_LAUNCH,
            {
                **LAUNCHED,
                "plugins": [{"plugin": "review@fixture", "marketplace": "owner/marketplace"}],
            },
            960.0,
        ),
        (SIGNED_IN_LAUNCH, SIGNED_IN, 180.0),
    ],
    ids=["connection", "plugins", "own sign-in"],
)
def test_a_resident_start_and_its_answer(wire, supervisor, launch, sent, timeout_s):
    resident = wire.client.ensure_shared_resident(
        "athr_source", token="lease", launch=launch, profiling=PROFILING
    )

    (exchange,) = wire.exchanges
    assert (exchange.method, exchange.path) == ("POST", "/shared-sandboxes/athr_source/resident")
    assert json.loads(exchange.body) == {
        "token": "lease",
        "borrow_only": False,
        "launch": sent,
        "profiling": PROFILING,
    }
    assert (exchange.sent_as, exchange.timeout_s) == ("application/json", timeout_s)
    answered = _with(DESCRIBED, "startup_stages", RESIDENT_STAGES)
    assert (exchange.status, exchange.answer) == (200, answered)
    assert exchange.answered_as == {"content-type": "application/json"}
    assert resident == json.loads(answered)
    # The launch arrives as the runner built it, its credentials included.
    assert supervisor.calls == [("resident", "athr_source", "lease", launch, PROFILING, False)]


def test_a_probe_and_its_answer(wire, supervisor):
    resident = wire.client.ensure_shared_resident(
        "athr_source", token="lease", launch=LAUNCH, borrow_only=True
    )

    assert json.loads(wire.last().body) == {
        "token": "lease",
        "borrow_only": True,
        "launch": LAUNCHED,
        "profiling": None,
    }
    assert supervisor.calls == [("resident", "athr_source", "lease", LAUNCH, None, True)]
    # What its turn masks for the process it borrows.
    answered = _with(
        _with(DESCRIBED, "startup_stages", RESIDENT_STAGES),
        "launch_secrets",
        b'{"credential":"held-key"}',
    )
    assert wire.last().answer == answered
    assert resident == json.loads(answered)


def _conflict(
    error: SessionBusy | SessionLeaseLost, *, action: str = "create", disk_full: bool = False
) -> Exception:
    error.container_action = action
    if isinstance(error, SessionBusy):
        error.disk_full = disk_full
    return error


def _start_failed(error: DriverError, *, listed: tuple[str, ...] = (), sign_ins: int = 0) -> Any:
    error.listed_models = listed
    if isinstance(error, SubscriptionSignInRequired):
        error.sign_ins = sign_ins
    return error


VENDOR = subscription_vendor("codex")
assert VENDOR is not None


class Refused(NamedTuple):
    """A failure of the supervisor, the answer that it becomes, and what the runner reads of it."""

    failure: Exception
    status: int
    code: str
    #: The headers of what it tells besides.
    told: Mapping[str, str] = MappingProxyType({})
    facts: dict[str, Any] | None = None
    owner_readable: bool = False


def _conflicted(failure: Exception, code: str, action: str | None) -> Refused:
    told = {} if action is None else {"x-sandbox-container-action": action}
    return Refused(failure, 409, code, told, {"container_action": action}, owner_readable=True)


ACQUIRE_REFUSALS = {
    "transition": _conflicted(
        _conflict(SessionInTransition("a check runs"), action="none"), "transition", "none"
    ),
    "busy": _conflicted(_conflict(SessionBusy("another turn is active")), "busy", "create"),
    "disk full": _conflicted(
        _conflict(SessionBusy("the final archive waits"), action="reuse", disk_full=True),
        "disk_full",
        "reuse",
    ),
    "changed": _conflicted(
        _conflict(SessionChanged("the lifecycle changed"), action="start"), "changed", "start"
    ),
    "lease lost": _conflicted(SessionLeaseLost("the lease is stale"), "lease_lost", None),
    "gone": Refused(RetainedChatLost("the chat is gone"), 410, "gone", owner_readable=True),
    "restore failed": Refused(
        SandboxRestoreFailed("no space left"),
        424,
        "restore_failed",
        facts={"checkpoint_valid": None},
    ),
    "checkpoint read": Refused(
        SandboxRestoreFailed("no space left", checkpoint_valid=True),
        424,
        "restore_failed",
        {"x-checkpoint-valid": "1"},
        {"checkpoint_valid": True},
    ),
    "checkpoint invalid": Refused(
        SandboxRestoreFailed("another digest", checkpoint_valid=False),
        424,
        "restore_failed",
        {"x-checkpoint-valid": "0"},
        {"checkpoint_valid": False},
    ),
    "value": Refused(ValueError("no such format"), 422, "invalid"),
    "failed": Refused(SandboxError("docker did not answer"), 503, "unavailable"),
}
RESIDENT_REFUSALS = {
    "busy": _conflicted(SessionBusy("another turn is active"), "busy", None),
    "activation unknown": _conflicted(ActivationUnknown(), "activation_unknown", None),
    "gone": Refused(NativeSessionGone("the session is gone"), 410, "gone", owner_readable=True),
    "value": Refused(ValueError("no such plugin"), 422, "invalid"),
    "failed": Refused(DriverError("the CLI exited"), 503, "unavailable"),
    "models listed": Refused(
        _start_failed(AgentChoiceRefused("no such model"), listed=("model-a", "model-b")),
        503,
        "agent_not_started",
        {"x-sandbox-listed-models": "model-a,model-b"},
        {"listed_models": ("model-a", "model-b")},
        owner_readable=True,
    ),
    "sign-in required": Refused(
        _start_failed(SubscriptionSignInRequired(VENDOR), sign_ins=2),
        503,
        "sign_in_required",
        {"x-sandbox-sign-in-required": "2"},
        {"listed_models": (), "sign_ins": 2},
        owner_readable=True,
    ),
    "sign-in required after its models": Refused(
        _start_failed(SubscriptionSignInRequired(VENDOR), listed=("model-a",)),
        503,
        "sign_in_required",
        {"x-sandbox-sign-in-required": "0", "x-sandbox-listed-models": "model-a"},
        {"listed_models": ("model-a",), "sign_ins": 0},
        owner_readable=True,
    ),
}


def _stages_told(refusal: SandboxManagerError) -> list[Any]:
    assert isinstance(refusal.call_facts, StagesHad)
    return refusal.call_facts.startup_stages


def _assert_refused(
    wire: ManagerWire, refusal: SandboxManagerError, expected: Refused, *, stages: str
) -> None:
    said = str(expected.failure)
    detail = said if expected.status in {409, 410, 422} else said[:300]
    readable = {"x-sandbox-owner-readable": "1"} if expected.owner_readable else {}
    assert wire.last().status == expected.status
    assert json.loads(wire.last().answer) == {"detail": detail}
    assert wire.last().answered_as == {
        "content-type": "application/json",
        "x-refusal": expected.code,
        "x-sandbox-stages": stages,
        **expected.told,
        **readable,
    }

    assert (refusal.status_code, refusal.message) == (expected.status, detail)
    assert refusal.owner_readable is expected.owner_readable
    assert refusal.activation_unknown is isinstance(expected.failure, ActivationUnknown)
    assert refusal.refusal is not None and refusal.refusal.code == expected.code
    assert (refusal.facts and vars(refusal.facts)) == expected.facts
    assert _stages_told(refusal) == json.loads(stages)


@pytest.mark.parametrize("expected", ACQUIRE_REFUSALS.values(), ids=ACQUIRE_REFUSALS.keys())
def test_an_acquire_that_is_refused(wire, supervisor, expected):
    supervisor.failure = expected.failure

    refusal = _refused(lambda: _acquire(wire.client))

    _assert_refused(wire, refusal, expected, stages=ACQUIRE_STAGES_FAILED)


@pytest.mark.parametrize("expected", RESIDENT_REFUSALS.values(), ids=RESIDENT_REFUSALS.keys())
def test_a_resident_start_that_is_refused(wire, supervisor, expected):
    supervisor.failure = expected.failure

    refusal = _refused(
        lambda: wire.client.ensure_shared_resident("athr_source", token="lease", launch=LAUNCH)
    )

    _assert_refused(wire, refusal, expected, stages=RESIDENT_STAGES_FAILED)


STARTS = {
    "acquire": _acquire,
    "resident": lambda client: client.ensure_shared_resident(
        "athr_source", token="lease", launch=LAUNCH
    ),
}
every_start = pytest.mark.parametrize("start", STARTS.values(), ids=STARTS.keys())


@every_start
def test_a_start_the_manager_cannot_carry_out(wire, supervisor, start):
    """What the client says of a manager that fails, stops, or answers something else."""
    supervisor.failure = RuntimeError("unexpected")
    failed = _refused(lambda: start(wire.client))
    assert (failed.status_code, wire.last().status) == (500, 500)
    assert failed.message.startswith("sandbox manager failed unexpectedly (RuntimeError in POST ")
    assert "x-sandbox-stages" not in wire.last().answered_as
    assert not failed.not_begun

    asyncio.run(wire.app.state.context.endpoint_calls.seal_and_wait())
    stopping = _refused(lambda: start(wire.client))
    assert "x-sandbox-stages" not in wire.last().answered_as
    assert (stopping.status_code, stopping.not_served, stopping.not_begun) == (503, True, True)

    client = client_over(lambda _: httpx.Response(200, content=b"[]"))
    other = _refused(lambda: start(client))
    assert (other.status_code, other.message) == (
        502,
        "shared Session Supervisor returned invalid data",
    )


def test_a_launch_that_breaks_its_type_is_refused_by_its_field(wire, supervisor):
    launch = replace(LAUNCH, github_repo="r" * 513)

    refusal = _refused(
        lambda: wire.client.ensure_shared_resident("athr_source", token="lease", launch=launch)
    )

    assert (refusal.status_code, wire.last().status) == (422, 422)
    assert json.loads(wire.last().answer) == {
        "detail": [
            {
                "loc": ["body", "launch", "github_repo"],
                "msg": "String should have at most 512 characters",
                "type": "string_too_long",
            }
        ]
    }
    assert refusal.message == (
        "shared Session Supervisor rejected the lifecycle transition (resident): HTTP 422 "
        "Unprocessable Entity (launch.github_repo: String should have at most 512 characters)"
    )
    assert supervisor.calls == []


# -- a start's stages ---------------------------------------------------------------


def _full(stages: StageLog) -> None:
    """As many stages as a log holds, of more text than a header does."""
    for number in range(MAX_STAGES):
        with stages.stage(f"{number:02}{'x' * 200}"):
            pass


def test_a_refusal_tells_the_first_stages_that_its_header_has_room_for(wire, supervisor):
    logs: list[StageLog] = []

    def acquire(*_args: Any, stages: StageLog, **_asked: Any) -> None:
        logs.append(stages)
        _full(stages)
        raise SandboxError("docker did not answer")

    supervisor.acquire = acquire

    refusal = _refused(lambda: _acquire(wire.client))

    everything = logs[0].told()
    header = wire.last().answered_as["x-sandbox-stages"]
    count = len(json.loads(header))
    assert header == json.dumps(everything[:count], separators=(",", ":"))
    assert len(header) <= 8192 < len(json.dumps(everything[: count + 1], separators=(",", ":")))
    assert _stages_told(refusal) == everything[:count]


#: What a manager of another build may say in place of the stages, as JSON.
OTHER_STAGES = [None, "null", '"soon"', '{"name":"cli_spawn"}', "7", "[]", '[7,{"name":true}]']


@pytest.mark.parametrize("said", OTHER_STAGES)
@every_start
def test_a_start_goes_on_without_stages_that_it_can_read(start, said):
    """A manager of a build before the stages says none."""
    plain = LEASE if start is _acquire else DESCRIBED
    answered = plain if said is None else _with(plain, "startup_stages", said.encode())
    client = client_over(lambda _: httpx.Response(200, content=answered))

    assert StartupStages().call(start, client) == json.loads(plain)


@pytest.mark.parametrize("said", [*OTHER_STAGES, "", "[{", "not json"])
@every_start
def test_a_refused_start_is_the_same_without_stages_that_it_can_read(start, said):
    headers = {} if said is None else {"x-sandbox-stages": said}
    client = client_over(
        lambda _: httpx.Response(503, json={"detail": "docker did not answer"}, headers=headers)
    )

    refusal = _refused(lambda: StartupStages().call(start, client))

    assert (refusal.status_code, refusal.message) == (503, "docker did not answer")
    assert _stages_told(refusal) == ([7, {"name": True}] if said == OTHER_STAGES[-1] else [])
