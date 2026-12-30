"""A background loop's log lines have the ids of the one thing it is working on."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from tests.support.log_ids import ids_now
from tests.support.storage import partial_storage

from cloud_agent.application import (
    compute_retirement,
    owner_termination,
    pending_messages,
    residency,
    send_now,
    session_fork,
    ssh_servers,
)
from cloud_agent.application.goals import controller
from cloud_agent.mcp.host import McpHost, SessionKey
from cloud_agent.measurement.measurement_writer import MeasurementWriter
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.storage.repositories.attempt_commands.reaper import ReaperMixin
from cloud_agent.workers import attempts, sandbox_deletion, sandbox_move_out, terminal_replay
from cloud_agent_shared import log_context
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

pytestmark = pytest.mark.asyncio


class _Seen(list[dict[str, Any]]):
    """The ids that a line would have had at each call of one step of a loop's work."""

    def step(self, answer: Any = None) -> Any:
        async def called(*_args: Any, **_kwargs: Any) -> Any:
            # As a real step does, it lets the other items' tasks run before it is over.
            await asyncio.sleep(0)
            self.append(ids_now())
            return answer

        return called


@pytest.fixture()
def seen():
    """No id is left once the loop's pass is over."""
    noted = _Seen()
    yield noted
    assert ids_now() == {}


