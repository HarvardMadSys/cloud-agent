"""How long an owner's terminals stand still around a turn, whatever ends it.

A turn freezes the terminals of its sandbox while it prepares the workspace. The control plane is
the whole application over PostgreSQL. The turn, the Sandbox Manager and the terminals' shells are
processes of this machine, and all requests between them are real. Only the container and the
agent are stand-ins.

The control plane's own loops do not run here. A test makes the passes that would follow, so it can
say which one thaws the terminals. On a host the lease of a turn is 120 s and is renewed every
30 s; the reaper and the replay of the terminals each run every 30 s.
"""

from __future__ import annotations

import asyncio
import os
import signal
import threading
import time
from typing import TYPE_CHECKING, Any

import pytest
from tests.support.follow_ups import append_follow_up
from tests.support.host_process import RunnerProcess, runner_process
from tests.support.host_turns import HOST, TurnHost, configure
from tests.support.live_processes import is_alive
from tests.support.local_accounts import make_account
from tests.support.model_connections import verified_connection
from tests.support.served_logs import serving
from tests.support.terminal_host import Shell, TerminalHost, process_state, terminal_host
from tests.support.turn_process import ENV_HOLD, HeldTurn

from cloud_agent.app import create_app
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_commands import terminal_output
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerClient,
    SandboxManagerError,
)
from cloud_agent.workers import attempts
from cloud_agent.workers.terminal_replay import ReplayCursor, _reconcile_settled_terminals
from cloud_agent_shared.contract.manager_terminals import RESUME_TERMINALS

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterator
    from pathlib import Path

    import asyncpg

    from cloud_agent.storage.assembly import Storage
    from cloud_agent_shared.contract.call import Call

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

_WAIT_S = 30.0


async def _until(true: Callable[[], Any], what: str) -> None:
    ends_at = time.monotonic() + _WAIT_S
    while not true():
        assert time.monotonic() < ends_at, what
        await asyncio.sleep(0.02)


class _Turn:
    """One attempt of a turn, in its own process, and what holds its preparation."""

    def __init__(self, job_id: str, pid: int, held: HeldTurn) -> None:
        self.job_id = job_id
        self.held = held
        self._pid = pid

    async def ended(self) -> None:
        await _until(lambda: not is_alive(self._pid), "the turn's process did not end")

    async def killed(self) -> None:
        os.kill(self._pid, signal.SIGKILL)
        await self.ended()


class _Chat:
    """A chat whose first turn is done, and its owner's open terminal."""

    def __init__(
        self,
        pool: asyncpg.Pool,
        storage: Storage,
        host: TurnHost,
        runner: RunnerProcess,
        first: dict[str, Any],
        hold: Path,
    ) -> None:
        self.runner = runner
        self.thread_id = str(first["thread_id"])
        self.shell: Shell
        self._pool = pool
        self._storage = storage
        self._host = host
        self._last_job = first
        self._hold = hold

    async def message(self) -> str:
        """Queue the owner's next message."""
        job = await append_follow_up(
            self._pool,
            parent_job_id=str(self._last_job["id"]),
            user_id=self._last_job["user_id"],
            prompt="the next prompt",
        )
        assert job is not None
        self._last_job = job
        return str(job["id"])

    async def run(self, job_id: str) -> _Turn:
        """Claim the waiting turn and start its process, whose preparation is held."""
        # A claim leaves a turn alone for the first seconds after a hand-back.
        await self._pool.execute("UPDATE agent_jobs SET claim_retry_at = NULL")
        claim = await asyncio.to_thread(self._host.claim)
        assert claim is not None
        assert claim["job_id"] == job_id
        pid = await asyncio.to_thread(self.runner.launch, claim)
        return _Turn(job_id, pid, HeldTurn(self._hold, claim["attempt_id"]))

    async def freeze(self) -> _Turn:
        """Start the next turn, and wait until it prepares the workspace with the terminal frozen."""
        turn = await self.run(await self.message())
        await _until(turn.held.is_preparing, "the turn does not prepare its workspace")
        assert self.shell.is_frozen()
        return turn

    async def stop(self, turn: _Turn) -> None:
        """What the owner's Stop writes; the turn's process hears of it with its lease."""
        await self._storage.attempt_commands.request_cancel(
            job_id=turn.job_id, user_id=self._last_job["user_id"]
        )

    async def lease_ends(self) -> None:
        """Let the time pass that is left on the lease of the running turn."""
        await self._pool.execute(
            "UPDATE agent_attempts SET lease_expires_at = clock_timestamp() - INTERVAL '1 second' "
            "WHERE status = 'running'"
        )

    async def reaper_passes(self) -> None:
        await attempts._reap_expired_attempts(self._storage, None, None)

    async def replay_passes(self) -> None:
        await _reconcile_settled_terminals(self._storage, cursor=ReplayCursor())

    async def job(self, job_id: str) -> dict[str, Any]:
        job = await self._storage.conversation_queries.get_job(job_id)
        assert job is not None
        return dict(job)

    async def phases(self, job_id: str) -> list[str]:
        """The steps that the turn's record says about its terminals and its hand-backs."""
        rows = await self._pool.fetch(
            "SELECT event_type, payload->>'phase' AS phase FROM agent_job_events "
            "WHERE job_id = $1 ORDER BY id",
            job_id,
        )
        kept = {"workspace_preparing", "workspace_ready"}
        return [
            row["phase"] or row["event_type"]
            for row in rows
            if row["phase"] in kept or row["event_type"].startswith("attempt_")
        ]


