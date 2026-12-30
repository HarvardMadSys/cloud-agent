"""The relays' metrics: the API's names, on a port no sandbox reaches.

A sandbox's tunnel ends at each relay's own port, so that port must not answer
a scrape, and the second port must be open only in containers that no sandbox
network is attached to. The queue, turn, Host and background-loop values stay
with the API process, which would otherwise not be the only one to count them.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import socket
import subprocess
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import yaml
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from prometheus_client.parser import text_string_to_metric_families
from tests.servers.test_model_relay import _Store as ModelStore
from tests.support.services import started_kind, use_services
from tests.unit.test_metrics import _loops, _reading, _Source as DeploymentSource

from cloud_agent import app as app_module, metrics
from cloud_agent.api.deps import get_storage
from cloud_agent.bootstrap.background_loops import LoopState
from cloud_agent.domain.metrics import PoolUsage
from cloud_agent.metrics import METRICS_PORT
from cloud_agent.metrics.http import HTTP_DURATION, HTTP_REQUESTS
from cloud_agent.relays.github import relay as github_relay
from cloud_agent.relays.mcp import relay as mcp_relay
from cloud_agent.relays.model import relay as model_relay
from cloud_agent.tokens import mint_residency_model_token

ROOT = Path(__file__).resolve().parents[2]

#: Every metric a relay serves, with its labels.
RELAY_METRICS = {
    "cloud_agent_http_requests": {"route", "method", "status_class"},
    "cloud_agent_http_request_duration_seconds": {"route", "method", "le"},
    "cloud_agent_db_pool_connections_in_use": set(),
    "cloud_agent_db_pool_connections_max": set(),
    "cloud_agent_db_pool_acquire_wait_seconds": {"le"},
}

#: What the API process serves besides those.
API_ONLY_METRICS = {
    "cloud_agent_queued_turns",
    "cloud_agent_oldest_queued_turn_age_seconds",
    "cloud_agent_turn_start_wait_seconds",
    "cloud_agent_turns_finished",
    "cloud_agent_host_slots_total",
    "cloud_agent_host_slots_used",
    "cloud_agent_background_queue_waiting",
    "cloud_agent_background_queue_oldest_due_age_seconds",
    "cloud_agent_background_queue_given_up",
    "cloud_agent_host_loop_last_success_timestamp_seconds",
    "cloud_agent_background_loop_up",
    "cloud_agent_background_loop_restarts",
    "cloud_agent_background_loop_last_success_timestamp_seconds",
}

#: Each Compose service, the application it runs, and the same one without metrics.
RELAYS = {
    "mcp-relay": ("create_measured_mcp_app", "create_mcp_app"),
    "github-relay": ("create_measured_github_relay_app", "create_github_relay_app"),
    "model-relay": ("create_measured_model_relay_app", "create_model_relay_app"),
}

#: What each relay answers to a path that is not one of its own, and under which route.
STRANGER = {
    "mcp-relay": (404, "unmatched"),
    "github-relay": (421, "/{path:path}"),
    "model-relay": (401, "/{path:path}"),
}


class _Source:
    """A pool to report, and a deployment that a relay must never read."""

    def __init__(self) -> None:
        self.deployment_reads = 0

    def pool_usage(self) -> PoolUsage:
        return PoolUsage(in_use=3, size=10)

    async def read_deployment(self, **_kwargs: Any) -> None:
        self.deployment_reads += 1
        raise AssertionError("a relay read the queue")

    read_background_queues = read_deployment


class _Relay:
    """One relay, built as its container builds it, but on ``port`` of the loopback."""

    def __init__(self, service: str, port: int, monkeypatch: pytest.MonkeyPatch) -> None:
        self.source = _Source()
        self.installed: list[dict[str, Any]] = []
        self.closed_with_port_open: list[bool] = []
        install = metrics.install_metrics

        def on_loopback(app: Any, **kwargs: Any) -> None:
            self.installed.append(kwargs)
            install(app, **{**kwargs, "host": "127.0.0.1", "port": port})

        @asynccontextmanager
        async def lifespan(app: Any, **kwargs: Any):
            use_services(app, started_kind(**kwargs), storage=SimpleNamespace(metrics=self.source))
            yield
            self.closed_with_port_open.append(_answers(port))

        monkeypatch.setattr(metrics, "install_metrics", on_loopback)
        monkeypatch.setattr(app_module, "lifespan", lifespan)
        self.app = getattr(app_module, RELAYS[service][0])()

    def client(self) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(app=self.app)
        return httpx.AsyncClient(transport=transport, base_url="http://customer-host")


def _answers(port: int) -> bool:
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
    except OSError:
        return False
    return True


@pytest.fixture(autouse=True)
def _secret(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "relay-metrics-test-secret")


@pytest.mark.parametrize("service", RELAYS)
async def test_a_relay_serves_its_own_requests_and_pool_and_nothing_else(
    service, monkeypatch, free_port
) -> None:
    port = free_port()
    relay = _Relay(service, port, monkeypatch)
    status, route = STRANGER[service]
    async with (
        relay.app.router.lifespan_context(relay.app),
        relay.client() as sandbox,
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        for path in ("/repos/customer-owner/customer-repository", "/v1/customer/athr_customer"):
            answer = await sandbox.get(
                f"{path}?key=customer-query", headers={"Authorization": "Bearer customer-token"}
            )
            assert answer.status_code == status, path
        await sandbox.request("CUSTOMVERB", "/customer-path")
        scrape = await scraper.get("/metrics")
        assert (await scraper.get("/")).status_code == 404

    assert relay.installed == [{"host": "0.0.0.0", "deployment_values": False}]
    assert scrape.status_code == 200
    families = list(text_string_to_metric_families(scrape.text))
    assert {
        family.name: {label for sample in family.samples for label in sample.labels}
        for family in families
    } == RELAY_METRICS
    assert "customer" not in scrape.text.lower() and "CUSTOMVERB" not in scrape.text
    samples = {
        (sample.name, tuple(sorted(sample.labels.items()))): sample.value
        for family in families
        for sample in family.samples
    }
    labels = (("method", "GET"), ("route", route), ("status_class", "4xx"))
    assert samples[("cloud_agent_http_requests_total", labels)] >= 2
    assert samples[("cloud_agent_db_pool_connections_in_use", ())] == 3
    assert samples[("cloud_agent_db_pool_connections_max", ())] == 10
    assert relay.source.deployment_reads == 0


@pytest.mark.parametrize("factory", ["create_control_plane_app", *(r[0] for r in RELAYS.values())])
async def test_only_the_api_serves_the_queue_the_hosts_and_the_loops(
    factory, monkeypatch, free_port
) -> None:
    """The same process state behind each real factory: a relay's lifespan runs loops too."""
    port = free_port()
    install = metrics.install_metrics

    @asynccontextmanager
    async def lifespan(app: Any, **kwargs: Any):
        use_services(
            app,
            started_kind(**kwargs),
            storage=SimpleNamespace(metrics=DeploymentSource(_reading())),
            background_loops=_loops(LoopState("settings_task", True, 0)),
        )
        yield

    monkeypatch.setattr(
        metrics,
        "install_metrics",
        lambda app, **kwargs: install(app, **{**kwargs, "host": "127.0.0.1", "port": port}),
    )
    monkeypatch.setattr(app_module, "lifespan", lifespan)
    app = getattr(app_module, factory)()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        text = (await scraper.get("/metrics")).text
    served = {family.name for family in text_string_to_metric_families(text)}
    api_only = API_ONLY_METRICS if factory == "create_control_plane_app" else set()
    assert served == RELAY_METRICS.keys() | api_only


