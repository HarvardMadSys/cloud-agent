"""A command in the background ends with the CLI that started it, however that CLI goes.

It leads a session of its own, so the kill of the CLI's process group leaves it running.
"""

from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.model_urls import connection_url
from tests.support.supervisor_stand_ins import StandInManager, StandInTransportFactory
from tests.unit.test_claude_turn_settlement import _ResidentProcess
from tests.unit.test_shared_session_supervisor import _launch, _members, _spec

from cloud_agent_host import resident_transport
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import LaunchContext
from cloud_agent_host.resident_transport import (
    ResidentLaunch,
    ResidentTransport,
    ResidentTransportFactory,
)
from cloud_agent_host.runtimes import EMPTY_RUNTIME_MCP_CONFIG, ClaudeCodeRuntime
from cloud_agent_host.runtimes.live import driver_for
from cloud_agent_host.supervisor.shared_session_supervisor import SharedChatSessionSupervisor

if TYPE_CHECKING:
    from collections.abc import Callable

_SLOT = 0


def _claude_session(state_dir: str, process: _ResidentProcess, *, commands: bool = True) -> Any:
    session = driver_for(ClaudeCodeRuntime()).launch_live(
        LaunchContext(
            workdir="/w",
            model_base_url=connection_url("claude-code"),
            credential="agr",
            mcp_config=EMPTY_RUNTIME_MCP_CONFIG,
            state_dir=state_dir,
            spawn_live=lambda _argv, _env: process,  # type: ignore[arg-type,return-value]
        )
    )
    session.ensure_started(model="glm-5.1", reasoning_effort=None)
    if commands:
        session._claude_tasks.known.add("bash-1")  # type: ignore[attr-defined]
    return session


class _Factory(StandInTransportFactory):
    """Opens Claude's real session, whose agent has run a command in the background."""

    def __init__(self, state_dir: str) -> None:
        super().__init__()
        self._state_dir = state_dir
        self.processes: list[_ResidentProcess] = []
        #: For each time the leftovers were ended, whether each CLI so far still ran.
        self.ended: list[list[bool]] = []
        #: And whether another chat could take the supervisor's lock meanwhile.
        self.lock_was_free: list[bool] = []
        self.lock: Any = None

    def _end_left_commands(self) -> None:
        self.ended.append([item.poll() is None for item in self.processes])

        def another_chat() -> None:
            free = self.lock.acquire(timeout=1)
            self.lock_was_free.append(free)
            if free:
                self.lock.release()

        thread = threading.Thread(target=another_chat)
        thread.start()
        thread.join()

    def open(self, spec: Any, launch: ResidentLaunch, *, deadline=None) -> Any:
        self.opened.append(launch)
        process = _ResidentProcess()
        self.processes.append(process)
        return ResidentTransport(
            launch=launch,
            session=_claude_session(self._state_dir, process, commands=len(self.processes) == 1),
            end_left_commands=self._end_left_commands,
        )


def _acquire(owner: SharedChatSessionSupervisor, attempt: int) -> str:
    return owner.acquire(
        _spec(),
        thread_id="athr_source",
        owner=f"attempt:{attempt}",
        activation_generation=attempt,
        has_settled_context=True,
        manifest=_members(),
    ).token


@pytest.fixture
def host(tmp_path):
    """A chat between turns, whose CLI runs."""
    factory = _Factory(str(tmp_path))
    owner = SharedChatSessionSupervisor(
        StandInManager(),  # type: ignore[arg-type]
        transport_factory=factory,  # type: ignore[arg-type]
    )
    factory.lock = owner.state.lock
    launch = _launch("athr_source", native_session_id="native-source", slot=_SLOT)
    token = _acquire(owner, 1)
    owner.ensure_resident("athr_source", token, launch)
    owner.settle("athr_source", token, job_id="ajob_source", context_status="live")
    yield SimpleNamespace(owner=owner, factory=factory, launch=launch)
    owner.close()


def _die(host) -> None:
    host.factory.processes[0].kill()
    host.owner.status("athr_source")


