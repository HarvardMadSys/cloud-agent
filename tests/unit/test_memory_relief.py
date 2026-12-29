"""Idle sandboxes give their memory back when the server runs short of it."""

from __future__ import annotations

import time
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.archive_policy import hooked_supervisor
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import CommandsLeft
from cloud_agent_host.memory_room import RECLAIM_BYTES, MemoryProbe, MemoryRoom
from cloud_agent_host.supervisor import (
    group_environment,
    memory_relief,
    shared_admission_proof,
)
from cloud_agent_host.supervisor.group_history import SERVICES
from cloud_agent_host.supervisor.workspace_history import held_still

if TYPE_CHECKING:
    from collections.abc import Iterator

GIB = 1024**3
#: What each sandbox of these tests holds while it runs.
HELD = GIB


class KataHost(StandInManager):
    """Starts a container as Kata does: past the ``size`` that guests share, the machine dies."""

    def __init__(self, size: int) -> None:
        super().__init__()
        self.size = size
        self.stopped: list[str] = []
        self.unstoppable: set[str] = set()

    @property
    def left(self) -> int:
        return self.size - HELD * sum(item.running for item in self.items.values())

    def add(self, spec: Any) -> None:
        self.items[spec.container_name] = replace(
            self._inspection(spec, running=False), container_id=f"container-{spec.sandbox_id}"
        )

    def start(self, spec: Any, **options: Any) -> Any:
        if self.left < HELD:
            raise SandboxError("chat sandbox could not be started: exited (255)")
        return super().start(spec, **options)

    def stop(self, spec: Any, **options: Any) -> Any:
        if spec.thread_id in self.unstoppable:
            raise SandboxError("docker does not answer")
        if self.items[spec.container_name].running:
            self.stopped.append(spec.thread_id)
        return super().stop(spec, **options)


class Probe(MemoryProbe):
    def __init__(self, host: KataHost) -> None:
        super().__init__(kata=True)
        self.host = host

    def rooms(self) -> list[MemoryRoom]:
        return [MemoryRoom("memory", self.host.left, self.host.size)]


class Server:
    """A supervisor over a :class:`KataHost`, whose chats run one short turn each."""

    def __init__(self, size: int) -> None:
        self.now = 0.0
        self.host = KataHost(size)
        self.transports = StandInTransportFactory()
        self.supervisor = hooked_supervisor(
            self.host,
            transport_factory=self.transports,
            clock=lambda: self.now,
            memory=Probe(self.host),
        )

    def chat(self, name: str, *, left: CommandsLeft = CommandsLeft.NONE) -> None:
        """Run a turn of the chat ``name``, a new one or one that was here before."""
        self.now += 60
        spec = replace(_spec(), thread_id=name, sandbox_id=f"asbx_{name}")
        if spec.container_name not in self.host.items:
            self.host.add(spec)
        supervisor = self.supervisor
        lease = supervisor.acquire(
            spec,
            thread_id=name,
            owner=f"attempt:{self.now}",
            activation_generation=int(self.now),
            has_settled_context=True,
            manifest=[replace(_members()[0], thread_id=name)],
        )
        supervisor.ensure_resident(
            name, lease.token, _launch(name, native_session_id="native-source", slot=0)
        )
        turn = supervisor.start_turn(
            name, lease.token, prompt="hello", model="glm-5.1", reasoning_effort=None
        )
        self.transports.transports[-1].turns[-1].left = left
        supervisor.complete_turn(name, lease.token, turn)
        supervisor.settle(
            name,
            token=lease.token,
            job_id=f"ajob_{self.now}",
            context_status="live",
        )

    def running(self) -> set[str]:
        return {
            group.spec.thread_id
            for group in self.supervisor.state.groups.values()
            if group.inspection.running
        }


@pytest.fixture
def server() -> Iterator[Server]:
    made = Server(8 * GIB)
    yield made
    made.supervisor.close()


def test_chats_go_on_starting_beside_idle_sandboxes(server: Server) -> None:
    """One after another, each done before the next begins, far within the idle timeout."""
    for index in range(20):
        server.chat(f"athr_{index}")
    # Only the starts made room here: no sweep ran. The longest idle went first.
    assert server.host.stopped == [f"athr_{index}" for index in range(len(server.host.stopped))]
    assert server.host.left > 0