async def test_the_mcp_relay_s_route_is_recorded_as_its_template(monkeypatch, free_port) -> None:
    port = free_port()
    relay = _Relay("mcp-relay", port, monkeypatch)
    async with (
        relay.app.router.lifespan_context(relay.app),
        relay.client() as sandbox,
        httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper,
    ):
        await sandbox.get("/v1/agent/mcp")
        assert 'route="/v1/agent/mcp"' in (await scraper.get("/metrics")).text


@pytest.mark.parametrize("service", RELAYS)
async def test_the_port_a_sandbox_reaches_has_no_metrics(service, monkeypatch, free_port) -> None:
    relay = _Relay(service, free_port(), monkeypatch)
    async with relay.app.router.lifespan_context(relay.app), relay.client() as sandbox:
        for path in ("/metrics", "/metrics/", "/v1/agent/mcp/metrics"):
            answer = await sandbox.get(path)
            assert answer.status_code == STRANGER[service][0], path
            assert "# TYPE" not in answer.text, path


@pytest.mark.parametrize("service", RELAYS)
async def test_a_taken_port_leaves_the_relay_running(service, monkeypatch) -> None:
    with socket.create_server(("127.0.0.1", 0)) as taken:
        relay = _Relay(service, taken.getsockname()[1], monkeypatch)
        async with relay.app.router.lifespan_context(relay.app), relay.client() as sandbox:
            assert (await sandbox.get("/x")).status_code == STRANGER[service][0]


