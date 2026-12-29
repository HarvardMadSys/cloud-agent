"""The private listener that serves ``/metrics``, inside the application's process.

The metrics are in this process's memory, so another process could not serve them. Only

the containers start it, and Compose publishes its port nowhere.
"""

from __future__ import annotations

import asyncio
import socket
from contextlib import asynccontextmanager, contextmanager
from typing import TYPE_CHECKING, Any

import uvicorn
from prometheus_client import CollectorRegistry, disable_created_metrics, generate_latest
from prometheus_client.exposition import CONTENT_TYPE_LATEST
from starlette.responses import PlainTextResponse, Response
from uvicorn.protocols.http.h11_impl import H11Protocol

from cloud_agent.logging_utils import get_logger
from cloud_agent.metrics.background_loops import BackgroundLoopMetrics
from cloud_agent.metrics.certificate import register_certificate_end
from cloud_agent.metrics.database_pool import POOL_WAIT, PoolGauges
from cloud_agent.metrics.http import HTTP_DURATION, HTTP_REQUESTS, HttpMetrics
from cloud_agent.metrics.turns import DeploymentMetrics
from cloud_agent.workers.process_services import GitHubRelayServices, ListenerServices, services_of

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator
    from datetime import datetime

    from fastapi import FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send

    from cloud_agent.ports.metrics import MetricsQueries
    from cloud_agent.workers.process_services import BackgroundLoopStates

logger = get_logger(__name__)

#: The metrics port of each control-plane process, which no public proxy forwards to.
METRICS_PORT = 9464


def build_registry(
    source: MetricsQueries,
    loops: BackgroundLoopStates | None,
    certificate_end: datetime | None = None,
) -> tuple[CollectorRegistry, DeploymentMetrics | None]:
    """Everything a scrape answers, and the part of it to refresh before each one.

    A relay has no ``loops``: its requests and its connection pool alone, nothing to refresh.
    Only one that serves TLS itself has a ``certificate_end``.
    """
    # Without each counter's and histogram's creation-time series.
    disable_created_metrics()
    registry = CollectorRegistry()
    for process_metric in (HTTP_REQUESTS, HTTP_DURATION, POOL_WAIT):
        registry.register(process_metric)
    if certificate_end is not None:
        register_certificate_end(certificate_end, registry)
    if loops is None:
        registry.register(PoolGauges(source))
        return registry, None
    BackgroundLoopMetrics(loops, registry)
    return registry, DeploymentMetrics(source, registry)


def metrics_app(registry: CollectorRegistry, deployment: DeploymentMetrics | None) -> ASGIApp:
    """An application that answers ``GET /metrics`` and nothing else."""

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return
        response: Response
        if scope["path"] != "/metrics" or scope["method"] not in ("GET", "HEAD"):
            response = PlainTextResponse("Not Found", status_code=404)
        else:
            if deployment is not None:
                await deployment.refresh()
            # In a thread: writing out thousands of series takes milliseconds.
            text = await asyncio.to_thread(generate_latest, registry)
            response = Response(text, headers={"Content-Type": CONTENT_TYPE_LATEST})
        await response(scope, receive, send)

    return app


class _UnloggedProtocol(H11Protocol):
    """uvicorn's protocol without its line per request, for this listener alone.

    uvicorn applies ``access_log=False`` to a process-wide logger, silencing the application's too.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.access_log = False


class _Server(uvicorn.Server):
    """A server that leaves the process's signals to the application's own."""

    @contextmanager
    def capture_signals(self) -> Iterator[None]:
        yield


@asynccontextmanager
async def serve_metrics(
    source: MetricsQueries,
    loops: BackgroundLoopStates | None,
    *,
    host: str,
    port: int,
    certificate_end: datetime | None = None,
) -> AsyncIterator[None]:
    """Serve ``/metrics`` on ``host`` and ``port`` for as long as the context is open.

    A port that cannot be opened is logged and leaves the application running without metrics.
    """
    registry, deployment = build_registry(source, loops, certificate_end)
    try:
        listening = socket.create_server((host, port))
    except OSError:
        logger.exception(
            "metrics_listener_failed", extra={"event": "metrics_listener_failed", "port": port}
        )
        yield
        return
    server = _Server(
        uvicorn.Config(
            metrics_app(registry, deployment),
            lifespan="off",
            ws="none",
            http=_UnloggedProtocol,
            log_config=None,
            timeout_graceful_shutdown=2,
        )
    )
    serving = asyncio.create_task(server.serve(sockets=[listening]))
    logger.info("metrics listener started on port %d", port)
    try:
        yield
    finally:
        server.should_exit = True
        await asyncio.wait({serving})
        if deployment is not None:
            await deployment.close()
        if not serving.cancelled() and (error := serving.exception()) is not None:
            logger.error("metrics_listener_stopped", exc_info=error)


def install_metrics(
    app: FastAPI,
    *,
    host: str = "127.0.0.1",
    port: int = METRICS_PORT,
    deployment_values: bool = True,
) -> None:
    """Time ``app``'s requests, and serve its metrics on ``host``:``port`` while it runs.

    ``deployment_values`` is for exactly one process of a deployment, the API. Call it once

    ``app`` has its other middleware, so this one is outermost and sees each final status.

    The listener opens after the application's own lifespan starts and closes before that one

    stops, so no scrape finds a loop missing only because the process is starting or ending.
    """
    app.add_middleware(HttpMetrics)
    application_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(running: Any) -> AsyncIterator[Any]:
        async with application_lifespan(running) as state:
            services = services_of(app, ListenerServices)
            async with serve_metrics(
                services.storage.metrics,
                services.background_loops if deployment_values else None,
                host=host,
                port=port,
                certificate_end=(
                    services.certificate_end if isinstance(services, GitHubRelayServices) else None
                ),
            ):
                yield state

    app.router.lifespan_context = lifespan
