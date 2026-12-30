"""Acceptance: an administrator's switch really controls collection.

This walks the whole chain against a real PostgreSQL and the real applications
served on real sockets: a Start moves the control row, the control plane's
policy loop publishes it, a real runner policy sync carries it to a separately
served sandbox manager, a file read is measured and stored under it, the admin
page reads it back, and a Stop ends it.

There is no container here, so the workspace read is the in-process double of
the measurement acceptance test, which validates selections through the real
``operation_call`` code.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from tests.integration.servers.test_measurement_acceptance_db import (
    ADMIN,
    HOST,
    REPO,
    _arrange_chain,
    _dsn,
    _SandboxManager,
    _serve,
    _signed_in_owner,
)
from tests.servers.test_compute_response_models import described
from tests.support.db import db_config
from tests.support.local_accounts import LOCAL_SECRET
from tests.support.process_state import (
    forget_applied_profiling_policy,
    forget_measured_interactions,
    forget_profiling,
)

from cloud_agent.accounts.config import ENV_LOCAL_SESSION_SECRET
from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.app import create_app
from cloud_agent.application.profiling_control import ProfilingControlService
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.profiling.profiling_control_config import profiling_control_deployment
from cloud_agent.schemas import measurement_views as views
from cloud_agent.storage.assembly import Storage
from cloud_agent.tokens import mint_host_token
from cloud_agent.workers.profiling_control import ProfilingPolicyWorker
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.profiling.schema import ENV_PROFILING_RUN, ENV_PROFILING_SINK

if TYPE_CHECKING:
    from collections.abc import AsyncIterator


pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

START_REQUEST_ID = "acceptance-start-1"
STOP_REQUEST_ID = "acceptance-stop-1"

DURATION_SECONDS = 600


class _IdleSupervisor:
    """The smallest supervisor beside which the sandbox manager agrees to start."""

    def refuse_deleted(self, _deleted) -> None:
        """No sandbox is deleted here."""

    def start(self) -> None:
        """Start nothing."""
        return None

    def refuse_waiting_stops(self) -> None:
        """No stop waits here."""
        return None

    def close(self) -> None:
        """Close nothing."""
        return None

    def owns(self, _workspace_id: str) -> bool:
        """Own no workspace."""
        return False


@dataclass
class _ControlChain:
    """Everything the assertions below reach for, assembled."""

    pool: Any
    store: Storage
    base_url: str
    sandbox_manager: _SandboxManager
    job_id: str
    sandbox_id: str
    service: ProfilingControlService
    worker: ProfilingPolicyWorker
    worker_task: asyncio.Task[None]
    #: The sandbox manager's own application, on its own socket.
    sandbox_manager_base_url: str
    #: The real host credential, so the runner's configuration exchange authenticates.
    host_credential: str
    #: A minted owner session: the file and terminal routes are owner routes.
    owner_cookie: dict[str, str]


@pytest_asyncio.fixture
async def control_chain(monkeypatch, db) -> AsyncIterator[_ControlChain]:
    """The whole control plane, in Admin control mode, over a real database."""
    monkeypatch.setenv("AGENT_DATABASE_URL", _dsn(db_config()))
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "acceptance-control-secret-of-32-bytes")
    monkeypatch.setenv("ADMIN_TOKEN", "acceptance-admin-token")
    monkeypatch.setenv(ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "acceptance-settings-key-of-32-bytes!")
    monkeypatch.setenv(
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "acceptance-credential-key-of-32-bytes"
    )
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", REPO)
    # The table does not need the optional file of records.
    monkeypatch.delenv(ENV_PROFILING_SINK, raising=False)
    # A stale descriptor outside environment mode must start no experiment.
    monkeypatch.delenv(operation_profiling.ENV_PROFILING_MODE, raising=False)
    monkeypatch.setenv(
        ENV_PROFILING_RUN,
        json.dumps(
            {
                "run_id": "stale-environment-run",
                "operations": ["attempt.startup"],
                "expires_at": (datetime.now(UTC) + timedelta(minutes=30)).isoformat(),
                "max_operations": 8,
            }
        ),
    )
    monkeypatch.delenv("AGENT_OPERATION_PROFILING_DEPLOYMENT", raising=False)
    forget_profiling()

    from cloud_agent.sandbox_manager import sandbox_manager_routing

    forget_measured_interactions()

    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = create_app()
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    server, task, base_url = await _serve(app)
    store = Storage(db)
    owner_cookie = await _signed_in_owner(store, base_url)
    job, sandbox = await _arrange_chain(store)
    # The runner's configuration exchange presents this credential.
    host_credential = mint_host_token(host=HOST)
    async with db.acquire() as conn:
        await conn.execute(
            "UPDATE agent_runner_hosts SET credential_hash = $1 WHERE host = $2",
            hash_secret(host_credential),
            HOST,
        )

    from tests.support.process_backend import ProcessBackend

    from cloud_agent_host.sandbox_manager import create_app as create_sandbox_manager_app

    forget_applied_profiling_policy()
    sandbox_manager_app = create_sandbox_manager_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token="acceptance-sandbox-manager-token",
        shared_session_supervisor=_IdleSupervisor(),  # type: ignore[arg-type]
    )
    sandbox_manager_server, sandbox_manager_task, sandbox_manager_base_url = await _serve(
        sandbox_manager_app
    )
    chain_job = job

    # The policy loop, as the lifespan drives it, without its wait.
    service = ProfilingControlService(
        store=store,
        deployment=profiling_control_deployment(),
    )
    worker = ProfilingPolicyWorker(service=service)
    worker._wait = _no_wait  # type: ignore[method-assign]
    worker_task = asyncio.create_task(worker.run())
    await asyncio.sleep(0)

    chain = _ControlChain(
        pool=db,
        store=store,
        base_url=base_url,
        sandbox_manager=sandbox_manager,
        job_id=str(chain_job["id"]),
        sandbox_id=str(sandbox["sandbox_id"]),
        service=service,
        worker=worker,
        worker_task=worker_task,
        owner_cookie=owner_cookie,
        sandbox_manager_base_url=sandbox_manager_base_url,
        host_credential=host_credential,
    )
    try:
        yield chain
    finally:
        worker_task.cancel()
        import contextlib

        with contextlib.suppress(asyncio.CancelledError):
            await worker_task
        sandbox_manager_server.should_exit = True
        await asyncio.wait_for(sandbox_manager_task, timeout=10)
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        from cloud_agent.measurement import measurement_writer

        measurement_writer.reset_writer(None)
        forget_profiling()


async def _no_wait(interval: float) -> None:
    """Replace the worker's inter-pass sleep with a yield."""
    await asyncio.sleep(0)


