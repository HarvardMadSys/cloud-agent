"""The private listener that serves ``/metrics``, inside the application's process.

A second server on a port of its own, on the application's event loop: the
request and pool metrics are in this process's memory, so another process
could not serve them. Only the containers start it
(:func:`cloud_agent.app.create_control_plane_app` and the relays'
``create_measured_*``), where the port is reachable from the Compose network
and Compose publishes it nowhere.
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
from cloud_agent.metrics.database_pool import POOL_WAIT, PoolGauges
from cloud_agent.metrics.http import HTTP_DURATION, HTTP_REQUESTS, HttpMetrics
from cloud_agent.metrics.turns import DeploymentMetrics

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    from fastapi import FastAPI
    from starlette.types import ASGIApp, Receive, Scope, Send

    from cloud_agent.metrics.background_loops import BackgroundLoopStates
    from cloud_agent.ports.metrics import MetricsQueries

logger = get_logger(__name__)

#: The metrics port of each control-plane process, which no public proxy forwards to.
METRICS_PORT = 9464


def build_registry(
    source: MetricsQueries, loops: BackgroundLoopStates | None
) -> tuple[CollectorRegistry, DeploymentMetrics | None]:
    """Everything a scrape answers, and the part of it to refresh before each one.

    ``loops`` is the API process's. A relay has ``None``, and answers with its
    requests and its connection pool alone: nothing to refresh.
    """
    # Each counter and histogram would add a series for when it was created.
    disable_created_metrics()
    registry = CollectorRegistry()
    for process_metric in (HTTP_REQUESTS, HTTP_DURATION, POOL_WAIT):
        registry.register(process_metric)
    if loops is None:
        registry.register(PoolGauges(source))
        return registry, None
    BackgroundLoopMetrics(loops, registry)
    # With the pool's gauges among its own.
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
            # In a thread: writing out thousands of series takes milliseconds
            # that every other request would wait for.
            text = await asyncio.to_thread(generate_latest, registry)
            response = Response(text, headers={"Content-Type": CONTENT_TYPE_LATEST})
        await response(scope, receive, send)

    return app


class _UnloggedProtocol(H11Protocol):
    """uvicorn's protocol without its line per request, for this listener alone.

    ``access_log=False`` would not do: uvicorn applies it to the process-wide
    ``uvicorn.access`` logger, and so silences the application's server too.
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
    source: MetricsQueries, loops: BackgroundLoopStates | None, *, host: str, port: int
) -> AsyncIterator[None]:
    """Serve ``/metrics`` on ``host`` and ``port`` for as long as the context is open.

    A port that cannot be opened is logged and leaves the application running
    without metrics: they are not worth an outage. ``loops`` is as for
    :func:`build_registry`.
    """
    registry, deployment = build_registry(source, loops)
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
            # The process's logging is the application's server's to configure.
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

    ``deployment_values`` adds the queue, turn and Host values and the state of
    the background loops. Exactly one process of a deployment, the API, serves
    them; the relays pass ``False``.

    Call it once ``app`` has its other middleware, so that this one is
    outermost and sees the status each caller got.

    The listener opens once the application's own lifespan has started, and
    closes before that one stops anything. So a scrape before the end of
    start-up or during shutdown is refused, and none finds a background loop
    missing or stopped only because the process is starting or ending.
    """
    app.add_middleware(HttpMetrics)
    application_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(running: Any) -> AsyncIterator[Any]:
        async with (
            application_lifespan(running) as state,
            serve_metrics(
                app.state.storage.metrics,
                # Not asked for where it is not served: a relay may have none.
                app.state.background_loops if deployment_values else None,
                host=host,
                port=port,
            ),
        ):
            yield state

    app.router.lifespan_context = lifespan


__all__ = ["METRICS_PORT", "build_registry", "install_metrics", "metrics_app", "serve_metrics"]
