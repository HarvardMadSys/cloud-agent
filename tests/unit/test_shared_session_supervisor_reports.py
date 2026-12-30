"""What a shared session's supervisor reports of a start, and of the resources of a turn."""

from __future__ import annotations

from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import sample_and_checkpoint
from tests.unit.test_shared_session_supervisor import (
    SharedMemberManifest,
    SimpleNamespace,
    _launch,
    _Manager,
    _members,
    _spec,
    _TransportFactory,
    pytest,
    replace,
)

from cloud_agent_host.container.sandbox import KATA_RUNTIME
from cloud_agent_host.observe.tool_windows import ToolMark


def test_shared_claude_turn_fences_and_returns_exact_tool_marks():
    """The supervisor must carry the retained hook slice to the sandbox manager."""

    class Manager(_Manager):
        def tool_mark_reader(self, _spec):
            self.events.append(("marks-begin",))

            def read():
                self.events.append(("marks-finish",))
                return [ToolMark(10.0, "pre", "toolu_1"), ToolMark(10.1, "post", "toolu_1")]

            return SimpleNamespace(read=read)

    manager = Manager()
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

    turn = supervisor.start_turn(
        "athr_source",
        lease.token,
        prompt="work",
        model="glm-5.1",
        reasoning_effort=None,
    )
    telemetry = supervisor.complete_turn("athr_source", lease.token, turn)

    assert telemetry.tool_marks == (
        ToolMark(10.0, "pre", "toolu_1"),
        ToolMark(10.1, "post", "toolu_1"),
    )
    # The census and the tool-mark fence are armed side by side, so either may
    # be recorded first; both come before the marks are read back and before
    # the turn's new processes are reaped.
    assert sorted(manager.events[-5:-3]) == [("census", 0), ("marks-begin",)]
    assert manager.events[-3:] == [
        ("marks-finish",),
        ("reap-except", 0, ((41, 400),)),
        ("normalize", 0),
    ]


def test_the_census_has_its_own_clock_and_honours_its_own_interval():
    """The census must not depend on the turn emitting events."""
    manager = _Manager()
    manager.backend.runtime = KATA_RUNTIME
    supervisor = hooked_supervisor(
        manager,
        transport_factory=_TransportFactory(),
        window_sample_interval_s=10.0,
    )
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
    # The sampler thread is started with the supervisor; stop it so this test
    # drives the tick itself and asserts the interval deterministically.
    supervisor._stop.set()
    if supervisor._sampler_thread is not None:
        supervisor._sampler_thread.join(timeout=30)

    supervisor.start_turn(
        "athr_source",
        lease.token,
        prompt="work",
        model="glm-5.1",
        reasoning_effort=None,
    )
    registered = [event for event in manager.events if event[0] == "member-window"]
    assert registered[-1] == ("member-window", "register")

    assert supervisor.sample_open_windows() == 1
    sampled = [event for event in manager.events if event[0] == "member-window"]
    assert sampled[-1] == ("member-window", "sample")

    # Within the interval nothing more is due, so the period is the census's
    # own property rather than however often a caller happens to ask.
    assert supervisor.sample_open_windows() == 0
    assert [event for event in manager.events if event[0] == "member-window"] == sampled


def test_a_member_without_an_open_window_is_never_censused():
    """Nothing is measured for a member that is not running a turn."""
    manager = _Manager()
    manager.backend.runtime = KATA_RUNTIME
    supervisor = hooked_supervisor(
        manager,
        transport_factory=_TransportFactory(),
        window_sample_interval_s=10.0,
    )
    supervisor._stop.set()

    assert supervisor.sample_open_windows() == 0
    assert [event for event in manager.events if event[0] == "member-window"] == []


