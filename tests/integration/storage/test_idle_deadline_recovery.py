"""Real Postgres checks that a retained sandbox nothing uses always gets an idle deadline.

The first tests drive the host's own supervisor, sandbox manager app and
heartbeat rows against the store, across a restart of the sandbox manager.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from tests.support.admin_sandboxes import seed
from tests.support.archive_policy import hooked_supervisor
from tests.support.attempt_ledger import seed_attempt as _seed_attempt
from tests.support.db import settle_task as _settle_task, waiting_on as _waiting_on
from tests.support.host_heartbeats import (
    HOST,
    beat as _beat,
    enrolled as _enrolled,
    hot as _hot,
    member as _member,
    membership as _membership,
    observed as _observed,
)
from tests.support.process_backend import ProcessBackend
from tests.support.supervisor_stand_ins import StandInManager

from cloud_agent.storage._sql.sandbox_observations import STOPPED_REPORTS_SETTLE_S
from cloud_agent.storage._sql.sandbox_transitions import PREPARE_SESSION_FORK_GROUP_SQL
from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_manifest import SharedMemberManifest
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
from cloud_agent_host.service import host_service
from cloud_agent_shared.environment import BoundEnvironment

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

SANDBOX = "asbx_recovering"
#: The column's default, in seconds.
IDLE_TIMEOUT_S = 1800


async def _set(db, assignments: str) -> None:
    async with db.acquire() as conn:
        await conn.execute(f"UPDATE agent_sandboxes SET {assignments} WHERE id = $1", SANDBOX)


async def _group(db) -> dict[str, Any]:
    async with db.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM agent_sandboxes WHERE id = $1", SANDBOX)
    assert row is not None
    return dict(row)


async def _awake(db, store, **member: Any) -> dict:
    """A running group with no deadline, as activity leaves it, and its settled member."""
    job = await seed(db, store, SANDBOX)
    await _set(db, "idle_deadline = NULL")
    await _member(db, SANDBOX, job, **{"native_session_id": "native-session", **member})
    return job


def _one_window_from_now(deadline: datetime | None) -> bool:
    return deadline is not None and (
        timedelta(seconds=IDLE_TIMEOUT_S - 60)
        < deadline - datetime.now(UTC)
        <= timedelta(seconds=IDLE_TIMEOUT_S)
    )


class _Host:
    """One host's containers, its sandbox manager process, and the beats its runner sends."""

    def __init__(self, job: dict, monkeypatch) -> None:
        self.thread_id = job["thread_id"]
        self.containers = StandInManager()
        self.spec = ChatSandboxSpec(
            thread_id=self.thread_id,
            sandbox_id=SANDBOX,
            generation=1,
            runtime_id="claude-code",
            runtime_version="2.1.220",
            sandbox_image_digest="sha256:image",
            resident_slot_capacity=4,
        )
        self.supervisor = hooked_supervisor(self.containers)
        self._runner = host_service._HostBeatSandboxManager()
        monkeypatch.setattr(host_service, "sandbox_manager_from_env", self._client)

    def _client(self, **_options: Any) -> SandboxManagerClient:
        app = create_app(
            backend=ProcessBackend(acknowledged_unsafe=True),
            token="test-secret",
            shared_session_supervisor=self.supervisor,
        )
        client = SandboxManagerClient("http://testserver", "test-secret")
        client._client.close()
        client._client = TestClient(app, headers=client._client.headers)
        return client

    def manifest(self) -> list[SharedMemberManifest]:
        return [
            SharedMemberManifest(
                thread_id=self.thread_id,
                native_session_id="native-session",
                context_status="live",
                activation_generation=1,
                process_generation=1,
                residency_generation=1,
                resident_state="live",
                resident_slot_id=0,
            )
        ]

    def register(self) -> None:
        """Install the control plane's manifest, as every workspace request does first."""
        self.supervisor.register_manifest(self.spec, self.manifest())

    @property
    def running(self) -> bool:
        return self.containers.items[self.spec.container_name].running

    def restart_sandbox_manager(self) -> None:
        """Shut the process down as a deployment does, and start another."""
        self.supervisor.quiesce()
        self.supervisor.stop_all_for_shutdown()
        self.supervisor.close()
        self._runner.close()
        self.supervisor = hooked_supervisor(self.containers)
        self._runner = host_service._HostBeatSandboxManager()
        self.supervisor.reconcile()

    def sample(self) -> dict[str, Any]:
        """The group as a beat built now lists it."""
        rows = host_service._retained_sandbox_heartbeat_rows(self._runner)
        assert rows is not None
        [row] = rows
        return row

    async def send(self, store, row: dict[str, Any]) -> list[str]:
        """Send a beat that lists ``row``, carry out the stops it answers, and name their reasons."""
        answer = await _beat(store, [row])
        stops = answer.retained_sandboxes_stop
        host_service._stop_retained_sandboxes([stop.model_dump() for stop in stops])
        return [stop.reason for stop in stops]

    async def beat(self, store) -> dict[str, Any]:
        """Send one beat of the group as it is now, and return its row."""
        row = self.sample()
        await self.send(store, row)
        return row

    def sample_starts(self, monkeypatch) -> list[dict[str, Any]]:
        """Collect the group's row inside its next start, and between that and its first use.

        The second is taken once the start is over and before the request that
        asked for it has its lease or its terminal: nothing holds the group yet.
        """
        samples: list[dict[str, Any]] = []
        start, prove = self.containers.start, self.supervisor._lifecycle.start_and_prove

        def sampled_start(*args: Any, **options: Any) -> Any:
            started = start(*args, **options)
            samples.append(self.sample())
            return started

        def sampled_prove(*args: Any, **options: Any) -> Any:
            proved = prove(*args, **options)
            samples.append(self.sample())
            return proved

        monkeypatch.setattr(self.containers, "start", sampled_start)
        monkeypatch.setattr(self.supervisor._lifecycle, "start_and_prove", sampled_prove)
        return samples