def test_a_sweep_stops_one_sandbox_at_a_time_until_enough_is_free(server: Server) -> None:
    for name in ("athr_a", "athr_b", "athr_c", "athr_d", "athr_e"):
        server.chat(name)
    assert server.supervisor.sweep() == []
    server.chat("athr_f")
    # `a` was used again since, so `b` has been idle longest.
    server.chat("athr_a")
    assert [stopped.thread_id for stopped in server.supervisor.sweep()] == ["athr_b"]
    assert [stopped.thread_id for stopped in server.supervisor.sweep()] == ["athr_c"]
    assert server.supervisor.sweep() == []
    assert server.host.left == 4 * GIB
    # It does not begin again at once: a new sandbox fits first.
    server.chat("athr_g")
    assert server.supervisor.sweep() == []
    # A stopped one starts again with its next message.
    server.chat("athr_b")
    assert "athr_b" in server.running()


def test_a_sandbox_that_somebody_or_something_uses_is_left_alone(server: Server) -> None:
    server.chat("athr_command", left=CommandsLeft.ALL)
    server.chat("athr_terminal")
    server.supervisor.terminal_opened("athr_terminal")
    for name in ("athr_a", "athr_b", "athr_c", "athr_d"):
        server.chat(name)
    for _ in range(8):
        server.supervisor.sweep()
    assert server.host.stopped == ["athr_a", "athr_b"]
    server.chat("athr_e")
    server.chat("athr_f")
    for name in ("athr_c", "athr_d", "athr_e", "athr_f"):
        server.supervisor.terminal_opened(name)
    for _ in range(8):
        server.supervisor.sweep()
    assert {"athr_command", "athr_terminal"} <= server.running()
    # The idle timeout still ends it.
    server.now += server.supervisor.idle_timeout_s
    server.supervisor.sweep()
    assert "athr_command" not in server.running()