@pytest.fixture
def manager(tmp_path: Path) -> Iterator[TerminalHost]:
    with terminal_host(tmp_path / "host") as host:
        yield host


@pytest.fixture
async def chat(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    pool: asyncpg.Pool,
    storage: Storage,
    manager: TerminalHost,
) -> AsyncIterator[_Chat]:
    configure(monkeypatch)
    _keep_connections_apart(monkeypatch, manager)
    # What its passes do, each test does itself.
    monkeypatch.setattr("cloud_agent.bootstrap.loops.reap_expired_attempts", _idle)
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", manager.url)
    owner = await make_account(storage, "owner@example.com", admission="approved")
    connection = await verified_connection(storage, owner)
    first = await storage.conversation_commands.create_job(
        user_id=owner,
        repo=None,
        task_prompt="the prompt",
        runtime="claude-code",
        model="provider-model",
        model_connection_id=str(connection["id"]),
        environment_selection={},
    )
    monkeypatch.setenv(ENV_HOLD, str(tmp_path / "held"))
    with serving(create_app, log_config=None) as address:
        base_url = "http://{}:{}".format(*address)
        host = await TurnHost.enroll(storage, base_url=base_url, manager_url=manager.url)
        with runner_process(base_url, HOST) as runner:
            chat = _Chat(pool, storage, host, runner, dict(first), tmp_path / "held")
            turn = await chat.run(str(first["id"]))
            turn.held.go_on()
            await turn.ended()
            assert (await chat.job(turn.job_id))["state"] == "succeeded"
            chat.shell = await manager.open_shell(chat.thread_id)
            yield chat


def _keep_connections_apart(monkeypatch: pytest.MonkeyPatch, manager: TerminalHost) -> None:
    """Give the passes of this thread connections of their own to the Sandbox Manager.

    The control plane keeps its connections for the whole process. They belong to the event loop of
    the thread that serves it here, which is uvloop, and a use from another thread can end the
    process with a segmentation fault.
    """
    kept = sandbox_manager_routing._client_for
    this_thread = threading.get_ident()

    def client_for(host: dict[str, Any]) -> SandboxManagerClient | None:
        return manager.client() if threading.get_ident() == this_thread else kept(host)

    monkeypatch.setattr(sandbox_manager_routing, "_client_for", client_for)


async def _idle(_storage: object, **_kwargs: Any) -> None:
    await asyncio.Event().wait()


async def test_a_turn_freezes_the_terminals_only_while_it_prepares_the_workspace(chat: _Chat):
    turn = await chat.freeze()

    turn.held.go_on()
    await turn.ended()

    assert chat.shell.runs()
    assert (await chat.job(turn.job_id))["state"] == "succeeded"
    assert await chat.phases(turn.job_id) == ["workspace_preparing", "workspace_ready"]


