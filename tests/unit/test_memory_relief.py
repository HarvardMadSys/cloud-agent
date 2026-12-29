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
from cloud_agent_host.supervisor import memory_relief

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
    monkeypatch.setattr(relief, "_candidates", lambda: found)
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
    server.supervisor._memory.before_start()
    # 1.5 GiB were left. Without the wait every idle sandbox would have been stopped.
    assert server.host.stopped == ["athr_0", "athr_1"]
    assert slow.short(RECLAIM_BYTES) is None
    assert len(waited) == 6
