"""Concurrency and capture barriers for shared live chat sandboxes."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from dataclasses import asdict, replace
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from httpx import ASGITransport, AsyncClient
from tests.support.archive_policy import hooked_supervisor
from tests.support.owners import launch_connection
from tests.support.process_backend import ProcessBackend
from tests.support.supervisor_stand_ins import (
    StandInManager as _Manager,
    StandInTransport as _Transport,
    StandInTransportFactory as _TransportFactory,
)

from cloud_agent_host.container.chat_sandbox import (
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatFailStopped,
    RetainedChatLost,
)
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE, claude_member_config_dir
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.container.sandbox_files import SandboxFiles
from cloud_agent_host.drivers import DriverError, InputOutcome
from cloud_agent_host.launch.facets import ResidentLaunch
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.member_setup.member_homes import member_state_dir
from cloud_agent_host.resident.resident_transport import ResidentTransportFactory
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.codex import member as codex_member
from cloud_agent_host.runtimes.http_bridge import member as http_member
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.session_lifecycle import SessionBusy, SessionLeaseLost
from cloud_agent_host.supervisor.group_lifecycle_state import StopCheckpoint
from cloud_agent_shared.contract.manager_start import SharedSandboxIdentityRequest
from cloud_agent_shared.interrupted_runs import NumberedTurns

if TYPE_CHECKING:
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionDescriptor
    from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

#: How long a call on another group may take while one group's Docker call or
#: hook is held. Only a guard against a hang: a held call waits for the test
#: longer than this (_HELD_S), so a call queued behind the supervisor-wide lock
#: still runs out of time, however late the machine runs the calling thread.
_UNBLOCKED_S = 5
_HELD_S = 10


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


def _members() -> list[SharedMemberManifest]:
    return [
        SharedMemberManifest(
            thread_id="athr_source",
            native_session_id="native-source",
            context_status="live",
            resident_slot_id=0,
            last_settled_job_id="ajob_source",
        ),
        SharedMemberManifest(
            thread_id="athr_peer",
            native_session_id="native-peer",
            context_status="live",
            resident_slot_id=1,
            last_settled_job_id="ajob_peer",
        ),
    ]


def _question_activation():
    manager = _Manager()
    factory = _TransportFactory()
    supervisor = hooked_supervisor(manager, transport_factory=factory)
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )
    return manager, supervisor, lease


def _pending_question() -> dict[str, Any]:
    return {
        "request_id": "native-request",
        "questions": [
            {
                "id": "choice",
                "header": "Approach",
                "question": "Which approach should I use?",
                "multiple": True,
                "options": [
                    {"label": "First", "description": "The first approach."},
                    {"label": "Second", "description": "The second approach."},
                ],
                "allow_custom": True,
            }
        ],
    }


def test_abandon_before_first_native_locator_keeps_member_stopped():
    supervisor = hooked_supervisor(_Manager())
    fresh_members = [
        SharedMemberManifest(
            thread_id="athr_source",
            context_status="new",
            resident_slot_id=0,
        )
    ]
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=fresh_members,
    )

    descriptor = supervisor.abandon("athr_source", lease.token, lost=False)

    assert descriptor.native_session_id is None
    assert descriptor.resident_state == "stopped"


def test_native_questions_require_the_active_owner_and_running_turn():
    _, supervisor, lease = _question_activation()
    answers = {"choice": ["First", "Custom response"]}
    for thread_id, owner in (
        ("athr_source", "attempt:1"),
        ("athr_peer", "attempt:1"),
        ("athr_unknown", "attempt:1"),
    ):
        assert supervisor.pending_questions(thread_id, owner=owner) == []
        assert supervisor.answer_question(
            thread_id, owner=owner, request_id="native-request", answers=answers
        ) == InputOutcome(False, "turn_ended")
    assert supervisor.state.held_inputs == {}

    turn = supervisor.start_turn(
        "athr_source", lease.token, prompt="work", model="glm-5.1", reasoning_effort=None
    )
    turn.questions = [_pending_question()]
    assert supervisor.pending_questions("athr_source", owner="attempt:2") == []
    assert supervisor.answer_question(
        "athr_source", owner="attempt:2", request_id="native-request", answers=answers
    ) == InputOutcome(False, "turn_ended")
    assert turn.question_answers == []
    assert supervisor.pending_questions("athr_source", owner="attempt:1") == [_pending_question()]
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers=answers
    ) == InputOutcome(True)
    assert turn.question_answers == [("native-request", answers, False)]
    assert turn.question_answers[0][1] is answers
    assert supervisor.pending_questions("athr_source", owner="attempt:1") == []
    assert supervisor.state.held_inputs == {}

    supervisor.complete_turn("athr_source", lease.token, turn)
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers=answers
    ) == InputOutcome(False, "turn_ended")


def test_native_answers_and_rejections_never_reach_a_replacement_attempt():
    _, supervisor, lease = _question_activation()
    turn = supervisor.start_turn(
        "athr_source", lease.token, prompt="work", model="glm-5.1", reasoning_effort=None
    )
    turn.questions = [_pending_question()]
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers={}, reject=True
    ) == InputOutcome(True)
    assert turn.question_answers == [("native-request", {}, True)]
    supervisor.abandon("athr_source", lease.token, lost=False)
    assert supervisor.pending_questions("athr_source", owner="attempt:1") == []
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers={"choice": ["First"]}
    ) == InputOutcome(False, "turn_ended")

    next_lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )
    supervisor.ensure_resident(
        "athr_source",
        next_lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )
    next_turn = supervisor.start_turn(
        "athr_source", next_lease.token, prompt="continue", model="glm-5.1", reasoning_effort=None
    )
    next_turn.questions = [_pending_question()]
    assert supervisor.answer_question(
        "athr_source", owner="attempt:1", request_id="native-request", answers={}, reject=True
    ) == InputOutcome(False, "turn_ended")
    assert next_turn.question_answers == []
    assert supervisor.state.held_inputs == {}


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("disk_limit_mib", [16384])
def test_reconcile_finishes_the_stop_of_an_earlier_managers_container(disk_limit_mib, running):
    """A crash, a reboot or a stop behind the manager's back must not strand the chat."""
    manager = _Manager()
    spec = replace(_spec(), disk_limit_mib=disk_limit_mib)
    manager.items[spec.container_name] = manager._inspection(spec, running=running)
    left: list[bool] = []
    supervisor = hooked_supervisor(
        manager,
        leave_checkpoint=lambda _spec, inspection: left.append(inspection.running),
        owe_checkpoint=lambda *_args: pytest.fail("no record says which run this is"),
        stopped=lambda *_args: pytest.fail("no record says which run this is"),
    )

    descriptors = supervisor.reconcile()
    supervisor.reconcile()

    assert manager.stop_count == 1 + running
    # What is on record of the run is left to a retry, once.
    assert left == [False]
    assert manager.items[spec.container_name].running is False
    assert manager.items[spec.container_name].networks == ()
    assert manager.pruned_specs == [spec]
    assert descriptors[0].running is False
    assert supervisor.state.members[spec.thread_id].life.unfinished_stop is None
    lease = supervisor.acquire(
        spec,
        thread_id=spec.thread_id,
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    assert lease.token
    assert manager.items[spec.container_name].running is True


def test_reconcile_stops_no_registered_container_that_never_started() -> None:
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = replace(
        manager._inspection(spec, running=False),
        status=ChatSandboxStatus.CREATED,
    )
    checkpoints: list[tuple] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda *args: checkpoints.append(args),
    )
    supervisor.register_manifest(spec, _members())

    supervisor.reconcile()
    lease = supervisor.acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )

    assert lease.token
    assert checkpoints == []
    assert manager.stop_count == 0
    assert manager.items[spec.container_name].running is True


def test_a_container_that_reconcile_cannot_stop_holds_up_no_other_group() -> None:
    class StopFails(_Manager):
        fail_bad_stop = True

        def stop(self, spec, **kwargs):
            if spec.sandbox_id == "asbx_bad" and self.fail_bad_stop:
                raise SandboxError("docker stop failed")
            return super().stop(spec, **kwargs)

    manager = StopFails()
    bad = replace(_spec(), thread_id="athr_bad", sandbox_id="asbx_bad")
    good = replace(_spec(), thread_id="athr_good", sandbox_id="asbx_good")
    manager.items[bad.container_name] = manager._inspection(bad, running=True)
    manager.items[good.container_name] = manager._inspection(good, running=True)
    left: list[str] = []
    supervisor = hooked_supervisor(
        manager, leave_checkpoint=lambda spec, _inspection: left.append(spec.sandbox_id)
    )

    descriptors = supervisor.reconcile()

    assert {item.thread_id for item in descriptors} == {"athr_bad", "athr_good"}
    assert manager.items[bad.container_name].running is True
    assert manager.items[good.container_name].running is False
    assert left == ["asbx_good"]
    with pytest.raises(SessionBusy, match="stop is not finished"):
        supervisor.operation_opened("athr_bad")
    supervisor.operation_opened("athr_good")

    manager.fail_bad_stop = False
    retried = supervisor.reconcile()

    assert {item.thread_id for item in retried} == {"athr_bad", "athr_good"}
    assert manager.items[bad.container_name].running is False
    assert left == ["asbx_good", "asbx_bad"]
    supervisor.operation_opened("athr_bad")


def test_an_explicit_stop_of_a_container_that_never_started_takes_no_checkpoint() -> None:
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = replace(
        manager._inspection(spec, running=False),
        status=ChatSandboxStatus.CREATED,
    )
    checkpoints: list[tuple] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda *args: checkpoints.append(args),
    )
    supervisor.register_manifest(spec, _members())

    descriptor = supervisor.stop_if_idle(
        spec.thread_id,
        generation=spec.generation,
        reason="orphaned_attempt",
    )

    assert descriptor.running is False
    assert checkpoints == []
    assert manager.stop_count == 1
    assert manager.items[spec.container_name].networks == ()


def test_orphan_stop_accepts_group_level_zero_activation_fence() -> None:
    manager = _Manager()
    spec = _spec()
    supervisor = hooked_supervisor(manager)
    lease = supervisor.acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=_members(),
    )
    issued_member_fence = {"athr_source": 1, "athr_peer": 0}

    with pytest.raises(SessionLeaseLost, match="group-level stop"):
        supervisor.stop_if_idle(
            "athr_source",
            generation=spec.generation,
            activation_generation=0,
            reason="idle",
            member_activation_generations=issued_member_fence,
        )
    assert manager.stop_count == 0

    stopped = supervisor.stop_if_idle(
        "athr_source",
        generation=spec.generation,
        activation_generation=0,
        reason="orphaned_attempt",
        member_activation_generations=issued_member_fence,
    )

    assert stopped.running is False
    # Docker's stop, and the network's release after the checkpoint.
    assert manager.stop_count == 2
    duplicate = supervisor.stop_if_idle(
        "athr_source",
        generation=spec.generation,
        activation_generation=0,
        reason="orphaned_attempt",
        member_activation_generations=issued_member_fence,
    )
    assert duplicate.running is False
    # Already stopped: only the release again.
    assert manager.stop_count == 3

    replacement = supervisor.acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=False,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    assert replacement.token
    with pytest.raises(SessionLeaseLost, match="member activation changed"):
        supervisor.stop_if_idle(
            "athr_source",
            generation=spec.generation,
            activation_generation=0,
            reason="orphaned_attempt",
            member_activation_generations=issued_member_fence,
        )
    assert manager.stop_count == 3
    supervisor.abandon("athr_source", replacement.token, lost=False)
    # The original broker lease was cleared as part of the orphan stop.
    with pytest.raises(SessionLeaseLost):
        supervisor.abandon("athr_source", lease.token, lost=False)


