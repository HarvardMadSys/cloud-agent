"""The metrics endpoint: what it says, what it never says, and where it is not."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import json
import os
import re
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx
import pytest
import yaml
from fastapi import FastAPI, Request
from fastapi.routing import APIRoute
from prometheus_client import CollectorRegistry, generate_latest
from prometheus_client.parser import text_string_to_metric_families
from starlette.requests import ClientDisconnect
from starlette.responses import PlainTextResponse, StreamingResponse
from tests.support.fake_postgres import FakePostgres
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent import app as app_module
from cloud_agent.bootstrap.background_loops import LoopState
from cloud_agent.bootstrap.lifespan import DATABASE_POOL_SIZE, create_database_pool
from cloud_agent.domain.execution import TERMINAL_STATES
from cloud_agent.domain.metrics import (
    BackgroundQueue,
    DeploymentReading,
    HostSlots,
    HostSuccesses,
    PoolUsage,
    QueueFigures,
    TurnProgress,
)
from cloud_agent.metrics import (
    METRICS_PORT,
    http as http_module,
    install_metrics,
    turns as turns_module,
)
from cloud_agent.metrics.database_pool import POOL_WAIT
from cloud_agent.metrics.http import HTTP_REQUESTS, HttpMetrics
from cloud_agent.metrics.turns import READ_TTL_S, DeploymentMetrics

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 1, 1, tzinfo=UTC)

#: Every metric with its labels. A new label is a decision about cardinality
#: and privacy, so it is made here too.
DEPLOYMENT_METRICS = {
    "cloud_agent_queued_turns": set(),
    "cloud_agent_oldest_queued_turn_age_seconds": set(),
    "cloud_agent_turn_start_wait_seconds": {"le"},
    "cloud_agent_turns_finished": {"result", "host"},
    "cloud_agent_host_slots_total": {"host"},
    "cloud_agent_host_slots_used": {"host"},
    "cloud_agent_host_loop_last_success_timestamp_seconds": {"host", "loop"},
    "cloud_agent_db_pool_connections_in_use": set(),
    "cloud_agent_db_pool_connections_max": set(),
    "cloud_agent_background_queue_waiting": {"queue"},
    "cloud_agent_background_queue_oldest_due_age_seconds": {"queue"},
    "cloud_agent_background_queue_given_up": {"queue"},
    "cloud_agent_background_loop_up": {"loop"},
    "cloud_agent_background_loop_restarts": {"loop"},
    "cloud_agent_background_loop_last_success_timestamp_seconds": {"loop"},
}
PROCESS_METRICS = {
    "cloud_agent_http_requests": {"route", "method", "status_class"},
    "cloud_agent_http_request_duration_seconds": {"route", "method", "le"},
    "cloud_agent_db_pool_acquire_wait_seconds": {"le"},
}


def _reading(*turns: TurnProgress, at: datetime = NOW) -> DeploymentReading:
    return DeploymentReading(
        read_at=at,
        queued=2,
        oldest_wait_s=42.0,
        hosts=(
            HostSlots(host="host-a", slots=3, used=2),
            HostSlots(host="host-b", slots=None, used=0),
        ),
        turns=turns,
        successes=(
            HostSuccesses("host-a", 1000.5, {"claims": 900, "idle_sweep": 10}),
            HostSuccesses("host-gone", 5.0, {}),
        ),
    )


_QUEUES = (
    QueueFigures(BackgroundQueue.FORKS, waiting=3, oldest_due_age_s=61.5, given_up=1),
    QueueFigures(BackgroundQueue.ANNOUNCEMENTS, waiting=0, oldest_due_age_s=0, given_up=0),
)


class _Source:
    """Answers each read with the next of ``readings``, the last one from then on."""

    def __init__(self, *readings: DeploymentReading | Exception) -> None:
        self.readings = list(readings)
        self.asked: list[tuple[datetime | None, set[str]]] = []
        self.queues: tuple[QueueFigures, ...] | Exception = _QUEUES
        self.queue_reads = 0

    def pool_usage(self) -> PoolUsage:
        return PoolUsage(in_use=4, size=10)

    async def read_deployment(self, *, since, followed, **_cap) -> DeploymentReading:
        self.asked.append((since, set(followed)))
        await asyncio.sleep(0)
        answer = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def read_background_queues(self, **_limit) -> tuple[QueueFigures, ...]:
        self.queue_reads += 1
        if isinstance(self.queues, Exception):
            raise self.queues
        return self.queues


def _loops(*states: LoopState) -> SimpleNamespace:
    return SimpleNamespace(states=lambda: list(states))


def _samples(text: str) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    return {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in text_string_to_metric_families(text)
        for sample in family.samples
    }


def _finished(registry: CollectorRegistry) -> dict[tuple[str, str], float]:
    """The turns that a scrape counts as ended, by Host and result."""
    return {
        (dict(labels)["host"], dict(labels)["result"]): value
        for (name, labels), value in _samples(generate_latest(registry).decode()).items()
        if name == "cloud_agent_turns_finished_total"
    }


def _labels(text: str) -> dict[str, set[str]]:
    return {
        family.name: {label for sample in family.samples for label in sample.labels}
        for family in text_string_to_metric_families(text)
    }


@pytest.fixture
def no_ttl(monkeypatch) -> None:
    monkeypatch.setattr(turns_module, "READ_TTL_S", 0.0)


# --- Where the endpoint is ------------------------------------------------------


@asynccontextmanager
async def _no_lifespan(app, **kwargs):
    use_services(app, storage=SimpleNamespace(metrics=_Source(_reading())))
    yield


@pytest.fixture(scope="module")
def built_app():
    """The API as ``factory`` builds it, without its lifespan, and built once for the module.

    Building it and its schema takes seconds, and no test here changes it.
    """

    @functools.cache
    def build(factory: str) -> FastAPI:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(app_module, "lifespan", _no_lifespan)
            return getattr(app_module, factory)()

    return build


@pytest.mark.parametrize("factory", ["create_app", "create_control_plane_app"])
async def test_the_api_has_no_metrics_route(factory, built_app) -> None:
    app = built_app(factory)
    assert not [path for path in app.openapi()["paths"] if "metrics" in path]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://api"
    ) as client:
        for path in ("/metrics", "/metrics/", "/v1/agent/metrics", "/admin/agent/metrics"):
            assert (await client.get(path)).status_code == 404, path


def test_the_image_serves_metrics_and_compose_publishes_no_port_for_them() -> None:
    compose = yaml.safe_load((ROOT / "deploy/control-plane/docker-compose.yml").read_text())
    published = [
        str(port) for service in compose["services"].values() for port in service.get("ports", [])
    ]
    assert published
    assert not [port for port in published if port.endswith(f":{METRICS_PORT}")]
    assert str(METRICS_PORT) not in (ROOT / "deploy/control-plane/edge.nginx.conf").read_text()
    dockerfile = (ROOT / "deploy/control-plane/Dockerfile").read_text()
    assert "cloud_agent.app:create_control_plane_app" in dockerfile
    exposed = [line for line in dockerfile.splitlines() if line.startswith("EXPOSE")]
    assert exposed == ["EXPOSE 8000"]


# --- The listener ---------------------------------------------------------------


def _application(source: _Source, port: int) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app):
        use_services(
            app,
            storage=SimpleNamespace(metrics=source),
            background_loops=_loops(
                LoopState("reaper_task", alive=True, restarts=0, succeeded_at=1_790_000_000.0),
                LoopState("settings_task", alive=False, restarts=1),
                LoopState("capacity_task", alive=True, restarts=7, crash_looping=True),
            ),
        )
        yield {"kept": True}

    app = FastAPI(lifespan=lifespan)

    @app.get("/v1/things/{thing_id}")
    async def thing(thing_id: str) -> dict[str, str]:
        return {"id": thing_id}

    install_metrics(app, port=port)
    return app


async def test_a_scrape_holds_the_expected_metrics_and_labels_and_nothing_a_user_supplied(
    free_port,
) -> None:
    port = free_port()
    turn = TurnProgress(turn_id="ajob_secret", state="running", start_wait_s=None, host="host-a")
    app = _application(_Source(_reading(turn)), port)
    async with (
        app.router.lifespan_context(app) as state,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        assert state == {"kept": True}, "the application's own lifespan state is lost"
        await api.get("/v1/things/customer-repository?token=query-secret")
        await api.get("/no/such/customer-path")
        await api.request("CUSTOMVERB", "/v1/things/x")
        answer = await scraper.get("/metrics")
        assert (await scraper.get("/")).status_code == 404
        assert (await scraper.post("/metrics")).status_code == 404

    assert answer.status_code == 200
    assert answer.headers["content-type"].startswith("text/plain; version=")
    assert _labels(answer.text) == DEPLOYMENT_METRICS | PROCESS_METRICS
    for supplied in ("secret", "customer", "CUSTOMVERB"):
        assert supplied not in answer.text
    samples = _samples(answer.text)
    for route, method, status in (
        ("/v1/things/{thing_id}", "GET", "2xx"),
        ("unmatched", "GET", "4xx"),
        ("/v1/things/{thing_id}", "other", "4xx"),
    ):
        labels = (("method", method), ("route", route))
        assert samples[("cloud_agent_http_request_duration_seconds_count", labels)] >= 1, labels
        labels = (*labels, ("status_class", status))
        assert samples[("cloud_agent_http_requests_total", labels)] >= 1, labels
    assert samples[("cloud_agent_queued_turns", ())] == 2
    assert samples[("cloud_agent_oldest_queued_turn_age_seconds", ())] == 42
    for figure, forks in (("waiting", 3), ("oldest_due_age_seconds", 61.5), ("given_up", 1)):
        name = f"cloud_agent_background_queue_{figure}"
        assert samples[(name, (("queue", "forks"),))] == forks
        assert samples[(name, (("queue", "announcements"),))] == 0
    host = (("host", "host-a"),)
    assert samples[("cloud_agent_host_slots_total", host)] == 3
    assert samples[("cloud_agent_host_slots_used", host)] == 2
    # A Host that is gone keeps its line, by which an alert finds it.
    succeeded = "cloud_agent_host_loop_last_success_timestamp_seconds"
    assert {labels: at for (name, labels), at in samples.items() if name == succeeded} == {
        (("host", "host-a"), ("loop", "heartbeat")): 1000.5,
        (("host", "host-a"), ("loop", "claims")): 900,
        (("host", "host-a"), ("loop", "idle_sweep")): 10,
        (("host", "host-gone"), ("loop", "heartbeat")): 5,
    }
    assert samples[("cloud_agent_db_pool_connections_in_use", ())] == 4
    assert samples[("cloud_agent_db_pool_connections_max", ())] == 10

    # Every loop the process started, and no other. One that is alive between
    # two crashes does not count as up.
    for metric, expected in (
        ("up", {"reaper_task": 1, "settings_task": 0, "capacity_task": 0}),
        ("restarts_total", {"reaper_task": 0, "settings_task": 1, "capacity_task": 7}),
        (
            "last_success_timestamp_seconds",
            {"reaper_task": 1_790_000_000, "settings_task": 0, "capacity_task": 0},
        ),
    ):
        name = f"cloud_agent_background_loop_{metric}"
        assert {
            labels[0][1]: value for (sample, labels), value in samples.items() if sample == name
        } == expected

    with pytest.raises(OSError):
        await asyncio.open_connection("127.0.0.1", port)


async def test_no_scrape_is_answered_while_the_application_starts_or_stops(free_port) -> None:
    """Loops that are not started yet, or already cancelled, are never seen as down."""
    port = free_port()
    refused = []

    async def probe(when: str) -> None:
        with pytest.raises(OSError):
            await asyncio.open_connection("127.0.0.1", port)
        refused.append(when)

    @asynccontextmanager
    async def lifespan(app):
        use_services(
            app, storage=SimpleNamespace(metrics=_Source(_reading())), background_loops=_loops()
        )
        await probe("starting")
        yield
        await probe("stopping")

    app = FastAPI(lifespan=lifespan)
    install_metrics(app, port=port)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        assert (await scraper.get("/metrics")).status_code == 200
    assert refused == ["starting", "stopping"]


_SERVED = """
from contextlib import asynccontextmanager
from types import SimpleNamespace

