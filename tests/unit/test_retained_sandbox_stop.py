"""The stops a host's heartbeats ask for: a few sandboxes at once, each by one request at a time."""

from __future__ import annotations

import threading
import time
from collections import Counter
from typing import TYPE_CHECKING, Any

import pytest

from cloud_agent_host.service import retained_sandbox_stop
from cloud_agent_host.service.retained_sandbox_stop import RetainedSandboxStopWorker

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def _stop(thread_id: str, *, activation: int = 1) -> dict[str, Any]:
    return {"thread_id": thread_id, "generation": 1, "activation_generation": activation}


def _until(condition: Callable[[], bool]) -> bool:
    deadline = time.monotonic() + 10
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.005)
    return condition()


class _SlowStops:
    """Stops that wait until their sandbox is released, or every one is."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.running: Counter[str] = Counter()
        self.begun: list[tuple[str, int]] = []
        self.most_of_one = 0
        self.released: set[str] = set()
        self.all_released = threading.Event()
        self.worker = RetainedSandboxStopWorker(self.apply)

    def apply(self, commands: list[dict[str, Any]]) -> None:
        for command in commands:
            thread_id = command["thread_id"]
            with self.lock:
                self.begun.append((thread_id, command["activation_generation"]))
                self.running[thread_id] += 1
                self.most_of_one = max(self.most_of_one, self.running[thread_id])
            while thread_id not in self.released and not self.all_released.wait(0.005):
                pass
            with self.lock:
                self.running[thread_id] -= 1


@pytest.fixture
def stops() -> Iterator[_SlowStops]:
    slow = _SlowStops()
    yield slow
    slow.all_released.set()
    slow.worker.close()


def test_a_slow_stop_holds_up_no_other_sandbox(stops):
    stops.worker.submit([_stop("athr_slow")])
    assert _until(lambda: stops.running["athr_slow"] == 1)
    stops.released.update({"athr_b", "athr_c"})

    stops.worker.submit([_stop("athr_b"), _stop("athr_c")])

    assert _until(lambda: {name for name, _ in stops.begun} == {"athr_slow", "athr_b", "athr_c"})
    assert stops.running["athr_slow"] == 1


def test_only_a_few_sandboxes_stop_at_once(stops):
    at_once = retained_sandbox_stop._RETAINED_STOPS_AT_ONCE
    names = [f"athr_{number}" for number in range(at_once + 2)]

    stops.worker.submit([_stop(name) for name in names])

    assert _until(lambda: len(stops.begun) == at_once)
    time.sleep(0.05)
    assert len(stops.begun) == at_once
    stops.released.add(names[0])
    assert _until(lambda: len(stops.begun) == at_once + 1)
    assert stops.begun[-1][0] == names[at_once], "the oldest that waits comes next"


def test_one_sandbox_is_stopped_by_one_request_at_a_time(stops):
    stops.worker.submit([_stop("athr_a"), _stop("athr_a", activation=2), _stop("athr_b")])
    assert _until(lambda: len(stops.begun) == 2)
    # A heartbeat repeats what has not ended.
    stops.worker.submit([_stop("athr_a"), _stop("athr_a", activation=2)])
    assert sorted(stops.begun) == [("athr_a", 1), ("athr_b", 1)]

    stops.released.add("athr_a")

    assert _until(lambda: len(stops.begun) == 3)
    assert stops.begun[-1] == ("athr_a", 2)
    assert stops.most_of_one == 1


def test_a_stop_that_fails_lets_the_next_one_run():
    applied: list[str] = []

    def apply(commands: list[dict[str, Any]]) -> None:
        applied.append(commands[0]["thread_id"])
        raise RuntimeError("docker is busy")

    worker = RetainedSandboxStopWorker(apply)
    names = [f"athr_{number}" for number in range(10)]
    worker.submit([_stop(name) for name in names])
    assert _until(lambda: sorted(applied) == names)
    worker.submit([_stop("athr_0")])
    assert _until(lambda: applied.count("athr_0") == 2)
    worker.close()


def test_closing_waits_for_the_stops_in_flight_and_drops_the_rest(stops):
    at_once = retained_sandbox_stop._RETAINED_STOPS_AT_ONCE
    stops.worker.submit([_stop(f"athr_{number}") for number in range(at_once + 2)])
    assert _until(lambda: len(stops.begun) == at_once)

    closing = threading.Thread(target=stops.worker.close)
    closing.start()
    time.sleep(0.05)
    assert closing.is_alive()
    stops.all_released.set()
    closing.join(10)

    assert not closing.is_alive()
    assert sum(stops.running.values()) == 0
    stops.worker.submit([_stop("athr_late")])
    assert len(stops.begun) == at_once
