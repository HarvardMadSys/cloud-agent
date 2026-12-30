"""Assemble the public API and the separate sandbox-facing listeners."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import Depends, FastAPI, Request, Response
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import RequestValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import PlainTextResponse

from cloud_agent.api._database_unavailable import DatabaseUnavailableGuard
from cloud_agent.api._host_paths import HostPaths
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.api._sensitive_routes import no_store, validation_answer
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.api.services import ApiServices
from cloud_agent.bootstrap.lifespan import lifespan
from cloud_agent.logging_utils import configure_process_logging, get_logger
from cloud_agent.workers.process_services import (
    GitHubRelayServices,
    ListenerServices,
    MainServices,
    SourceControlServices,
    attach_services,
    services_of,
)
from cloud_agent_shared.log_context import RequestLogContext

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

logger = get_logger(__name__)


#: Paths whose answers no intermediary may store, matched whole or as a prefix.
_NO_STORE_PREFIXES = (
    "/v1/admin",
    "/v1/memories",
    "/v1/insights",
    "/v1/profile",
    "/v1/config",
    "/v1/task-groups",
    "/v1/projects",
    "/v1/skills",
    "/v1/read-receipts",
)


async def answer_validation_error(request: Request, exc: Exception) -> Response:
    """Every listener's answer to a request that failed validation, without its input."""
    assert isinstance(exc, RequestValidationError)
    return validation_answer(exc.errors())


def install_admin_no_store(app: FastAPI) -> None:
    """Keep the refusals and errors of :data:`_NO_STORE_PREFIXES` out of every cache.

    FastAPI builds a fresh response for them, so a route dependency cannot set the
    header. Not a middleware, which would sit in front of the event streams.
    """

    def protected(request: Request) -> bool:
        path = request.url.path
        return any(path == prefix or path.startswith(f"{prefix}/") for prefix in _NO_STORE_PREFIXES)

    async def with_no_store(request: Request, exc: Exception) -> Response:
        response: Response
        if isinstance(exc, RequestValidationError):
            response = await answer_validation_error(request, exc)
        else:
            response = await http_exception_handler(request, exc)  # type: ignore[arg-type]
        if protected(request):
            no_store(response)
        return response

    async def unexpected_with_no_store(request: Request, exc: Exception) -> Response:
        logger.error(
            "unhandled_request_error",
            exc_info=exc,
            extra={"event": "unhandled_request_error", "path": request.url.path},
        )
        return PlainTextResponse(
            "Internal Server Error",
            status_code=500,
            headers={"Cache-Control": "no-store"} if protected(request) else None,
        )

    app.add_exception_handler(StarletteHTTPException, with_no_store)
    app.add_exception_handler(RequestValidationError, with_no_store)
    app.add_exception_handler(Exception, unexpected_with_no_store)


#: ``app.openapi()`` still builds the schema; only publishing it is left out.
_NO_DOCS: dict[str, Any] = {"docs_url": None, "redoc_url": None, "openapi_url": None}


def _install_api_docs(app: FastAPI) -> None:
    """Serve ``/docs``, ``/redoc`` and ``/openapi.json`` while the ``api_docs`` setting is on.

    Off by default: the schema describes every route to anyone who asks, and the two
    pages load unpinned scripts from a CDN on the origin the web app shares.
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


def install_environment_errors(app: FastAPI) -> None:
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


@asynccontextmanager
async def _api_lifespan(app: FastAPI) -> AsyncIterator[None]:
    """The main process's, with what the API keeps in memory for its own routes."""
    from cloud_agent.api._admitted_bodies import LargeBodies
    from cloud_agent.application.workspace.chat_terminals import TerminalAccess

    async with lifespan(app):
        services = ApiServices(
            **vars(services_of(app, MainServices)),
            shared_token_uses={},
            terminal_access=TerminalAccess(),
            large_bodies=LargeBodies(),
        )
        attach_services(app, services)
        yield