from fastapi import FastAPI
from tests.support.services import use_services
from tests.unit.test_metrics import _loops, _reading, _Source

from cloud_agent.metrics import install_metrics


@asynccontextmanager
async def lifespan(app):
    storage = SimpleNamespace(metrics=_Source(_reading()))
    use_services(app, storage=storage, background_loops=_loops())
    yield


def create():
    app = FastAPI(lifespan=lifespan)
    app.get("/v1/asked")(lambda: "ok")
    install_metrics(app, port={port})
    return app
"""


async def test_the_api_keeps_its_access_log_beside_the_listener(tmp_path, free_port) -> None:
    """Both servers share uvicorn's process-wide loggers, so this runs the image's command."""
    api_port, metrics_port = free_port(), free_port()
    (tmp_path / "served.py").write_text(_SERVED.format(port=metrics_port))
    dockerfile = (ROOT / "deploy/control-plane/Dockerfile").read_text()
    command = json.loads(dockerfile[dockerfile.rindex("CMD [") + 4 :].replace("\\\n", ""))
    assert command[0] == "uvicorn"
    command[1] = "served:create"
    command[command.index("--host") + 1] = "127.0.0.1"
    command[command.index("--port") + 1] = str(api_port)
    log = tmp_path / "log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [sys.executable, "-m", *command],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": f"{tmp_path}:{ROOT}:{ROOT / 'apps/backend'}"},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        async with asyncio.timeout(60), httpx.AsyncClient() as client:
            while True:
                assert server.poll() is None, log.read_text()
                with contextlib.suppress(httpx.TransportError):
                    scrape = await client.get(f"http://127.0.0.1:{metrics_port}/metrics")
                    assert scrape.status_code == 200
                    answer = await client.get(f"http://127.0.0.1:{api_port}/v1/asked")
                    assert answer.status_code == 200
                    break
                await asyncio.sleep(0.1)
    finally:
        server.terminate()
        await asyncio.to_thread(server.wait, 30)
    logged = log.read_text()
    assert logged.count('"GET /v1/asked HTTP/1.1" 200') == 1, logged
    assert "/metrics" not in logged


async def test_a_taken_port_leaves_the_application_running() -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        app = _application(_Source(_reading()), taken.getsockname()[1])
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://api") as api,
        ):
            assert (await api.get("/v1/things/a")).status_code == 200


# --- The database's values ------------------------------------------------------


async def test_a_scrape_answers_with_the_database_down(no_ttl) -> None:
    registry = CollectorRegistry()
    source = _Source(ConnectionRefusedError("down"), _reading())
    source.queues = ConnectionRefusedError("down")
    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    await metrics.refresh()
    down = _samples(generate_latest(registry).decode())
    counted = _finished(registry)
    assert down[("cloud_agent_db_pool_connections_in_use", ())] == 4
    of_the_database = ("cloud_agent_queued", "cloud_agent_host", "cloud_agent_background_queue")
    assert not [name for name, _ in down if name.startswith(of_the_database)]
    # The counts stay: they are this process's own.
    assert counted[("", "failed")] == 0

    await metrics.refresh()
    up = _samples(generate_latest(registry).decode())
    assert up[("cloud_agent_queued_turns", ())] == 2


def _of_the_queues(registry: CollectorRegistry) -> tuple[bool, bool]:
    """Whether a scrape has the turn queue's gauges, and the background queues'."""
    names = {name for name, _ in _samples(generate_latest(registry).decode())}
    return (
        "cloud_agent_queued_turns" in names,
        any(name.startswith("cloud_agent_background_queue_") for name in names),
    )


@pytest.mark.parametrize("fault", ["fails", "takes too long", "ignores its cancellation"])
async def test_only_its_own_gauges_are_missing_without_the_background_read(
    no_ttl, monkeypatch, caplog, fault
) -> None:
    monkeypatch.setattr(turns_module, "BACKGROUND_QUEUES_TIMEOUT_S", 0.01)
    monkeypatch.setattr(turns_module, "asyncio", _ImpatientAsyncio())
    source, registry, answered = _Source(_reading()), CollectorRegistry(), asyncio.Event()
    read = source.read_background_queues

    async def faulty(**_limit) -> tuple[QueueFigures, ...]:
        if fault == "fails":
            raise ConnectionResetError("gone")
        while not answered.is_set():
            try:
                await answered.wait()
            except asyncio.CancelledError:
                if fault == "takes too long":
                    raise
        return _QUEUES

    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    await metrics.refresh()
    assert _of_the_queues(registry) == (True, True)
    monkeypatch.setattr(source, "read_background_queues", faulty)
    async with asyncio.timeout(2):
        for reads in (2, 3):
            await metrics.refresh()
            assert _of_the_queues(registry) == (True, False)
            assert len(source.asked) == reads, "the other read waited for this one"
    failures = [r.event for r in caplog.records if getattr(r, "event", "").endswith("_read_failed")]
    assert failures == ["background_queues_read_failed"], "an outage is logged once"

    answered.set()
    monkeypatch.setattr(source, "read_background_queues", read)
    await metrics.refresh()
    assert _of_the_queues(registry) == (True, True)
    await metrics.close()


async def test_the_background_gauges_stay_without_the_other_read(no_ttl) -> None:
    source, registry = _Source(_reading(), ConnectionResetError("gone")), CollectorRegistry()
    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    await metrics.refresh()
    await metrics.refresh()
    assert _of_the_queues(registry) == (False, True)


async def test_a_read_that_ignores_its_cancellation_holds_up_no_scrape(monkeypatch) -> None:
    """A connection to a database that vanished can wait on the cancellation as well."""
    monkeypatch.setattr(turns_module, "READ_TIMEOUT_S", 0.01)
    answered = asyncio.Event()
    source = _Source(_reading())

    async def stuck(**_kwargs):
        source.asked.append((None, set()))
        while not answered.is_set():
            try:
                await answered.wait()
            except asyncio.CancelledError:
                continue
        return _reading()

    monkeypatch.setattr(source, "read_deployment", stuck)
    registry = CollectorRegistry()
    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    monkeypatch.setattr(turns_module, "asyncio", _ImpatientAsyncio())
    async with asyncio.timeout(2):
        await metrics.refresh()
        await metrics.refresh()
    assert len(source.asked) == 1, "a second scrape took another connection"
    text = generate_latest(registry).decode()
    assert "cloud_agent_queued_turns" not in text
    answered.set()
    await metrics.close()


class _ImpatientAsyncio:
    """``asyncio``, whose ``wait`` gives up at once, so the test needs no real second."""

    def __getattr__(self, name):
        return getattr(asyncio, name)

    async def wait(self, tasks, timeout=None):
        return await asyncio.wait(tasks, timeout=None if timeout is None else 0.05)


async def test_scrapes_within_the_ttl_share_one_read(monkeypatch) -> None:
    clock = SimpleNamespace(now=0.0)
    monkeypatch.setattr(turns_module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    source = _Source(OSError("down"), _reading())
    metrics = DeploymentMetrics(partial_storage(metrics=source), CollectorRegistry())
    await asyncio.gather(*(metrics.refresh() for _ in range(5)))
    clock.now = READ_TTL_S - 1
    await metrics.refresh()
    assert len(source.asked) == source.queue_reads == 1, "a failed read is kept for the TTL too"
    clock.now = READ_TTL_S
    await metrics.refresh()
    assert len(source.asked) == source.queue_reads == 2


async def test_each_turn_is_counted_once_across_overlapping_reads(no_ttl) -> None:
    def turn(name: str, state: str, wait: float | None = None) -> TurnProgress:
        return TurnProgress(turn_id=name, state=state, start_wait_s=wait, host="host-a")

    later = [NOW + timedelta(minutes=minute) for minute in range(4)]
    source = _Source(
        _reading(turn("old", "running"), turn("next", "queued"), at=later[0]),
        # "old" ends, "next" starts, and "short" began and ended between reads.
        _reading(
            turn("old", "succeeded"),
            turn("next", "running", 7.0),
            turn("short", "failed", 1.0),
            at=later[1],
        ),
        # The reads overlap: the same facts again.
        _reading(turn("next", "running", 7.0), turn("short", "failed", 1.0), at=later[2]),
        _reading(turn("next", "cancelled"), at=later[3]),
    )
    registry = CollectorRegistry()
    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    for _ in range(4):
        await metrics.refresh()

    samples = _samples(generate_latest(registry).decode())
    assert {key: value for key, value in _finished(registry).items() if value} == {
        ("host-a", "succeeded"): 1,
        ("host-a", "failed"): 1,
        ("host-a", "cancelled"): 1,
    }
    assert samples[("cloud_agent_turn_start_wait_seconds_count", ())] == 2
    assert samples[("cloud_agent_turn_start_wait_seconds_sum", ())] == 8
    # Nothing before the first read is asked for, then a minute of overlap.
    assert source.asked == [
        (None, set()),
        (later[0], {"old", "next"}),
        (later[0], {"next"}),
        (later[1], {"next"}),
    ]


async def test_a_host_starts_at_zero_before_its_first_turn_is_counted(no_ttl) -> None:
    """Prometheus's ``increase`` leaves out what a series first appears with."""

    def turn(name: str, state: str, host: str | None) -> TurnProgress:
        return TurnProgress(turn_id=name, state=state, start_wait_s=None, host=host)

    def failed() -> dict[str, float]:
        return {
            host: value
            for (host, result), value in _finished(registry).items()
            if result == "failed"
        }

    # Offline, so not among the Hosts of any read: only its turn names it.
    ended = turn("short", "failed", "offline")
    source = _Source(
        _reading(turn("old", "running", "host-a")),
        _reading(turn("old", "failed", "host-a"), ended, turn("unclaimed", "failed", None)),
        _reading(turn("old", "failed", "host-a"), ended, turn("unclaimed", "failed", None)),
        _reading(ended),
    )
    registry = CollectorRegistry()
    metrics = DeploymentMetrics(partial_storage(metrics=source), registry)
    assert failed() == {"": 0}
    await metrics.refresh()
    assert failed() == {"": 0, "host-a": 0, "host-b": 0}
    assert set(_finished(registry)) == {
        (host, result) for host in ("", "host-a", "host-b") for result in TERMINAL_STATES
    }
    await metrics.refresh()
    assert failed() == {"": 1, "host-a": 1, "host-b": 0, "offline": 0}
    for _ in range(2):
        await metrics.refresh()
        assert failed() == {"": 1, "host-a": 1, "host-b": 0, "offline": 1}
    # Asked for by name until it is counted, however long ago it was created.
    assert [followed for _since, followed in source.asked] == [set(), {"old"}, {"short"}, set()]


