"""Borrowing a chat's live CLI process for its next turn, and why one cannot be borrowed."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.sandbox_manager_stand_ins import (
    SharedSupervisor,
    manager_app,
    session_descriptor,
)
from tests.unit.test_agent_runner import (
    _configure_host,
    _probe_then_replace,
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

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_shared.logging_utils import JsonLogFormatter
from cloud_agent_shared.model_connections import ModelConnectionAccess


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


def _reuses_refused(caplog):
    """The lines about a live process that could not serve its chat's next turn."""
    event = "shared_member_process_not_reused"
    return [record for record in caplog.records if getattr(record, "event", None) == event]


@pytest.mark.parametrize(
    ("change", "takes_a_turn", "differs"),
    [
        ({"model": "glm-5.2"}, True, ["model"]),
        ({"mcp_server_ids": ("docs",), "mcp_credential": "mcp-secret"}, True, ["mcp"]),
        (
            {"model": "glm-5.2", "residency_generation": 9},
            True,
            ["model", "residency_generation"],
        ),
        ({}, False, []),
    ],
    ids=["model", "a credential", "two fields", "no field"],
)
def test_the_log_names_what_kept_a_live_process_from_the_next_turn(
    caplog, change, takes_a_turn, differs
):
    """The refusal costs the turn a process restart, and only this line says why."""
    factory = _TransportFactory()
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    supervisor, lease = _settled_member(factory, launch)
    factory.transports[0].reserve = lambda: takes_a_turn
    caplog.set_level("INFO")

    with pytest.raises(SandboxError, match="requires a renewable credential"):
        supervisor.ensure_resident(
            "athr_source",
            lease.token,
            replace(launch, credential=None, **change),
            borrow_only=True,
        )

    (line,) = _reuses_refused(caplog)
    assert line.differs == differs
    assert (line.thread_id, line.resident_slot_id, line.activation_generation) == (
        "athr_source",
        0,
        2,
    )
    written = JsonLogFormatter().format(line)
    assert not [value for value in ("glm-5", "provider-key", "mcp-secret") if value in written]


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
def test_a_probe_never_opens_a_process_in_place_of_one_that_died(signed_in, caplog):
    """It carries none of the residency's credentials, so the process would run without them."""
    caplog.set_level("INFO")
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
    assert _reuses_refused(caplog) == []


def test_a_probe_reaches_the_supervisor_as_one_that_may_only_borrow():
    asked = []

    class RecordingSupervisor(SharedSupervisor):
        def ensure_resident(self, thread_id, token, launch, *, borrow_only=False, stages=None):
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