@pytest.fixture
def container_of_the_stand_in(monkeypatch):
    """The stand-in names its one container ``container-shared``; so must the seeded group."""

    async def adopt(db) -> None:
        await _set(db, "container_id = 'container-shared'")

    return adopt


async def test_a_sandbox_whose_manager_restarted_under_an_open_terminal_is_recorded_stopped(
    ledger_db, ledger_store, monkeypatch, container_of_the_stand_in
):
    """The restart stops the container while the open terminal still holds its deadline off."""
    await _enrolled(ledger_store)
    job = await _awake(ledger_db, ledger_store)
    await container_of_the_stand_in(ledger_db)
    host = _Host(job, monkeypatch)
    host.register()
    host.supervisor.terminal_opened(host.thread_id)

    row = await host.beat(ledger_store)
    assert (row["running"], row["activity_active"], row["terminal_count"]) == (True, True, 1)
    group = await _group(ledger_db)
    assert (group["state"], group["idle_deadline"], group["terminal_count"]) == ("running", None, 1)
    # A terminal is counted by the host alone: only a Fork counts as an operation here.
    assert group["active_operation_count"] == 0

    host.restart_sandbox_manager()
    # The page the terminal was open on asks for it again, which starts nothing.
    host.register()
    row = await host.beat(ledger_store)
    assert (row["running"], row["terminal_count"]) == (False, 0)
    assert (await _membership(ledger_db, host.thread_id))["resident_state"] == "restarting"
    group = await _group(ledger_db)
    assert (group["state"], group["active_operation_count"]) == ("running", 0)
    assert _one_window_from_now(group["idle_deadline"])

    # One window only, and the stop once it has passed.
    await host.beat(ledger_store)
    assert (await _group(ledger_db))["idle_deadline"] == group["idle_deadline"]
    await _set(ledger_db, "idle_deadline = NOW() - INTERVAL '1 second'")
    await host.beat(ledger_store)
    group = await _group(ledger_db)
    assert (group["state"], group["idle_deadline"]) == ("stopped", None)