# --- Requests -------------------------------------------------------------------


def _count(*labels: str) -> float:
    return HTTP_REQUESTS.labels(*labels)._value.get()


async def test_an_event_stream_is_passed_on_piece_by_piece_and_recorded_when_it_starts() -> None:
    more = asyncio.Event()
    app = FastAPI()

    @app.get("/test-stream")
    async def stream() -> StreamingResponse:
        async def events():
            yield b"data: 1\n\n"
            await more.wait()
            yield b"data: 2\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    sent: asyncio.Queue = asyncio.Queue()
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "GET",
        "path": "/test-stream",
        "raw_path": b"/test-stream",
        "query_string": b"",
        "root_path": "",
        "headers": [],
    }

    async def receive():
        await asyncio.Event().wait()

    serving = asyncio.create_task(HttpMetrics(app)(scope, receive, sent.put))
    async with asyncio.timeout(5):
        assert (await sent.get())["type"] == "http.response.start"
        assert (await sent.get())["body"] == b"data: 1\n\n"
        assert sent.empty() and not serving.done()
        assert _count("/test-stream", "GET", "2xx") == 1
        more.set()
        assert (await sent.get())["body"] == b"data: 2\n\n"
        await serving
    assert _count("/test-stream", "GET", "2xx") == 1


def _served_templates(routes, prefix: str = "") -> Iterator[tuple[str, str]]:
    """Each route's method and full template, following included routers and their prefixes."""
    for route in routes:
        included = getattr(route, "original_router", None)
        if included is not None:
            yield from _served_templates(included.routes, prefix + route.include_context.prefix)
            continue
        for method in route.methods:
            yield method, prefix + route.path