@pytest.mark.parametrize("service", RELAYS)
async def test_a_relay_stops_its_listener_first_and_leaves_nothing_behind(
    service, monkeypatch, free_port
) -> None:
    port = free_port()
    relay = _Relay(service, port, monkeypatch)
    before = asyncio.all_tasks()
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}") as scraper:
        async with asyncio.timeout(10), relay.app.router.lifespan_context(relay.app):
            # A scraper keeps its connection open between scrapes.
            assert (await scraper.get("/metrics")).status_code == 200
        # The pool the gauges read closes with the application's own lifespan.
        assert relay.closed_with_port_open == [False]
    assert not _answers(port)
    assert asyncio.all_tasks() <= before


#: Runs in the relay's own process: its real factory, with a stand-in for the
#: database's lifespan and the metrics listener on a port of the loopback.
_SERVED = """
from contextlib import asynccontextmanager
from types import SimpleNamespace

from tests.support.services import started_kind, use_services
from tests.unit.test_relay_metrics import _Source

from cloud_agent import app as app_module, metrics

install = metrics.install_metrics
metrics.install_metrics = lambda app, **kwargs: install(
    app, **{{**kwargs, "host": "127.0.0.1", "port": {port}}}
)


@asynccontextmanager
async def lifespan(app, **kwargs):
    use_services(app, started_kind(**kwargs), storage=SimpleNamespace(metrics=_Source()))
    yield


app_module.lifespan = lifespan
{factory} = app_module.{factory}
"""