async def _await_policy(*, run_id: str | None, timeout_s: float = 5.0) -> None:
    """Wait for this process's published policy to name the wanted run."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    while True:
        published = operation_profiling.policy_store().published()
        current = published.run.run_id if published is not None and published.run else None
        if current == run_id:
            return
        if loop.time() > deadline:
            pytest.fail(f"policy never reached run {run_id!r} (it is {current!r})")
        await asyncio.sleep(0.01)


async def _measurement_count(chain: _ControlChain, run_id: str) -> int:
    """Return how many rows this experiment has stored."""
    async with chain.pool.acquire() as conn:
        return int(
            await conn.fetchval(
                "SELECT COUNT(*) FROM agent_operation_measurements WHERE profiling_run_id = $1",
                run_id,
            )
            or 0
        )


@pytest.mark.parametrize("duration_seconds", [600, None])
async def test_start_collects_reads_a_real_sample_and_stop_ends_it(
    control_chain: _ControlChain,
    duration_seconds: int | None,
) -> None:
    """The whole acceptance: Start, collect, read back, Stop, stay stopped."""
    import httpx

    chain = control_chain
    async with httpx.AsyncClient(base_url=chain.base_url, headers=ADMIN) as admin:
        # A Start that could not measure anything is refused, not half-applied.
        for request_id, operations, host, duration, named in (
            ("acceptance-bad-op", ["files.delete"], HOST, DURATION_SECONDS, "files.delete"),
            (
                "acceptance-bad-host",
                ["files.open"],
                "no-such-host",
                DURATION_SECONDS,
                "no-such-host",
            ),
            ("acceptance-too-long", ["files.open"], HOST, 3600, None),
        ):
            refused = await admin.post(
                "/admin/agent/profiling-runs",
                json={
                    "request_id": request_id,
                    "expected_revision": 0,
                    "operations": operations,
                    "target": {"host": host},
                    "duration_seconds": duration,
                },
            )
            assert refused.status_code == 422, refused.text
            if named is not None:
                assert named in refused.json()["detail"]["error"]["message"]

        before_response = await admin.get("/admin/agent/profiling-control")
        assert before_response.status_code == 200, before_response.text
        before = described(views.ProfilingControlSnapshot, before_response.json())
        assert before["mode"] == operation_profiling.MODE_ADMIN
        assert before["deployment"] == "default"
        assert before["configured"] is True
        assert before["status"] == "off"
        assert before["run"] is None
        assert before["run_active"] is False
        assert before["last_stopped_run"] is None
        assert before["revision"] == 0
        assert before["stored_samples"] == 0
        # The stale environment descriptor was not used.
        assert operation_profiling.active_run() is None

        started = await admin.post(
            "/admin/agent/profiling-runs",
            json={
                "request_id": START_REQUEST_ID,
                "expected_revision": 0,
                "operations": ["files.list", "files.open", "terminal.open"],
                "target": {"host": HOST},
                "duration_seconds": duration_seconds,
            },
        )
        assert started.status_code == 201, started.text
        body = described(views.ProfilingCommandResponse, started.json())
        run_id = body["run_id"]
        assert body["revision"] == 1
        assert body["control"]["run"]["run_id"] == run_id
        assert body["control"]["stored_samples"] == 0
        assert body["control"]["budget_scope"] == (
            "unlimited" if duration_seconds is None else "producer_instance"
        )

        # A retry with the same id and body is the same experiment and keeps its deadline.
        retried = await admin.post(
            "/admin/agent/profiling-runs",
            json={
                "request_id": START_REQUEST_ID,
                "expected_revision": 0,
                "operations": ["files.list", "files.open", "terminal.open"],
                "target": {"host": HOST},
                "duration_seconds": duration_seconds,
            },
        )
        assert retried.status_code == 201, retried.text
        assert retried.json()["run_id"] == run_id
        assert retried.json()["revision"] == 1

        # A second Start is refused, with the revision to re-read.
        overlapping = await admin.post(
            "/admin/agent/profiling-runs",
            json={
                "request_id": "acceptance-second",
                "expected_revision": 0,
                "operations": ["files.open"],
                "target": {"host": HOST},
                "duration_seconds": DURATION_SECONDS,
            },
        )
        assert overlapping.status_code == 409, overlapping.text
        error = overlapping.json()["detail"]["error"]
        assert error["type"] == "already_active"
        assert error["revision"] == 1

        await _await_policy(run_id=run_id)
        published = operation_profiling.policy_store().published()
        assert published is not None and published.run is not None
        assert published.run.run_id == run_id
        assert published.run.manifest.source == operation_profiling.SOURCE_ADMIN
        assert published.config_version == 1
        assert published.run.deadline_mono > time.monotonic()

        # The runner's own sync carries it to the sandbox manager.
        from cloud_agent_host.manager_api.sandbox_manager_profiling_policy import applied_state
        from cloud_agent_host.sandbox_manager_client import SandboxManagerClient
        from cloud_agent_host.service.profiling_policy import ProfilingPolicySync

        sandbox_manager_client = SandboxManagerClient(
            chain.sandbox_manager_base_url, "acceptance-sandbox-manager-token", timeout=10
        )
        sync = ProfilingPolicySync(
            base_url=chain.base_url,
            credential=chain.host_credential,
            host=HOST,
            sandbox_manager=sandbox_manager_client,
        )
        try:
            # Synchronous, and both servers run on this loop.
            interval = await asyncio.to_thread(sync._sync_once)
        finally:
            sync.stop()
        assert interval == 5.0, "an experiment in force is polled quickly"
        published = operation_profiling.policy_store().published()
        assert published is not None and published.run is not None
        assert published.run.run_id == run_id
        assert published.config_version == 1
        # The sandbox manager really received it: its own applied state names the run.
        assert applied_state()["revision"] == 1
        assert applied_state()["run_id"] == run_id

        async with httpx.AsyncClient(base_url=chain.base_url, cookies=chain.owner_cookie) as owner:
            read = await owner.get(
                f"/v1/agent/jobs/{chain.job_id}/files", params={"path": "README.md"}
            )
        assert read.status_code == 200, read.text
        metadata = read.json().get("profiling")
        assert metadata is not None, "the read must report the selection it was measured under"
        measurement_id = metadata["measurement_id"]

        # Validated through the sandbox manager's own ``open_call``.
        assert metadata["fragment_recorded"] is True

        from tests.integration.servers.test_measurement_acceptance_db import _await_row

        row = await _await_row(chain.pool, measurement_id)
        assert row["profiling_run_id"] == run_id
        assert row["producer"] == "control-plane"
        assert row["operation"] in {"files.list", "files.open"}
        record = json.loads(row["record"])
        assert record["run_source"] == operation_profiling.SOURCE_ADMIN
        assert record["control_revision"] == 1

        live = described(
            views.ProfilingControlSnapshot,
            (await admin.get("/admin/agent/profiling-control")).json(),
        )
        assert live["run"]["run_id"] == run_id
        assert live["stored_samples"] == 1
        assert live["status"] == "on"
        assert live["run_active"] is True
        if duration_seconds is None:
            assert live["run"]["expires_at"] is None
            assert live["run"]["continuous"] is True
            assert record["run_expires_at"] is None
        else:
            assert live["run"]["seconds_remaining"] > 0
        history = await admin.get("/admin/agent/measurements", params={"run_id": run_id})
        assert history.status_code == 200
        described(views.MeasurementPage, history.json())
        assert any(
            item["measurement_id"] == measurement_id for item in history.json()["measurements"]
        )

        stopped = await admin.post(
            f"/admin/agent/profiling-runs/{run_id}/stop",
            json={"request_id": STOP_REQUEST_ID},
        )
        assert stopped.status_code == 200, stopped.text
        described(views.ProfilingCommandResponse, stopped.json())
        assert stopped.json()["revision"] == 2
        assert stopped.json()["control"]["status"] == "off"
        # Nothing is in force, and the stopped experiment is still named beside it.
        assert stopped.json()["control"]["run"] is None
        assert stopped.json()["control"]["run_active"] is False
        assert stopped.json()["control"]["last_stopped_run"]["run_id"] == run_id
        assert stopped.json()["control"]["last_stopped_run"]["stop_reason"]

        await _await_policy(run_id=None)

        # A second Stop is idempotent.
        again = await admin.post(
            f"/admin/agent/profiling-runs/{run_id}/stop",
            json={"request_id": "acceptance-stop-2"},
        )
        assert again.status_code == 200, again.text
        assert again.json()["revision"] == 2

        async with httpx.AsyncClient(base_url=chain.base_url, cookies=chain.owner_cookie) as owner:
            after = await owner.get(
                f"/v1/agent/jobs/{chain.job_id}/files", params={"path": "README.md"}
            )
        assert after.status_code == 200, after.text
        assert after.json().get("profiling") is None, (
            "a stopped experiment must not select anything, and must not report "
            "a measurement block for a request it did not measure"
        )
        assert await _measurement_count(chain, run_id) == 1
        final = described(
            views.ProfilingControlSnapshot,
            (await admin.get("/admin/agent/profiling-control")).json(),
        )
        assert final["status"] == "off"
        assert final["run"] is None
        assert final["last_stopped_run"]["run_id"] == run_id
        assert final["last_stopped_run"]["stop_reason"]
        # The live count describes the experiment in force, and there is none.
        assert final["stored_samples"] == 0


async def _started_by_the_release_before(chain: _ControlChain, *operations: str) -> str:
    """A continuous run whose operations this release would refuse at its start."""
    now = datetime.now(UTC)
    run_id = "admin-before"
    result = await chain.store.profiling_control.start_run(
        deployment=chain.service.deployment,
        request_id="acceptance-before",
        fingerprint="before",
        expected_revision=0,
        run={
            "run_id": run_id,
            "operations": list(operations),
            "target": {},
            "expires_at": None,
            "config_version": 1,
            "max_operations": 0,
            "continuous": True,
            "admission_instances": [],
        },
        actor_id="admin",
        now=now,
    )
    assert result.applied
    return run_id


async def _control(chain: _ControlChain) -> dict[str, Any]:
    import httpx

    async with httpx.AsyncClient(base_url=chain.base_url, headers=ADMIN) as admin:
        response = await admin.get("/admin/agent/profiling-control")
    assert response.status_code == 200, response.text
    return described(views.ProfilingControlSnapshot, response.json())


async def test_a_run_of_startups_alone_ends_at_the_upgrade(control_chain: _ControlChain) -> None:
    run_id = await _started_by_the_release_before(control_chain, "attempt.startup")
    deadline = time.monotonic() + 5
    while (control := await _control(control_chain))["run"] is not None:
        assert time.monotonic() < deadline, "nothing ended the run"
        await asyncio.sleep(0.02)
    assert control["status"] == "off"
    assert control["last_stopped_run"]["run_id"] == run_id
    assert control["last_stopped_run"]["stop_reason"] == "every turn records its own startup"


async def test_a_run_that_also_names_the_startup_goes_on_after_the_upgrade(
    control_chain: _ControlChain,
) -> None:
    import httpx
    from tests.integration.servers.test_measurement_acceptance_db import _await_row

    run_id = await _started_by_the_release_before(control_chain, "attempt.startup", "files.open")
    await _await_policy(run_id=run_id)
    async with httpx.AsyncClient(
        base_url=control_chain.base_url, cookies=control_chain.owner_cookie
    ) as owner:
        read = await owner.get(
            f"/v1/agent/jobs/{control_chain.job_id}/files", params={"path": "README.md"}
        )
    assert read.status_code == 200, read.text
    assert read.json()["profiling"]["fragment_recorded"] is True

    row = await _await_row(control_chain.pool, read.json()["profiling"]["measurement_id"])
    assert (row["profiling_run_id"], row["operation"]) == (run_id, "files.open")
    control = await _control(control_chain)
    assert control["run_active"] is True
    assert (control["run"]["run_id"], control["stored_samples"]) == (run_id, 1)


@pytest.mark.parametrize("duration_seconds", [600])
async def test_a_measurement_open_when_the_switch_flips_still_lands(
    control_chain: _ControlChain,
    duration_seconds: int | None,
) -> None:
    """Disabling stops selecting; it does not cancel or truncate work in flight."""
    import httpx
    from tests.integration.servers.test_measurement_acceptance_db import _await_row

    from cloud_agent.api._operation_measurements import record_measurement
    from cloud_agent.measurement.operation_measurement import (
        operation as measured_operation,
        root_scope,
    )

    chain = control_chain
    job = await chain.store.conversation_queries.get_job(chain.job_id)
    assert job is not None
    async with httpx.AsyncClient(base_url=chain.base_url, headers=ADMIN) as admin:
        started = await admin.post(
            "/admin/agent/profiling-runs",
            json={
                "request_id": "acceptance-open-start",
                "expected_revision": 0,
                "operations": ["files.open"],
                "target": {"host": HOST},
                "duration_seconds": duration_seconds,
            },
        )
        assert started.status_code == 201, started.text
        run_id = started.json()["run_id"]
        await _await_policy(run_id=run_id)

        # Selected while the experiment is on; the block stays open across the Stop.
        selection = None
        with measured_operation(root_scope(job, "files.open")) as measure:
            assert measure is not None, "the experiment must select this request"
            selection = measure
            measurement_id = measure.measurement_id
            measure.mark("read")
            assert measure.confirm("files.open") is True

            stopped = await admin.post(
                f"/admin/agent/profiling-runs/{run_id}/stop",
                json={"request_id": "acceptance-open-stop"},
            )
            assert stopped.status_code == 200, stopped.text
            await _await_policy(run_id=None)

            assert (
                operation_profiling.start_operation(
                    operation="files.open",
                    producer="control-plane",
                    host=HOST,
                    coverage_scope=operation_profiling.COVERAGE_SERVER_REQUEST,
                )
                is None
            )
            # The attempt was selected before the switch and its container work happens after
            # it: the fragment is still collected, under the experiment that selected it.
            measure.mark("supervisor_acquire")
            fragment = measure.begin_call("supervisor_acquire")
            context = measure.context(fragment)
            assert context is not None
            assert context["run"]["run_id"] == run_id
            recorder = operation_profiling.start_stage_recording(context)
            assert recorder is not None, "a selected operation keeps its later stages"
            assert recorder.operation == "files.open"
            with recorder.stage("admission"):
                pass
            assert measure.record_answer(
                "supervisor_acquire",
                fragment,
                {
                    "profiling_call_id": fragment,
                    "profiling_recorded": True,
                    "stages": list(recorder.stages),
                },
            )

            measure.outcome = "completed"

        assert selection is not None
        record_measurement(store=chain.store, job=job, measure=selection)

    row = await _await_row(chain.pool, measurement_id)
    assert row["profiling_run_id"] == run_id
    assert row["outcome"] == "completed"
    assert row["collection_complete"] is True
    record = json.loads(row["record"])
    assert record["profiling_run_id"] == run_id
    assert "profiling_stopped" not in record.get("facts", {})
    assert "missing_fragments" not in record
    stages = [item for group in record["stages"] for item in group.get("children", [])]
    assert [item["stage"] for item in stages] == ["admission"]
