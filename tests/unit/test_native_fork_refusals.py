"""A native fork refuses what it cannot make, and trusts only a finished journal."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.owners import launch_connection
from tests.support.supervisor_stand_ins import StandInManager

from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.member_setup.member_homes import empty_place_steps
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_shared.interrupted_runs import NumberedTurns

_OPERATION = "fork-operation"


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_source",
        sandbox_id="asbx_shared",
        generation=1,
        runtime_id="claude-code",
        runtime_version="2.1.220",
        sandbox_image_digest="sha256:image",
        resident_slot_capacity=4,
    )


def _launch(thread_id: str, *, native_session_id: str | None, slot: int) -> ResidentLaunch:
    return ResidentLaunch(
        thread_id=thread_id,
        runtime_id="claude-code",
        runtime_version="2.1.220",
        native_session_id=native_session_id,
        model="glm-5.1",
        reasoning_effort=None,
        credential="provider-key",
        slot_id=slot,
        residency_generation=slot + 1,
        **launch_connection("claude-code"),
    )


def _source(launch: ResidentLaunch, fork: Any = None) -> Any:
    return SimpleNamespace(
        native_session_id="native-source",
        launch=launch,
        session=SimpleNamespace(fork_native=fork),
        close=lambda: None,
    )


def _journal(state: str, **extra: object) -> dict[str, object]:
    return {
        "operation_id": _OPERATION,
        "sandbox_id": "asbx_shared",
        "sandbox_generation": 1,
        "runtime_id": "claude-code",
        "runtime_version": "2.1.220",
        "source_session_id": "native-source",
        "source_native_turn_no": 1,
        "target_thread_id": "athr_child",
        "target_slot_id": 2,
        "state": state,
        **extra,
    }


@pytest.fixture
def factory(monkeypatch: pytest.MonkeyPatch) -> tuple[ResidentTransportFactory, list[Any]]:
    """A factory whose journal is in memory: reads are queued, writes are kept."""
    factory = ResidentTransportFactory(StandInManager())  # type: ignore[arg-type]
    writes: list[Any] = []
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(
        factory, "_write_fork_journal", lambda _spec, _operation, value: writes.append(value)
    )
    return factory, writes


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"runtime_version": "2.1.221"}, "cannot change runtime version"),
        ({"credential": None}, "needs a residency credential"),
    ],
)
def test_a_fork_that_cannot_be_made_is_refused_before_it_is_journaled(
    factory: tuple[ResidentTransportFactory, list[Any]],
    monkeypatch: pytest.MonkeyPatch,
    change: dict[str, object],
    reason: str,
) -> None:
    transport, writes = factory
    read: list[str] = []
    monkeypatch.setattr(transport, "_read_fork_journal", lambda *_args: read.append("read"))
    source = _source(_launch("athr_source", native_session_id="native-source", slot=0))
    target = replace(_launch("athr_child", native_session_id=None, slot=2), **change)

    with pytest.raises(DriverError, match=reason):
        transport.fork_native(_spec(), source, _OPERATION, target, 1)

    assert read == []
    assert writes == []


def test_a_fork_whose_helper_cannot_be_installed_is_not_journaled(
    factory: tuple[ResidentTransportFactory, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """It made no child, so the chat can be forked again."""
    transport, writes = factory

    def fail(_commands: Any, _spec: Any) -> None:
        raise SandboxError("could not install the fork helper")

    monkeypatch.setattr(claude_member, "install_fork_helper_once", fail)
    source = _source(_launch("athr_source", native_session_id="native-source", slot=0))
    target = _launch("athr_child", native_session_id=None, slot=2)

    with pytest.raises(SandboxError, match="could not install"):
        transport.fork_native(_spec(), source, _OPERATION, target, 1)

    assert writes == []


def test_a_ready_journal_returns_its_child_without_forking_again(
    factory: tuple[ResidentTransportFactory, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, writes = factory
    monkeypatch.setattr(
        transport,
        "_read_fork_journal",
        lambda *_args: _journal("ready", target_session_id="native-child"),
    )
    source = _source(_launch("athr_source", native_session_id="native-source", slot=0))
    target = _launch("athr_child", native_session_id=None, slot=2)

    assert transport.fork_native(_spec(), source, _OPERATION, target, 1) == "native-child"
    assert writes == []


@pytest.mark.parametrize("journal", [None, "preparing", "ready"])
def test_the_place_is_emptied_only_before_the_first_try_for_its_child(
    factory: tuple[ResidentTransportFactory, list[Any]],
    monkeypatch: pytest.MonkeyPatch,
    journal: str | None,
) -> None:
    """A repeated Fork may find its child's own files there, also after a try that was cut."""
    transport, _writes = factory
    manager: Any = transport._manager
    if journal is not None:
        found = _journal(journal, target_session_id="native-child")
        monkeypatch.setattr(transport, "_read_fork_journal", lambda *_args: found)
    monkeypatch.setattr(transport, "_recover_preparing_fork", lambda *_args: (None, ""))
    monkeypatch.setattr(transport, "_settle_forked_state", lambda *_args: None)
    monkeypatch.setattr(transport, "_make_fork_child", lambda *_args: "native-child")
    journaled_after: list[Any] = []
    monkeypatch.setattr(
        transport,
        "_write_fork_journal",
        lambda *_args: journaled_after.append(list(manager.member_steps)),
    )
    source = _source(_launch("athr_source", native_session_id="native-source", slot=0))
    target = _launch("athr_child", native_session_id=None, slot=2)

    assert transport.fork_native(_spec(), source, _OPERATION, target, 1) == "native-child"

    if journal is not None:
        assert manager.member_steps == []
        return
    before = journaled_after[0]
    assert before[0] == ("reap", 2)
    assert manager.member_steps == before
    assert {uid for uid, *_ in before[1:]} == {MEMBER_UID_BASE + 2}
    ran = [argv[-len(step.argv) :] for step in empty_place_steps(2) for _, *argv in before[1:]]
    assert all(list(step.argv) in ran for step in empty_place_steps(2))