async def test_a_terminal_opened_again_after_the_restart_takes_the_deadline_off(
    ledger_db, ledger_store, monkeypatch, container_of_the_stand_in
):
    await _enrolled(ledger_store)
    job = await _awake(ledger_db, ledger_store)
    await container_of_the_stand_in(ledger_db)
    host = _Host(job, monkeypatch)
    host.register()
    host.supervisor.terminal_opened(host.thread_id)
    await host.beat(ledger_store)
    host.restart_sandbox_manager()
    await host.beat(ledger_store)
    assert (await _group(ledger_db))["idle_deadline"] is not None

    host.register()
    token, _ = host.supervisor.terminal_opened(host.thread_id)
    # Even a window that ran out meanwhile stops nothing that is open now.
    await _set(ledger_db, "idle_deadline = NOW() - INTERVAL '1 second'")
    await host.beat(ledger_store)
    group = await _group(ledger_db)
    assert (group["state"], group["idle_deadline"], group["terminal_count"]) == ("running", None, 1)
    assert host.running

    host.supervisor.terminal_closed(host.thread_id, token)
    await host.beat(ledger_store)
    assert _one_window_from_now((await _group(ledger_db))["idle_deadline"])


async def test_a_container_started_for_a_request_that_then_failed_gets_a_deadline_and_stops(
    ledger_db, ledger_store, monkeypatch, container_of_the_stand_in
):
    """The host has no deadline of its own for it, and says that nothing is active."""
    await _enrolled(ledger_store)
    job = await _awake(ledger_db, ledger_store)
    await container_of_the_stand_in(ledger_db)
    host = _Host(job, monkeypatch)
    host.register()
    host.restart_sandbox_manager()
    host.register()
    assert not host.running

    def unreadable(*_args: Any) -> dict[str, Any]:
        raise SandboxError("the environment receipt could not be read")

    with pytest.raises(SandboxError, match="receipt"):
        host.supervisor.prepare_environment(
            host.thread_id,
            BoundEnvironment(binding_id="binding"),
            SimpleNamespace(status=unreadable),
        )
    assert host.running

    row = await host.beat(ledger_store)
    assert (row["activity_active"], row["idle_remaining_seconds"]) == (False, None)
    deadline = (await _group(ledger_db))["idle_deadline"]
    assert _one_window_from_now(deadline)
    await host.beat(ledger_store)
    assert (await _group(ledger_db))["idle_deadline"] == deadline
    assert host.running

    await _set(ledger_db, "idle_deadline = NOW() - INTERVAL '1 second'")
    await host.beat(ledger_store)
    assert not host.running


async def test_reports_taken_while_a_terminal_starts_its_container_stop_nothing(
    ledger_db, ledger_store, monkeypatch, container_of_the_stand_in
):
    """The control plane does not know of the terminal, so such a report may arm a deadline."""
    await _enrolled(ledger_store)
    job = await _awake(ledger_db, ledger_store)
    await container_of_the_stand_in(ledger_db)
    host = _Host(job, monkeypatch)
    host.register()
    host.restart_sandbox_manager()
    host.register()
    samples = host.sample_starts(monkeypatch)
    host.supervisor.terminal_opened(host.thread_id)
    starting, started = samples
    assert (starting["running"], starting["activity_active"]) == (False, True)
    assert (started["running"], started["activity_active"]) == (True, False)
    assert started["idle_remaining_seconds"] is None

    for row in (starting, started):
        await _set(ledger_db, "idle_deadline = NULL")
        # A whole window: the beat that armed it asks for no stop.
        assert await host.send(ledger_store, row) == []
        assert _one_window_from_now((await _group(ledger_db))["idle_deadline"])
        # The next beat sees the terminal and takes the deadline off.
        await host.beat(ledger_store)
        assert (await _group(ledger_db))["idle_deadline"] is None

    # Were there no beat for the whole window, the stop would still find the terminal open.
    await _set(ledger_db, "idle_deadline = NOW() - INTERVAL '1 second'")
    assert await host.send(ledger_store, started) == ["idle"]
    assert host.running
    assert (await host.beat(ledger_store))["terminal_count"] == 1
    assert (await _group(ledger_db))["idle_deadline"] is None