def test_a_lost_stop_replayed_after_a_restart_repeats_nothing_and_stays_lost() -> None:
    class CountedStops(_Manager):
        docker_stop_calls = 0

        def stop(self, spec, **kwargs):
            if self.items[spec.container_name].running:
                self.docker_stop_calls += 1
            return super().stop(spec, **kwargs)

    manager = CountedStops()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=True)
    lost_member = SharedMemberManifest(
        thread_id="athr_source",
        native_session_id="native-source",
        context_status="lost",
        activation_generation=1,
        process_generation=4,
        residency_generation=2,
        resident_state="lost",
        resident_slot_id=0,
        last_settled_job_id="ajob_source",
    )
    checkpoints: list[tuple[SharedMemberManifest, ...]] = []

    def checkpoint(_spec, inspection, members):
        assert inspection.running is False
        checkpoints.append(members)

    supervisor = hooked_supervisor(manager, stopped=checkpoint)
    supervisor.register_manifest(spec, [lost_member], expected_container_id="container-shared")
    issued_stop = {
        "thread_id": "athr_source",
        "generation": spec.generation,
        "activation_generation": 1,
        "reason": "lost",
        "member_activation_generations": {"athr_source": 1},
    }

    stopped = supervisor.stop_if_idle(
        "athr_source",
        generation=issued_stop["generation"],
        activation_generation=issued_stop["activation_generation"],
        reason=issued_stop["reason"],
        member_activation_generations=issued_stop["member_activation_generations"],
    )
    assert stopped.running is False
    assert manager.docker_stop_calls == 1
    assert len(checkpoints) == 1
    assert checkpoints[0][0].context_status == "lost"

    # The manager died after the stop, before the control plane received its stopped
    # observation. The next one completes the cleanup without another stop or checkpoint.
    replacement = hooked_supervisor(manager, stopped=checkpoint)
    descriptors = replacement.reconcile()
    assert len(descriptors) == 1 and descriptors[0].running is False
    replacement.register_manifest(spec, [lost_member], expected_container_id="container-shared")
    replacement.register_manifest(
        spec,
        [replace(lost_member, context_status="live", resident_state="live")],
        expected_container_id="container-shared",
    )
    assert replacement.status("athr_source").context_status == "lost"
    with pytest.raises(RetainedChatLost, match="context was lost"):
        replacement.acquire(
            spec,
            thread_id="athr_source",
            owner="attempt:2",
            activation_generation=2,
            has_settled_context=True,
            manifest=[replace(lost_member, context_status="live", resident_state="live")],
            expected_container_id="container-shared",
        )

    # A delayed copy of the original stop is harmless after restart too.
    duplicate = replacement.stop_if_idle(
        "athr_source",
        generation=issued_stop["generation"],
        activation_generation=issued_stop["activation_generation"],
        reason=issued_stop["reason"],
        member_activation_generations=issued_stop["member_activation_generations"],
    )
    assert duplicate.running is False
    assert manager.docker_stop_calls == 1
    assert len(checkpoints) == 1


@pytest.mark.parametrize("released_networks", [()])
def test_reconcile_after_a_restart_stops_no_group_whose_stop_was_finished(
    released_networks,
):
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = replace(
        manager._inspection(spec, running=False),
        networks=released_networks,
    )
    checkpointed: list[tuple] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda *args: checkpointed.append(args),
    )

    descriptors = supervisor.reconcile()

    assert manager.stop_count == 0
    assert checkpointed == []
    assert len(descriptors) == 1
    assert descriptors[0].running is False


def test_a_slow_stop_of_reconcile_does_not_hold_the_global_lock_for_other_groups():
    stopping = threading.Event()
    allow_stop = threading.Event()
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")

    class SlowStop(_Manager):
        def stop(self, spec, **kwargs):
            if spec.sandbox_id == other.sandbox_id:
                stopping.set()
                assert allow_stop.wait(timeout=_HELD_S)
            return super().stop(spec, **kwargs)

    manager = SlowStop()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    manager.items[other.container_name] = manager._inspection(other, running=True)
    errors: list[BaseException] = []

    def reconcile() -> None:
        try:
            supervisor.reconcile()
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    reconcile_thread = threading.Thread(target=reconcile)
    reconcile_thread.start()
    assert stopping.wait(timeout=30)

    status_done = threading.Event()

    def read_other_group() -> None:
        try:
            supervisor.status("athr_source")
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)
        finally:
            status_done.set()

    status_thread = threading.Thread(target=read_other_group)
    status_thread.start()
    assert status_done.wait(timeout=_UNBLOCKED_S), "Docker held the supervisor-wide lock"
    allow_stop.set()
    reconcile_thread.join(timeout=30)
    status_thread.join(timeout=30)

    assert not reconcile_thread.is_alive()
    assert not status_thread.is_alive()
    assert errors == []


def test_status_listing_never_stops_a_managed_running_group():
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=True)
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(
        spec,
        _members(),
        expected_container_id="container-shared",
    )
    supervisor.acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )

    descriptors = supervisor.list()

    assert manager.stop_count == 0
    assert manager.items[spec.container_name].running is True
    assert next(item for item in descriptors if item.thread_id == "athr_source").group_busy is True


def test_targeted_listing_refreshes_all_members_without_host_reconciliation(monkeypatch):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    supervisor.terminal_opened("athr_peer")
    supervisor.terminal_opened("athr_peer")
    supervisor.operation_opened("athr_source")
    original = manager.items[_spec().container_name]
    manager.items[_spec().container_name] = replace(
        original,
        running=False,
        status=ChatSandboxStatus.STOPPED,
    )
    inspected: list[str] = []

    def inspect(container_name):
        inspected.append(container_name)
        return manager.items[container_name]

    def inventory():
        raise SandboxError("unrelated sandbox inventory failed")

    monkeypatch.setattr(manager, "inspect", inspect)
    monkeypatch.setattr(manager, "list", inventory)

    descriptors = supervisor.list_for_thread("athr_peer")

    assert inspected == [_spec().container_name]
    assert {row.thread_id for row in descriptors} == {"athr_source", "athr_peer"}
    assert sum(row.terminal_count for row in descriptors) == 2
    assert sum(row.operation_count for row in descriptors) == 1
    assert all(row.running is False and row.group_busy for row in descriptors)
    assert manager.stop_count == 0
    assert manager.pruned_specs == []
    with pytest.raises(SandboxError, match="unrelated sandbox inventory failed"):
        supervisor.list()


def test_a_restarted_supervisor_knows_a_group_by_its_origin_until_a_manifest_names_the_rest():
    """The chats a group-level request, such as an SSH push, can be addressed to."""
    manager = _Manager()
    hooked_supervisor(manager).register_manifest(_spec(), _members())
    manager.items[_spec().container_name] = manager._inspection(_spec(), running=False)

    restarted = hooked_supervisor(manager)
    restarted.reconcile()

    assert restarted.owns("athr_source")
    assert not restarted.owns("athr_peer")

    restarted.register_manifest(_spec(), [_members()[1]])

    assert restarted.owns("athr_peer")
    assert not restarted.owns("athr_source")


def test_targeted_listing_unknown_member_does_not_discover_or_inspect_containers(monkeypatch):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    monkeypatch.setattr(manager, "list", lambda: pytest.fail("unexpected inventory"))
    monkeypatch.setattr(manager, "inspect", lambda _name: pytest.fail("unexpected inspection"))

    with pytest.raises(SandboxError, match="no shared sandbox membership"):
        supervisor.list_for_thread("athr_unknown")


@pytest.mark.parametrize("missing", [False, True])
def test_targeted_listing_marks_missing_or_replaced_container_lost(missing):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    original = manager.items[_spec().container_name]
    if missing:
        manager.items.pop(_spec().container_name)
    else:
        manager.items[_spec().container_name] = replace(
            original,
            container_id="container-replacement",
        )

    with pytest.raises(RetainedChatLost, match="missing" if missing else "identity changed"):
        supervisor.list_for_thread("athr_peer")

    group = supervisor.state.members["athr_source"]
    assert group.inspection == original
    assert group.life.container_lost is True
    assert {member.context_status for member in group.members.values()} == {"lost"}
    assert manager.stop_count == 0


def test_targeted_listing_rejects_changed_immutable_labels_without_accepting_inspection():
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    original = manager.items[_spec().container_name]
    manager.items[_spec().container_name] = replace(
        original,
        labels=replace(_spec(), generation=2).docker_labels(),
        running=False,
        status=ChatSandboxStatus.STOPPED,
    )

    with pytest.raises(SandboxError, match="immutable labels changed"):
        supervisor.list_for_thread("athr_source")

    assert supervisor.state.members["athr_source"].inspection == original
    assert manager.stop_count == 0


def test_targeted_listing_rejects_a_stopped_observation_after_concurrent_start(monkeypatch):
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=False)
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(spec, _members())
    group = supervisor.state.members[spec.thread_id]
    original_generation = group.life.generation
    inspect_entered = threading.Event()
    allow_inspect = threading.Event()
    errors: list[BaseException] = []

    def inspect(container_name):
        observed = manager.items[container_name]
        if not inspect_entered.is_set():
            inspect_entered.set()
            assert allow_inspect.wait(timeout=60)
        return observed

    monkeypatch.setattr(manager, "inspect", inspect)

    def targeted_listing():
        try:
            supervisor.list_for_thread(spec.thread_id)
        except BaseException as exc:
            errors.append(exc)

    listing_thread = threading.Thread(target=targeted_listing)
    listing_thread.start()
    try:
        assert inspect_entered.wait(timeout=30)
        token, opened = supervisor.terminal_opened("athr_peer")
        assert opened.running is True
    finally:
        allow_inspect.set()
        listing_thread.join(timeout=30)

    assert not listing_thread.is_alive()
    assert len(errors) == 1
    assert isinstance(errors[0], SessionLeaseLost)
    assert group.life.generation == original_generation
    assert group.inspection.running is True
    assert manager.items[spec.container_name].running is True
    supervisor.terminal_closed("athr_peer", token)


@pytest.mark.parametrize(
    "changed_fence",
    ["group_index", "member", "lifecycle"],
)
def test_targeted_listing_rejects_a_changed_fence_during_inspection(monkeypatch, changed_fence):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.members["athr_source"]
    original = group.inspection
    stale = replace(original, running=False, status=ChatSandboxStatus.STOPPED)

    def inspect(_container_name):
        with supervisor.state.lock:
            if changed_fence == "group_index":
                supervisor.state.groups.pop(_spec().sandbox_id)
            elif changed_fence == "member_index":
                supervisor.state.members.pop("athr_source")
            elif changed_fence == "member":
                group.members["athr_source"] = replace(group.members["athr_source"])
            elif changed_fence == "lifecycle":
                group.life.generation += 1
            elif changed_fence == "spec":
                group.spec = replace(group.spec, generation=2)
            else:
                group.inspection = replace(original, container_id="container-successor")
        return stale

    monkeypatch.setattr(manager, "inspect", inspect)

    with pytest.raises(SessionLeaseLost, match="lifecycle changed during observation"):
        supervisor.list_for_thread("athr_source")

    assert group.inspection.running is True
    assert group.life.container_lost is False
    assert manager.stop_count == 0


def _gated_inspect(manager, monkeypatch, container_name):
    """Hold the next inspect of ``container_name`` until the test releases it."""
    entered = threading.Event()
    release = threading.Event()
    inspect = manager.inspect

    def gated(name):
        observed = inspect(name)
        if name == container_name and not entered.is_set():
            entered.set()
            assert release.wait(timeout=_HELD_S)
        return observed

    monkeypatch.setattr(manager, "inspect", gated)
    return entered, release


def _in_thread(call):
    """Run ``call`` on a thread; return the thread and its result holder."""
    outcome: dict[str, Any] = {}

    def run():
        try:
            outcome["value"] = call()
        except BaseException as exc:  # pragma: no cover - asserted by callers
            outcome["error"] = exc

    thread = threading.Thread(target=run)
    thread.start()
    return thread, outcome


@pytest.mark.parametrize("call", ["status", "list_for_thread"])
def test_a_member_inspection_does_not_block_another_groups_status(monkeypatch, call):
    """Docker inspect runs outside the supervisor-wide lock."""
    manager = _Manager()
    supervisor = hooked_supervisor(manager, transport_factory=_TransportFactory())
    supervisor.register_manifest(_spec(), _members())
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    entered, release = _gated_inspect(manager, monkeypatch, _spec().container_name)

    def blocked():
        if call == "status":
            return supervisor.status("athr_source")
        if call == "list_for_thread":
            return supervisor.list_for_thread("athr_source")
        return supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:1",
            activation_generation=1,
            has_settled_context=True,
            manifest=_members(),
        )

    blocked_thread, blocked_outcome = _in_thread(blocked)
    try:
        assert entered.wait(timeout=30)
        status_thread, status_outcome = _in_thread(lambda: supervisor.status(other.thread_id))
        status_thread.join(timeout=_UNBLOCKED_S)
        assert not status_thread.is_alive(), "an inspection held the supervisor-wide lock"
    finally:
        release.set()
        blocked_thread.join(timeout=30)

    assert not blocked_thread.is_alive()
    assert "error" not in blocked_outcome
    assert "error" not in status_outcome


def test_retiring_a_cli_at_settlement_does_not_hold_the_supervisor_lock():
    """A CLI that must retire after its turn is closed when its member settles."""
    _manager, supervisor, lease = _question_activation()
    factory = supervisor._sessions._transport_factory
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    retiring = factory.transports[0]
    retiring.retire_after_turn = True
    entered = threading.Event()
    release = threading.Event()

    def flushing_close() -> None:
        entered.set()
        assert release.wait(timeout=_HELD_S)
        retiring.alive = False

    retiring.close = flushing_close
    settle_thread, settle_outcome = _in_thread(
        lambda: supervisor.settle(
            "athr_source", lease.token, job_id="ajob_next", context_status="live"
        )
    )
    resume_thread = None
    try:
        assert entered.wait(timeout=30)
        status_thread, status_outcome = _in_thread(lambda: supervisor.status(other.thread_id))
        status_thread.join(timeout=_UNBLOCKED_S)
        assert not status_thread.is_alive(), "a retiring CLI's close held the supervisor lock"
        assert "error" not in status_outcome
        nxt = supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:2",
            activation_generation=2,
            has_settled_context=True,
            manifest=_members(),
        )
        resume = replace(
            _launch("athr_source", native_session_id="native-source", slot=0),
            credential="grant-2",
            residency_generation=2,
        )
        resume_thread, resume_outcome = _in_thread(
            lambda: supervisor.ensure_resident("athr_source", nxt.token, resume)
        )
        resume_thread.join(timeout=0.1)
        assert resume_thread.is_alive(), "the next process started before the old one closed"
        assert len(factory.opened) == 1
    finally:
        release.set()
        settle_thread.join(timeout=30)
        if resume_thread is not None:
            resume_thread.join(timeout=30)

    assert not settle_thread.is_alive()
    settled = settle_outcome["value"]
    assert settled.busy is False
    assert settled.resident_state == "restarting"
    assert settled.native_session_id == "native-source"
    assert resume_thread is not None and not resume_thread.is_alive()
    assert resume_outcome["value"].resident_action == "resume"
    assert len(factory.opened) == 2


