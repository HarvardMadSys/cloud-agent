"""Steps beside a launch: all ended before it goes on, their first error raised."""

from __future__ import annotations

import threading

import pytest

from cloud_agent_host.launch.side_steps import SideSteps


def _fail(message: str) -> None:
    raise ValueError(message)


def test_finish_waits_for_every_step_and_raises_the_error_of_one():
    release = threading.Event()
    done: list[str] = []

    def slow() -> None:
        assert release.wait(60)
        done.append("slow")

    side = SideSteps()
    side.start(slow)
    side.start(lambda: _fail("broken"))
    threading.Timer(0.05, release.set).start()

    with pytest.raises(ValueError, match="broken"):
        side.finish()
    assert done == ["slow"]
    side.finish()


def test_leaving_the_block_raises_a_steps_error():
    with pytest.raises(ValueError, match="broken"), SideSteps() as side:
        side.start(lambda: _fail("broken"))


def test_the_launchs_own_error_is_the_one_reported():
    done: list[str] = []
    with pytest.raises(RuntimeError, match="launch"), SideSteps() as side:
        side.start(lambda: _fail("broken"))
        side.start(lambda: done.append("ended"))
        raise RuntimeError("launch")
    assert done == ["ended"]


def test_a_host_out_of_threads_runs_the_step_in_place(monkeypatch):
    def refuse(_thread):
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refuse)
    done: list[int] = []
    with SideSteps() as side:
        side.start(lambda: done.append(threading.get_ident()))
        assert done == [threading.get_ident()]