async def test_every_route_of_the_api_is_labelled_with_its_full_template(
    monkeypatch, built_app
) -> None:
    """A router included by another adds its prefix; the label has it, as openapi.json does."""
    app = built_app("create_app")
    published = {
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    }
    # Some routes are left out of the schema, and some paths take any text.
    served = {
        (method, path.replace(":path}", "}")): path
        for method, path in _served_templates(app.routes)
    }
    assert published <= set(served)

    seen: list[tuple[str, str]] = []

    class _Labels:
        def labels(self, route, method, *_status):
            seen.append((method, route))
            return SimpleNamespace(inc=lambda: None, observe=lambda _seconds: None)

    monkeypatch.setattr(http_module, "HTTP_REQUESTS", _Labels())
    monkeypatch.setattr(http_module, "HTTP_DURATION", SimpleNamespace(labels=_Labels().labels))

    # Routing alone: the matched route answers without running.
    async def answered(self, scope, receive, send):
        await PlainTextResponse("")(scope, receive, send)

    monkeypatch.setattr(APIRoute, "handle", answered)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=HttpMetrics(app)), base_url="http://api"
    ) as client:
        for method, template in published | set(served):
            seen.clear()
            await client.request(method, re.sub(r"\{[^}]+\}", "1", template))
            assert {(m, r.replace(":path}", "}")) for m, r in seen} == {(method, template)}