async def test_reports_taken_while_a_turn_begins_arm_nothing(
    ledger_db, ledger_store, monkeypatch, container_of_the_stand_in
):
    await _enrolled(ledger_store)
    job = await _awake(ledger_db, ledger_store)
    await container_of_the_stand_in(ledger_db)
    host = _Host(job, monkeypatch)
    host.register()
    host.restart_sandbox_manager()
    host.register()
    # Before the turn has reserved the group, a report may arm a window. The reservation ends it.
    await host.beat(ledger_store)
    assert _one_window_from_now((await _group(ledger_db))["idle_deadline"])
    group = await _group(ledger_db)
    _, attempt = await _seed_attempt(ledger_db, ledger_store, job=job)
    async with ledger_db.acquire() as conn:
        await conn.execute("UPDATE agent_attempts SET host_id = $2 WHERE id = $1", attempt, HOST)
        await conn.execute(
            "UPDATE agent_jobs SET current_attempt_id = $2 WHERE id = $1",
            job["id"],
            attempt,
        )
    reserved = await ledger_store.sandbox.reserve_thread_sandbox(
        thread_id=host.thread_id,
        attempt_id=attempt,
        lease_generation=1,
        sandbox_id=SANDBOX,
        **{
            column: group[column]
            for column in (
                "host",
                "container_name",
                "runtime_id",
                "runtime_version",
                "sandbox_image_digest",
                "execution_profile",
                "memory_limit",
                "cpu_limit",
                "disk_limit_mib",
                "stop_timeout_seconds",
            )
        },
    )
    assert reserved is not None
    assert (await _group(ledger_db))["idle_deadline"] is None

    samples = host.sample_starts(monkeypatch)
    host.supervisor.acquire(
        host.spec,
        thread_id=host.thread_id,
        owner=f"attempt:{attempt}",
        activation_generation=reserved["activation_generation"],
        has_settled_context=True,
        manifest=host.manifest(),
    )
    starting, started = samples
    assert (starting["running"], starting["activity_active"]) == (False, True)
    assert (started["running"], started["activity_active"]) == (True, False)
    assert started["idle_remaining_seconds"] is None

    for row in (starting, started):
        assert await host.send(ledger_store, row) == []
        assert (await _group(ledger_db))["idle_deadline"] is None
    # Not even a deadline left behind, already past, stops the turn.
    await _set(ledger_db, "idle_deadline = NOW() - INTERVAL '1 second'")
    assert await host.send(ledger_store, started) == []
    assert host.running
    assert (await _group(ledger_db))["idle_deadline"] is None


@pytest.mark.parametrize("running", [True, False])
@pytest.mark.parametrize("holder", ["turn", "operation"])
async def test_a_turn_or_an_operation_in_progress_keeps_the_deadline_off(
    ledger_db, ledger_store, running, holder
):
    """Its container may be observed stopped just before its start, or idle just after."""
    job = await seed(ledger_db, ledger_store, SANDBOX)
    await _set(ledger_db, "idle_deadline = NULL")
    if holder == "turn":
        _, attempt = await _seed_attempt(ledger_db, ledger_store, job=job)
        await _member(ledger_db, SANDBOX, job, active_attempt_id=attempt, **_hot())
    else:
        await _member(ledger_db, SANDBOX, job)
        await _set(ledger_db, "active_operation_count = 1")

    await ledger_store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[_observed(job, SANDBOX, running=running, activity_active=False)],
    )

    group = await _group(ledger_db)
    assert (group["state"], group["idle_deadline"]) == ("running", None)


