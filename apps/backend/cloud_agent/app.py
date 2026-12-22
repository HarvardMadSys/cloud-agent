"""Assemble the public API and the separate sandbox-facing listeners.

Bootstrap owns resources, background workers, and shutdown. This module mounts
HTTP surfaces and installs shared exception and response policies. The MCP
listener exposes sandbox tools separately from the owner and admin API.

Source-control account credentials remain in the control plane, which mints
short-lived repository-scoped GitHub tokens. Hosts inject authorized tokens
into the owning sandbox member as described in AGENTS.md. Session recovery
requires the retained container and native CLI state.
"""

from __future__ import annotations

from typing import Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import JSONResponse, PlainTextResponse

from cloud_agent.api._database_unavailable import DatabaseUnavailableGuard
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api._sensitive_routes import no_store, validation_answer
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.logging_utils import configure_process_logging, get_logger
from cloud_agent.source_control.entitlement import RepoAccessUnavailable

logger = get_logger(__name__)


def install_repository_access_errors(app: FastAPI) -> None:
    """Return a retryable, bounded error when repository permissions are unknown."""

    async def unavailable(request: Request, exc: Exception) -> Response:
        return JSONResponse(
            status_code=503,
            content={
                "detail": {
                    "error": {
                        "type": "repo_access_unavailable",
                        "message": "Repository access is temporarily unavailable. Please try again.",
                    }
                }
            },
            headers={"Cache-Control": "no-store", "Retry-After": "30"},
        )

    app.add_exception_handler(RepoAccessUnavailable, unavailable)


#: Every admin surface. Their bodies are time-varying and describe other
#: users' runs, hosts and settings, so no intermediary may store one.
#:
#: The whole prefix rather than a list of routers: a list drifted, and the
#: refusals of the admin routers added after it — conversations, sandboxes,
#: usage, runner hosts, compute — went out without ``no-store``.
ADMIN_READ_PREFIXES = ("/admin",)


async def answer_validation_error(request: Request, exc: Exception) -> Response:
    """Every listener's answer to a request that failed validation.

    Where each error is and why, never the input it refused
    (``api/_sensitive_routes.py``): the control plane's API and its MCP
    listener both install it.
    """
    assert isinstance(exc, RequestValidationError)
    return validation_answer(exc.errors())


def install_admin_no_store(
    app: FastAPI, *, prefixes: tuple[str, ...] = ADMIN_READ_PREFIXES
) -> None:
    """Keep admin read responses, refusals included, out of every cache.

    A route dependency can set a header on a response the route returns, but
    FastAPI builds a fresh response for a raised refusal and for its own
    validation errors. These handlers answer a refusal as FastAPI's default
    does and a validation error as every listener does
    (:func:`answer_validation_error`), and are registered here rather than as
    middleware: middleware would also sit in front of the event streams, which
    are long-lived by design.
    """
    normalized = tuple(prefix.rstrip("/") for prefix in prefixes)

    async def with_no_store(request: Request, exc: Exception) -> Response:
        response: Response
        if isinstance(exc, RequestValidationError):
            response = await answer_validation_error(request, exc)
        else:
            response = await http_exception_handler(request, exc)  # type: ignore[arg-type]
        if any(
            request.url.path == prefix or request.url.path.startswith(f"{prefix}/")
            for prefix in normalized
        ):
            no_store(response)
        return response

    async def unexpected_with_no_store(request: Request, exc: Exception) -> Response:
        protected = any(
            request.url.path == prefix or request.url.path.startswith(f"{prefix}/")
            for prefix in normalized
        )
        logger.error(
            "unhandled_request_error",
            exc_info=exc,
            extra={"event": "unhandled_request_error", "path": request.url.path},
        )
        return PlainTextResponse(
            "Internal Server Error",
            status_code=500,
            headers={"Cache-Control": "no-store"} if protected else None,
        )

    app.add_exception_handler(StarletteHTTPException, with_no_store)
    app.add_exception_handler(RequestValidationError, with_no_store)
    app.add_exception_handler(Exception, unexpected_with_no_store)


from cloud_agent.bootstrap.lifespan import lifespan

#: What FastAPI needs to serve none of its documentation routes.
#: ``app.openapi()`` still builds the schema; only publishing it is left out.
_NO_DOCS: dict[str, Any] = {"docs_url": None, "redoc_url": None, "openapi_url": None}