def create_app() -> FastAPI:
    """Build the control plane application."""
    configure_process_logging()

    from cloud_agent.api import (
        _cross_site,
        admin_account_mail,
        admin_accounts,
        admin_audit,
        admin_compute,
        admin_configuration,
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
        admin_startups,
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
        readiness,
        routes,
        service_load,
        session,
        site_config,
        skills,
        ssh_servers,
        teams,
        trajectories,
        turn_stream,
        uploads,
        usage,
        user_profile,
        waitlist,
        weather,
        work_insights,
    )

    app = FastAPI(
        title="Cloud Agent",
        description="Cloud coding agents on sandboxed hosts",
        version="0.1.0",
        lifespan=_api_lifespan,
        # A NUL or an integer no column holds is refused here, not by the first query.
        dependencies=[Depends(refuse_unstorable_parameters)],
        **_NO_DOCS,
    )
    _install_api_docs(app)
    # SameSite=Lax admits the session cookie from any page on the same site.
    app.add_middleware(_cross_site.CrossSiteWriteGuard)
    # Outside both, so it sees what every route and the guard above let escape.
    app.add_middleware(DatabaseUnavailableGuard)
    # Outside the guards, so that they see the path that a route has.
    app.add_middleware(HostPaths)
    app.add_middleware(RequestLogContext)
    # Routes are tried in this order, so the hosts' busy routes come first. The MCP relay
    # is deliberately absent: a sandbox's token replayed here must find no tool route.
    for module in (
        routes,
        hosts,
        host_profiling,
        host_archive_requests,
        usage,
        owner_usage,
        context,
        file_activity,
        skills,
        environments,
        work_insights,
        weather,
        queue_status,
        service_load,
        agent_memory,
        user_profile,
        model_connections,
        kept_logins,
        model_sign_in,
        teams,
        trajectories,
        turn_stream,
        uploads,
        mcp_connections,
        ssh_servers,
        admin_hosts,
        admin_runtime_upgrades,
        admin_compute,
        compute_registration,
        admin_conversations,
        admin_database,
        admin_database_backup,
        admin_database_browser,
        admin_runs,
        admin_startups,
        admin_sandboxes,
        admin_settings,
        admin_configuration,
        admin_github_app,
        admin_operator_models,
        admin_usage,
        admin_measurements,
        admin_profiling_control,
        admin_audit,
        admin_overview,
        admin_security_checks,
        admin_teams,
        admin_tokens,
        session,
        auth,
        auth_account,
        auth_browser,
        auth_phone,
        auth_provider,
        waitlist,
        admin_accounts,
        admin_account_mail,
        site_config,
        readiness,
    ):
        app.include_router(module.router)
    install_environment_errors(app)
    install_admin_no_store(app)
    install_domain_errors(app)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness only; ``/readyz`` also asks the database and the background loops."""
        return {"status": "ok"}

    return app


def create_control_plane_app() -> FastAPI:
    """Build what the container image runs: the API, with its private metrics listener.

    The metrics port answers on every address of the container, for a Prometheus on
    the Compose network; Compose does not publish it and no proxy forwards to it.
    """
    from cloud_agent.metrics import install_metrics

    app = create_app()
    install_metrics(app, host="0.0.0.0")
    return app


def create_mcp_app() -> FastAPI:
    """Build a listener that serves the MCP relay and nothing else.

    **A sandbox is the least trusted thing in this system.** Its tunnel ends here,
    so this application does not *contain* the control plane's other routes, which
    is stronger than any of them refusing. Nor does ``create_app`` serve the relay:
    behind the public edge, a tool route would answer a token carried out of a
    sandbox and replayed from anywhere.
    """
    configure_process_logging()

    from cloud_agent.relays.mcp import relay as mcp_relay

    app = FastAPI(
        title="Cloud Agent — MCP relay",
        description="The only surface a sandbox may reach",
        version="0.1.0",
        # The reaper and maintenance loops belong to the control-plane process alone.
        lifespan=lambda app: lifespan(app, background=False),
        dependencies=[Depends(refuse_unstorable_parameters)],
        **_NO_DOCS,
    )
    app.include_router(mcp_relay.router)
    app.add_exception_handler(RequestValidationError, answer_validation_error)
    app.add_middleware(DatabaseUnavailableGuard)
    app.add_middleware(RequestLogContext)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """Liveness, for the tunnel's health check."""
        return {"status": "ok"}

    return app


