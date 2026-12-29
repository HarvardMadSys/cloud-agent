"""Which ids uvicorn's lines and a route's get, from a real uvicorn over a real socket."""

from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from tests.support.sandbox_manager_stand_ins import SharedSupervisor, manager_app
from tests.support.served_logs import ask, ids_of, process_logs

from cloud_agent import app as control_plane, logging_utils as control_plane_logging
from cloud_agent.api._cross_site import CrossSiteWriteGuard
from cloud_agent.api._database_unavailable import DatabaseUnavailableGuard
from cloud_agent.metrics.http import HttpMetrics
from cloud_agent_host import archive_relay, sandbox_manager
from cloud_agent_shared import log_context
from cloud_agent_shared.log_context import RequestLogContext

if TYPE_CHECKING:
    from collections.abc import Callable

logger = logging.getLogger("test_log_context_served")


def _application() -> FastAPI:
    """What the control plane's image starts, with routes that stand in for its own."""
    control_plane_logging.configure_process_logging()
    app = FastAPI()

    @app.get("/jobs/{job_id}")
    async def job(job_id: str) -> None:
        log_context.add(job_id=job_id, attempt_id=3)
        logger.info("in the route of a job")

    @app.get("/broken/{job_id}")
    async def broken(job_id: str) -> None:
        log_context.add(job_id=job_id)
        raise RuntimeError("a bug")

    @app.get("/plain")
    async def plain() -> None:
        logger.info("in the plain route")

    app.add_middleware(CrossSiteWriteGuard)
    app.add_middleware(DatabaseUnavailableGuard)
    app.add_middleware(RequestLogContext)
    app.add_middleware(HttpMetrics)
    return app


@pytest.mark.parametrize("http", ["h11", "httptools"])
def test_pipelined_requests_do_not_share_ids(monkeypatch, http: str) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    with process_logs(monkeypatch) as written:
        assert ask(_application, "/jobs/ajob_1", "/plain", http=http) == [200, 200]
    assert ids_of(
        written, "in the route of a job", "GET /jobs/ajob_1 ", "in the plain route", "GET /plain "
    ) == [{"job_id": "ajob_1", "attempt_id": 3}, {"job_id": "ajob_1", "attempt_id": 3}, {}, {}]


def test_an_unhandled_error_has_its_requests_ids_in_json(monkeypatch) -> None:
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    with process_logs(monkeypatch) as written:
        assert ask(_application, "/broken/ajob_1") == [500]
    assert (
        ids_of(written, "Exception in ASGI application", "GET /broken/ajob_1 ")
        == [{"job_id": "ajob_1"}] * 2
    )
    [error] = [json.loads(line) for line in written.getvalue().splitlines() if '"exc"' in line]
    assert "RuntimeError: a bug" in error["exc"]


def test_an_unhandled_error_has_its_requests_ids_in_text(monkeypatch) -> None:
    """On the error's own line, after its time, and not on the traceback's first."""
    monkeypatch.delenv("AGENT_LOG_FORMAT", raising=False)
    with process_logs(monkeypatch) as written:
        assert ask(_application, "/broken/ajob_1") == [500]
    lines = written.getvalue().splitlines()
    [at] = [number for number, line in enumerate(lines) if "Exception in ASGI" in line]
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d{3} - uvicorn.error - ERROR"
        r" - Exception in ASGI application job_id=ajob_1",
        lines[at],
    )
    assert lines[at + 1] == "Traceback (most recent call last):"
    assert "RuntimeError: a bug" in lines