def _install_api_docs(app: FastAPI) -> None:
    """Serve ``/docs``, ``/redoc`` and ``/openapi.json`` while ``api_docs`` is on.

    The admin setting is read on every request, so turning it on or off takes
    effect within one settings synchronization, with no restart. Off by
    default: the schema describes every route to anyone who asks, and the two
    pages load their scripts from a CDN at a floating major version with no
    integrity check, on the origin the web app shares.
    """
    from fastapi.openapi.docs import (
        get_redoc_html,
        get_swagger_ui_html,
        get_swagger_ui_oauth2_redirect_html,
    )
    from fastapi.responses import JSONResponse

    from cloud_agent.settings import boolean_setting

    def require_docs() -> None:
        try:
            enabled = boolean_setting("api_docs")
        except ValueError:
            enabled = False
        if not enabled:
            raise StarletteHTTPException(status_code=404, detail="Not Found")

    @app.get("/openapi.json", include_in_schema=False, dependencies=[Depends(require_docs)])
    def openapi_schema() -> JSONResponse:
        return JSONResponse(app.openapi())

    @app.get("/docs", include_in_schema=False, dependencies=[Depends(require_docs)])
    def swagger_ui() -> Any:
        return get_swagger_ui_html(
            openapi_url="/openapi.json",
            title=f"{app.title} - Swagger UI",
            oauth2_redirect_url="/docs/oauth2-redirect",
        )

    @app.get("/docs/oauth2-redirect", include_in_schema=False, dependencies=[Depends(require_docs)])
    def swagger_ui_redirect() -> Any:
        return get_swagger_ui_oauth2_redirect_html()

    @app.get("/redoc", include_in_schema=False, dependencies=[Depends(require_docs)])
    def redoc() -> Any:
        return get_redoc_html(openapi_url="/openapi.json", title=f"{app.title} - ReDoc")


def _install_environment_errors(app: FastAPI) -> None:
    """Answer every environment failure with its status code and no-store."""
    from fastapi.responses import JSONResponse

    from cloud_agent.environments.environments import (
        EnvironmentAccessRevoked,
        EnvironmentBusy,
        EnvironmentConflict,
        EnvironmentEncryptionError,
        EnvironmentForbidden,
        EnvironmentNotFound,
    )

    async def environment_failure(request: Request, exc: Exception) -> JSONResponse:
        if isinstance(exc, EnvironmentNotFound):
            code, detail = 404, "Environment not found"
        elif isinstance(exc, EnvironmentForbidden):
            code, detail = 403, str(exc)
        elif isinstance(exc, EnvironmentEncryptionError):
            code, detail = 503, "Environment encryption is unavailable"
        else:
            code, detail = 409, str(exc)
        return JSONResponse(
            status_code=code, content={"detail": detail}, headers={"Cache-Control": "no-store"}
        )

    for failure in (
        EnvironmentNotFound,
        EnvironmentConflict,
        EnvironmentBusy,
        EnvironmentEncryptionError,
        EnvironmentForbidden,
        EnvironmentAccessRevoked,
    ):
        app.add_exception_handler(failure, environment_failure)