async def test_an_upload_its_client_abandons_is_not_counted_as_a_server_error() -> None:
    """Nobody got an answer: it is neither the API's failure nor a refusal."""
    app = FastAPI()

    @app.post("/test-upload")
    async def upload(request: Request) -> None:
        async for _ in request.stream():
            pass

    messages = [
        {"type": "http.request", "body": b"half", "more_body": True},
        {"type": "http.disconnect"},
    ]

    async def receive():
        return messages.pop(0)

    async def send(_message):
        pass

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "path": "/test-upload",
        "raw_path": b"/test-upload",
        "query_string": b"",
        "root_path": "",
        "headers": [],
    }
    app.add_middleware(HttpMetrics)
    with pytest.raises(ClientDisconnect):
        await app(scope, receive, send)
    assert _count("/test-upload", "POST", "client_disconnect") == 1
    assert _count("/test-upload", "POST", "5xx") == 0


@pytest.mark.parametrize("started", [False, True])
async def test_a_cancelled_request_is_counted_only_if_it_was_answered(started) -> None:
    """The answer passes through as it is, and so does the cancellation."""
    start = {"type": "http.response.start", "status": 200}
    sent: list[dict] = []

    async def send(outgoing):
        sent.append(outgoing)

    async def cancelled(scope, receive, send):
        if started:
            await send(start)
        raise asyncio.CancelledError

    def counts() -> dict[str, float]:
        kinds = ("2xx", "4xx", "5xx", "client_disconnect")
        return {kind: _count("unmatched", "GET", kind) for kind in kinds}

    before = counts()
    with pytest.raises(asyncio.CancelledError):
        await HttpMetrics(cancelled)({"type": "http", "method": "GET"}, None, send)
    assert sent == ([start] if started else [])
    added = {kind: after - before[kind] for kind, after in counts().items() if after > before[kind]}
    assert added == ({"2xx": 1} if started else {})