def _switch_model(host) -> None:
    token = _acquire(host.owner, 2)
    host.owner.ensure_resident("athr_source", token, replace(host.launch, model="another"))


def _retire(host, *, awaited: bool) -> None:
    """Settle a turn that costs the CLI, while the next one may already wait for it to go."""
    token = _acquire(host.owner, 2)
    host.owner.ensure_resident("athr_source", token, host.launch)
    member = host.owner.state.members["athr_source"].members["athr_source"]
    member.transport.session.retire_after_turn = True
    if awaited:
        assert member.turn_lock.acquire(blocking=False)
    host.owner.settle("athr_source", token, job_id="ajob_next", context_status="live")
    if awaited:
        member.turn_lock.release()


def _abandon(host) -> None:
    host.owner.abandon("athr_source", _acquire(host.owner, 2), lost=True)


@pytest.mark.parametrize(
    "goes",
    [
        pytest.param(_die, id="it dies by itself"),
        pytest.param(_switch_model, id="another model"),
        pytest.param(lambda host: _retire(host, awaited=False), id="its turn retires it"),
        pytest.param(lambda host: _retire(host, awaited=True), id="and the next turn waits"),
        pytest.param(_abandon, id="the session is lost"),
        pytest.param(
            lambda host: host.owner.residency_lost("athr_source", generation=1),
            id="its credential ends",
        ),
        pytest.param(
            lambda host: host.owner.stop_if_idle("athr_source", generation=1),
            id="the sandbox stops",
        ),
        pytest.param(lambda host: host.owner.close(), id="the sandbox manager stops"),
    ],
)
def test_a_cli_that_goes_takes_its_commands_with_it(host, goes: Callable[[Any], None]):
    goes(host)

    # Once, after the CLI: a command ended before it would open a turn. A newer CLI is not up yet.
    assert host.factory.ended == [[False]]
    # In a slow sandbox that takes up to 30 seconds, which no other chat may wait for.
    assert host.factory.lock_was_free == [True]


@pytest.mark.parametrize("borrowed", [False, True], ids=["before the CLI", "with the CLI"])
def test_a_turn_that_ends_before_its_prompt_keeps_the_commands_of_earlier_ones(host, borrowed):
    """It was stopped or handed back: nothing reached the CLI, which the next turn uses again."""
    token = _acquire(host.owner, 2)
    if borrowed:
        host.owner.ensure_resident("athr_source", token, host.launch)

    left = host.owner.abandon("athr_source", token, lost=False)

    assert (left.resident_state, left.busy) == ("live", False)
    assert left.idle_deadline_monotonic is not None
    assert host.factory.ended == []
    session = host.owner.state.members["athr_source"].members["athr_source"].transport.session
    assert not session._reserved, "a process nobody waits for could not be given up"

    token = _acquire(host.owner, 3)
    answer = host.owner.ensure_resident("athr_source", token, host.launch)
    assert (answer.resident_action, len(host.factory.processes)) == ("reuse", 1)


def _send_prompt(host, token: str) -> None:
    host.owner.ensure_resident("athr_source", token, host.launch)
    host.owner.start_turn("athr_source", token, prompt="go", model="glm-5.1", reasoning_effort=None)


def _open_another(host, token: str) -> None:
    host.owner.ensure_resident("athr_source", token, replace(host.launch, model="another"))


def _find_it_dead(host, _token: str) -> None:
    host.factory.processes[0].kill()


@pytest.mark.parametrize("use", [_send_prompt, _open_another, _find_it_dead])
def test_a_cli_that_an_abandoned_turn_used_is_closed(host, use):
    token = _acquire(host.owner, 2)
    use(host, token)

    left = host.owner.abandon("athr_source", token, lost=False)

    assert left.resident_state == "restarting"
    assert all(process.poll() is not None for process in host.factory.processes)
    assert host.owner.state.members["athr_source"].members["athr_source"].transport is None


