"""Why a turn could not borrow its chat's live CLI process, and what the record keeps."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.process_state import flush_profiling_sink
from tests.support.sandbox_manager_stand_ins import (
    SharedSupervisor,
    manager_app,
    session_descriptor,
)
from tests.support.turn_outcomes import completed_turn
from tests.unit.test_agent_runner import (  # noqa: F401 - the autouse pytest fixture
    _configure_host,
    _enable_profiling,
    _probe_then_replace,
    _profiled_measurement,
    _reset_profiling_cache,
    _run_shared_boundary_case,
)
from tests.unit.test_agent_sandbox_manager import _resident_launch, _runner_client
from tests.unit.test_shared_session_supervisor import (
    _launch,
    _Manager,
    _members,
    _spec,
    _TransportFactory,
)

from cloud_agent_host import resident_probe
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.turn import shared_live_attempt
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.model_connections import ModelConnectionAccess
from cloud_agent_shared.profiling.schema import ENV_PROFILING_SINK


@pytest.mark.parametrize("borrow_only", [True], ids=["probe"])
@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"model": "glm-5.2"}, "(differs: model)"),
        ({"residency_generation": 9}, "(differs: residency_generation)"),
    ],
)
def test_a_refused_probe_names_what_differs_without_its_value(change, reason, borrow_only):
    """A credential-less probe that cannot borrow the live process says why."""
    supervisor = hooked_supervisor(_Manager(), transport_factory=_TransportFactory())
    first = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor.ensure_resident("athr_source", first.token, launch)
    supervisor.settle("athr_source", first.token, job_id="ajob_source", context_status="live")
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )

    with pytest.raises(SandboxError, match="requires a renewable credential") as refused:
        supervisor.ensure_resident(
            "athr_source",
            lease.token,
            replace(launch, credential=None, **change),
            borrow_only=borrow_only,
        )

    message = str(refused.value)
    assert message.endswith(reason)
    assert "glm-5.2" not in message
    assert "provider-key" not in message


def _signed_in(launch):
    """The same member on its owner's own Claude sign-in: no key, relay or translation."""
    access = ModelConnectionAccess(
        connection_id="sub_claude-code",
        revision=1,
        base_url="https://api.anthropic.com",
        protocol="anthropic_messages",
        subscription=True,
    )
    return replace(launch, credential="", **access.launch_fields())


def _settled_member(factory, launch):
    """A supervisor whose member settled a turn on ``launch``, and the next turn's lease."""
    supervisor = hooked_supervisor(_Manager(), transport_factory=factory)
    lease = None
    for generation in (1, 2):
        lease = supervisor.acquire(
            _spec(),
            thread_id="athr_source",
            owner=f"attempt:{generation}",
            activation_generation=generation,
            has_settled_context=True,
            manifest=_members(),
        )
        if generation == 1:
            supervisor.ensure_resident("athr_source", lease.token, launch)
            supervisor.settle(
                "athr_source", lease.token, job_id="ajob_source", context_status="live"
            )
    return supervisor, lease


def test_a_grant_on_its_owners_own_sign_in_replaces_the_process_a_probe_could_not_borrow():
    """Neither carries a key, so only the probe's own mark tells the two apart."""
    factory = _TransportFactory()
    launch = _signed_in(_launch("athr_source", native_session_id="native-source", slot=0))
    supervisor, lease = _settled_member(factory, launch)
    switched = replace(launch, model="sonnet")

    with pytest.raises(SandboxError, match=r"\(differs: model\)$"):
        supervisor.ensure_resident(
            "athr_source", lease.token, replace(switched, credential=None), borrow_only=True
        )
    assert len(factory.opened) == 1
    assert factory.transports[0].alive

    granted = replace(switched, residency_generation=launch.residency_generation + 1)
    descriptor = supervisor.ensure_resident("athr_source", lease.token, granted)

    assert descriptor.resident_action == "resume"
    assert [opened.model for opened in factory.opened] == [launch.model, "sonnet"]
    assert not factory.opened[1].credential
    assert not factory.transports[0].alive
    assert factory.transports[1].alive


@pytest.mark.parametrize("signed_in", [True], ids=["sign-in"])
def test_a_probe_never_opens_a_process_in_place_of_one_that_died(signed_in):
    """It carries none of the residency's credentials, so the process would run without them."""
    factory = _TransportFactory()
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    launch = _signed_in(launch) if signed_in else launch
    supervisor, lease = _settled_member(factory, launch)
    factory.transports[0].close()

    with pytest.raises(SandboxError, match="no live resident process to borrow"):
        supervisor.ensure_resident(
            "athr_source", lease.token, replace(launch, credential=None), borrow_only=True
        )
    assert len(factory.opened) == 1