async def test_a_stop_thaws_the_terminals_once_the_turn_hears_of_it(chat: _Chat):
    turn = await chat.freeze()

    await chat.stop(turn)
    await turn.ended()

    assert chat.shell.runs()
    assert (await chat.job(turn.job_id))["state"] == "cancelled"


async def test_a_hand_back_thaws_the_terminals_before_the_turn_goes_back(chat: _Chat):
    turn = await chat.freeze()

    turn.held.hand_back()
    await turn.ended()

    assert chat.shell.runs()
    job = await chat.job(turn.job_id)
    assert (job["state"], job["terminal_resume_pending"]) == ("queued", False)


async def test_a_hand_back_whose_one_request_fails_thaws_the_terminals_all_the_same(
    chat: _Chat, monkeypatch: pytest.MonkeyPatch
):
    """The turn's record does not say that they are frozen, so no replay would thaw them."""
    turn = await chat.freeze()
    asked = _refuse(monkeypatch, RESUME_TERMINALS)

    turn.held.hand_back()
    await turn.ended()

    assert asked == [chat.thread_id]
    assert chat.shell.runs()
    job = await chat.job(turn.job_id)
    assert (job["state"], job["terminal_resume_pending"]) == ("queued", False)


async def test_a_turn_that_loses_its_lease_thaws_the_terminals_as_it_ends(chat: _Chat):
    turn = await chat.freeze()

    await chat.lease_ends()
    await turn.ended()

    assert chat.shell.runs()


@pytest.mark.parametrize("killed", ["child", "runner"])
async def test_a_killed_attempt_leaves_the_terminals_to_the_replay(
    chat: _Chat, killed: str, caplog: pytest.LogCaptureFixture
):
    """The rest of the lease, then the reaper, then the replay: each is waited for.

    What the turn's process had started in the container may still write meanwhile.
    """
    turn = await chat.freeze()
    if killed == "child":
        await turn.killed()
    else:
        await asyncio.to_thread(chat.runner.kill)
    # Until the lease ends the turn counts as running, and nothing thaws its terminals.
    await chat.reaper_passes()
    await chat.replay_passes()
    assert chat.shell.is_frozen()
    assert (await chat.job(turn.job_id))["state"] == "running"

    await chat.lease_ends()
    await turn.ended()
    await chat.reaper_passes()
    assert chat.shell.is_frozen()
    job = await chat.job(turn.job_id)
    assert (job["state"], job["terminal_resume_pending"]) == ("failed", True)

    await chat.replay_passes()
    assert chat.shell.runs()
    assert (await chat.job(turn.job_id))["terminal_resume_pending"] is False
    # The reaper told the Sandbox Manager too. It only logs a request that fails.
    assert "cleanup_failed" not in caplog.text


async def test_a_killed_manager_leaves_the_shells_stopped_until_the_next_one_ends_the_container(
    chat: _Chat, manager: TerminalHost
):
    await chat.freeze()

    await asyncio.to_thread(manager.kill)
    assert chat.shell.is_frozen()

    await asyncio.to_thread(manager.start)
    await _until(lambda: process_state(chat.shell.pid) is None, "the shell was not ended")
    with pytest.raises(SandboxManagerError) as gone:
        await terminal_output(manager.client(), chat.thread_id, chat.shell.id)
    assert gone.value.status_code == 404


def _refuse(monkeypatch: pytest.MonkeyPatch, refused: Call[Any, Any]) -> list[str]:
    """Have the control plane's ``refused`` fail, and return each chat that it is sent for."""
    asked: list[str] = []
    send = SandboxManagerClient.send

    async def fails(
        client: SandboxManagerClient, call: Call[Any, Any], request: Any, **more: Any
    ) -> Any:
        if call is not refused:
            return await send(client, call, request, **more)
        asked.append(more["workspace_id"])
        raise SandboxManagerError(503, "the sandbox manager is away")

    monkeypatch.setattr(SandboxManagerClient, "send", fails)
    return asked