async def test_an_unhandled_error_is_recorded_as_5xx_and_raised() -> None:
    async def broken(scope, receive, send):
        raise RuntimeError("bug")

    before = _count("unmatched", "GET", "5xx")
    with pytest.raises(RuntimeError, match="bug"):
        await HttpMetrics(broken)({"type": "http", "method": "GET"}, None, None)
    assert _count("unmatched", "GET", "5xx") == before + 1


# --- The connection pool --------------------------------------------------------


async def test_every_way_to_take_a_connection_records_its_wait() -> None:
    def waits() -> tuple[float, float]:
        samples = {sample.name: sample.value for sample in POOL_WAIT.collect()[0].samples}
        name = "cloud_agent_db_pool_acquire_wait_seconds"
        return samples[f"{name}_count"], samples[f"{name}_sum"]

    async with FakePostgres() as server:
        pool = await create_database_pool(server.dsn)
        try:
            count, total = waits()
            async with pool.acquire() as conn:
                await conn.execute("SELECT 1")
            await pool.execute("SELECT 1")
            held = [await pool.acquire() for _ in range(DATABASE_POOL_SIZE)]
            assert waits()[0] == count + 2 + DATABASE_POOL_SIZE

            with pytest.raises(TimeoutError):
                await pool.acquire(timeout=0.05)
            assert waits()[0] == count + 3 + DATABASE_POOL_SIZE
            assert waits()[1] >= total + 0.05
            for conn in held:
                await pool.release(conn)
        finally:
            pool.terminate()