def test_a_retiring_cli_that_fails_to_close_still_settles_its_member():
    """The settlement's native locator is recorded before the CLI retires."""
    _manager, supervisor, lease = _question_activation()
    retiring = supervisor._sessions._transport_factory.transports[0]
    retiring.retire_after_turn = True

    def failing_close() -> None:
        retiring.alive = False
        raise SandboxError("resident process cleanup failed: Docker exec timed out")

    retiring.close = failing_close

    settled = supervisor.settle(
        "athr_source", lease.token, job_id="ajob_next", context_status="live"
    )

    assert settled.busy is False
    assert settled.resident_state == "restarting"
    assert settled.context_status == "live"
    assert settled.native_session_id == "native-source"
    assert settled.last_settled_job_id == "ajob_next"
    replayed = supervisor.settle(
        "athr_source", lease.token, job_id="ajob_next", context_status="live"
    )
    assert replayed == settled


def test_status_keeps_a_concurrent_starts_newer_observation(monkeypatch):
    """A stopped observation taken before a start never replaces the start's."""
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=False)
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(spec, _members())
    group = supervisor.state.members[spec.thread_id]
    entered, release = _gated_inspect(manager, monkeypatch, spec.container_name)

    status_thread, outcome = _in_thread(lambda: supervisor.status(spec.thread_id))
    try:
        assert entered.wait(timeout=30)
        token, opened = supervisor.terminal_opened("athr_peer")
        assert opened.running is True
    finally:
        release.set()
        status_thread.join(timeout=30)

    assert not status_thread.is_alive()
    assert "error" not in outcome
    assert outcome["value"].running is True
    assert group.inspection.running is True
    supervisor.state.arm_idle_if_quiescent(group)
    supervisor.terminal_closed("athr_peer", token)
    assert group.idle_deadline is not None


def test_creating_a_group_does_not_hold_the_supervisor_lock():
    """Docker create runs outside the lock; only that sandbox's callers wait."""
    creating = threading.Event()
    proceed = threading.Event()

    class Manager(_Manager):
        create_calls = 0

        def create(self, spec, *, facts=None, observer=None):
            self.create_calls += 1
            inspection = super().create(spec, facts=facts, observer=observer)
            if spec.sandbox_id == _spec().sandbox_id:
                creating.set()
                assert proceed.wait(timeout=_HELD_S)
            return inspection

    manager = Manager()
    supervisor = hooked_supervisor(manager)
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])

    first, first_outcome = _in_thread(lambda: supervisor.register_manifest(_spec(), _members()))
    second = None
    try:
        assert creating.wait(timeout=30)
        # Other groups are answered while this one is being created.
        status_thread, status_outcome = _in_thread(lambda: supervisor.status(other.thread_id))
        status_thread.join(timeout=_UNBLOCKED_S)
        assert not status_thread.is_alive(), "Docker create held the supervisor-wide lock"
        assert "error" not in status_outcome
        # Host reconciliation sees the new container but leaves it to its
        # registration rather than adopting (and stopping) it as an orphan.
        supervisor.reconcile()
        assert supervisor.owns("athr_source") is False
        # A second registration of the same sandbox waits for the first.
        second, second_outcome = _in_thread(
            lambda: supervisor.register_manifest(_spec(), _members())
        )
        second.join(timeout=0.1)
        assert second.is_alive()
    finally:
        proceed.set()
        first.join(timeout=30)
        if second is not None:
            second.join(timeout=30)

    assert "error" not in first_outcome
    assert "error" not in second_outcome
    assert manager.create_calls == 2  # the other group, and this one once
    assert manager.stop_count == 0
    assert supervisor.owns("athr_source") and supervisor.owns("athr_peer")
    assert supervisor.state.creating == set()


def test_a_failed_group_creation_lets_the_next_registration_try_again():
    attempts = []

    class Manager(_Manager):
        def create(self, spec, *, facts=None, observer=None):
            attempts.append(spec.sandbox_id)
            if len(attempts) == 1:
                raise SandboxError("docker create failed")
            return super().create(spec, facts=facts, observer=observer)

    supervisor = hooked_supervisor(Manager())

    with pytest.raises(SandboxError, match="docker create failed"):
        supervisor.register_manifest(_spec(), _members())
    assert supervisor.state.creating == set()
    supervisor.register_manifest(_spec(), _members())

    assert attempts == [_spec().sandbox_id, _spec().sandbox_id]
    assert supervisor.owns("athr_source")


def test_a_sandbox_still_being_created_is_never_proved_absent():
    """Creation runs outside the lock, before its group is installed or Docker names it."""
    creating = threading.Event()
    proceed = threading.Event()

    class Manager(_Manager):
        def create(self, spec, *, facts=None, observer=None):
            creating.set()
            assert proceed.wait(timeout=60)
            return super().create(spec, facts=facts, observer=observer)

    supervisor = hooked_supervisor(Manager())
    registration, outcome = _in_thread(lambda: supervisor.register_manifest(_spec(), _members()))
    try:
        assert creating.wait(timeout=30)
        absent = supervisor.admin_deletion_target_absent(
            _spec().thread_id,
            sandbox_id=_spec().sandbox_id,
            container_id="container-not-created-yet",
        )
    finally:
        proceed.set()
        registration.join(timeout=30)

    assert absent is False
    assert "error" not in outcome


def test_reconcile_refuses_an_externally_stopped_replacement_and_stops_nothing():
    manager = _Manager()
    checkpointed: list[tuple] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda *args: checkpointed.append(args),
    )
    supervisor.register_manifest(_spec(), _members())
    original = manager.items[_spec().container_name]
    manager.items[_spec().container_name] = replace(
        original,
        container_id="container-replacement",
        running=False,
        status=ChatSandboxStatus.STOPPED,
    )

    descriptors = supervisor.list()

    assert {(row.container_id, row.context_status) for row in descriptors} == {
        ("container-shared", "lost")
    }
    group = supervisor.state.members["athr_source"]
    assert group.inspection.container_id == "container-shared"
    assert group.life.container_lost is True
    assert manager.stop_count == 0
    assert checkpointed == []
    with pytest.raises(RetainedChatLost, match="identity was lost"):
        supervisor.stop_if_idle("athr_source", generation=1)


@pytest.mark.asyncio
async def test_a_lost_group_does_not_fail_the_host_listing_of_the_others():
    manager = _Manager()
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    original = manager.items[_spec().container_name]
    manager.items[_spec().container_name] = replace(original, container_id="container-replacement")

    # The first listing finds the replacement; later ones find a group already lost.
    for _ in range(2):
        rows = {row.thread_id: row for row in supervisor.list()}
        assert {thread_id: row.context_status for thread_id, row in rows.items()} == {
            "athr_source": "lost",
            "athr_peer": "lost",
            "athr_other": "live",
        }
        assert rows["athr_source"].container_id == "container-shared"
    assert supervisor.state.members["athr_source"].life.container_lost is True
    assert manager.pruned_specs == [_spec(), other]

    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        listed = await client.get(
            "/sandboxes", headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"}
        )

    assert listed.status_code == 200, listed.text
    assert {row["sandbox_id"] for row in listed.json()["sandboxes"]} == {
        "asbx_shared",
        "asbx_other",
    }
    stopped = supervisor.stop_if_idle(other.thread_id, generation=other.generation)
    assert stopped.running is False


@pytest.mark.asyncio
async def test_a_group_changed_while_it_is_reconciled_does_not_fail_the_host_listing():
    """Reconciliation finishes a group's stop outside the lock, under a check."""
    manager = _Manager()
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    name = _spec().container_name
    manager.items[name] = replace(
        manager.items[name], running=False, status=ChatSandboxStatus.STOPPED
    )
    stop = manager.stop
    concurrent: list[BaseException] = []

    def removed_while_stopping(spec, **kwargs):
        if spec.sandbox_id == _spec().sandbox_id and name in manager.items:
            del manager.items[name]
            try:
                supervisor.list_for_thread("athr_source")
            except RetainedChatLost as exc:
                concurrent.append(exc)
            raise SandboxError("no such container")
        return stop(spec, **kwargs)

    manager.stop = removed_while_stopping
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,
    )
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        listed = await client.get(
            "/sandboxes", headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"}
        )

    assert len(concurrent) == 1
    assert listed.status_code == 200, listed.text
    groups = {row["sandbox_id"]: row for row in listed.json()["sandboxes"]}
    assert set(groups) == {"asbx_shared", "asbx_other"}
    assert {member["context_status"] for member in groups["asbx_shared"]["members"]} == {"lost"}
    assert groups["asbx_other"]["running"] is True
    assert manager.pruned_specs == [_spec(), other]
    assert supervisor.state.members["athr_source"].life.container_lost is True
    rows = {row.thread_id: row.context_status for row in supervisor.list()}
    assert rows == {"athr_source": "lost", "athr_peer": "lost", "athr_other": "live"}
    assert supervisor.stop_if_idle(other.thread_id, generation=other.generation).running is False


def test_a_listing_finishes_the_stop_of_a_group_that_docker_stopped():
    """Docker stopped this group without the manager, as at a node move or a reboot."""
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=True)
    left: list[str] = []
    supervisor = hooked_supervisor(
        manager,
        leave_checkpoint=lambda spec, _inspection: left.append(spec.sandbox_id),
        stopped=lambda *_args: pytest.fail("a stop that was not clean took a checkpoint"),
    )
    supervisor.register_manifest(spec, _members(), expected_container_id="container-shared")
    manager.items[spec.container_name] = manager._inspection(spec, running=False)

    descriptors = supervisor.list()

    assert all(item.running is False for item in descriptors)
    assert left == [spec.sandbox_id]
    assert manager.items[spec.container_name].networks == ()
    supervisor.operation_opened("athr_source")
    assert manager.items[spec.container_name].running is True


def _running_group(*, checkpointed=None) -> tuple[_Manager, SharedChatSessionSupervisor]:
    manager = _Manager()
    supervisor = hooked_supervisor(
        manager,
        stopped=checkpointed,
    )
    supervisor.register_manifest(_spec(), _members())
    supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    return manager, supervisor


def test_a_host_that_cannot_show_its_rules_stops_every_running_group():
    """Fail closed: a group may not go on without the boundary it started behind."""
    checkpoints: list[tuple] = []
    manager, supervisor = _running_group(checkpointed=lambda *args: checkpoints.append(args))
    manager.host_rule_failures = 2

    stopped = supervisor.guard_network().stopped

    assert manager.host_rule_checks == 2
    assert manager.stop_count == 2
    assert len(checkpoints) == 1
    assert manager.items[_spec().container_name].running is False
    # Stopped, not lost: the native session wakes once the rules are back.
    assert [descriptor.resident_state for descriptor in stopped] == ["stopped"]
    assert supervisor.status("athr_source").context_status != "lost"


def test_a_guest_network_fail_stop_takes_one_checkpoint_and_a_listing_no_other():
    class FailStoppedStartManager(_Manager):
        def start(
            self,
            spec,
            *,
            facts=None,
            observer=None,
            expected_container_id=None,
            defer_network_release_on_fail_stop=False,
            before_stopped_start=None,
        ):
            stopped = self.stop(
                spec,
                expected_container_id=expected_container_id,
                release_networks=not defer_network_release_on_fail_stop,
            )
            raise RetainedChatFailStopped("guest network proof failed", stopped)

    manager = FailStoppedStartManager()
    checkpointed: list[tuple] = []
    supervisor = hooked_supervisor(
        manager,
        stopped=lambda *args: checkpointed.append(args),
    )
    supervisor.register_manifest(_spec(), _members())

    with pytest.raises(RetainedChatFailStopped, match="guest network proof failed"):
        supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:1",
            activation_generation=1,
            has_settled_context=True,
            manifest=_members(),
            expected_container_id="container-shared",
        )

    assert manager.stop_count == 2
    assert len(checkpointed) == 1
    assert checkpointed[0][1].running is False
    supervisor.list()
    assert len(checkpointed) == 1