async def test_reaped_attempts(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(sandbox_manager_routing, "sandbox_manager_for_job", seen.step())
    await attempts._cleanup_reaped_shared_residencies(
        partial_storage(host_pool=SimpleNamespace()),
        [
            {
                "job_id": f"ajob_{number}",
                "attempt_id": number,
                "cleanup_residency": {"thread_id": f"athr_{number}", "generation": 1},
            }
            for number in (1, 2)
        ],
    )
    assert seen == [
        {"job_id": f"ajob_{number}", "attempt_id": number, "thread_id": f"athr_{number}"}
        for number in (1, 2)
    ]


async def test_expired_attempts(seen: _Seen, monkeypatch) -> None:
    class Connection:
        fetch = AsyncMock(return_value=[{"id": 7}, {"id": 8}])

        @asynccontextmanager
        async def transaction(self):
            yield

    @asynccontextmanager
    async def acquire():
        yield Connection()

    reaping: Any = SimpleNamespace(
        _pool=SimpleNamespace(acquire=acquire), _reap_attempt=seen.step()
    )
    assert await ReaperMixin.reap_expired(reaping) == []
    assert seen == [{"attempt_id": 7}, {"attempt_id": 8}]


_FORKS = [
    {
        "id": f"fork_{number}",
        "source_job_id": f"ajob_{number}",
        "source_thread_id": f"athr_{number}",
    }
    for number in (1, 2)
]
_FORK_IDS = [{"job_id": f"ajob_{number}", "thread_id": f"athr_{number}"} for number in (1, 2)]


async def test_stalled_forks(seen: _Seen) -> None:
    forks = SimpleNamespace(
        reap_stalled_session_forks=AsyncMock(
            return_value=[{**fork, "recovery_action": "finalize"} for fork in _FORKS]
        ),
        finalize_session_fork=seen.step(True),
    )
    await attempts._reconcile_stalled_session_forks(SimpleNamespace(session_fork=forks))  # type: ignore[arg-type]
    assert seen == _FORK_IDS


async def test_forks_given_up(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(session_fork, "sandbox_manager_for_job", seen.step())
    store: Any = SimpleNamespace(
        host_pool=None,
        session_fork=SimpleNamespace(given_up_session_forks=AsyncMock(return_value=_FORKS)),
    )
    await session_fork.end_given_up_forks(store)
    assert seen == _FORK_IDS


async def test_messages_sent_into_a_turn(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(send_now, "hand_over", seen.step())
    waiting = [{"job_id": "ajob_1", "message_id": "m1", "revision": 1}]
    messages = SimpleNamespace(
        # What the pass finds, then what waits for this turn, then nothing more.
        recoverable_send_now_handoffs=AsyncMock(side_effect=[waiting, waiting, []]),
        claim_send_now_handoff=AsyncMock(
            return_value={"message": {"thread_id": "athr_1", "revision": 2}, "attempt_id": 3}
        ),
        mark_send_now_handoff_accepted=AsyncMock(return_value=True),
        expired_send_now_handoffs=AsyncMock(return_value=[]),
    )
    await send_now.recover_handoffs(SimpleNamespace(pending_messages=messages))  # type: ignore[arg-type]
    assert seen == [{"job_id": "ajob_1", "attempt_id": 3, "thread_id": "athr_1"}]


async def test_messages_to_return_to_their_queue(seen: _Seen) -> None:
    messages = SimpleNamespace(
        recoverable_send_now_handoffs=AsyncMock(return_value=[]),
        expired_send_now_handoffs=AsyncMock(
            return_value=[
                {
                    "message_id": f"apmsg_{number}",
                    "thread_id": f"athr_{number}",
                    "revision": 1,
                    "reason": "given_back",
                }
                for number in (1, 2)
            ]
        ),
        return_to_queue=seen.step(),
    )
    await send_now.recover_handoffs(SimpleNamespace(pending_messages=messages))  # type: ignore[arg-type]
    assert seen == [{"thread_id": "athr_1"}, {"thread_id": "athr_2"}]


async def test_terminals_to_resume(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(terminal_replay, "_resume", seen.step())
    rows = [
        {"id": f"ajob_{number}", "thread_id": f"athr_{number}", "updated_at": datetime.now(UTC)}
        for number in (1, 2)
    ]
    await terminal_replay._run_page(SimpleNamespace(), rows, terminal_replay.ReplayCursor())  # type: ignore[arg-type]
    assert seen == _FORK_IDS


async def test_waiting_queues(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(
        pending_messages, "settle_queue_with", seen.step(pending_messages.SettleOutcome())
    )
    messages = SimpleNamespace(threads_to_settle=AsyncMock(return_value=["athr_1", "athr_2"]))
    store: Any = SimpleNamespace(pending_messages=messages)
    await pending_messages.settle_waiting_queues(store, owners=None, github_app=None)
    assert seen == [{"thread_id": "athr_1"}, {"thread_id": "athr_2"}]


async def test_goals_to_continue(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(controller, "consume_wakeup", seen.step())
    wakeup = {"id": 1, "thread_id": "athr_1", "updated_at": datetime.now(UTC)}
    wakeups = SimpleNamespace(claim_wakeups=AsyncMock(side_effect=[[wakeup], []]))
    await controller.run_goal_wakeups(store=SimpleNamespace(goal_wakeups=wakeups))
    assert seen == [{"thread_id": "athr_1"}]


async def test_residencies_to_close(seen: _Seen) -> None:
    hosts: Any = SimpleNamespace(get_host=seen.step())
    released = {"host": "a", "thread_id": "athr_1", "generation": 1}
    stopping = {"host": "a", "thread_id": "athr_2", "attempt_id": 3}
    await residency.close_released_residencies(
        partial_storage(host_pool=hosts), [released], [stopping]
    )
    assert seen == [{"thread_id": "athr_2", "attempt_id": 3}, {"thread_id": "athr_1"}]


async def test_places_of_deleted_chats(seen: _Seen) -> None:
    deleted = AsyncMock(return_value=[{"host": "a", "thread_id": "athr_1", "generation": 1}])
    store: Any = SimpleNamespace(
        host_pool=SimpleNamespace(get_host=seen.step()),
        residency=SimpleNamespace(deleted_members=deleted),
    )
    assert not await residency.free_deleted_places(store, job_id="ajob_1")
    assert seen == [{"thread_id": "athr_1"}]


_SANDBOXES = [
    {
        "sandbox_id": f"asbx_{number}",
        "generation": 1,
        "container_id": "c",
        "state": "running",
    }
    for number in (1, 2)
]
_SANDBOX_IDS = [{"sandbox_id": "asbx_1"}, {"sandbox_id": "asbx_2"}]


async def test_sandboxes_whose_chats_were_deleted(seen: _Seen) -> None:
    policy = SandboxArchivePolicy()
    store: Any = SimpleNamespace(
        host_pool=SimpleNamespace(sandbox_archive_policy=AsyncMock(return_value=policy)),
        sandbox=SimpleNamespace(
            sandboxes_of_deleted_sessions=AsyncMock(return_value=_SANDBOXES),
            request_deleted_sessions_stop=seen.step("accepted"),
        ),
    )
    assert await sandbox_deletion.retire_deleted_session_sandboxes(store) == 2
    assert seen == _SANDBOX_IDS


async def test_a_sandbox_to_delete(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(sandbox_deletion, "_archive_and_delete", seen.step())
    monkeypatch.setattr(sandbox_deletion._Attempt, "reach", AsyncMock())
    claim = {
        "id": "asbx_1",
        "deletion_request_id": "r",
        "deletion_claim_token": "t",
        "generation": 1,
        "container_id": "c",
        "deletion_state": "requested",
    }
    claiming = AsyncMock(return_value=claim)
    store: Any = SimpleNamespace(sandbox=SimpleNamespace(claim_due_admin_sandbox_deletion=claiming))
    assert await sandbox_deletion.delete_one_archived_sandbox(store, packing=True)
    assert seen == [{"sandbox_id": "asbx_1"}]


async def test_sandboxes_moving_out(seen: _Seen) -> None:
    store: Any = SimpleNamespace(
        sandbox=SimpleNamespace(
            release_moving_out_groups=AsyncMock(return_value=[]),
            sandboxes_moving_out=AsyncMock(return_value=_SANDBOXES),
            request_move_out_stop=seen.step("accepted"),
        )
    )
    assert await sandbox_move_out.move_out_sandboxes(store) == 2
    assert seen == _SANDBOX_IDS


async def test_containers_left_behind(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(compute_retirement, "discard_container", seen.step(True))
    left = [{**row, "request_id": "r"} for row in _SANDBOXES]
    repository = SimpleNamespace(
        authorize_superseded_removals=AsyncMock(return_value=left),
        record_superseded_removal=AsyncMock(),
    )
    manager = SimpleNamespace(list_sandboxes=AsyncMock(return_value=[]))
    retirement: Any = SimpleNamespace(repository=repository)
    await compute_retirement.ComputeRetirement.remove_superseded(
        retirement, {"id": "op"}, {"host": "a"}, manager
    )
    assert seen == _SANDBOX_IDS


async def test_terminals_of_an_account_that_lost_access(seen: _Seen, monkeypatch) -> None:
    monkeypatch.setattr(owner_termination, "_end_group_terminals", seen.step(True))
    ended = owner_termination._end_terminals(
        SimpleNamespace(),  # type: ignore[arg-type]
        _SANDBOXES,
        "token",
        timedelta(0),
    )
    assert await ended
    assert seen == _SANDBOX_IDS


async def test_sandboxes_to_send_ssh_access(seen: _Seen, monkeypatch) -> None:
    client = SimpleNamespace(sync_ssh_access=seen.step())
    monkeypatch.setattr(ssh_servers, "build_ssh_access", lambda _state, _cipher: {})
    monkeypatch.setattr(ssh_servers, "sandbox_manager_for_host", lambda _group: client)
    groups = [{**row, "origin_thread_id": row["sandbox_id"]} for row in _SANDBOXES]
    states = {row["sandbox_id"]: row for row in _SANDBOXES}
    await ssh_servers._push_ssh_host(
        "a",
        groups,
        states,
        SimpleNamespace(),  # type: ignore[arg-type]
        asyncio.Semaphore(1),
        set(),
    )
    assert seen == _SANDBOX_IDS


@pytest.mark.parametrize(
    ("member", "ids"),
    [("ajob_1:3", {"job_id": "ajob_1", "attempt_id": 3}), ("ajob_1:x", {"job_id": "ajob_1"})],
)
async def test_mcp_sessions_to_close(seen: _Seen, member: str, ids: dict[str, Any]) -> None:
    host: Any = McpHost(policy=SimpleNamespace())  # type: ignore[arg-type]
    key = SessionKey(connection_id="1", member=member)
    host._sessions[key.handle()] = SimpleNamespace(key=key, reusable=True, busy=False)
    assert await host.reap_inactive(seen.step(True)) == 0
    assert seen == [ids]


async def test_measurements_are_not_written_as_the_job_measured_first(seen: _Seen) -> None:
    """Its request starts the writer, which goes on for every later one."""
    writer = MeasurementWriter()
    with log_context.bind(job_id="ajob_1"):
        writer.start()
    assert writer.offer(persist=seen.step("stored"), payload={})
    await writer.shutdown()
    assert seen == [{}]