def _install_probes(app: FastAPI) -> None:
    """Mount the liveness probe and, from its own module, the readiness one."""
    from cloud_agent.api import readiness

    app.include_router(readiness.router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness only — deliberately not readiness.

        It answers while the process serves requests, whatever else is wrong.
        `/readyz` also asks the database and the essential background loops.
        Neither says anything about a degraded control plane (no mail transport,
        no git credential): what counts as one belongs to whoever operates it.
        """
        return {"status": "ok"}


def create_app() -> FastAPI:
    """Build the control plane application."""
    configure_process_logging()

    from cloud_agent.api import (
        _cross_site,
        admin_account_mail,
        admin_accounts,
        admin_audit,
        admin_compute,
        admin_conversations,
        admin_database,
        admin_database_backup,
        admin_database_browser,
        admin_github_app,
        admin_hosts,
        admin_measurements,
        admin_operator_models,
        admin_overview,
        admin_profiling_control,
        admin_runs,
        admin_runtime_upgrades,
        admin_sandboxes,
        admin_security_checks,
        admin_settings,
        admin_teams,
        admin_tokens,
        admin_usage,
        agent_memory,
        auth,
        auth_account,
        auth_browser,
        auth_phone,
        auth_provider,
        compute_registration,
        context,
        environments,
        file_activity,
        host_archive_requests,
        host_profiling,
        hosts,
        kept_logins,
        mcp_connections,
        model_connections,
        model_sign_in,
        owner_usage,
        queue_status,
        routes,
        session,
        site_config,
        skills,
        ssh_servers,
        teams,
        uploads,
        usage,
        user_profile,
        waitlist,
        work_insights,
    )

    app = FastAPI(
        title="Cloud Agent",
        description="Cloud coding agents on sandboxed hosts",
        version="0.1.0",
        lifespan=lifespan,
        # Every route, before its own dependencies: a NUL or an integer no
        # column holds is refused here rather than by the first query.
        dependencies=[Depends(refuse_unstorable_parameters)],
        **_NO_DOCS,
    )
    _install_api_docs(app)
    # Every browser-facing write carries the session cookie, and SameSite=Lax
    # admits it from any page on the same site. Machine callers send bearers
    # and pass untouched; see the module for the exact rule.
    app.add_middleware(_cross_site.CrossSiteWriteGuard)
    # Outermost, so it sees what every route and the guard above let escape:
    # the database out of reach (a restart, a pooled connection the server
    # just ended) is a 503 with Retry-After rather than the catch-all's 500.
    app.add_middleware(DatabaseUnavailableGuard)
    # Routes are tried in the order they are included until one matches, so
    # the busiest come first: the agent API, whose first surface takes the
    # hosts' event batches, then the hosts' heartbeats and profiling-policy
    # exchanges, each at least every 30 seconds per host. Nothing else depends
    # on the order: no request is fully matched by routes of two routers
    # (tests/unit/test_route_order_independence.py).
    app.include_router(routes.router)
    # The host routes, then two siblings under the same credential. Host policy
    # exchange is the profiling feature's own channel, and archive access signs
    # requests for the archive objects a host holds now, as hosts hold no S3
    # credential of their own. Each should be removable without editing the
    # host API.
    for host_router in (hosts.router, host_profiling.router, host_archive_requests.router):
        app.include_router(host_router)
    app.include_router(usage.router)
    app.include_router(owner_usage.router)
    app.include_router(context.router)
    app.include_router(file_activity.router)
    # Owner-facing, and never on the relay's own listener: adding a connection
    # or approving a call is not sandbox work. The relay itself is the reverse
    # — only ``create_mcp_app`` serves it. This application sits behind the
    # public edge, so a sandbox's ``mcp`` token carried out and replayed there
    # must find no tool route at all, not one that merely refuses it.
    app.include_router(skills.router)
    _install_environment_errors(app)

    app.include_router(environments.router)
    app.include_router(work_insights.router)
    app.include_router(queue_status.router)
    app.include_router(agent_memory.router)
    app.include_router(user_profile.router)
    app.include_router(model_connections.router)
    app.include_router(kept_logins.router)
    app.include_router(model_sign_in.router)
    app.include_router(teams.router)
    app.include_router(uploads.router)
    app.include_router(mcp_connections.router)
    app.include_router(ssh_servers.router)
    app.include_router(admin_hosts.router)
    app.include_router(admin_runtime_upgrades.router)
    app.include_router(admin_compute.router)
    # A new compute node reports its SSH host keys here with a one-time token,
    # before the control plane connects to it. Public by necessity: the node
    # has no other credential yet.
    app.include_router(compute_registration.router)
    app.include_router(admin_conversations.router)
    # Admin → Database: pgAdmin, the backup download and the row browser.
    for database_router in (
        admin_database.router,
        admin_database_backup.router,
        admin_database_browser.router,
    ):
        app.include_router(database_router)
    app.include_router(admin_runs.router)
    app.include_router(admin_sandboxes.router)
    app.include_router(admin_settings.router)
    # Creating the GitHub App from the dashboard: it saves source-control settings.
    app.include_router(admin_github_app.router)
    app.include_router(admin_operator_models.router)
    app.include_router(admin_usage.router)
    app.include_router(admin_measurements.router)
    # Start/Stop for the same feature, in its own module so the write path's
    # transaction and audit imports do not load on the read-only page's route
    # table. Same guard, same prefix, same no-store: it is one surface.
    app.include_router(admin_profiling_control.router)
    # Read-only, each in its own module: the audit trail, written by every admin
    # handler and read by this one page; the Overview's counts, top token users
    # and latest sensitive actions; the Overview's security checklist; and the
    # teams across every owner. Then the named admin tokens, which only a person
    # or the recovery token manages.
    for admin_router in (
        admin_audit.router,
        admin_overview.router,
        admin_security_checks.router,
        admin_teams.router,
        admin_tokens.router,
    ):
        app.include_router(admin_router)
    install_admin_no_store(
        app,
        prefixes=(
            *ADMIN_READ_PREFIXES,
            "/v1/agent/memories",
            "/v1/agent/insights",
            "/v1/agent/profile",
            "/v1/agent/conversations/read-receipts",
        ),
    )
    install_repository_access_errors(app)
    # What application flows refuse, answered as the HTTPException it maps to.
    install_domain_errors(app)
    # The session's own reads (``/me``, sign-out). Mounted alongside the
    # others rather than inside ``routes.py`` because sign-out authenticates
    # nothing on entry.
    app.include_router(session.router)
    # The account system: sign-in, phone codes, the identity provider, the
    # browser's accounts, the owner's own account, the waiting list and their
    # administration.
    for local_router in (
        auth.router,
        auth_account.router,
        auth_browser.router,
        auth_phone.router,
        auth_provider.router,
        waitlist.router,
        admin_accounts.router,
        admin_account_mail.router,
    ):
        app.include_router(local_router)
    app.include_router(site_config.router)

    _install_probes(app)

    return app


def create_control_plane_app() -> FastAPI:
    """Build what the container image runs: the API, with its private metrics listener.

    The listener is a second port of the same process (``cloud_agent.metrics``)
    and adds no route to the API. It listens on every address of the container,
    so that a Prometheus on the Compose network can scrape it; Compose does not
    publish the port, and no proxy forwards to it. :func:`create_app` alone
    opens no port, which is what tests, tools and a development server use.
    """
    from cloud_agent.metrics import install_metrics

    app = create_app()
    install_metrics(app, host="0.0.0.0")
    return app


def create_mcp_app() -> FastAPI:
    """Build a listener that serves the MCP relay and nothing else.

    **A sandbox is the least trusted thing in this system, and this listener is
    one of only two fixed agent-phase endpoints it may reach.** Pointed at the
    main application, its tunnel would reach jobs, sessions, host registration
    and admin — every route the control plane has. Those refuse an
    ``mcp``-scoped token, so nothing was exploitable through them; but the
    entire trusted control plane sat one authorization bug away from code
    nobody in this repository wrote, and that is a reachability decision rather
    than an authorization one.

    So the separation is structural. This application does not *contain* the
    other routes, which is a stronger statement than any of them refusing:
    there is no path prefix to get wrong in a proxy, no rule to leave off a new
    router, and a route added to ``create_app`` tomorrow is not silently
    exposed here.

    **It runs the other way too: this is the only application that serves the
    relay.** ``create_app`` sits behind the public edge, where a tool route
    would answer an ``mcp`` token carried out of a sandbox and replayed from
    anywhere. Keeping tool calls here narrows replay to hosts that already
    reach a relay tunnel. It does not bind a token to one sandbox, so the
    relay's scope, approval and fence checks still carry that weight.

    Same process image, same database, same lifespan — it is a second
    listener, not a second service. The cost is one more port; the alternative
    was a path-restricted proxy, which is the same policy written where it can
    be misconfigured and where nothing tests it.
    """
    configure_process_logging()

    from cloud_agent.api import mcp_relay

    app = FastAPI(
        title="Cloud Agent — MCP relay",
        description="The only surface a sandbox may reach",
        version="0.1.0",
        # No reaper and no maintenance loops: they belong to the control-plane
        # process, and a second copy would renew every grant twice and race the
        # other's passes. This listener still maintains its own upstream MCP
        # sockets.
        lifespan=lambda app: lifespan(app, background=False),
        dependencies=[Depends(refuse_unstorable_parameters)],
        # Never, whatever the main listener does: a sandbox reaches this one,
        # and its contract is the relay, not a description of it.
        **_NO_DOCS,
    )
    app.include_router(mcp_relay.router)
    app.add_exception_handler(RequestValidationError, answer_validation_error)
    # A tool call that meets a database restart is one for the agent to retry.
    app.add_middleware(DatabaseUnavailableGuard)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness, so the tunnel's health check has something to ask."""
        return {"status": "ok"}

    return app


def create_github_relay_app() -> FastAPI:
    """Build a listener that serves the GitHub relay and nothing else.

    The third sandbox-reachable listener, separate for the reason the MCP
    relay is: a sandbox's tunnel ends here, and this application contains the
    GitHub relay's one catch-all route and no other. A catch-all is exactly
    what must never sit in front of the control plane's own routes, and an
    ``agh.`` placeholder is accepted nowhere else.

    It answers for ``github.com`` and ``api.github.com`` (the listener holds a
    certificate for those two names that only this deployment's CA signs), so
    it has no health route of its own: every path is GitHub's. Its liveness is
    the TLS handshake, which is what the tunnel's health check asks.

    It forwards with a client of its own rather than the process's shared
    pool: a clone or a push holds its connection for as long as it runs, and
    this listener carries every running turn's.
    """
    from contextlib import asynccontextmanager

    configure_process_logging()

    from cloud_agent.api import github_relay

    @asynccontextmanager
    async def relay_lifespan(app: FastAPI) -> Any:
        # No reaper and no maintenance loops, as for the MCP relay; but the
        # GitHub App's credentials, which renew an owner's GitHub token.
        async with (
            lifespan(app, background=False, source_control=True),
            github_relay.relay_client() as client,
        ):
            app.state.github_relay_http = client
            yield

    app = FastAPI(
        title="Cloud Agent — GitHub relay",
        description="git and gh in a sandbox, as the conversation's owner",
        version="0.1.0",
        lifespan=relay_lifespan,
        **_NO_DOCS,
    )
    app.include_router(github_relay.router)
    # git and gh are answered in the relay's own refusal shape.
    app.add_middleware(DatabaseUnavailableGuard, answer=github_relay.database_unavailable_response)
    return app


def create_model_relay_app() -> FastAPI:
    """Build a listener that serves the model relay and nothing else.

    The fourth listener, and the third a sandbox reaches, separate for the
    reason the other two are: a sandbox's model tunnel ends here, and this
    application contains the model relay's one catch-all route and a health
    check. An ``amd.`` placeholder is accepted nowhere else, and this listener
    accepts no other credential: not an owner's session, not a worker's
    token, not the MCP or GitHub relay's.

    It forwards to the connections an administrator configured, with the
    deployment's key, so its upstream client is its own: pinned to addresses
    checked as public, reading no proxy from the environment, following no
    redirect and keeping no cookies.
    """
    from contextlib import asynccontextmanager

    configure_process_logging()

    from cloud_agent.api import model_relay

    @asynccontextmanager
    async def relay_lifespan(app: FastAPI) -> Any:
        # No reaper and no maintenance loops, as for the other relays.
        async with lifespan(app, background=False), model_relay.relay_client() as client:
            app.state.model_relay_http = client
            try:
                yield
            finally:
                # While the database is still open: a charge not written yet
                # gets one last try before the process goes.
                try:
                    await model_relay.close_pending()
                finally:
                    model_relay.close_limits()

    app = FastAPI(
        title="Cloud Agent — model relay",
        description="A provided model, for the turn that runs on it",
        version="0.1.0",
        lifespan=relay_lifespan,
        **_NO_DOCS,
    )

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness, so the tunnel's health check has something to ask."""
        return {"status": "ok"}

    app.include_router(model_relay.router)
    return app


def _measured_relay(app: FastAPI) -> FastAPI:
    """Give a relay's application the private metrics listener, for its own container.

    A sandbox's tunnel ends at the relay's own port, so the relay itself gets
    no route for metrics: they are on a second port, which no tunnel forwards
    to and Compose does not publish. The port answers on every address of the
    container, so it is only for a container on the control plane's network
    alone. One that a sandbox's bridge is attached to runs the plain factory,
    as the local stack's MCP relay does.
    """
    from cloud_agent.metrics import install_metrics

    install_metrics(app, host="0.0.0.0", deployment_values=False)
    return app


def create_measured_mcp_app() -> FastAPI:
    """Build what the ``mcp-relay`` container runs: :func:`create_mcp_app`, with metrics."""
    return _measured_relay(create_mcp_app())


def create_measured_github_relay_app() -> FastAPI:
    """Build what ``github-relay`` runs: :func:`create_github_relay_app`, with metrics."""
    return _measured_relay(create_github_relay_app())


def create_measured_model_relay_app() -> FastAPI:
    """Build what ``model-relay`` runs: :func:`create_model_relay_app`, with metrics."""
    return _measured_relay(create_model_relay_app())