def create_github_relay_app() -> FastAPI:
    """Build a listener that serves the GitHub relay's catch-all route and nothing else.

    It answers for ``github.com`` and ``api.github.com``, so every path is GitHub's
    and its liveness is the TLS handshake. It forwards with a client of its own: a
    clone or a push holds its connection for as long as it runs.
    """
    configure_process_logging()

    from cloud_agent.relays.github import relay as github_relay
    from cloud_agent.relays.github.certificate import certificate_end, certificate_watched
    from cloud_agent.relays.github.refusals import database_unavailable_response

    served_until = certificate_end()

    @asynccontextmanager
    async def relay_lifespan(app: FastAPI) -> Any:
        # With the GitHub App's credentials, which renew an owner's GitHub token.
        async with (
            lifespan(app, background=False, source_control=True),
            github_relay.relay_client() as client,
            certificate_watched(served_until),
        ):
            built = services_of(app, SourceControlServices)
            attach_services(
                app,
                GitHubRelayServices(**vars(built), upstream=client, certificate_end=served_until),
            )
            try:
                yield
            finally:
                # While the database is still open: a pull request not recorded yet gets one last
                # try.
                await github_relay.close_records()

    app = FastAPI(
        title="Cloud Agent — GitHub relay",
        description="git and gh in a sandbox, as the conversation's owner",
        version="0.1.0",
        lifespan=relay_lifespan,
        **_NO_DOCS,
    )
    app.include_router(github_relay.router)
    app.add_middleware(DatabaseUnavailableGuard, answer=database_unavailable_response)
    app.add_middleware(RequestLogContext)
    return app


def create_model_relay_app() -> FastAPI:
    """Build a listener that serves the model relay and a health check, and nothing else.

    Its upstream client is its own: pinned to addresses checked as public, or the one the
    operator named for a provider inside, with no proxy from the environment, no redirects and
    no cookies.
    """
    configure_process_logging()

    from cloud_agent.relays.model import relay as model_relay
    from cloud_agent.relays.model.charges import HoldRequests
    from cloud_agent.relays.model.direct_route import configured_direct_route
    from cloud_agent.relays.model.key_checks import KeyChecks
    from cloud_agent.relays.model.refusals import database_unavailable_response
    from cloud_agent.relays.model.services import ModelRelayServices

    direct_route = configured_direct_route()

    @asynccontextmanager
    async def relay_lifespan(app: FastAPI) -> Any:
        async with lifespan(app, background=False), model_relay.relay_client() as client:
            built = services_of(app, ListenerServices)
            attach_services(
                app,
                ModelRelayServices(
                    **vars(built),
                    upstream=client,
                    key_checks=KeyChecks(),
                    direct_route=direct_route,
                ),
            )
            try:
                yield
            finally:
                # While the database is still open: what a cut request used, and unwritten charges.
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
        """Liveness, for the tunnel's health check."""
        return {"status": "ok"}

    app.include_router(model_relay.router)
    app.add_middleware(HoldRequests, serving=model_relay.SERVING)
    # A model's answer cut short must not look complete, so no stream is ended cleanly.
    app.add_middleware(
        DatabaseUnavailableGuard,
        answer=database_unavailable_response,
        resumable_streams=False,
    )
    app.add_middleware(RequestLogContext)
    return app


def _measured_relay(app: FastAPI) -> FastAPI:
    """Give a relay's application the private metrics listener, on a port no tunnel forwards to.

    Only for a container on the control plane's network alone, not one that a
    sandbox's bridge is attached to.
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