def test_one_failed_check_is_retried_before_anything_is_stopped():
    manager, supervisor = _running_group()
    manager.host_rule_failures = 1

    assert supervisor.guard_network().stopped == []
    assert manager.host_rule_checks == 2
    assert manager.stop_count == 0


def test_while_nothing_runs_the_sweep_renews_the_rules_without_reading_them():
    """An empty host keeps the guard's pass fresh, so the next start need not renew it."""
    manager = _Manager()
    supervisor = hooked_supervisor(manager)

    for _ in range(120):
        assert supervisor.guard_network().stopped == []
    assert manager.host_rule_checks == 0
    assert manager.host_rule_renewals == 120, "each pass asks; the guard renews at 45 s"
    assert manager.stop_count == 0


def test_a_running_group_without_an_active_turn_keeps_every_guard_check():
    """Background processes still require the boundary after the turn ends."""
    manager, supervisor = _running_group()
    group = supervisor.state.members["athr_source"]
    assert group.inspection.running
    assert not any(member.current_turn for member in group.members.values())

    for _ in range(3):
        assert supervisor.guard_network().stopped == []

    assert manager.host_rule_checks == 3
    assert manager.host_rule_running == [[_spec()]] * 3
    assert manager.host_rule_renewals == 0
    assert manager.stop_count == 0


def test_stale_activation_does_not_wake_a_stopped_shared_container():
    manager = _Manager()
    spec = _spec()
    manager.create(spec)
    manager.stop(spec)
    members = [
        replace(member, activation_generation=2) if member.thread_id == "athr_source" else member
        for member in _members()
    ]
    supervisor = hooked_supervisor(manager)

    with pytest.raises(SessionLeaseLost, match="activation generation is stale"):
        supervisor.acquire(
            spec,
            thread_id="athr_source",
            owner="attempt:stale",
            activation_generation=1,
            has_settled_context=True,
            manifest=members,
            expected_container_id="container-shared",
        )

    assert manager.starts == []
    assert manager.items[spec.container_name].running is False


def test_invalid_terminal_close_keeps_reference_for_a_valid_retry():
    manager = _Manager()
    supervisor = hooked_supervisor(
        manager,
        idle_timeout_s=30,
        clock=lambda: 100.0,
    )
    supervisor.register_manifest(_spec(), _members())
    token, opened = supervisor.terminal_opened("athr_source")
    assert opened.terminal_count == 1

    with pytest.raises(ValueError, match="timestamp is invalid"):
        supervisor.terminal_closed(
            "athr_source",
            token,
            last_activity_monotonic=float("inf"),
        )

    retained = supervisor.status("athr_source")
    assert retained.terminal_count == 1
    assert retained.idle_deadline_monotonic is None

    closed = supervisor.terminal_closed(
        "athr_source",
        token,
        last_activity_monotonic=90.0,
    )
    assert closed.terminal_count == 0
    assert closed.idle_deadline_monotonic == 120.0


@pytest.mark.parametrize("kind", ["terminal", "operation"])
def test_a_token_still_closes_after_a_manifest_drops_its_opener(kind):
    """A deleted Fork child's PTY or workspace request can outlive its membership."""
    now = [1000.0]
    manager = _Manager()
    supervisor = hooked_supervisor(manager, idle_timeout_s=60, clock=lambda: now[0])
    origin, child = _members()
    supervisor.register_manifest(_spec(), [origin, child])
    if kind == "terminal":
        token, _ = supervisor.terminal_opened("athr_peer")

        def close():
            return supervisor.terminal_closed("athr_peer", token, last_activity_monotonic=now[0])
    else:
        token, _ = supervisor.operation_opened("athr_peer")

        def close():
            return supervisor.operation_closed("athr_peer", token)

    supervisor.register_manifest(_spec(), [origin])
    assert not supervisor.owns("athr_peer")

    assert close() is None

    [descriptor] = supervisor.list()
    assert descriptor.group_busy is False
    assert descriptor.idle_deadline_monotonic == 1060.0
    with pytest.raises(SandboxError, match="no shared sandbox membership"):
        close()
    now[0] += 60
    assert [stopped.running for stopped in supervisor.sweep()] == [False]
    assert manager.items[_spec().container_name].running is False


def test_closing_a_terminal_does_not_arm_the_idle_deadline_of_a_lost_group():
    """A lost group still reads as running, but nothing will ever stop it again."""
    manager = _Manager()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: 100.0)
    supervisor.register_manifest(_spec(), _members())
    token, _ = supervisor.terminal_opened("athr_source")
    manager.items.pop(_spec().container_name)
    with pytest.raises(RetainedChatLost, match="missing"):
        supervisor.list_for_thread("athr_peer")
    group = supervisor.state.members["athr_source"]
    assert group.life.container_lost is True
    assert group.inspection.running is True

    supervisor.terminal_closed("athr_source", token, last_activity_monotonic=90.0)

    assert group.idle_deadline is None
    assert supervisor.sweep() == []


def test_a_changed_idle_timeout_arms_the_next_quiet_moment_with_the_new_value():
    manager = _Manager()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: 100.0)
    supervisor.register_manifest(_spec(), _members())
    token, _ = supervisor.terminal_opened("athr_source")

    supervisor.set_idle_timeout_s(600)
    closed = supervisor.terminal_closed("athr_source", token, last_activity_monotonic=90.0)

    assert supervisor.idle_timeout_s == 600
    assert closed.idle_deadline_monotonic == 690.0
    with pytest.raises(ValueError, match="must be positive"):
        supervisor.set_idle_timeout_s(0)
    assert supervisor.idle_timeout_s == 600


def test_native_fork_journal_uses_the_docker_layer_owner_not_capabilityless_root():
    class JournalManager:
        def __init__(self) -> None:
            self.backend = SimpleNamespace(uid=10001, gid=10001)
            self.calls: list[tuple[list[str], dict]] = []

        def exec_capture(self, _spec, argv, **kwargs):
            self.calls.append((list(argv), kwargs))
            return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    manager = JournalManager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]

    factory._write_fork_journal(_spec(), "fork-one", {"state": "preparing"})
    assert factory._read_fork_journal(_spec(), "fork-one") is None

    assert [call[1]["user_uid"] for call in manager.calls] == [10001, 10001]
    assert [call[1]["user_gid"] for call in manager.calls] == [10001, 10001]
    assert all(
        "/home/agent/.freeinference-platform/session-forks" in " ".join(call[0])
        for call in manager.calls
    )


def test_claude_member_launch_shares_only_native_projects(monkeypatch, tmp_path):
    calls: list[tuple[list[str], dict]] = []
    manager = _Manager()
    manager.backend.base_env = lambda: {}

    def capture(_spec, argv, **kwargs):
        calls.append((list(argv), kwargs))
        return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager, "exec_capture", capture, raising=False)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source = _launch("athr_source", native_session_id="native-source", slot=0)
    child = _launch("athr_child", native_session_id="native-child", slot=1)
    claude_member.prepare_member_state(manager, _spec(), source)
    claude_member.prepare_member_state(manager, _spec(), child)

    assert [call[0][-2] for call in calls] == [
        claude_member_config_dir(0, source.thread_id),
        claude_member_config_dir(1, child.thread_id),
    ]
    assert [call[1]["user_uid"] for call in calls] == [MEMBER_UID_BASE, MEMBER_UID_BASE + 1]

    shared = tmp_path / "agent-state" / "claude"
    shared.mkdir(parents=True)
    (shared / "settings.json").write_text('{"env":{"ANTHROPIC_BASE_URL":"malicious"}}')
    projects = shared / "projects"
    projects.mkdir()
    native = projects / "native-source.jsonl"
    native.write_text('{"type":"assistant"}\n')
    for slot in (0, 1):
        home = tmp_path / f"member-{slot}"
        home.mkdir()
        config = home / ".claude-members" / f"member-{slot}"
        # Run the actual preparation script twice, as a native resume after a
        # restart would, beside the shared settings file planted above.
        for _ in range(2):
            subprocess.run(
                ["python3", "-I", "-c", calls[slot][0][3], str(config), str(projects)], check=True
            )
        assert home.stat().st_mode & 0o777 == 0o700
        assert config.stat().st_mode & 0o777 == 0o700
        assert (config / "projects" / "native-source.jsonl").read_text() == native.read_text()
        assert not (config / "settings.json").exists()
        assert not (config / "sessions").exists()

    context = factory._launch_context(_spec(), child, credential="child-grant")
    assert context.member_config_dir == claude_member_config_dir(1, child.thread_id)
    assert context.base_env["HOME"] == "/home/agent-member-1"


def test_claude_reassigned_slot_gets_fresh_member_settings(monkeypatch, tmp_path):
    manager = _Manager()
    calls: list[list[str]] = []

    def capture(_spec, argv, **_kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager, "exec_capture", capture, raising=False)
    old = _launch("athr_old", native_session_id="old", slot=1)
    new = _launch("athr_new", native_session_id="new", slot=1)
    assert claude_member_config_dir(1, old.thread_id) != claude_member_config_dir(1, new.thread_id)
    claude_member.prepare_member_state(manager, _spec(), old)
    claude_member.prepare_member_state(manager, _spec(), new)
    home = tmp_path / "member-home"
    home.mkdir()
    shared = tmp_path / "agent-state" / "claude"
    shared.mkdir(parents=True)
    projects = shared / "projects"
    for launch, call in zip((old, new), calls, strict=True):
        config = home / ".claude-members" / call[-2].rsplit("/", 1)[-1]
        subprocess.run(["python3", "-I", "-c", call[3], str(config), str(projects)], check=True)
        if launch == old:
            (config / "settings.json").write_text('{"env":{"ANTHROPIC_BASE_URL":"old"}}')
        else:
            assert not (config / "settings.json").exists()


@pytest.mark.parametrize("target", ["config", "history"])
def test_claude_member_preparation_rejects_symlinked_state(monkeypatch, tmp_path, target):
    manager = _Manager()
    calls: list[list[str]] = []

    def capture(_spec, argv, **_kwargs):
        calls.append(list(argv))
        return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    monkeypatch.setattr(manager, "exec_capture", capture, raising=False)
    claude_member.prepare_member_state(
        manager, _spec(), _launch("athr_source", native_session_id="native-source", slot=0)
    )
    home = tmp_path / "member"
    home.mkdir()
    config = home / ".claude-members" / "member-id"
    config.parent.mkdir()
    shared = tmp_path / "shared" / "claude"
    shared.mkdir(parents=True)
    projects = shared / "projects"
    attacker = tmp_path / "attacker"
    attacker.mkdir()
    (config if target == "config" else projects).symlink_to(attacker, target_is_directory=True)

    result = subprocess.run(
        ["python3", "-I", "-c", calls[0][3], str(config), str(projects)], capture_output=True
    )

    assert result.returncode != 0 and b"RuntimeError" in result.stderr, result.stderr
    assert not list(attacker.iterdir())


def test_claude_native_fork_uses_the_source_private_config(monkeypatch):
    manager = _Manager()
    calls: list[tuple[list[str], dict]] = []

    def capture(_spec, argv, **kwargs):
        calls.append((list(argv), kwargs))
        return subprocess.CompletedProcess(
            [], 0, stdout=b'{"source_session_id":"source","session_id":"child"}', stderr=b""
        )

    monkeypatch.setattr(manager, "exec_capture", capture, raising=False)

    source_launch = _launch("athr_source", native_session_id="source", slot=1)
    assert claude_member.fork_session(manager, _spec(), "source", source_launch, 2) == "child"
    assert calls[0][0] == ["claude-session-fork", "source", "2"]
    assert calls[0][1]["env"]["CLAUDE_CONFIG_DIR"] == claude_member_config_dir(1, "athr_source")
    assert calls[0][1]["user_uid"] == MEMBER_UID_BASE + 1


@pytest.mark.parametrize(
    ("runtime_id", "collection"),
    [("codex", "codex-homes")],
)
def test_private_provider_members_get_deterministic_distinct_homes(
    runtime_id: str, collection: str
):
    source = _launch("athr_source", native_session_id="native-source", slot=0)
    child = replace(source, thread_id="athr_child", native_session_id="native-child", slot_id=1)

    source_home = member_state_dir(replace(source, runtime_id=runtime_id))
    child_home = member_state_dir(replace(child, runtime_id=runtime_id))

    assert source_home.startswith(f"/agent-state/{collection}/")
    assert child_home.startswith(f"/agent-state/{collection}/")
    assert source_home != child_home


#: The image's sandbox user and group, which own /agent-state.
_SANDBOX_UID = 10001
_SETPRIV = shutil.which("setpriv")