async def test_a_stopped_report_that_races_a_fork_sees_the_operation_it_opened(
    ledger_db, ledger_store
):
    job = await _awake(ledger_db, ledger_store)
    beat: asyncio.Task[Any] | None = None
    async with ledger_db.acquire() as conn:
        fork = conn.transaction()
        await fork.start()
        try:
            await conn.execute(
                "SELECT 1 FROM agent_thread_sandbox_memberships WHERE thread_id = $1 FOR UPDATE",
                job["thread_id"],
            )
            await conn.execute(PREPARE_SESSION_FORK_GROUP_SQL, SANDBOX)
            beat = asyncio.create_task(
                ledger_store.sandbox.reconcile_thread_sandbox_observations(
                    host=HOST, observations=[_observed(job, SANDBOX, running=False)]
                )
            )
            await _waiting_on(ledger_db, await conn.fetchval("SELECT pg_backend_pid()"))
        except BaseException:
            await fork.rollback()
            await _settle_task(beat)
            raise
        await fork.commit()
    assert beat is not None
    await asyncio.wait_for(beat, timeout=30)

    group = await _group(ledger_db)
    assert (group["active_operation_count"], group["idle_deadline"]) == (1, None)


async def _idle_group(db, store) -> dict:
    """A running group with most of its idle window left, as its last idle beat left it."""
    job = await _awake(db, store)
    await _report(store, job, running=True, idle_remaining_seconds=1500.0)
    assert (await _group(db))["terminal_count"] == 0
    return job


async def _report(store, job: dict, *, running: bool, **changes: Any) -> str | None:
    [answer] = await store.sandbox.reconcile_thread_sandbox_observations(
        host=HOST,
        observations=[
            _observed(
                job,
                SANDBOX,
                running=running,
                **{"activity_active": False, "terminal_count": 0 if running else None, **changes},
            )
        ],
    )
    return answer


async def _settle(db) -> None:
    """Let the time pass that a group must go unchanged before stopped reports stop it."""
    await _set(
        db, f"updated_at = updated_at - make_interval(secs => {STOPPED_REPORTS_SETTLE_S + 1})"
    )


async def test_a_container_reported_stopped_beat_after_beat_is_recorded_stopped(
    ledger_db, ledger_store
):
    """An early stop or an update leaves most of the idle window; the reports do not wait for it."""
    job = await _idle_group(ledger_db, ledger_store)
    # However long the group went unchanged before, the first report only starts the count.
    await _settle(ledger_db)
    assert await _report(ledger_store, job, running=False) is None
    assert await _report(ledger_store, job, running=False) is None
    group = await _group(ledger_db)
    assert group["state"] == "running"
    assert group["idle_deadline"] > datetime.now(UTC) + timedelta(seconds=1000)

    await _settle(ledger_db)
    assert await _report(ledger_store, job, running=False) == "stopped"
    group = await _group(ledger_db)
    assert (group["state"], group["idle_deadline"]) == ("stopped", None)
    assert (await _membership(ledger_db, job["thread_id"]))["resident_state"] == "stopped"


async def test_a_running_report_in_between_starts_the_count_again(ledger_db, ledger_store):
    job = await _idle_group(ledger_db, ledger_store)
    await _report(ledger_store, job, running=False)
    await _settle(ledger_db)
    assert await _report(ledger_store, job, running=True, idle_remaining_seconds=1400.0)
    await _settle(ledger_db)

    assert await _report(ledger_store, job, running=False) is None
    assert (await _group(ledger_db))["state"] == "running"


@pytest.mark.parametrize("since", ["start", "activity", "operation", "container"])
async def test_a_stopped_report_does_not_stop_a_sandbox_used_since(ledger_db, ledger_store, since):
    """A report sampled before a start arrives after it, and must not undo it."""
    job = await _idle_group(ledger_db, ledger_store)
    await _report(ledger_store, job, running=False)
    await _settle(ledger_db)
    changes: dict[str, Any] = {}
    if since == "start":
        # What every request that may start the container takes first.
        fenced = await ledger_store.sandbox.fence_workspace_start(
            thread_id=job["thread_id"], host=HOST, generation=1
        )
        assert fenced is not None and fenced[0] == "running"
    elif since == "activity":
        changes = {"activity_active": True}
    elif since == "operation":
        await _set(ledger_db, "active_operation_count = 1")
    else:
        await _set(ledger_db, "container_id = 'container-newer'")

    assert await _report(ledger_store, job, running=False, **changes) is None
    assert (await _group(ledger_db))["state"] == "running"