def test_a_sandbox_used_since_it_was_found_idle_is_not_stopped(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("athr_a", "athr_b", "athr_c", "athr_d", "athr_e", "athr_f"):
        server.chat(name)
    relief = server.supervisor._memory
    found = relief._candidates()
    server.chat("athr_a")
    monkeypatch.setattr(relief, "_candidates", lambda _idle_for: found)
    assert [stopped.thread_id for stopped in server.supervisor.sweep()] == ["athr_b"]


def test_a_sandbox_that_cannot_be_stopped_does_not_keep_the_next_one_running(
    server: Server,
) -> None:
    for name in ("athr_a", "athr_b", "athr_c", "athr_d", "athr_e", "athr_f"):
        server.chat(name)
    server.host.unstoppable.add("athr_a")
    assert [stopped.thread_id for stopped in server.supervisor.sweep()] == ["athr_b"]


def test_a_start_goes_on_when_nothing_can_be_stopped(server: Server) -> None:
    for index in range(7):
        server.chat(f"athr_{index}", left=CommandsLeft.ALL)
    server.chat("athr_last")
    assert server.host.stopped == []
    assert server.host.left == 0


def test_a_start_waits_for_the_memory_of_a_stopped_sandbox(
    server: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A guest's memory comes back a moment after Docker calls its container stopped."""
    for index in range(6):
        server.chat(f"athr_{index}")
    slow = Probe(server.host)
    owed = [0]
    waited: list[float] = []
    stop = server.host.stop

    def stop_slowly(spec: Any, **options: Any) -> Any:
        ran = server.host.items[spec.container_name].running
        answer = stop(spec, **options)
        owed[0] += HELD * ran
        return answer

    def rooms() -> list[MemoryRoom]:
        return [MemoryRoom("memory", server.host.left - owed[0], server.host.size)]

    def sleep(seconds: float) -> None:
        waited.append(seconds)
        if len(waited) % 3 == 0:
            owed[0] = 0

    monkeypatch.setattr(server.host, "stop", stop_slowly)
    monkeypatch.setattr(slow, "rooms", rooms)
    monkeypatch.setattr(server.supervisor._memory, "_probe", slow)
    monkeypatch.setattr(
        memory_relief, "time", SimpleNamespace(monotonic=time.monotonic, sleep=sleep)
    )
    server.host.size -= GIB // 2
    server.supervisor._memory.before_start(None)
    # 1.5 GiB were left. Without the wait every idle sandbox would have been stopped.
    assert server.host.stopped == ["athr_0", "athr_1"]
    assert slow.short(RECLAIM_BYTES) is None
    assert len(waited) == 6


NAMES = ("athr_a", "athr_b", "athr_c", "athr_d", "athr_e", "athr_f")


@pytest.fixture
def short(server: Server) -> Server:
    """A server short of memory whose longest idle chat is ``athr_a``."""
    for name in NAMES:
        server.chat(name)
    server.now += memory_relief.RECENT_S
    return server


def _sweep_after(server: Server, monkeypatch: pytest.MonkeyPatch, owner: Any, step: str) -> None:
    """Sweep once ``step`` of an admission has returned, before the admission takes its hold."""
    real = getattr(owner, step)

    def then_sweep(*args: Any, **options: Any) -> Any:
        answer = real(*args, **options)
        server.supervisor.sweep()
        return answer

    monkeypatch.setattr(owner, step, then_sweep)


def _message(server: Server) -> None:
    server.chat("athr_a")


def _terminal(server: Server) -> None:
    server.supervisor.terminal_opened("athr_a")


def _file_view(server: Server) -> None:
    server.supervisor.operation_opened("athr_a", reads_only=True)


def _hold_still(server: Server) -> None:
    supervisor = server.supervisor
    with held_still(supervisor.state, supervisor._lifecycle, "athr_a", start_seq=None):
        pass


@pytest.mark.parametrize("request_of", [_message, _terminal, _file_view, _hold_still])
def test_a_sandbox_a_request_is_being_admitted_to_is_not_stopped(
    short: Server, monkeypatch: pytest.MonkeyPatch, request_of: Any
) -> None:
    """The longest idle chat is just the one its owner opens again."""
    _sweep_after(short, monkeypatch, short.supervisor._lifecycle, "start_and_prove")
    request_of(short)
    assert short.host.stopped == ["athr_b"]
    assert "athr_a" in short.running()
    assert not short.supervisor.state._admissions


def test_a_file_view_that_needs_no_new_proof_keeps_its_sandbox_too(
    short: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(shared_admission_proof, "standing_network_proof", lambda *_a, **_kw: 1.0)
    group = short.supervisor.state.members["athr_a"]
    group.network_proof = (group.life.generation, 1.0)
    monkeypatch.setattr(short.supervisor._lifecycle, "ensure_running", None)
    _sweep_after(short, monkeypatch, shared_admission_proof, "_standing_proof")
    _file_view(short)
    assert short.host.stopped == ["athr_b"]


def test_a_preparation_an_owner_asked_for_keeps_its_sandbox(
    short: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A terminal opens only after the environment is ready."""
    environment = SimpleNamespace(binding_id="binding", start_script="", skip_start=False)
    monkeypatch.setattr(
        group_environment,
        "ready_boot",
        lambda *_a: short.supervisor.sweep() or {"ready": True},
    )
    short.supervisor.prepare_environment("athr_a", environment, None, start_seq=None)
    short.supervisor.sweep()
    assert "athr_a" in short.running()


def test_an_admission_that_fails_leaves_its_sandbox_idle(
    short: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupted(*_args: Any, **_options: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(short.supervisor._lifecycle, "start_and_prove", interrupted)
    with pytest.raises(KeyboardInterrupt):
        _terminal(short)
    assert [stopped.thread_id for stopped in short.supervisor.sweep()] == ["athr_a"]


def test_a_sweep_leaves_a_sandbox_alone_that_was_just_used(server: Server) -> None:
    for name in NAMES:
        server.chat(name)
    server.now = server.supervisor.state.members["athr_a"].idle_since + memory_relief.RECENT_S - 1
    assert server.supervisor.sweep() == []
    # A start has nothing older to stop, so it takes the longest idle one.
    server.host.size -= int(1.5 * GIB)
    server.supervisor._memory.before_start(None)
    assert server.host.stopped[0] == "athr_a"


class Leak(Probe):
    """Something else takes whatever a stopped sandbox gives back."""

    left = GIB

    def rooms(self) -> list[MemoryRoom]:
        return [
            MemoryRoom("memory", self.left, self.host.size),
            MemoryRoom("another", 8 * GIB, 8 * GIB),
        ]


def test_fewer_and_fewer_sandboxes_are_stopped_when_that_returns_no_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = Server(64 * GIB)
    leak = Leak(server.host)
    monkeypatch.setattr(server.supervisor._memory, "_probe", leak)
    monkeypatch.setattr(memory_relief, "MEMORY_RETURN_S", 0.0)
    monkeypatch.setattr(server.supervisor._lifecycle, "make_room", lambda _wait_until: None)
    for index in range(20):
        server.chat(f"athr_{index}")
    server.now += memory_relief.RECENT_S
    began, stopped_at = server.now, []
    while server.now < began + 500:
        stopped_at += [server.now - began] * len(server.supervisor.sweep())
        server.now += 5
    assert stopped_at == [0, 5, 35, 95, 215, 455]
    # What else holds the memory took more, so it is worth another try.
    assert server.supervisor.sweep() == []
    leak.left -= GIB // 2
    assert len(server.supervisor.sweep()) == 1
    assert server.supervisor.sweep() == []
    # A start waits less long.
    server.now += memory_relief.MAX_START_PAUSE_S
    server.supervisor._memory.before_start(None)
    assert len(server.host.stopped) == len(stopped_at) + 2
    server.supervisor.close()


class Late(Probe):
    """The memory of a stopped sandbox comes back ``delay`` seconds after its stop."""

    def __init__(self, server: Server, delay: float) -> None:
        super().__init__(server.host)
        self.server, self.delay = server, delay
        self.stopped_at: list[float] = []

    def rooms(self) -> list[MemoryRoom]:
        self.stopped_at += [self.server.now] * (len(self.host.stopped) - len(self.stopped_at))
        back = sum(self.server.now >= at + self.delay for at in self.stopped_at)
        return [MemoryRoom("memory", GIB // 2 + back * 300 * 1024**2, 64 * GIB)]


@pytest.mark.parametrize("delay", [0.0, 8.0, 20.0, 60.0])
def test_memory_that_comes_back_late_does_not_keep_the_server_short(
    monkeypatch: pytest.MonkeyPatch, delay: float
) -> None:
    server = Server(64 * GIB)
    monkeypatch.setattr(memory_relief, "MEMORY_RETURN_S", 0.0)
    for index in range(30):
        server.chat(f"athr_{index}")
    monkeypatch.setattr(server.supervisor._memory, "_probe", Late(server, delay))
    server.now += memory_relief.RECENT_S
    # Only the early stops, not the idle timeout.
    for group in server.supervisor.state.groups.values():
        group.idle_deadline = server.now + 10_000
    for _ in range(120):
        server.supervisor.sweep()
        server.now += 5
    assert server.supervisor._memory._probe.short(memory_relief.RECLAIMED_BYTES) is None
    assert len(server.host.stopped) < 20
    server.supervisor.close()


def test_a_later_shortage_begins_without_a_pause(
    short: Server, monkeypatch: pytest.MonkeyPatch
) -> None:
    leak = Leak(short.host)
    monkeypatch.setattr(short.supervisor._memory, "_probe", leak)
    monkeypatch.setattr(memory_relief, "MEMORY_RETURN_S", 0.0)
    assert [len(short.supervisor.sweep()) for _ in range(3)] == [1, 1, 0]
    leak.left = 8 * GIB
    assert short.supervisor.sweep() == []
    leak.left = GIB
    assert len(short.supervisor.sweep()) == 1


def test_memory_that_another_program_takes_after_a_stop_does_not_end_the_stops(
    short: Server,
) -> None:
    """A sandbox that starts between two sweeps takes what the first one's stop returned."""
    short.host.size -= GIB // 2
    assert [stopped.thread_id for stopped in short.supervisor.sweep()] == ["athr_a"]
    short.host.size -= GIB
    for _ in range(4):
        short.now += 5
        short.supervisor.sweep()
    assert short.host.stopped == ["athr_a", "athr_b", "athr_c"]
    short.chat("athr_new")
    assert "athr_new" in short.running()


def test_what_a_start_script_runs_ends_last_and_a_capture_is_waited_for(short: Server) -> None:
    groups = short.supervisor.state.members
    groups["athr_a"].history.opened(SERVICES)
    groups["athr_b"].history.running = True
    short.host.size -= 5 * GIB
    assert [stopped.thread_id for stopped in short.supervisor.sweep()] == ["athr_c"]
    for _ in range(6):
        short.supervisor.sweep()
    assert short.host.stopped == ["athr_c", "athr_d", "athr_e", "athr_f", "athr_a"]


@pytest.mark.parametrize(("left_s", "stops"), [(0.0, 1), (15.0, 1), (None, 3)])
def test_a_start_stops_one_sandbox_however_near_its_deadline_and_then_only_in_time(
    short: Server, monkeypatch: pytest.MonkeyPatch, left_s: float | None, stops: int
) -> None:
    now = [100.0]
    clock = SimpleNamespace(
        monotonic=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s)
    )
    monkeypatch.setattr(memory_relief, "time", clock)
    stop = short.host.stop

    def slow_stop(spec: Any, **options: Any) -> Any:
        now[0] += 6 if spec.thread_id != "athr_a" or left_s is not None else 1
        return stop(spec, **options)

    monkeypatch.setattr(short.host, "stop", slow_stop)
    short.host.size -= 2 * GIB
    short.supervisor._memory.before_start(None if left_s is None else 100.0 + left_s)
    assert len(short.host.stopped) == stops