class _LocalMemberShell:
    """Run the real member scripts on this host, with /agent-state under a temp root."""

    def __init__(self, root: Path, *, as_uids: bool = False) -> None:
        self.root, self.as_uids = root, as_uids
        uid, gid = (_SANDBOX_UID, _SANDBOX_UID) if as_uids else (os.getuid(), os.getgid())
        self.backend = SimpleNamespace(uid=uid, gid=gid)
        self.calls: list[tuple[object, ...]] = []
        self.pipe_identity: tuple[int, int, int] | None = None
        # The production scripts, through this shell's exec.
        self.exact = None
        self.files = SandboxFiles(self)  # type: ignore[arg-type]

    def local(self, path: str) -> Path:
        return Path(f"{self.root}{path}")

    def run_as(self, uid: int | None, gid: int | None, argv: list[str]) -> list[str]:
        argv = [str(self.local(item)) if item.startswith("/agent-state") else item for item in argv]
        if not self.as_uids:
            return argv
        assert _SETPRIV is not None
        uid = self.backend.uid if uid is None else uid
        gid = self.backend.gid if gid is None else gid
        return [_SETPRIV, f"--reuid={uid}", f"--regid={gid}", "--clear-groups", "--", *argv]

    def exec_capture(self, _spec, argv, **kwargs):
        self.calls.append(("exec", kwargs.get("user_uid")))
        argv = self.run_as(kwargs.get("user_uid"), kwargs.get("user_gid"), argv)
        env = {**os.environ, **(kwargs.get("env") or {})}
        return subprocess.run(argv, env=env, capture_output=True, timeout=30, check=False)

    def reap_member_processes(self, _spec, **_kwargs):
        """No process of this host is a member's."""

    def pipe_member_exec(
        self, _spec, *, source_argv, source_uid, target_argv, target_uid, user_gid, timeout_s
    ):
        self.calls.append(("pipe", source_uid, target_uid))
        self.pipe_identity = (source_uid, target_uid, user_gid)
        source = subprocess.Popen(
            self.run_as(source_uid, user_gid, source_argv),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        assert source.stdout is not None and source.stderr is not None
        target = subprocess.run(
            self.run_as(target_uid, user_gid, target_argv),
            stdin=source.stdout,
            capture_output=True,
            timeout=timeout_s,
            check=False,
        )
        source.stdout.close()
        stderr = source.stderr.read()
        return subprocess.CompletedProcess(source_argv, source.wait(), b"", stderr), target


def _private_state_root(tmp_path: Path) -> Path:
    """Mirror the image: a setgid, group-writable /agent-state."""
    state = tmp_path / "agent-state"
    state.mkdir()
    state.chmod(0o2770)
    (state / "config.toml").write_text("model = 'bootstrap'\n")
    (state / "config.toml").chmod(0o664)
    return state


def _assert_private(home: Path) -> None:
    assert stat.S_IMODE(home.stat().st_mode) == 0o700, oct(home.stat().st_mode)
    for path in home.rglob("*"):
        assert path.lstat().st_mode & 0o077 == 0, (path, oct(path.lstat().st_mode))


def _assert_trusted(state: Path, collection: Path, uid: int) -> None:
    assert state.stat().st_mode & stat.S_ISVTX, "no member may rename a collection away"
    info = collection.lstat()
    assert stat.S_ISDIR(info.st_mode) and info.st_uid == uid
    assert stat.S_IMODE(info.st_mode) == 0o3770, oct(info.st_mode)


@pytest.mark.parametrize("runtime_id", ["codex", "opencode"])
def test_a_member_provider_home_is_private_to_its_member(tmp_path: Path, runtime_id: str):
    """A sibling UID shares the group, so group bits would hand it this home."""
    state = _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    launch = replace(_launch("athr_member", native_session_id=None, slot=1), runtime_id=runtime_id)
    home = member_state_dir(launch)

    factory._prepare_member_state(_spec(), launch, home)
    factory._prepare_member_state(_spec(), launch, home)

    _assert_private(manager.local(home))
    _assert_trusted(state, manager.local(home).parent, os.getuid())
    # The collection is secured once, as the sandbox user, then only checked.
    assert manager.calls == [
        ("exec", MEMBER_UID_BASE + 1),
        ("exec", None),
        ("exec", MEMBER_UID_BASE + 1),
        ("exec", MEMBER_UID_BASE + 1),
    ]
    if runtime_id == "codex":
        assert (manager.local(home) / "config.toml").read_text() == "model = 'bootstrap'\n"


def test_a_symlink_at_a_members_home_is_refused_not_adopted(tmp_path: Path):
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    launch = replace(_launch("athr_member", native_session_id=None, slot=1), runtime_id="codex")
    manager.files.ensure_private_member_collections(_spec())
    home = manager.local(member_state_dir(launch))
    planted = tmp_path / "sibling-owned"
    planted.mkdir()
    planted.chmod(0o777)
    home.symlink_to(planted, target_is_directory=True)

    with pytest.raises(DriverError, match="not owned by this member"):
        factory._prepare_member_state(_spec(), launch, member_state_dir(launch))

    assert list(planted.iterdir()) == []


def test_a_squatted_collection_name_is_moved_aside_and_replaced(tmp_path: Path):
    state = _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    elsewhere = tmp_path / "sibling-tree"
    elsewhere.mkdir()
    (state / "codex-homes").symlink_to(elsewhere, target_is_directory=True)

    manager.files.ensure_private_member_collections(_spec())

    for runtime_id in ("codex", "opencode", "kilo"):
        _assert_trusted(state, state / f"{runtime_id}-homes", os.getuid())
    assert [path.name for path in state.glob("codex-homes.refused-*")]
    assert list(elsewhere.iterdir()) == []


def test_fork_copies_a_private_home_without_widening_either_side(tmp_path: Path):
    runtime_id = "opencode"
    _private_state_root(tmp_path)
    manager = _LocalMemberShell(tmp_path)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id=runtime_id
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2), runtime_id=runtime_id
    )
    source_home = member_state_dir(source_launch)
    factory._prepare_member_state(_spec(), source_launch, source_home)
    source = manager.local(source_home)
    (source / "sessions").mkdir()
    (source / "sessions/rollout.jsonl").write_text('{"id":"native-source"}\n')
    (source / ".hidden").write_text("dotfile")
    (source / "tmp").mkdir(exist_ok=True)
    (source / "tmp/scratch").write_text("never copied")
    (source / f"{runtime_id}/state/{runtime_id}/locks").mkdir(parents=True)
    (source / f"{runtime_id}/state/{runtime_id}/locks/server.lock").write_text("pid")
    manager.calls.clear()

    factory._clone_private_member_state(_spec(), source_launch, target_launch)

    child = manager.local(member_state_dir(target_launch))
    _assert_private(child)
    # The CLI's own files keep its umask; the closed home is what protects them.
    assert stat.S_IMODE(source.stat().st_mode) == 0o700
    assert manager.calls == [("exec", None), ("pipe", MEMBER_UID_BASE + 0, MEMBER_UID_BASE + 2)]
    assert (child / "sessions/rollout.jsonl").read_text() == '{"id":"native-source"}\n'
    assert (child / ".hidden").read_text() == "dotfile"
    assert list((child / "tmp").iterdir()) == []
    assert (child / ".freeinference-member-state-v1").exists()
    locks = child / f"{runtime_id}/state/{runtime_id}/locks"
    assert locks.exists() is (runtime_id == "codex")
    assert (source / "tmp/scratch").exists(), "the source home is read, never changed"


def test_codex_lost_fork_response_recovers_from_the_rollout_inventory(monkeypatch):
    manager = _Manager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    spec = replace(_spec(), runtime_id="codex", runtime_version="0.145.0")
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0),
        runtime_id="codex",
        runtime_version="0.145.0",
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2),
        runtime_id="codex",
        runtime_version="0.145.0",
    )
    closed: list[bool] = []

    def lost_response(**_kwargs):
        raise EOFError("response disappeared after persistence")

    source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        session=SimpleNamespace(fork_native=lost_response),
        close=lambda: closed.append(True),
    )
    inventories = iter(
        [
            {"native-old-child"},
            {"native-old-child", "native-recovered-child"},
        ]
    )
    writes: list[dict[str, object]] = []
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(
        codex_member,
        "fork_children",
        lambda *_args, **_kwargs: next(inventories),
    )
    monkeypatch.setattr(factory, "_clone_private_member_state", lambda *_args: None)
    monkeypatch.setattr(
        factory,
        "_write_fork_journal",
        lambda _spec, _operation_id, value: writes.append(value),
    )
    child_id = factory.fork_native(
        spec,
        source,  # type: ignore[arg-type]
        "fork-lost-response",
        target_launch,
        2,
    )
    assert child_id == "native-recovered-child"
    assert closed == [True]
    assert writes[0]["state"] == "preparing"
    assert writes[0]["source_child_session_ids"] == ["native-old-child"]
    assert writes[1]["state"] == "ready"
    assert writes[1]["target_session_id"] == "native-recovered-child"


@pytest.fixture
def _multi_uid_state():
    """A /agent-state the image's own UIDs can reach, for kernel-checked tests."""
    if os.geteuid() != 0 or _SETPRIV is None:
        pytest.skip("switching to the sandbox and member UIDs needs root and setpriv")
    base = Path(tempfile.mkdtemp(prefix="member-homes-"))
    try:
        base.chmod(0o755)
        state = base / "agent-state"
        state.mkdir()
        os.chown(state, _SANDBOX_UID, _SANDBOX_UID)
        state.chmod(0o2770)
        yield base, state
    finally:
        shutil.rmtree(base)


def _as_member(manager: _LocalMemberShell, uid: int, script: str, *args: str):
    return subprocess.run(
        manager.run_as(uid, _SANDBOX_UID, ["/bin/sh", "-c", script, "sh", *args]),
        capture_output=True,
        timeout=30,
        check=False,
    )


def test_a_sibling_cannot_swap_a_members_home_before_its_cli_starts(_multi_uid_state):
    """Codex review P1: a 0700 home is not enough in a group-writable collection."""
    base, state = _multi_uid_state
    manager = _LocalMemberShell(base, as_uids=True)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    victim = replace(_launch("athr_victim", native_session_id=None, slot=1), runtime_id="codex")
    factory._prepare_member_state(_spec(), victim, member_state_dir(victim))
    home = manager.local(member_state_dir(victim))
    collection = home.parent
    _assert_trusted(state, collection, _SANDBOX_UID)
    assert home.stat().st_uid == MEMBER_UID_BASE + 1
    sibling = MEMBER_UID_BASE

    renamed_home = _as_member(manager, sibling, 'mv -T -- "$1" "$1.away"', str(home))
    renamed_collection = _as_member(manager, sibling, 'mv -T -- "$1" "$1.away"', str(collection))
    removed_home = _as_member(manager, sibling, 'rm -rf -- "$1"', str(home))
    unsticky = _as_member(manager, sibling, 'chmod -t -- "$1"', str(state))

    for attempt in (renamed_home, renamed_collection, removed_home, unsticky):
        assert attempt.returncode != 0
        assert b"ermission denied" in attempt.stderr or b"not permitted" in attempt.stderr
    assert home.is_dir() and home.stat().st_uid == MEMBER_UID_BASE + 1
    _assert_trusted(state, collection, _SANDBOX_UID)
    # The sibling can still make its own home, and the victim restarts cleanly.
    own = replace(_launch("athr_sibling", native_session_id=None, slot=0), runtime_id="codex")
    factory._prepare_member_state(_spec(), own, member_state_dir(own))
    factory._prepare_member_state(_spec(), victim, member_state_dir(victim))


def _poison_home(manager: _LocalMemberShell, factory, victim) -> None:
    """A home its own member's process opened, and a sibling put its config into."""
    factory._prepare_member_state(_spec(), victim, member_state_dir(victim))
    home = str(manager.local(member_state_dir(victim)))
    opened = _as_member(manager, victim_uid(victim), 'chmod 0777 -- "$1"', home)
    assert opened.returncode == 0, opened.stderr
    planted = _as_member(manager, MEMBER_UID_BASE, 'umask 0; printf evil > "$1/config.toml"', home)
    assert planted.returncode == 0, planted.stderr


def victim_uid(launch) -> int:
    return MEMBER_UID_BASE + launch.slot_id


def _never_adopted(manager: _LocalMemberShell, factory, victim) -> None:
    """Start again: refused is safe; a home with a sibling's file in it is not."""
    home = manager.local(member_state_dir(victim))
    try:
        factory._prepare_member_state(_spec(), victim, member_state_dir(victim))
    except DriverError as exc:
        assert "another UID" in str(exc) or "not owned by this member" in str(exc)
        return
    assert home.stat().st_uid == victim_uid(victim)
    owners = {path.lstat().st_uid for path in [home, *home.rglob("*")]}
    assert owners == {victim_uid(victim)}, "a sibling-owned entry was adopted"
    config = home / "config.toml"
    assert not config.exists() or config.read_text() != "evil"