@pytest.mark.parametrize(
    ("message", "differs"),
    [
        # Free text that is not the field list stays out of the record.
        ("member resident transport is not live: secret-token-123", "other"),
    ],
)
def test_a_refused_probe_records_why_the_live_process_was_not_reused(
    monkeypatch, tmp_path, message, differs
):
    """A probe that keeps failing turns follow-ups into restarts; the record says why."""
    _configure_host(monkeypatch)
    sink = tmp_path / "startup.jsonl"
    _enable_profiling(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    measurement = _profiled_measurement()
    assert measurement is not None

    def configure(control, supervisor, _finish):
        _probe_then_replace(control, supervisor, residency={})
        answer = supervisor.ensure_shared_resident.side_effect

        def refuse_first(*args, **kwargs):
            if supervisor.ensure_shared_resident.call_count == 1:
                raise SandboxManagerError(503, message)
            return answer(*args, **kwargs)

        supervisor.ensure_shared_resident.side_effect = refuse_first

        def stream(**kwargs):
            operation_profiling.finish(kwargs.get("measurement"), outcome="dispatched")
            return completed_turn()

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)

    result, _control, supervisor, _finish = _run_shared_boundary_case(
        monkeypatch,
        code=0,
        frame={"kind": "result", "status": "completed", "exit_code": 0},
        runtime_id="claude-code",
        configure=configure,
        measurement=measurement,
        container_action="reuse",
        resident_action="resume",
    )

    assert result == 0
    assert supervisor.ensure_shared_resident.call_count == 2
    flush_profiling_sink()
    record = json.loads(sink.read_text().splitlines()[0])
    facts = record["facts"]
    assert facts["startup_path"] == "resume_running"
    assert facts["resident_probe"] == "refused"
    assert facts["resident_probe_status"] == 503
    assert facts["resident_probe_differs"] == differs
    assert facts["resident_probe_us"] >= 0
    assert "secret-token-123" not in json.dumps(record)


def test_an_accepted_probe_is_recorded_as_accepted(monkeypatch, tmp_path):
    _configure_host(monkeypatch)
    sink = tmp_path / "startup.jsonl"
    _enable_profiling(monkeypatch)
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    measurement = _profiled_measurement()
    assert measurement is not None

    def configure(_control, _supervisor, _finish):
        def stream(**kwargs):
            operation_profiling.finish(kwargs.get("measurement"), outcome="dispatched")
            return completed_turn()

        monkeypatch.setattr(shared_live_attempt, "_stream_shared_agent_turn", stream)

    result, *_ = _run_shared_boundary_case(
        monkeypatch,
        code=0,
        frame={"kind": "result", "status": "completed", "exit_code": 0},
        runtime_id="claude-code",
        configure=configure,
        measurement=measurement,
        container_action="reuse",
        resident_action="reuse",
    )

    assert result == 0
    flush_profiling_sink()
    facts = json.loads(sink.read_text().splitlines()[0])["facts"]
    assert facts["resident_probe"] == "accepted"
    assert "resident_probe_differs" not in facts


def test_probe_lease_state_keeps_to_a_known_vocabulary():
    assert resident_probe.probe_lease_state("restarting") == "restarting"
    assert resident_probe.probe_lease_state(None) == "absent"
    assert resident_probe.probe_lease_state("x" * 50) == "other"


def test_a_probe_reaches_the_supervisor_as_one_that_may_only_borrow():
    asked = []

    class RecordingSupervisor(SharedSupervisor):
        def ensure_resident(
            self, thread_id, token, launch, profiling=None, *, borrow_only=False, stages=None
        ):
            asked.append(borrow_only)
            return session_descriptor(thread_id)

    client = _runner_client(manager_app(RecordingSupervisor()))
    try:
        client.ensure_shared_resident(
            "athr_source", token="lease", launch=_resident_launch(), borrow_only=True
        )
        client.ensure_shared_resident("athr_source", token="lease", launch=_resident_launch())
    finally:
        client.close()

    assert asked == [True, False]


def test_only_a_probes_answer_names_what_the_live_process_was_started_with():
    """Its turn masks those values; a launch that opens a process brought its own."""
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor, lease = _settled_member(_TransportFactory(), launch)
    client = _runner_client(manager_app(supervisor))
    try:
        probed = client.ensure_shared_resident(
            "athr_source",
            token=lease.token,
            launch=replace(launch, credential=None),
            borrow_only=True,
        )
        opened = client.ensure_shared_resident(
            "athr_source", token=lease.token, launch=replace(launch, model="glm-5.2")
        )
    finally:
        client.close()

    assert (probed["resident_action"], opened["resident_action"]) == ("reuse", "resume")
    assert probed["launch_secrets"] == {"inference_credential": launch.credential}
    assert launch.credential not in json.dumps(opened)
    with pytest.raises(SessionLeaseLost):
        supervisor.borrowed_secrets("athr_source", "another turn's")


def test_a_runner_probes_as_a_borrower_and_opens_only_with_the_new_grant(monkeypatch):
    """The probe may only borrow; the launch holding the new residency grant may open."""
    _configure_host(monkeypatch)
    _result, _control, supervisor, _finish = _run_shared_boundary_case(
        monkeypatch,
        0,
        None,
        "claude-code",
        configure=lambda control, supervisor, _finish: _probe_then_replace(
            control, supervisor, residency={}
        ),
    )

    calls = supervisor.ensure_shared_resident.mock_calls
    assert [call.kwargs.get("borrow_only", False) for call in calls] == [True, False]
    assert calls[0].kwargs["launch"].credential is None
    assert calls[1].kwargs["launch"].credential == "provider-key-2"


@pytest.mark.parametrize(("status", "lost"), [(410, True), (503, False)])
def test_a_refused_start_loses_the_chat_only_when_its_session_is_gone(monkeypatch, status, lost):
    refusal = SandboxManagerError(
        status, "Grok Build no longer has this chat's session", owner_readable=True
    )

    def configure(control, supervisor, _finish):
        _probe_then_replace(control, supervisor, residency={})
        supervisor.ensure_shared_resident.side_effect = refusal

    _, control, _, finish = _run_shared_boundary_case(
        monkeypatch, 0, None, "claude-code", configure=configure
    )

    control.admit_chat_turn.assert_not_called()
    assert control.abandon_chat_sandbox.call_args.kwargs["lost"] is lost
    assert finish.call_args.args[:2] == ("failed", refusal.message)