def test_a_cli_given_up_between_turns_is_replaced_and_not_used(host):
    """It is still running when it is given up."""
    session = host.owner.state.members["athr_source"].members["athr_source"].transport.session
    session._given_up = True

    token = _acquire(host.owner, 2)
    answer = host.owner.ensure_resident("athr_source", token, host.launch)

    assert answer.resident_action == "resume"
    assert host.factory.ended == [[False]]
    assert host.owner.status("athr_source").resident_state == "live"


def _transport(session: Any, end: Callable[[], None]) -> ResidentTransport[Any]:
    launch = _launch("athr_source", native_session_id=None, slot=_SLOT)
    return ResidentTransport(launch=launch, session=session, end_left_commands=end)


def test_a_cli_whose_agent_ran_no_command_leaves_nothing_to_end(tmp_path):
    session = _claude_session(str(tmp_path), _ResidentProcess(), commands=False)
    _transport(session, lambda: pytest.fail("there was nothing to end")).close()

    assert session.closed


def test_commands_end_although_the_clis_kill_failed(tmp_path, monkeypatch):
    process = _ResidentProcess()
    monkeypatch.setattr(process, "close_stdin", lambda: None)

    def kill() -> None:
        raise SandboxError("docker did not answer")

    monkeypatch.setattr(process, "kill", kill)
    ended: list[bool] = []
    transport = _transport(_claude_session(str(tmp_path), process), lambda: ended.append(True))

    with pytest.raises(SandboxError, match="docker did not answer"):
        transport.close()
    assert ended == [True]


def test_a_failure_to_end_them_is_logged_and_no_failure_of_the_close(tmp_path, caplog):
    """The CLI's history is flushed all the same, which is what a caller asks the close for."""

    def end() -> None:
        raise SandboxError("container is not running")

    _transport(_claude_session(str(tmp_path), _ResidentProcess()), end).close()

    assert "container is not running" in caplog.text


def test_the_factory_ends_them_in_the_members_own_slot(tmp_path, monkeypatch):
    """The request goes to the member's UID, and says that its CLI is gone."""
    sent: list[dict[str, Any]] = []
    manager = SimpleNamespace(
        backend=SimpleNamespace(gid=10001),
        reap_after_member_cli=lambda _spec, **who: sent.append(who),
    )
    session = _claude_session(str(tmp_path), _ResidentProcess())
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    monkeypatch.setattr(factory, "_member_preparation", lambda *_a: (None, True))
    monkeypatch.setattr(factory, "_prepare_before_launch", lambda *_a: False)
    monkeypatch.setattr(factory, "_launch_context", lambda *_a, **_kw: None)
    monkeypatch.setattr(
        resident_transport,
        "get_driver",
        lambda _runtime: SimpleNamespace(launch_live=lambda _context: session),
    )

    factory.open(_spec(), _launch("athr_source", native_session_id=None, slot=2)).close()

    assert sent == [{"slot_id": 2, "user_uid": MEMBER_UID_BASE + 2, "user_gid": 10001}]


def test_a_second_close_waits_until_the_commands_have_ended() -> None:
    """The stop of a group archives the files once its own close returns, so nothing may write."""
    ending, go_on = threading.Event(), threading.Event()
    ended: list[str] = []

    def end_left_commands() -> None:
        ending.set()
        assert go_on.wait(timeout=10)
        ended.append("commands")

    session = SimpleNamespace(leaves_commands=True, closed=False, close=lambda: None)
    transport = ResidentTransport(
        launch=_launch("athr_source", native_session_id="native-source", slot=_SLOT),
        session=session,  # type: ignore[arg-type]
        end_left_commands=end_left_commands,
    )
    first = threading.Thread(target=transport.close)
    second = threading.Thread(target=lambda: (transport.close(), ended.append("second")))
    first.start()
    assert ending.wait(timeout=10)
    second.start()
    second.join(timeout=0.3)
    assert second.is_alive()

    go_on.set()
    first.join(timeout=10)
    second.join(timeout=10)
    assert ended == ["commands", "second"]