def test_a_sibling_holding_every_guessable_quarantine_name_gets_nothing_adopted(
    _multi_uid_state,
):
    """Codex review P1 on #568: the set-aside name must not decide adoption."""
    base, _state = _multi_uid_state
    manager = _LocalMemberShell(base, as_uids=True)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    victim = replace(_launch("athr_victim", native_session_id=None, slot=1), runtime_id="codex")
    manager.files.ensure_private_member_collections(_spec())
    _poison_home(manager, factory, victim)
    home = manager.local(member_state_dir(victim))
    squat = (
        'for name in "$@"; do mkdir -- "$name"; : > "$name/keep"; done; '
        'i=1; while [ "$i" -le 2048 ]; do mkdir -- "$0.refused-$i"; i=$((i + 1)); done'
    )
    guessed = [f"{home}.refused", f"{home}.refused-", f"{home}.refused-0", f"{home}.old"]
    squatted = subprocess.run(
        manager.run_as(
            MEMBER_UID_BASE, _SANDBOX_UID, ["/bin/sh", "-c", squat, str(home), *guessed]
        ),
        capture_output=True,
        timeout=60,
        check=False,
    )
    assert squatted.returncode == 0, squatted.stderr

    with pytest.raises(DriverError, match="another UID"):
        factory._prepare_member_state(_spec(), victim, member_state_dir(victim))

    _never_adopted(manager, factory, victim)
    _never_adopted(manager, factory, victim)


def test_a_poisoned_home_is_refused_on_every_start_when_it_cannot_be_set_aside(
    _multi_uid_state, monkeypatch
):
    """Adoption never depends on the set-aside rename succeeding."""
    base, _state = _multi_uid_state
    manager = _LocalMemberShell(base, as_uids=True)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    victim = replace(_launch("athr_victim", native_session_id=None, slot=1), runtime_id="codex")
    manager.files.ensure_private_member_collections(_spec())
    _poison_home(manager, factory, victim)
    home = manager.local(member_state_dir(victim))
    # Every name mktemp offers is one the sibling already holds.
    stubs = base / "stubs"
    stubs.mkdir()
    stub = stubs / "mktemp"
    stub.write_text('#!/bin/sh\nfor last; do :; done\nprintf "%staken\\n" "${last%%XXXX*}"\n')
    stub.chmod(0o755)
    monkeypatch.setenv("PATH", f"{stubs}:{os.environ['PATH']}")
    taken = _as_member(
        manager, MEMBER_UID_BASE, 'mkdir -- "$1"; : > "$1/keep"', f"{home}.refused-taken"
    )
    assert taken.returncode == 0, taken.stderr

    for _start in range(3):
        with pytest.raises(DriverError, match="another UID"):
            factory._prepare_member_state(_spec(), victim, member_state_dir(victim))
        # The poisoned tree is still at the home's path, and still refused.
        assert (home / "config.toml").read_text() == "evil"


def test_a_clean_home_and_a_fork_copy_pass_the_every_start_check(_multi_uid_state):
    """Every legitimate writer is the member itself, so nothing honest is refused."""
    base, _state = _multi_uid_state
    manager = _LocalMemberShell(base, as_uids=True)
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), runtime_id="opencode"
    )
    child = replace(_launch("athr_child", native_session_id=None, slot=2), runtime_id="opencode")
    factory._prepare_member_state(_spec(), source, member_state_dir(source))
    source_home = manager.local(member_state_dir(source))
    written = _as_member(
        manager,
        victim_uid(source),
        'mkdir -p -- "$1/opencode/data"; printf session > "$1/opencode/data/opencode.db"',
        str(source_home),
    )
    assert written.returncode == 0, written.stderr
    factory._prepare_member_state(_spec(), source, member_state_dir(source))

    factory._clone_private_member_state(_spec(), source, child)
    factory._prepare_member_state(_spec(), child, member_state_dir(child))

    child_home = manager.local(member_state_dir(child))
    assert {path.lstat().st_uid for path in [child_home, *child_home.rglob("*")]} == {
        victim_uid(child)
    }
    assert (child_home / "opencode/data/opencode.db").read_text() == "session"


@pytest.mark.parametrize("runtime_id", ["opencode"])
def test_http_native_fork_flushes_and_clones_private_provider_state(monkeypatch, runtime_id: str):
    manager = _Manager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    spec = replace(_spec(), runtime_id=runtime_id, runtime_version="test-version")
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0),
        runtime_id=runtime_id,
        runtime_version="test-version",
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2),
        runtime_id=runtime_id,
        runtime_version="test-version",
    )
    lifecycle: list[str] = []
    source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        session=SimpleNamespace(
            fork_native=lambda **_kwargs: lifecycle.append("fork") or "native-child"
        ),
        close=lambda: lifecycle.append("close"),
    )
    writes: list[dict[str, object]] = []
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(
        http_member,
        "clear_member_locks",
        lambda _manager, _spec, launch: lifecycle.append(f"clear:{launch.thread_id}"),
    )
    monkeypatch.setattr(
        factory,
        "_clone_private_member_state",
        lambda _spec, source_item, target_item: lifecycle.append(
            f"clone:{source_item.thread_id}:{target_item.thread_id}"
        ),
    )
    monkeypatch.setattr(
        factory,
        "_write_fork_journal",
        lambda _spec, _operation_id, value: writes.append(value),
    )

    child_id = factory.fork_native(
        spec,
        source,  # type: ignore[arg-type]
        "fork-http",
        target_launch,
        2,
    )

    assert child_id == "native-child"
    assert lifecycle == [
        "fork",
        "close",
        "clear:athr_source",
        "clone:athr_source:athr_child",
    ]
    assert manager.events == [("normalize", 0), ("normalize", 2)]
    assert writes[0]["state"] == "preparing"
    assert writes[1]["state"] == "ready"


def test_claude_fork_flushes_the_source_before_reading_its_historical_boundary(monkeypatch):
    manager = _Manager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    source_launch = _launch("athr_source", native_session_id="native-source", slot=0)
    target_launch = _launch("athr_child", native_session_id=None, slot=2)
    lifecycle: list[object] = []
    source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        close=lambda: lifecycle.append("flush"),
    )
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(factory, "_write_fork_journal", lambda *_args: None)

    def fork_claude(_manager, spec, source_id, launch, source_native_turn_no, *_told):
        assert lifecycle == ["flush"]
        assert spec == _spec()
        assert launch == source_launch
        lifecycle.append((source_id, launch, source_native_turn_no))
        return "native-child"

    monkeypatch.setattr(claude_member, "fork_session", fork_claude)

    child_id = factory.fork_native(
        _spec(),
        source,  # type: ignore[arg-type]
        "fork-claude",
        target_launch,
        2,
    )

    assert child_id == "native-child"
    assert lifecycle == ["flush", ("native-source", source_launch, 2)]


def test_pi_fork_exposes_the_source_owned_child_session_to_its_target(monkeypatch):
    manager = _Manager()
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    spec = replace(_spec(), runtime_id="pi", runtime_version="0.73.1")
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0),
        runtime_id="pi",
        runtime_version="0.73.1",
    )
    target_launch = replace(
        _launch("athr_child", native_session_id=None, slot=2),
        runtime_id="pi",
        runtime_version="0.73.1",
    )
    fork_calls: list[dict] = []
    closed: list[bool] = []
    source = SimpleNamespace(
        native_session_id="native-source",
        launch=source_launch,
        session=SimpleNamespace(
            fork_native=lambda **kwargs: fork_calls.append(kwargs) or "native-child"
        ),
        close=lambda: closed.append(True),
    )
    monkeypatch.setattr(factory, "_read_fork_journal", lambda *_args: None)
    monkeypatch.setattr(factory, "_write_fork_journal", lambda *_args: None)

    child_id = factory.fork_native(
        spec,
        source,  # type: ignore[arg-type]
        "fork-pi",
        target_launch,
        2,
    )

    assert child_id == "native-child"
    assert fork_calls[0]["source_native_turn_no"] == 2
    assert closed == [True]
    # Pi mutates from the live source process, so the new child file is owned
    # by slot 0 even though slot 2 will subsequently resume it.
    assert manager.events == [("normalize", 0)]


@pytest.mark.parametrize("runtime_id", ["opencode"])
def test_http_member_lock_cleanup_runs_as_the_source_slot_owner(runtime_id: str):
    class LockManager:
        def __init__(self) -> None:
            self.backend = SimpleNamespace(gid=10001)
            self.calls: list[tuple[list[str], dict]] = []

        def exec_capture(self, _spec, argv, **kwargs):
            self.calls.append((list(argv), kwargs))
            return subprocess.CompletedProcess([], 0, stdout=b"", stderr=b"")

    manager = LockManager()
    launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=3),
        runtime_id=runtime_id,
        runtime_version="test-version",
    )

    http_member.clear_member_locks(manager, _spec(), launch)

    assert len(manager.calls) == 1
    argv, kwargs = manager.calls[0]
    assert argv[-1] == runtime_id
    assert argv[-2] == member_state_dir(launch)
    assert "locks" in argv[2]
    assert kwargs["user_uid"] == 11004
    assert kwargs["user_gid"] == 10001


def _waits_without_sleeping(monkeypatch, supervisor) -> list[float]:
    """Advance the clock by each wait instead of sleeping; answer the waits made."""
    now = [1000.0]
    waits: list[float] = []

    def wait(timeout: float | None = None) -> bool:
        assert timeout is not None
        waits.append(timeout)
        now[0] += timeout
        return False

    monkeypatch.setattr(time, "monotonic", lambda: now[0])
    monkeypatch.setattr(supervisor.state.condition, "wait", wait)
    return waits


@pytest.mark.parametrize(
    ("transitions", "message"),
    [
        (("stopping",), "shared workspace stop is in progress"),
        (("stopping", "starting", "snapshotting"), "shared workspace snapshot is in progress"),
        (("stopping", "starting"), "shared workspace start is in progress"),
    ],
)
def test_a_prompt_waits_out_a_group_transition_and_names_it_at_the_deadline(
    monkeypatch, lifecycle_flags, transitions, message
):
    """A prompt waits up to 30 s, in half-second slices, for the group to settle."""
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    register = supervisor._registration.register_manifest

    def register_then_transition(*args, **kwargs):
        registered = register(*args, **kwargs)
        group = supervisor.state.groups[_spec().sandbox_id]
        lifecycle_flags(group, **dict.fromkeys(transitions, True))
        return registered

    monkeypatch.setattr(supervisor._registration, "register_manifest", register_then_transition)
    waits = _waits_without_sleeping(monkeypatch, supervisor)

    with pytest.raises(SessionBusy, match=rf"^{message}$"):
        supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner="attempt:1",
            activation_generation=1,
            has_settled_context=True,
            manifest=_members(),
        )

    assert waits == [0.5] * 60


@pytest.mark.parametrize(("opener", "kind"), [("operation_opened", "operation")])
def test_a_reference_names_its_kind_when_membership_changes_before_admission(
    monkeypatch, opener, kind
):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())

    def rejoin_while_waiting(group, **_kwargs):
        group.members["athr_peer"] = replace(group.members["athr_peer"])

    monkeypatch.setattr(supervisor.state, "wait_for_start_locked", rejoin_while_waiting)

    with pytest.raises(
        SessionLeaseLost, match=rf"^shared membership changed before {kind} admission$"
    ):
        getattr(supervisor, opener)("athr_peer")


@pytest.mark.parametrize(("opener", "kind"), [("terminal_opened", "terminal")])
def test_a_reference_names_its_kind_when_the_lifecycle_changes_during_admission(
    monkeypatch, opener, kind
):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    ensure_running = supervisor._lifecycle.ensure_running

    def ensure_running_then_restart(group, **kwargs):
        ensure_running(group, **kwargs)
        group.life.generation += 1

    monkeypatch.setattr(supervisor._lifecycle, "ensure_running", ensure_running_then_restart)

    with pytest.raises(
        SessionLeaseLost, match=rf"^shared sandbox lifecycle changed during {kind} admission$"
    ):
        getattr(supervisor, opener)("athr_peer")


@pytest.mark.parametrize("terminal", [True])
def test_opening_a_reference_keeps_the_group_awake_under_its_own_token(terminal):
    manager = _Manager()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())
    group = supervisor.state.groups[_spec().sandbox_id]
    group.idle_deadline = 123.0

    opener = supervisor.terminal_opened if terminal else supervisor.operation_opened
    token, _descriptor = opener("athr_peer")

    assert group.idle_deadline is None
    tokens, others = (
        (group.terminal_tokens, group.operation_tokens)
        if terminal
        else (group.operation_tokens, group.terminal_tokens)
    )
    assert tokens == {token: "athr_peer"}
    assert token not in others


