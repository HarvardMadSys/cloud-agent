"""The seam between the collector and the ingest, without a database.

A record the collector emits but the ingest refuses is a mismatch no single
link's tests can see. The real collector and the real validator meet here;
``tests/integration/storage/test_measurement_chain_db.py`` and
``tests/integration/servers/test_measurement_acceptance_db.py`` run the whole
chain into Postgres and back out through the Admin routes.
"""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.fake_storage import (
    FakeStorage,
)
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.jobs import (
    _attach_shared_workspace,
    _build_app,
    _create_job,
)
from tests.support.owners import use_session_secret
from tests.support.process_state import (
    flush_profiling_sink,
    forget_measured_interactions,
    forget_profiling,
)
from tests.support.start_fences import fenced

from cloud_agent.measurement import measurement_ingest
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent_host import operation_call
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_files import OPEN_PATH
from cloud_agent_shared.profiling.schema import ENV_PROFILING_RUN, ENV_PROFILING_SINK

RUN_ID = "e2e-run-1"
# Frozen for the module: a helper that re-derived it per call would state a
# different experiment every time, and the repository compares the instant.
# A day ahead, because it is fixed at import: a slow or serial run can reach
# these tests long after, and a run that expired before its test began selects
# nothing.
EXPIRES_AT = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)


@pytest.fixture(autouse=True)
def _deployment(monkeypatch, tmp_path):
    """One experiment, its sink, and the secrets the routes need."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "session-test-secret-32-bytes-minimum!")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "owner/name,o/n,private/repo")
    monkeypatch.setenv("ADMIN_TOKEN", "admin-e2e-test")
    use_session_secret(monkeypatch)
    monkeypatch.setenv(operation_profiling.ENV_PROFILING_MODE, operation_profiling.MODE_ENVIRONMENT)
    monkeypatch.setenv(
        ENV_PROFILING_RUN,
        json.dumps(
            {
                "run_id": RUN_ID,
                "operations": ["files.list", "files.open", "terminal.open"],
                "expires_at": EXPIRES_AT.isoformat(),
                "max_operations": 10,
                "target": {"sandbox_id": "asbx_e2e"},
            }
        ),
    )
    monkeypatch.setenv(ENV_PROFILING_SINK, str(tmp_path / "records.jsonl"))
    forget_profiling()
    forget_measured_interactions()
    yield
    forget_profiling()
    forget_measured_interactions()


class _SandboxManager(AnswersCalls):
    """A sandbox manager stand-in that speaks the same candidate protocol as the real one."""

    def __init__(self, *, delay_s: float = 0.03) -> None:
        self.delay_s = delay_s
        self.calls: list[str] = []

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    async def register_shared_sandbox(self, _sandbox: dict[str, object]) -> None:
        """Accept the manifest re-registration a workspace request performs."""
        return None

    @answers(OPEN_PATH)
    async def files(self, asked: Asked):
        """Answer one read, filed by the kind the read found."""
        path = asked.request.path
        self.calls.append(path)
        if self.delay_s:
            import asyncio

            await asyncio.sleep(self.delay_s)
        call = operation_call.open_call(
            asked.profiling, operations=("files.list", "files.open") if path else ("files.list",)
        )
        with call.stage("admission"):
            pass
        kind = "directory" if not path or path == "src" else "file"
        with call.stage("exec"):
            pass
        call.set_operation("files.list" if kind == "directory" else "files.open")
        body = (
            {"path": path, "kind": "directory", "entries": [], "writable": True}
            if kind == "directory"
            else {"path": path, "kind": "file", "content": "hello", "size": 5}
        )
        return call.answer(body)


@pytest.fixture
def store() -> FakeStorage:
    """The agent-jobs fake, carrying a real repository-shaped measurement port."""
    return FakeStorage()


@pytest_asyncio.fixture()
async def collector_client(store: FakeStorage, monkeypatch):
    """The control-plane routes a browser reaches, with a sandbox manager stand-in."""
    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = _build_app(store)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http, sandbox_manager


def _emitted() -> list[dict[str, object]]:
    """Return every record the collector froze, draining the exporter first."""
    flush_profiling_sink()
    sink = os.environ[ENV_PROFILING_SINK]
    if not os.path.exists(sink):
        return []
    with open(sink) as handle:
        return [json.loads(line) for line in handle if line.strip()]


def _manifest() -> dict[str, object]:
    """The experiment manifest the producer would send with its first record."""
    return {
        "run_id": RUN_ID,
        "operations": ["files.list", "files.open", "terminal.open"],
        "target": {"sandbox_id": "asbx_e2e"},
        "expires_at": EXPIRES_AT.isoformat(),
        "config_version": 1,
        "admission_instances": [{"instance": "cp-e2e", "max_operations": 10}],
    }


def _validated(record: dict[str, Any], *, run: Any = None) -> Any:
    """Validate a record the way the endpoint does, checks included.

    Deliberately not a shortcut: the point of this file is the seam, and a
    helper that ran fewer checks than the route would let a record pass here
    that production refuses.
    """
    stored = measurement_ingest.validate_measurement(record)
    measurement_ingest.require_record_matches_its_experiment(
        record=record,
        run=measurement_ingest.validate_run(run) if run is not None else None,
        now=datetime.now(UTC),
    )
    return stored


def test_real_nested_spans_survive_the_producer_ingest_seam():
    """The producer's nested span shape is part of the accepted v3 wire record."""
    measurement = operation_profiling.start_operation(
        operation="files.list",
        producer="control-plane",
        coverage_scope="server_request",
    )
    assert measurement is not None
    assert operation_profiling.bind(measurement, sandbox_id="asbx_e2e")

    with (
        operation_profiling.span(measurement, "outer"),
        operation_profiling.span(measurement, "inner"),
    ):
        pass

    record = operation_profiling.frozen_record(measurement, "completed")
    assert record is not None
    assert all(set(span) <= operation_profiling.V3_SPAN_FIELDS for span in record["spans"])

    stored = _validated(record, run=_manifest())
    outer, inner = stored.record["spans"]
    assert "parent_span_id" not in outer
    assert inner["parent_span_id"] == outer["span_id"]


async def test_a_record_never_carries_the_file_it_read(
    collector_client, store: FakeStorage, monkeypatch
):
    """The chain's content-free promise is enforceable at the seam."""
    browser, _sandbox_manager = collector_client
    job_id = await _create_job(browser)
    _attach_shared_workspace(store, job_id)
    store.jobs[job_id]["thread_sandbox"].update({"sandbox_id": "asbx_e2e", "host": "host-e2e"})

    response = await browser.get(f"/v1/agent/jobs/{job_id}/files?path=README.md")
    assert response.status_code == 200
    record = _emitted()[0]

    # The sandbox manager's answer is in the response body, and only the kind it found
    # is in the record: the content and the path stayed behind.
    assert response.json()["content"] == "hello"
    serialized = json.dumps(record)
    assert "hello" not in serialized
    assert "README.md" not in serialized
    assert record["facts"]["kind"] == "file"