def test_a_preparing_journal_is_refused_for_a_runtime_that_cannot_recover_it(
    factory: tuple[ResidentTransportFactory, list[Any]], monkeypatch: pytest.MonkeyPatch
) -> None:
    transport, writes = factory
    monkeypatch.setattr(transport, "_read_fork_journal", lambda *_args: _journal("preparing"))
    source = _source(_launch("athr_source", native_session_id="native-source", slot=0))
    target = _launch("athr_child", native_session_id=None, slot=2)

    with pytest.raises(DriverError, match="ambiguous preparing journal"):
        transport.fork_native(_spec(), source, _OPERATION, target, 1)

    assert writes == []


@pytest.mark.parametrize("runtime_id", ["opencode", "kilo", "pi"])
def test_the_session_is_told_how_many_prompts_its_history_holds(
    factory: tuple[ResidentTransportFactory, list[Any]],
    monkeypatch: pytest.MonkeyPatch,
    runtime_id: str,
) -> None:
    transport, _writes = factory
    monkeypatch.setattr(transport, "_settle_forked_state", lambda *_args: None)
    asked: list[dict[str, Any]] = []
    source = _source(
        replace(
            _launch("athr_source", native_session_id="native-source", slot=0),
            runtime_id=runtime_id,
        ),
        fork=lambda **kwargs: asked.append(kwargs) or "native-child",
    )
    target = replace(_launch("athr_child", native_session_id=None, slot=2), runtime_id=runtime_id)

    assert (
        transport.fork_native(_spec(), source, _OPERATION, target, 1, NumberedTurns(4))
        == "native-child"
    )
    assert asked[0]["numbered"] == NumberedTurns(4)


def test_a_fork_that_answers_with_its_own_source_is_never_marked_ready(
    factory: tuple[ResidentTransportFactory, list[Any]],
) -> None:
    transport, writes = factory
    source = _source(
        replace(_launch("athr_source", native_session_id="native-source", slot=0), runtime_id="pi"),
        fork=lambda **_kwargs: "native-source",
    )
    target = replace(_launch("athr_child", native_session_id=None, slot=2), runtime_id="pi")

    with pytest.raises(DriverError, match="invalid fork child id"):
        transport.fork_native(_spec(), source, _OPERATION, target, 1)

    assert [write["state"] for write in writes] == ["preparing"]


def test_a_live_runtime_without_a_fork_call_is_refused_after_journaling(
    factory: tuple[ResidentTransportFactory, list[Any]],
) -> None:
    transport, writes = factory
    source = _source(
        replace(_launch("athr_source", native_session_id="native-source", slot=0), runtime_id="pi")
    )
    target = replace(_launch("athr_child", native_session_id=None, slot=2), runtime_id="pi")

    with pytest.raises(DriverError, match="has no live native fork"):
        transport.fork_native(_spec(), source, _OPERATION, target, 1)

    assert [write["state"] for write in writes] == ["preparing"]