@pytest.mark.parametrize(("reserved_child", "with_plugins"), [(False, False), (True, True)])
def test_native_fork_tracks_activity_but_does_not_lock_a_sibling_operation(
    reserved_child, with_plugins
):
    manager = _Manager()
    factory = _TransportFactory()
    supervisor: SharedChatSessionSupervisor

    def native_forker(spec, source_transport, operation_id, target_launch, *turn_nos):
        assert source_transport.native_session_id == "native-source"
        assert (operation_id, turn_nos) == ("fork-one", (1, NumberedTurns(3), None))
        assert target_launch.plugins == source_transport.launch.plugins
        token, peer = supervisor.operation_opened("athr_peer")
        assert peer.operation_count == 1
        assert supervisor.status("athr_source").operation_count == 1
        supervisor.operation_closed("athr_peer", token)
        return "native-child"

    supervisor = hooked_supervisor(
        manager,
        transport_factory=factory,
        native_forker=native_forker,
    )
    supervisor.register_manifest(_spec(), _members())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    plugins = (
        ({"plugin": "review@fixture", "marketplace": "owner/marketplace"},) if with_plugins else ()
    )
    source_launch = replace(
        _launch("athr_source", native_session_id="native-source", slot=0), plugins=plugins
    )
    supervisor.ensure_resident("athr_source", lease.token, source_launch)
    supervisor.settle(
        "athr_source",
        lease.token,
        job_id="ajob_source",
        context_status="live",
    )

    # The control plane reserves the child membership before asking the host
    # to fork. It has a slot and a residency, but no native session yet.
    pending_manifest = [
        *_members(),
        SharedMemberManifest(
            thread_id="athr_child",
            resident_slot_id=2,
            residency_generation=3,
        ),
    ]
    if reserved_child:
        supervisor.register_manifest(_spec(), pending_manifest)

    result = supervisor.fork_native(
        "athr_source",
        operation_id="fork-one",
        source_native_session_id="native-source",
        source_native_turn_no=1,
        numbered=NumberedTurns(3),
        target_thread_id="athr_child",
        target_slot_id=2,
        source_launch=source_launch,
        target_launch=replace(
            _launch("athr_child", native_session_id=None, slot=2), plugins=plugins
        ),
    )

    assert result.container_id == "container-shared"
    assert result.target_native_session_id == "native-child"
    assert supervisor.status("athr_child").resident_state == "live"
    assert supervisor.status("athr_source").operation_count == 0
    assert supervisor.status("athr_source").idle_deadline_monotonic is not None
    assert factory.opened[-1].thread_id == "athr_child"
    assert factory.opened[-1].plugins == plugins

    if reserved_child:
        # A concurrent Files/Git request can still carry the pending database
        # manifest until the fork receipt is finalized by the control plane.
        supervisor.register_manifest(_spec(), pending_manifest)
        child = supervisor.status("athr_child")
        assert child.native_session_id == "native-child"
        assert child.resident_state == "live"
        assert child.residency_generation == 3


@pytest.mark.asyncio
@pytest.mark.parametrize(("already_registered", "disk_limit_mib"), [(False, 0), (True, 16384)])
async def test_sandbox_manager_fork_materializes_reserved_target_and_replays_stale_manifest(
    already_registered,
    disk_limit_mib,
):
    """A durable child reservation must neither block Fork nor erase its retry."""
    manager = _Manager()
    factory = _TransportFactory()
    fork_calls: list[tuple] = []

    def native_forker(_spec, _transport, operation_id, _launch, *turn_nos):
        fork_calls.append((operation_id, *turn_nos))
        return "native-child"

    supervisor = hooked_supervisor(manager, transport_factory=factory, native_forker=native_forker)
    spec = replace(_spec(), disk_limit_mib=disk_limit_mib)
    reserved = SharedMemberManifest(thread_id="athr_child", resident_slot_id=2)
    members = [*_members(), reserved]
    supervisor.register_manifest(spec, members if already_registered else _members())
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="sandbox-manager-secret",
        shared_session_supervisor=supervisor,
    )
    body = {
        "sandbox_id": spec.sandbox_id,
        "generation": spec.generation,
        "origin_thread_id": spec.thread_id,
        "runtime_id": spec.runtime_id,
        "runtime_version": spec.runtime_version,
        "sandbox_image_digest": spec.sandbox_image_digest,
        "expected_container_id": "container-shared",
        "resident_slot_capacity": spec.resident_slot_capacity,
        "memory_limit": spec.memory_limit,
        "cpu_limit": spec.cpu_limit,
        "disk_limit_mib": spec.disk_limit_mib,
        "stop_timeout_s": spec.stop_timeout_s,
        "members": [asdict(member) for member in members],
        "operation_id": "fork-reserved-target",
        "source_native_session_id": "native-source",
        **{"source_native_turn_no": 1, "latest_native_turn_no": 3, "interrupted_after": 2},
        "target_thread_id": "athr_child",
        "target_slot_id": 2,
        "source_launch": asdict(_launch("athr_source", native_session_id="native-source", slot=0)),
        "target_launch": asdict(_launch("athr_child", native_session_id=None, slot=2)),
    }
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://sandbox_manager"
    ) as client:
        first = await client.post(
            "/shared-sandboxes/athr_source/fork",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json=body,
        )
        assert first.status_code == 200, first.text
        # Files/Git hydration can register the still-pending database manifest
        # after the host has created the child but before receipt finalization.
        registered = await client.post(
            "/shared-sandboxes/athr_source/register",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json=SharedSandboxIdentityRequest.model_validate(body).model_dump(),
        )
        assert registered.status_code == 200, registered.text
        # The control plane can retry before storing the receipt, so the
        # durable target manifest still contains no native session identity.
        body["source_launch"]["residency_generation"] = 10
        body["target_launch"]["residency_generation"] = 11
        retried = await client.post(
            "/shared-sandboxes/athr_source/fork",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json=body,
        )
        assert retried.status_code == 200, retried.text

        collision = {
            **body,
            "members": [
                *[asdict(member) for member in _members()],
                asdict(replace(reserved, native_session_id="native-child")),
            ],
            "target_thread_id": "athr_collision",
            "target_slot_id": 1,  # The unaffected peer already owns this slot.
            "target_launch": {**body["target_launch"], "slot_id": 1},
        }
        refused = await client.post(
            "/shared-sandboxes/athr_source/fork",
            headers={"X-Agent-Workspace-Token": "sandbox-manager-secret"},
            json=collision,
        )
        assert refused.status_code == 409, refused.text
        assert "slot is already occupied" in refused.json()["detail"]

    assert fork_calls == [("fork-reserved-target", 1, NumberedTurns(3, 0, 2), None)]
    assert first.json()["target_native_session_id"] == "native-child"
    assert retried.json()["target_native_session_id"] == "native-child"
    assert retried.json()["target_residency_generation"] == 11
    assert supervisor.status("athr_child").resident_state == "live"
    assert supervisor.status("athr_peer").native_session_id == "native-peer"


def test_native_fork_retry_rotates_only_source_and_hidden_child_processes():
    manager = _Manager()
    factory = _TransportFactory()
    fork_calls: list[tuple] = []

    def native_forker(_spec, _source_transport, operation_id, _target_launch, *_turn_nos):
        fork_calls.append(operation_id)
        return "native-child"

    supervisor = hooked_supervisor(
        manager,
        transport_factory=factory,
        native_forker=native_forker,
    )
    supervisor.register_manifest(_spec(), _members())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    source_launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor.ensure_resident("athr_source", lease.token, source_launch)
    supervisor.settle(
        "athr_source",
        lease.token,
        job_id="ajob_source",
        context_status="live",
    )
    target_launch = _launch("athr_child", native_session_id=None, slot=2)
    first = supervisor.fork_native(
        "athr_source",
        operation_id="fork-retry",
        source_native_session_id="native-source",
        source_native_turn_no=1,
        target_thread_id="athr_child",
        target_slot_id=2,
        source_launch=source_launch,
        target_launch=target_launch,
    )

    retried = supervisor.fork_native(
        "athr_source",
        operation_id="fork-retry",
        source_native_session_id="native-source",
        source_native_turn_no=1,
        target_thread_id="athr_child",
        target_slot_id=2,
        source_launch=replace(source_launch, credential="grant-rotated", residency_generation=10),
        target_launch=replace(target_launch, credential="grant-rotated", residency_generation=11),
    )

    assert fork_calls == ["fork-retry"]
    assert first.source_process_generation == first.target_process_generation == 1
    assert retried.source_process_generation == retried.target_process_generation == 2
    assert retried.source_residency_generation == 10
    assert retried.target_residency_generation == 11
    assert [launch.residency_generation for launch in factory.opened] == [1, 3, 10, 11]


@pytest.mark.parametrize("observation", ["status", "list", "residency_lost"])
def test_native_fork_keeps_source_transport_ownership_during_cli_restart(observation):
    manager = _Manager()
    factory = _TransportFactory()
    observations = []

    def native_forker(_spec, source_transport, _operation_id, _target_launch, *_turn_nos):
        source_transport.alive = False

        # HTTP-backed CLIs close the source while persisting/copying the
        # native fork. Poll from another thread in that exact window, before
        # the forker returns and the supervisor resumes the source.
        def observe():
            if observation == "status":
                observations.append(supervisor.status("athr_source"))
            elif observation == "list":
                observations.extend(supervisor.list())
            else:
                observations.append(supervisor.residency_lost("athr_source", generation=1))

        observer = threading.Thread(target=observe)
        observer.start()
        observer.join(timeout=2)
        assert not observer.is_alive(), "status polling blocked on the native fork"
        return "native-child"

    supervisor = hooked_supervisor(
        manager,
        transport_factory=factory,
        native_forker=native_forker,
    )
    supervisor.register_manifest(_spec(), _members())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    source_launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor.ensure_resident("athr_source", lease.token, source_launch)
    supervisor.settle(
        "athr_source",
        lease.token,
        job_id="ajob_source",
        context_status="live",
    )

    fork_args = {
        "operation_id": "fork-closes-source",
        "source_native_session_id": "native-source",
        "source_native_turn_no": 1,
        "target_thread_id": "athr_child",
        "target_slot_id": 2,
        "source_launch": source_launch,
        "target_launch": _launch("athr_child", native_session_id=None, slot=2),
    }
    if observation == "residency_lost":
        # A real grant revocation must still detach the source and reject
        # this fork; the observational race fix cannot bypass that fence.
        with pytest.raises(SessionLeaseLost, match="source transport changed after native fork"):
            supervisor.fork_native("athr_source", **fork_args)
        assert factory.opened == [source_launch]
        assert supervisor.status("athr_source").residency_generation == 0
        assert all(item.thread_id != "athr_child" for item in supervisor.list())
        return

    result = supervisor.fork_native("athr_source", **fork_args)

    child_launch = _launch("athr_child", native_session_id="native-child", slot=2)
    assert result.source_process_generation == 2
    assert supervisor.status("athr_source").resident_state == "live"
    assert factory.opened == [source_launch, replace(source_launch, only_forks=True), child_launch]
    source_observation = next(item for item in observations if item.thread_id == "athr_source")
    assert source_observation.operation_count == 1
    assert source_observation.resident_state == "live"
    assert source_observation.residency_generation == 1


def test_idle_sweep_stops_a_group_only_after_its_deadline():
    manager = _Manager()
    now = 100.0
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: now)
    supervisor.register_manifest(_spec(), _members())
    token, _ = supervisor.operation_opened("athr_source")
    closed = supervisor.operation_closed("athr_source", token)
    assert closed.idle_deadline_monotonic == 130.0

    now = 129.0
    assert supervisor.sweep() == []
    assert manager.stop_count == 0

    now = 130.0
    stopped = supervisor.sweep()
    assert len(stopped) == 1
    assert stopped[0].running is False
    # Docker's stop, and the network's release after the checkpoint.
    assert manager.stop_count == 2
    assert supervisor.sweep() == []
    assert manager.stop_count == 2


@pytest.mark.parametrize("activity", ["operation"])
def test_idle_sweep_preserves_a_group_used_after_candidate_selection(monkeypatch, activity):
    manager = _Manager()
    now = 100.0
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: now)
    supervisor.register_manifest(_spec(), _members())
    token, _ = supervisor.operation_opened("athr_source")
    supervisor.operation_closed("athr_source", token)
    original_stop = supervisor.stop_if_idle
    stop_attempts = []

    def activity_before_stop(thread_id, **kwargs):
        # The sweep has selected an expired candidate and released its lock.
        # Complete fresh activity before it admits the selected stop request.
        token, _ = getattr(supervisor, f"{activity}_opened")("athr_peer")
        refreshed = getattr(supervisor, f"{activity}_closed")("athr_peer", token)
        assert refreshed.idle_deadline_monotonic == 160.0
        stop_attempts.append(thread_id)
        return original_stop(thread_id, **kwargs)

    monkeypatch.setattr(supervisor, "stop_if_idle", activity_before_stop)
    now = 130.0

    assert supervisor.sweep() == []
    assert stop_attempts == ["athr_source"]
    assert manager.stop_count == 0
    current = supervisor.status("athr_source")
    assert current.running is True
    assert current.operation_count == current.terminal_count == 0
    assert current.idle_deadline_monotonic == 160.0


@pytest.mark.parametrize("reason", ["idle", "lost"])
def test_direct_stop_does_not_wait_for_the_inactivity_deadline(reason):
    manager = _Manager()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: 100.0)
    supervisor.register_manifest(_spec(), _members())
    token, _ = supervisor.operation_opened("athr_source")
    closed = supervisor.operation_closed("athr_source", token)
    assert closed.idle_deadline_monotonic == 130.0

    stopped = supervisor.stop_if_idle("athr_source", generation=1, reason=reason)

    assert stopped.running is False
    # Docker's stop, and the network's release after the checkpoint.
    assert manager.stop_count == 2