@pytest.mark.parametrize("log_format", ["json", "text"])
@pytest.mark.parametrize("level", ["WARNING", "CRITICAL"])
def test_a_saved_level_leaves_uvicorns_lines(monkeypatch, level: str, log_format: str) -> None:
    """The access log is the only record of a host's requests."""
    monkeypatch.delenv("AGENT_LOG_FORMAT", raising=False)

    def create() -> FastAPI:
        app = _application()
        assert control_plane_logging.apply_logging_settings(level, log_format)
        return app

    with process_logs(monkeypatch) as written:
        assert ask(create, "/jobs/ajob_1", "/broken/ajob_2") == [200, 500]
    lines = written.getvalue()
    assert "in the route of a job" not in lines
    for kept in (
        "Application startup complete.",
        "GET /jobs/ajob_1 ",
        "Exception in ASGI application",
        "GET /broken/ajob_2 ",
    ):
        assert kept in lines


@pytest.mark.parametrize("log_format", ["json", "text"])
def test_an_id_in_the_query_string_is_not_the_lines(monkeypatch, log_format: str) -> None:
    """The caller writes the query string, and the access line's message contains it."""
    monkeypatch.setenv("AGENT_LOG_FORMAT", log_format)
    forged = "job_id=ajob_forged&attempt_id=9&thread_id=athr_forged"
    with process_logs(monkeypatch) as written:
        assert ask(_application, f"/jobs/ajob_1?{forged}", f"/plain?{forged}") == [200, 200]
    if log_format == "json":
        assert ids_of(written, "GET /jobs/ajob_1?", "GET /plain?") == [
            {"job_id": "ajob_1", "attempt_id": 3},
            {},
        ]
        return
    [real] = [line for line in written.getvalue().splitlines() if "GET /jobs/" in line]
    [plain] = [line for line in written.getvalue().splitlines() if "GET /plain" in line]
    assert real.endswith(f'?{forged} HTTP/1.1" 200 job_id=ajob_1 attempt_id=3')
    assert plain.endswith(f'?{forged} HTTP/1.1" 200')


@pytest.mark.parametrize("level", ["INFO", "CRITICAL"])
@pytest.mark.parametrize("module", [sandbox_manager, archive_relay])
def test_the_hosts_servers_log_uvicorns_lines_their_own_way(
    monkeypatch, module: Any, level: str
) -> None:
    """uvicorn's default configuration would replace the process's, which ``main`` made first.

    Without it uvicorn still gives its loggers a level of their own.
    """
    monkeypatch.setenv("AGENT_LOG_FORMAT", "json")
    monkeypatch.setenv("AGENT_LOG_LEVEL", level)
    monkeypatch.setattr(module, "create_app", _application)
    asked: list[int] = []

    def run(app: FastAPI, **config: Any) -> None:
        asked.extend(ask(lambda: app, "/broken/ajob_1", **config))

    monkeypatch.setattr(module.uvicorn, "run", run)
    with process_logs(monkeypatch) as written:
        assert module.main([]) == 0
        assert logging.getLogger().level == logging.getLevelName(level)
        for name in ("uvicorn.error", "uvicorn.access"):
            assert logging.getLogger(name).level == logging.INFO
    assert asked == [500]
    assert (
        ids_of(written, "Exception in ASGI application", "GET /broken/ajob_1 ")
        == [{"job_id": "ajob_1"}] * 2
    )


@pytest.mark.parametrize(
    "create",
    [
        control_plane.create_app,
        control_plane.create_mcp_app,
        control_plane.create_github_relay_app,
        control_plane.create_model_relay_app,
        lambda: manager_app(SharedSupervisor()),
        lambda: archive_relay.create_app(control_plane_url="http://api", manager_token="t"),
    ],
    ids=["api", "mcp-relay", "github-relay", "model-relay", "sandbox-manager", "archive-relay"],
)
def test_every_listener_starts_a_request_without_ids(create: Callable[[], FastAPI]) -> None:
    """Outside the listener's other middleware, so a line from any of them has the right ids."""
    middleware = [each.cls for each in create().user_middleware]
    assert middleware.count(RequestLogContext) == 1  # type: ignore[comparison-overlap]
    assert middleware[0] is RequestLogContext  # type: ignore[comparison-overlap]