def test_the_final_report_sequence_stays_above_every_checkpoint():
    """A checkpoint produced while the turn closes must not block the final."""
    manager = _Manager()
    manager.backend.runtime = KATA_RUNTIME
    supervisor = hooked_supervisor(
        manager,
        transport_factory=_TransportFactory(),
        window_sample_interval_s=10.0,
        checkpoint_interval_s=0.0,
    )
    lease = supervisor.acquire(
        replace(_spec(), cpu_limit="0.5"),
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
    supervisor._stop.set()
    if supervisor._sampler_thread is not None:
        supervisor._sampler_thread.join(timeout=30)

    turn = supervisor.start_turn(
        "athr_source",
        lease.token,
        prompt="work",
        model="glm-5.1",
        reasoning_effort=None,
    )
    # A later configuration must never relabel an already-open measurement.
    group = supervisor.state.members["athr_source"]
    group.spec = replace(group.spec, cpu_limit="4")
    assert supervisor.take_reported_checkpoint("athr_source", turn) is None
    sample_and_checkpoint(supervisor)
    pending = supervisor.take_reported_checkpoint("athr_source", turn)
    assert pending is not None and pending["state"] == "collecting"
    assert pending["cpu"]["capacity_cores"] == 0.5
    # Taking it is what makes forwarding happen once rather than repeatedly.
    assert supervisor.take_reported_checkpoint("athr_source", turn) is None
    sequences = [pending["report_seq"]]
    for _ in range(2):
        sample_and_checkpoint(supervisor)
        checkpoint = supervisor.take_reported_checkpoint("athr_source", turn)
        if checkpoint is not None:
            sequences.append(checkpoint["report_seq"])
            assert checkpoint["cpu"]["capacity_cores"] == 0.5
            # Taking it is what makes forwarding happen once rather than repeatedly.
            assert supervisor.take_reported_checkpoint("athr_source", turn) is None
    telemetry = supervisor.complete_turn("athr_source", lease.token, turn)

    assert telemetry.turn_resources is not None
    assert telemetry.turn_resources["report_seq"] > max(sequences)

    assert telemetry.turn_resources["cpu"]["capacity_cores"] == 0.5


@pytest.mark.parametrize(
    ("pre_existing", "running", "expected"),
    [
        # No container yet: this activation pays for creating it.
        (False, None, "create"),
        # It exists and is stopped: this activation starts it.
        (True, False, "start"),
        # It exists and is running: this activation only attaches to it.
        (True, True, "reuse"),
    ],
)
def test_acquire_reports_what_it_did_to_the_container(pre_existing, running, expected):
    """The four startup paths differ by the action, and only the call knows it."""
    manager = _Manager()
    spec = _spec()
    if pre_existing:
        manager.items[spec.container_name] = manager._inspection(spec, running=running)
    supervisor = hooked_supervisor(manager)

    lease = supervisor.acquire(
        spec,
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )

    assert lease.container_action == expected
    if expected == "create":
        # The fake manager, like the real one, starts what it just created:
        # the stronger fact must survive.
        assert manager.starts == [spec.container_name]


def test_ensure_resident_reports_a_reopened_native_session():
    """Reopening a retained native session is a resume, not a fresh CLI."""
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

    descriptor = supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id=None, slot=0),
    )

    # The retained member owns the locator, so an omitted field still resumes
    # the exact session rather than starting a fresh chat.
    assert descriptor.resident_action == "resume"


def test_ensure_resident_reports_a_first_process_as_new():
    """A member with no session to resume starts a new CLI."""
    manager = _Manager()
    factory = _TransportFactory()
    supervisor = hooked_supervisor(manager, transport_factory=factory)
    fresh = [
        SharedMemberManifest(
            thread_id="athr_source",
            native_session_id=None,
            context_status="new",
            resident_slot_id=0,
            last_settled_job_id=None,
        )
    ]
    lease = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=False,
        manifest=fresh,
    )

    descriptor = supervisor.ensure_resident(
        "athr_source",
        lease.token,
        _launch("athr_source", native_session_id=None, slot=0),
    )

    assert descriptor.resident_action == "new"


def test_ensure_resident_reports_reuse_for_a_hot_process():
    """The same live process accepting another turn is a reuse, not a start."""
    manager = _Manager()
    factory = _TransportFactory()
    supervisor = hooked_supervisor(manager, transport_factory=factory)
    launch = _launch("athr_source", native_session_id="native-source", slot=0)
    first = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:1",
        activation_generation=1,
        has_settled_context=True,
        manifest=_members(),
    )
    assert (
        supervisor.ensure_resident("athr_source", first.token, launch).resident_action == "resume"
    )
    supervisor.settle("athr_source", first.token, job_id="ajob_source", context_status="restored")

    second = supervisor.acquire(
        _spec(),
        thread_id="athr_source",
        owner="attempt:2",
        activation_generation=2,
        has_settled_context=True,
        manifest=_members(),
    )
    descriptor = supervisor.ensure_resident("athr_source", second.token, launch)

    assert descriptor.resident_action == "reuse"
    assert len(factory.opened) == 1