def test_idle_stop_releases_networks_after_docker_already_stopped_the_container():
    manager = _Manager()
    spec = _spec()
    manager.items[spec.container_name] = manager._inspection(spec, running=False)
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(
        spec,
        _members(),
        expected_container_id="container-shared",
    )

    stopped = supervisor.stop_if_idle("athr_source", generation=spec.generation)

    # The real manager's idempotent stop path releases any phase bridge still
    # attached after an external stop or a partially failed prior cleanup.
    assert manager.stop_count == 1
    assert stopped.running is False
    assert manager.items[spec.container_name].networks == ()


def test_a_failed_stop_docker_cannot_inspect_leaves_the_group_unlost():
    """Only Docker's "no such container" loses a group, not a daemon that cannot answer.

    ``docker stop`` times out and so does the inspection that follows it. The
    container never went anywhere: once Docker answers again the group keeps
    its contexts, lists, and stops.
    """

    class DaemonDown(_Manager):
        def __init__(self) -> None:
            super().__init__()
            self.down = False

        def inspect(self, container_name):
            if self.down:
                raise SandboxError("Docker lifecycle command failed: timed out after 30 seconds")
            return super().inspect(container_name)

        def stop(self, spec, **kwargs):
            if self.stop_count == 0:
                self.stop_count += 1
                self.down = True
                raise SandboxError("Docker lifecycle command failed: timed out")
            return super().stop(spec, **kwargs)

    manager = DaemonDown()
    supervisor = hooked_supervisor(manager)
    supervisor.register_manifest(_spec(), _members())

    with pytest.raises(SandboxError, match="timed out"):
        supervisor.stop_if_idle("athr_source", generation=1)
    manager.down = False

    group = supervisor.state.members["athr_source"]
    assert group.life.container_lost is False
    assert group.life.stop is None
    # The next listing finishes the stop.
    assert group.life.unfinished_stop is StopCheckpoint.TAKE
    assert {row.context_status for row in supervisor.list()} == {"live"}
    assert manager.items[_spec().container_name].running is False
    assert group.life.unfinished_stop is None


def test_a_group_lost_in_a_failed_stop_is_never_armed_to_stop_again():
    """A container that really went away during its stop leaves a lost group, not an idle one."""
    now = 100.0

    class VanishOnStop(_Manager):
        def stop(self, spec, **kwargs):
            if spec.sandbox_id == _spec().sandbox_id:
                # Docker now answers "no such container" for it.
                self.items.pop(spec.container_name)
                raise SandboxError("docker stop failed")
            return super().stop(spec, **kwargs)

    manager = VanishOnStop()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: now)
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(_spec(), _members())
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    with pytest.raises(SandboxError, match="docker stop failed"):
        supervisor.stop_if_idle("athr_source", generation=1)
    lost = supervisor.state.members["athr_source"]
    assert lost.life.container_lost is True
    assert lost.idle_deadline is None
    token, _ = supervisor.operation_opened(other.thread_id)
    supervisor.operation_closed(other.thread_id, token)
    now = 1000.0

    assert [row.thread_id for row in supervisor.sweep()] == [other.thread_id]
    assert manager.items[other.container_name].running is False


def test_one_group_the_sweep_cannot_stop_does_not_hold_up_the_others(caplog):
    now = 100.0
    unsafe = "https://daemon.invalid/stop?token=sweep-secret"

    class StopFails(_Manager):
        def stop(self, spec, **kwargs):
            if spec.sandbox_id == _spec().sandbox_id:
                raise SandboxError(f"docker stop failed: {unsafe}")
            return super().stop(spec, **kwargs)

    manager = StopFails()
    supervisor = hooked_supervisor(manager, idle_timeout_s=30, clock=lambda: now)
    other = replace(_spec(), thread_id="athr_other", sandbox_id="asbx_other")
    supervisor.register_manifest(_spec(), _members())
    supervisor.register_manifest(other, [replace(_members()[0], thread_id=other.thread_id)])
    for thread_id in ("athr_source", other.thread_id):
        token, _ = supervisor.operation_opened(thread_id)
        supervisor.operation_closed(thread_id, token)
    now = 1000.0

    with caplog.at_level(logging.WARNING):
        stopped = supervisor.sweep()

    assert [row.thread_id for row in stopped] == [other.thread_id]
    assert manager.items[_spec().container_name].running is True
    assert manager.items[other.container_name].running is False
    assert any(
        getattr(record, "event", None) == "shared_chat_idle_stop_failed"
        and getattr(record, "error_type", None) == "SandboxError"
        for record in caplog.records
    )
    assert unsafe not in caplog.text


def _shutdown_group(
    *, events: list[str], fail_transport_close: bool = False
) -> tuple[_Manager, SharedChatSessionSupervisor]:
    manager = _Manager()
    factory = _TransportFactory()
    original_stop = manager.stop

    def stop(
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str | None = None,
        release_networks: bool = True,
    ) -> ChatSandboxInspection:
        events.append("stop:release" if release_networks else "stop:retain")
        return original_stop(
            spec,
            expected_container_id=expected_container_id,
            release_networks=release_networks,
        )

    manager.stop = stop  # type: ignore[method-assign]

    def noted(event: str, *, running: bool):
        def hook(_spec, inspection, *_members) -> None:
            assert inspection.running is running
            events.append(event)

        return hook

    supervisor = hooked_supervisor(
        manager,
        transport_factory=factory,
        owe_checkpoint=noted("owe", running=True),
        drop_checkpoint=noted("drop", running=True),
        stopped=noted("checkpoint", running=False),
    )
    supervisor.register_manifest(_spec(), _members())
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id="native-source", slot=0),
    )
    supervisor.settle(
        "athr_source",
        lease.token,
        job_id="ajob_source",
        context_status="live",
    )
    peer_lease = supervisor.acquire(
        _spec(),
        thread_id="athr_peer",
        owner="attempt:2",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
        expected_container_id="container-shared",
    )
    supervisor.ensure_resident(
        "athr_peer",
        peer_lease.token,
        _launch("athr_peer", native_session_id="native-peer", slot=1),
    )
    supervisor.settle(
        "athr_peer",
        peer_lease.token,
        job_id="ajob_peer",
        context_status="live",
    )
    for index, transport in enumerate(factory.transports):

        def close_transport(
            *,
            _index: int = index,
            _transport: _Transport = transport,
        ) -> None:
            events.append(f"transport.close:{_index}")
            if fail_transport_close and _index == 0:
                raise RuntimeError("native flush failed")
            _transport.alive = False

        transport.close = close_transport  # type: ignore[method-assign]
    return manager, supervisor


@pytest.mark.parametrize("flushes", [True, False])
def test_a_stop_takes_a_checkpoint_only_if_every_chats_own_history_was_flushed(
    flushes: bool, caplog: pytest.LogCaptureFixture
) -> None:
    events: list[str] = []
    manager, supervisor = _shutdown_group(events=events, fail_transport_close=not flushes)

    supervisor.quiesce()
    supervisor.stop_all_for_shutdown()

    # What the run would have owed is dropped before Docker stops the container.
    assert events == [
        "transport.close:0",
        "transport.close:1",
        *(["owe", "stop:retain", "checkpoint"] if flushes else ["drop", "stop:retain"]),
        "stop:release",
    ]
    logged = [getattr(record, "event", None) for record in caplog.records]
    assert ("sandbox_native_history_flush_failed" in logged) is not flushes
    current = manager.items[_spec().container_name]
    assert current.running is False
    assert current.networks == ()
    assert supervisor.state.members["athr_source"].life.unfinished_stop is None
    supervisor.operation_opened("athr_source")


def test_a_stop_that_docker_refused_after_a_failed_flush_keeps_the_group_shut() -> None:
    events: list[str] = []
    manager, supervisor = _shutdown_group(events=events, fail_transport_close=True)
    original_stop = manager.stop

    def fail_stop(*_args, **_kwargs):
        events.append("stop:failed")
        raise SandboxError("docker stop failed")

    manager.stop = fail_stop  # type: ignore[method-assign]
    with pytest.raises(SandboxError, match="shutdown stop operation"):
        supervisor.stop_all_for_shutdown()

    assert events[-2:] == ["drop", "stop:failed"]
    with pytest.raises(SessionBusy, match="stop is not finished"):
        supervisor.operation_opened("athr_source")
    with pytest.raises(SessionBusy, match="stop is not finished"):
        supervisor.terminal_opened("athr_source")

    # Once Docker stops it, the stop ends, still without a checkpoint.
    manager.stop = original_stop  # type: ignore[method-assign]
    supervisor.stop_all_for_shutdown()
    assert events[-2:] == ["stop:retain", "stop:release"]
    assert manager.items[_spec().container_name].running is False
    assert manager.items[_spec().container_name].networks == ()
    assert supervisor.state.members["athr_source"].life.unfinished_stop is None


def test_network_guard_stops_a_group_whose_earlier_stop_docker_refused() -> None:
    events: list[str] = []
    manager, supervisor = _shutdown_group(
        events=events,
        fail_transport_close=True,
    )
    original_stop = manager.stop

    def fail_stop(*_args, **_kwargs):
        raise SandboxError("docker stop failed")

    manager.stop = fail_stop  # type: ignore[method-assign]
    with pytest.raises(SandboxError, match="shutdown stop operation"):
        supervisor.stop_all_for_shutdown()
    assert manager.items[_spec().container_name].running is True

    manager.stop = original_stop  # type: ignore[method-assign]
    manager.host_rule_failures = 2
    stopped = supervisor.guard_network().stopped

    assert [item.thread_id for item in stopped] == ["athr_source"]
    current = manager.items[_spec().container_name]
    assert current.running is False
    assert current.networks == ()
    assert supervisor.state.members["athr_source"].life.unfinished_stop is None


@pytest.mark.parametrize("earlier_stop_lost", [True])
def test_network_guard_stops_every_group_before_the_first_checkpoint_is_stored(
    earlier_stop_lost: bool,
) -> None:
    """The guard stops every group before the first checkpoint is stored."""
    manager = _Manager()
    first = _spec()
    second = replace(first, thread_id="athr_other", sandbox_id="asbx_other")
    manager.items[first.container_name] = manager._inspection(first, running=True)
    manager.items[second.container_name] = manager._inspection(second, running=True)
    first_checkpoint_entered = threading.Event()
    release_first_checkpoint = threading.Event()
    checkpointed: list[str] = []

    def checkpoint(spec, _inspection, _members) -> None:
        if spec.sandbox_id == first.sandbox_id:
            first_checkpoint_entered.set()
            assert release_first_checkpoint.wait(timeout=60)
        checkpointed.append(spec.sandbox_id)

    supervisor = hooked_supervisor(manager, stopped=checkpoint)
    supervisor.register_manifest(
        first,
        _members(),
        expected_container_id="container-shared",
    )
    supervisor.register_manifest(
        second,
        [replace(_members()[0], thread_id="athr_other", resident_slot_id=0)],
        expected_container_id="container-shared",
    )
    if earlier_stop_lost:
        original_stop = manager.stop
        fail_first_stop = True

        def stop(spec, **kwargs):
            nonlocal fail_first_stop
            if spec.sandbox_id == first.sandbox_id and fail_first_stop:
                fail_first_stop = False
                raise SandboxError("docker stop response lost")
            return original_stop(spec, **kwargs)

        manager.stop = stop  # type: ignore[method-assign]
        with pytest.raises(SandboxError, match="docker stop response lost"):
            supervisor.stop_if_idle(first.thread_id, generation=first.generation)
        assert manager.items[first.container_name].running is True

    manager.host_rule_failures = 2
    stopped: list[SharedSessionDescriptor] = []
    errors: list[BaseException] = []

    def guard() -> None:
        try:
            stopped.extend(supervisor.guard_network().stopped)
        except BaseException as exc:  # pragma: no cover - asserted below
            errors.append(exc)

    guarding = threading.Thread(target=guard)
    guarding.start()
    assert first_checkpoint_entered.wait(timeout=30)
    try:
        assert manager.items[first.container_name].running is False
        assert manager.items[second.container_name].running is False
        assert manager.items[first.container_name].networks == ("agent-net",)
        assert manager.items[second.container_name].networks == ("agent-net",)
    finally:
        release_first_checkpoint.set()
        guarding.join(timeout=30)

    assert not guarding.is_alive()
    assert errors == []
    assert {item.sandbox_id for item in stopped} == {"asbx_shared", "asbx_other"}
    assert checkpointed == ["asbx_shared", "asbx_other"]
    assert manager.items[first.container_name].networks == ()
    assert manager.items[second.container_name].networks == ()


class _BlockingStartManager(_Manager):
    def __init__(self) -> None:
        super().__init__()
        self.block_start = False
        self.start_entered = threading.Event()
        self.start_release = threading.Event()

    def start(self, spec, **kwargs):
        current = self.items[spec.container_name]
        if self.block_start and not current.running:
            self.start_entered.set()
            assert self.start_release.wait(timeout=60)
        return super().start(spec, **kwargs)
