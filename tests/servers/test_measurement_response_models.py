"""The measurement and profiling-control routes publish what they send, and send it unchanged.

The control answers here come from the real service behind the real routes. Each must validate
against the model the OpenAPI document names for it and keep every key, none added and none lost.
The stored measurements' answers are checked against a real database in
``tests/integration/storage/test_measurement_chain_db.py``.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.servers.test_compute_response_models import described
from tests.servers.test_profiling_control_api import (
    HOST,
    _client,
    _default_admin_mode as _default_admin_mode,
    _FakeStorage,
)
from tests.support.process_state import forget_profiling
from tests.support.services import use_services

from cloud_agent.api import admin_measurements, admin_profiling_control
from cloud_agent.measurement import measurement_writer
from cloud_agent.measurement.measurement_writer import MeasurementWriter
from cloud_agent.schemas import measurement_views as views
from cloud_agent_shared import operation_profiling

CONTROL = "/admin/agent/profiling-control"
RUNS = "/admin/agent/profiling-runs"


@pytest.mark.parametrize("router", [admin_measurements.router, admin_profiling_control.router])
def test_every_route_publishes_its_answer_without_filtering_it(router) -> None:
    app = FastAPI()
    use_services(app)
    app.include_router(router)
    paths = app.openapi()["paths"]
    for route in router.routes:
        for method in route.methods - {"HEAD"}:
            responses = paths[route.path][method.lower()]["responses"]
            (success,) = (code for code in responses if code.startswith("2"))
            schema = responses[success]["content"]["application/json"]["schema"]
            assert schema["$ref"].startswith("#/components/schemas/"), (method, route.path)
            # The model only documents the answer: the route sends what its store built.
            assert route.response_model is None, (method, route.path)


def test_a_start_a_live_run_and_a_stop_are_described() -> None:
    storage = _FakeStorage()
    with _client(storage) as client:
        idle = client.get(CONTROL)
        started = client.post(
            RUNS,
            json={
                "request_id": "req-1",
                "expected_revision": 0,
                "operations": ["attempt.startup", "files.list"],
                "target": {"host": HOST},
                "duration_seconds": 600,
            },
        )
        live = client.get(CONTROL)
        run_id = started.json()["run_id"]
        stopped = client.post(f"{RUNS}/{run_id}/stop", json={"request_id": "req-2"})
        after = client.get(CONTROL)

    assert started.status_code == 201, started.text
    assert stopped.status_code == 200, stopped.text
    described(views.ProfilingControlSnapshot, idle.json())
    described(views.ProfilingCommandResponse, started.json())
    assert described(views.ProfilingControlSnapshot, live.json())["run"]["run_id"] == run_id
    described(views.ProfilingCommandResponse, stopped.json())
    body = described(views.ProfilingControlSnapshot, after.json())
    assert body["last_stopped_run"]["lifecycle"] == "stopped"
    assert body["server_time"].endswith("+00:00")


def test_a_continuous_run_is_described() -> None:
    with _client(_FakeStorage()) as client:
        started = client.post(
            RUNS,
            json={
                "request_id": "req-1",
                "expected_revision": 0,
                "operations": ["terminal.open"],
                "target": {"host": None},
                "duration_seconds": None,
            },
        )
    assert started.status_code == 201, started.text
    run = described(views.ProfilingCommandResponse, started.json())["control"]["run"]
    assert run["continuous"] is True
    assert run["target"] == {}


@pytest.mark.parametrize(
    "mode", [operation_profiling.MODE_ENVIRONMENT, operation_profiling.MODE_DISABLED]
)
def test_a_deployment_the_admin_api_does_not_control_is_described(monkeypatch, mode) -> None:
    monkeypatch.setenv(operation_profiling.ENV_PROFILING_MODE, mode)
    forget_profiling()
    with _client(_FakeStorage()) as client:
        body = client.get(CONTROL).json()
    described(views.ProfilingControlSnapshot, body)
    assert body["operations"]["selectable"] == {}
    assert body["bounds"] == {}


def test_the_writer_status_is_described() -> None:
    local = MeasurementWriter()
    local.counts.note("queue_count")
    measurement_writer.reset_writer(local)
    try:
        app = FastAPI()
        use_services(app)
        app.include_router(admin_measurements.router)
        with TestClient(app, headers={"Authorization": "Bearer test-admin-token"}) as client:
            response = client.get("/admin/agent/measurement-writer")
    finally:
        measurement_writer.reset_writer(None)
    assert response.status_code == 200, response.text
    assert described(views.MeasurementWriterStatus, response.json())["counts"]["reasons"] == {
        "queue_count": 1
    }