def _write_certificate(directory: Path) -> None:
    """A certificate for the GitHub relay's TLS listener, valid for this test alone."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "relay.test")])
    now = datetime.now(UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    (directory / "relay.pem").write_bytes(certificate.public_bytes(serialization.Encoding.PEM))
    (directory / "relay.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )


@pytest.mark.parametrize("service", RELAYS)
async def test_a_relay_s_own_command_serves_metrics_and_keeps_its_request_log(
    service, tmp_path, free_port
) -> None:
    """Both servers share uvicorn's process-wide loggers, so this runs Compose's command."""
    own_port, metrics_port = free_port(), free_port()
    factory = RELAYS[service][0]
    (tmp_path / "served.py").write_text(_SERVED.format(port=metrics_port, factory=factory))
    _write_certificate(tmp_path)
    command = [
        # Only where the relay listens, and where its certificate is, differ.
        argument.replace("/etc/cloud-agent/github-relay", str(tmp_path))
        for argument in _services("deploy/control-plane/docker-compose.yml")[service]["command"]
    ]
    assert command[0] == "uvicorn"
    command[command.index(f"cloud_agent.app:{factory}")] = f"served:{factory}"
    command[command.index("--host") + 1] = "127.0.0.1"
    command[command.index("--port") + 1] = str(own_port)
    scheme = "https" if "--ssl-certfile" in command else "http"
    assert (scheme == "https") == (service == "github-relay")
    status, route = STRANGER[service]
    log = tmp_path / "log"
    with log.open("wb") as output:
        server = subprocess.Popen(
            [sys.executable, "-m", *command],
            cwd=ROOT,
            env={**os.environ, "PYTHONPATH": f"{tmp_path}:{ROOT}:{ROOT / 'apps/backend'}"},
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    scrape_url = f"http://127.0.0.1:{metrics_port}/metrics"
    try:
        async with asyncio.timeout(60), httpx.AsyncClient(verify=False) as client:
            while True:
                assert server.poll() is None, log.read_text()
                with contextlib.suppress(httpx.TransportError):
                    # A scrape before the logged request: it must not silence it.
                    assert (await client.get(scrape_url)).status_code == 200
                    answer = await client.get(f"{scheme}://127.0.0.1:{own_port}/customer/path")
                    break
                await asyncio.sleep(0.1)
            assert answer.status_code == status
            scrape = await client.get(scrape_url)
    finally:
        server.terminate()
        await asyncio.to_thread(server.wait, 30)

    logged = log.read_text()
    assert logged.count(f'"GET /customer/path HTTP/1.1" {status}') == 1, logged
    assert "/metrics" not in logged
    assert "Application shutdown complete" in logged and "Traceback" not in logged
    # A process of its own, so these are all the labels its requests left.
    assert {
        sample.labels["route"]
        for family in text_string_to_metric_families(scrape.text)
        for sample in family.samples
        if "route" in sample.labels
    } == {route}


# --- Callers that leave -----------------------------------------------------------


class _Leaver:
    """A sandbox's connection that breaks off: mid-upload, before the answer, or during it.

    Up to ASGI 2.3 (uvicorn's) a streamed response is told its caller left;
    from 2.4 its next send fails.
    """

    def __init__(self, service: str, *, spec_version: str = "2.3", upload: bool = False) -> None:
        self.tells = spec_version == "2.3"
        self.left = asyncio.Event()
        self.heard = asyncio.Event()
        self.statuses: list[int] = []
        # A POST whose body is whole, or half of one and then nobody.
        body = CALLS[service][1]
        self.unread = [{"type": "http.request", "body": body, "more_body": upload}]
        if upload:
            self.left.set()
        path, headers = CALLS[service][0], CALLS[service][2]
        self.scope = {
            "type": "http",
            "asgi": {"version": "3.0", "spec_version": spec_version},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": path,
            "raw_path": path.encode(),
            "query_string": b"",
            "root_path": "",
            "server": ("relay", 80),
            "client": ("192.0.2.1", 40000),
            "headers": [(b"content-type", b"application/json"), *headers],
        }

    async def receive(self) -> dict[str, Any]:
        if self.unread:
            return self.unread.pop(0)
        if not self.tells:
            await asyncio.Event().wait()
        await self.left.wait()
        return {"type": "http.disconnect"}

    async def send(self, message: dict[str, Any]) -> None:
        if self.left.is_set():
            if self.tells:
                return
            raise OSError("the caller has left")
        if message["type"] == "http.response.start":
            self.statuses.append(message["status"])
        elif message.get("body"):
            self.heard.set()


#: A forwarded POST to each relay: its path, body and headers.
_MODEL_CALL = b'{"model": "model-1", "messages": []}'
_MCP_CALL = b'{"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {}}'
CALLS: dict[str, tuple[str, bytes, list[tuple[bytes, bytes]]]] = {
    "mcp-relay": ("/v1/agent/mcp", _MCP_CALL, [(b"accept", b"text/event-stream")]),
    "github-relay": ("/owner/repo.git/git-upload-pack", b"0000", [(b"host", b"github.com")]),
    "model-relay": ("/v1/chat/completions", _MODEL_CALL, [(b"host", b"relay")]),
}


class _Upstream(httpx.AsyncByteStream):
    """An answer that begins, and goes on for as long as it is read."""

    async def __aiter__(self):
        while True:
            yield b"data: more\n\n"
            await asyncio.sleep(0.01)


@pytest.fixture
def _forwarding(monkeypatch):
    """Each relay with a caller it accepts and an upstream; ``answering`` unset holds that back."""
    answering = asyncio.Event()
    answering.set()

    async def upstream(request: httpx.Request) -> httpx.Response:
        await request.aread()
        await answering.wait()
        return httpx.Response(200, stream=_Upstream())

    async def allowed(*_args: Any) -> dict[str, Any]:
        return {"thread_id": "athr_1", "residency_generation": 2, "user_id": "owner"}

    async def endless(**_kwargs: Any) -> None:
        await asyncio.Event().wait()

    for module in (github_relay, model_relay):
        client = module.relay_client
        monkeypatch.setattr(
            module, "relay_client", lambda client=client: client(httpx.MockTransport(upstream))
        )
    monkeypatch.setattr(mcp_relay, "authorize_fence", allowed)
    monkeypatch.setattr(mcp_relay, "_host_document", endless)
    monkeypatch.setattr(mcp_relay, "_HOST_KEEPALIVE_S", 0.01)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "relay-metrics-settings-root-key")
    return answering


async def _counted(
    service: str, caller: _Leaver, port: int, monkeypatch, leave_when: Any = None
) -> Any:
    """Serve ``caller`` until it has left; the requests and durations that were recorded."""
    relay = _Relay(service, port, monkeypatch)
    app = relay.app
    if service == "model-relay":
        app.dependency_overrides[get_storage] = _model_store
        app.dependency_overrides[model_relay.get_endpoint_guard] = lambda: _public
        placeholder = mint_residency_model_token(thread_id="athr_1", residency_generation=2)
        bearer = f"Bearer {placeholder}".encode()
        caller.scope["headers"].append((b"authorization", bearer))
    path = "/v1/agent/mcp" if service == "mcp-relay" else "/{path:path}"

    def recorded() -> dict[str, float]:
        counts = {
            sample.labels["status_class"]: sample.value
            for sample in HTTP_REQUESTS.collect()[0].samples
            if (sample.labels["route"], sample.labels["method"]) == (path, "POST")
        }
        counts["durations"] = sum(
            sample.value
            for sample in HTTP_DURATION.collect()[0].samples
            if sample.name.endswith("_count")
            and (sample.labels["route"], sample.labels["method"]) == (path, "POST")
        )
        return counts

    before = recorded()
    async with asyncio.timeout(10), app.router.lifespan_context(app):
        serving = asyncio.ensure_future(app(caller.scope, caller.receive, caller.send))
        if leave_when is not None:
            waiting = asyncio.ensure_future(leave_when())
            await asyncio.wait({serving, waiting}, return_when=asyncio.FIRST_COMPLETED)
            assert waiting.done(), "the relay ended the request itself"
            caller.left.set()
        await asyncio.gather(serving, return_exceptions=True)
    after = recorded()
    return {name: n - before.get(name, 0) for name, n in after.items() if n != before.get(name, 0)}


def _model_store() -> Any:
    return ModelStore()


async def _public(_base_url: str) -> None:
    """Every Base URL is one the relay may dial."""


@pytest.mark.parametrize("spec_version", ["2.3", "2.4"])
@pytest.mark.parametrize("service", RELAYS)
async def test_a_caller_that_stops_reading_a_streamed_answer_is_counted_once_by_its_status(
    service, spec_version, monkeypatch, free_port, _forwarding
) -> None:
    """The answer had begun, so its status is known; leaving later adds nothing."""
    caller = _Leaver(service, spec_version=spec_version)
    counted = await _counted(service, caller, free_port(), monkeypatch, caller.heard.wait)
    assert caller.statuses == [200]
    assert counted == {"2xx": 1, "durations": 1}


@pytest.mark.parametrize("service", RELAYS)
async def test_an_upload_abandoned_at_a_relay_is_a_client_disconnect(
    service, monkeypatch, free_port, _forwarding
) -> None:
    caller = _Leaver(service, upload=True)
    counted = await _counted(service, caller, free_port(), monkeypatch)
    assert caller.statuses == []
    assert counted == {"client_disconnect": 1}


async def test_a_caller_that_leaves_before_the_provider_answers_is_no_server_error(
    monkeypatch, free_port, _forwarding
) -> None:
    """The model relay ends such a request with a 499 of its own, which nobody receives."""
    _forwarding.clear()
    caller = _Leaver("model-relay")

    async def sent() -> None:
        while caller.unread:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.05)

    counted = await _counted("model-relay", caller, free_port(), monkeypatch, sent)
    assert counted == {"4xx": 1, "durations": 1}


# --- Where the port is open -------------------------------------------------------


def _services(path: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / path).read_text())["services"]


def test_production_opens_the_port_on_the_control_plane_s_network_alone() -> None:
    services = _services("deploy/control-plane/docker-compose.yml")
    for service, (measured, _plain) in RELAYS.items():
        relay = services[service]
        assert f"cloud_agent.app:{measured}" in relay["command"], service
        assert relay["networks"] == ["control-plane"], service
        assert len(relay["ports"]) == 1 and str(METRICS_PORT) not in relay["ports"][0], service


def test_no_tunnel_forwards_to_the_metrics_port() -> None:
    for path in (
        "deploy/host/docker-compose.sandbox.yml",
        "deploy/host/sshd-tunnels.conf.example",
        "deploy/local/docker-compose.yml",
    ):
        assert str(METRICS_PORT) not in (ROOT / path).read_text(), path


def test_a_relay_on_a_sandbox_s_own_network_serves_no_metrics() -> None:
    """The local stack attaches the MCP relay itself, not a tunnel, to each group's bridge."""
    production = _services("deploy/control-plane/docker-compose.yml")
    attached = {
        name: service
        for name, service in _services("deploy/local/docker-compose.yml").items()
        if "agent-relays" in (service.get("networks") or ())
    }
    assert set(attached) == {"mcp-relay"}
    for name, service in attached.items():
        measured, plain = RELAYS[name]
        # Production's command with the plain application, so neither drifts.
        assert service["command"] == [
            f"cloud_agent.app:{plain}" if argument == f"cloud_agent.app:{measured}" else argument
            for argument in production[name]["command"]
        ]
        assert f"cloud_agent.app:{plain}" in service["command"]
