"""The control plane's internal assembly: resources, providers, lifecycle."""

from __future__ import annotations

import asyncio
import gc
import inspect
import os
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.application.detached_work import finish_detached_work
from cloud_agent.bootstrap.background_loops import BackgroundLoops
from cloud_agent.bootstrap.loops import MAIN_LOOPS, RELAY_LOOPS, ListenerNeeds, MainNeeds
from cloud_agent.bootstrap.readiness import Readiness, ask_database
from cloud_agent.logging_utils import get_logger
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.stop_notice import STOP_NOTICE
from cloud_agent.workers.work_signal import WorkSignal
from cloud_agent_shared.egress import protected_cidrs

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Iterator

    import asyncpg
    from fastapi import FastAPI


logger = get_logger("cloud_agent.app")


ENV_DATABASE_URL = "AGENT_DATABASE_URL"

#: How long work without a request may go on once the process was told to stop: as long as the
#: server lets open requests (``--timeout-graceful-shutdown``). Both times begin with the signal,
#: so the shutdown stays within ``stop_grace_period`` in deploy/control-plane/docker-compose.yml.
DETACHED_WORK_S = 10.0


#: No JIT compilation. The planner prices a correlated subquery per outer row, so a
#: statement reading a few hundred rows can pass ``jit_above_cost`` and compile
#: itself on every call: at a thousand hosts the admin host list spent 1.9 s
#: compiling a statement that ran in 85 ms.
DATABASE_SESSION_SETTINGS = {"jit": "off"}

#: The floor as well as the ceiling: asyncpg reopens in the background any
#: connection that closes under the pool, so there is no ping on acquire.
DATABASE_POOL_SIZE = 10


async def _release_as_is(_connection: asyncpg.Connection) -> None:
    """Return a pooled connection to the pool without asyncpg's reset query.

    The default reset is one more round trip for every repository call. So **no
    session state on a pooled connection**: a session-level ``SET``, LISTEN,
    advisory lock or cursor would outlive the caller that took it. asyncpg still
    rolls back an open transaction and drops its listeners before this.
    """


async def create_database_pool(dsn: str) -> asyncpg.Pool:
    """Open the control plane's connection pool, which times each wait for a connection."""
    import asyncpg

    from cloud_agent.bootstrap.lost_connections import PooledConnection
    from cloud_agent.metrics.database_pool import time_acquires

    pool: asyncpg.Pool = await asyncpg.create_pool(
        dsn,
        min_size=DATABASE_POOL_SIZE,
        max_size=DATABASE_POOL_SIZE,
        server_settings=DATABASE_SESSION_SETTINGS,
        reset=_release_as_is,
        connection_class=PooledConnection,
        init=PooledConnection.watch,
    )
    time_acquires(pool)
    return pool


async def _invoke(action: Any, errors: list[BaseException]) -> None:
    """Run one shutdown step. Remember a failure and let the next step run."""
    try:
        result = action()
        if inspect.isawaitable(result):
            await result
    except BaseException as exc:
        errors.append(exc)


def _surface_cleanup_errors(primary: BaseException | None, errors: list[BaseException]) -> None:
    """Raise cleanup errors only when they would not hide the lifespan error."""
    if not errors:
        return
    if primary is not None:
        for cleanup_error in errors:
            primary.add_note(
                f"lifespan cleanup also failed: {type(cleanup_error).__name__}: {cleanup_error}"
            )
            logger.error(
                "lifespan cleanup failed after %s",
                type(primary).__name__,
                exc_info=cleanup_error,
                extra={"event": "lifespan_cleanup_failed"},
            )
        return
    for extra in errors[1:]:
        logger.error(
            "lifespan cleanup failed",
            exc_info=extra,
            extra={"event": "lifespan_cleanup_failed"},
        )
    raise errors[0]


def _drop_mail_retries(app: FastAPI) -> None:
    retries = getattr(app.state, "mail_retries", None)
    if retries is not None:
        retries.close()


async def _shutdown_writer(writer: Any, reset_writer: Any, errors: list[BaseException]) -> None:
    """Flush the measurement writer, log its summary, and uninstall it."""
    try:
        counts = await writer.shutdown()
        if any(count for name, count in counts.as_dict().items() if name != "reasons"):
            logger.info(
                "operation_measurement_writer_summary",
                extra={
                    "event": "operation_measurement_writer_summary",
                    **counts.as_dict(),
                },
            )
    except Exception:
        logger.warning("Measurement writer shutdown failed", exc_info=True)
    except BaseException as exc:
        errors.append(exc)
    await _invoke(lambda: reset_writer(None), errors)


#: How long the database connections get to finish what they run and say goodbye.
POOL_CLOSE_S = 10.0


async def _close_pool(pool: Any) -> None:
    """Close the pool, dropping its connections when the database does not answer.

    ``Pool.close`` waits for every connection without end, and Docker would kill the process.
    """
    try:
        async with asyncio.timeout(POOL_CLOSE_S):
            await pool.close()
    except TimeoutError:
        # Cancelled, ``close`` has dropped them already.
        logger.warning(
            "agent_database_pool_dropped", extra={"event": "agent_database_pool_dropped"}
        )


async def _shutdown_lifespan(
    app: FastAPI,
    *,
    loops: BackgroundLoops,
    pool: Any,
    http: Any,
    writer: Any,
    log_stopped: bool,
    close_host: Any,
    close_sandbox_manager_clients: Any,
    reset_writer: Any,
    reset_settings: Any,
) -> list[BaseException]:
    """Release everything opened after the pool, and return every step that failed."""
    from cloud_agent.application.send_now import (
        close_send_now_handovers,
        stop_waiting_handovers,
    )
    from cloud_agent.mcp.refresh import drain_refreshes

    errors: list[BaseException] = []
    owner = asyncio.current_task()
    cancels_before = owner.cancelling() if owner is not None else 0
    # First, so that no loop starts again once they are ended below.
    loops.stop()
    stop_waiting_handovers()
    await _invoke(lambda: finish_detached_work(STOP_NOTICE.left_of(DETACHED_WORK_S)), errors)
    # Request-started handovers use the store, signals and sandbox manager clients.
    try:
        await close_send_now_handovers()
    except BaseException as exc:
        # The join finishes its children, then restores the owner's cancellation:
        # recorded, so that every later resource still closes.
        errors.append(exc)
    await _invoke(partial(_drop_mail_retries, app), errors)
    if writer is not None:
        await _shutdown_writer(writer, reset_writer, errors)
    await loops.end(
        errors,
        owner_cancelled=lambda: owner is not None and owner.cancelling() > cancels_before,
    )
    await _invoke(close_host, errors)
    # Innermost first.
    await _invoke(close_sandbox_manager_clients, errors)
    source_control = getattr(app.state, "source_control", None)
    if source_control is not None:
        # A token rotation in flight may have spent its single-use refresh token,
        # and needs the App's client and the pool to keep the new one.
        await _invoke(source_control.drain_token_rotations, errors)
        await _invoke(source_control.aclose, errors)
    # An MCP token refresh needs only the pool. It keeps running during the steps above.
    await _invoke(drain_refreshes, errors)
    if http is not None:
        await _invoke(http.aclose, errors)
    await _invoke(partial(_close_pool, pool), errors)
    await _invoke(reset_settings, errors)
    if log_stopped:
        await _invoke(lambda: logger.info("cloud agent control plane stopped"), errors)
    return errors


@contextmanager
def _startup_heap_frozen() -> Iterator[None]:
    """Leave what startup built out of every full garbage collection until shutdown.

    A full collection holds the GIL while it walks every tracked object, and half
    of them are startup's, never garbage: a pass inside a large Context read fell
    from about 200 ms to under 100 ms. A frozen object is still freed by reference
    counting, only never as cyclic garbage.
    """
    gc.collect()
    gc.freeze()
    try:
        yield
    finally:
        gc.unfreeze()


@asynccontextmanager
async def lifespan(  # noqa: PLR0915 complexity baseline, #771
    app: FastAPI, *, background: bool = True, source_control: bool | None = None
) -> AsyncIterator[None]:
    """Open the store, start this listener's background work, serve, and tear down.

    Args:
        app: The application whose state is being built.
        background: Whether this process owns the reaper and the maintenance loops.
            Exactly one process on a database may: a second would reap every lease
            twice.
        source_control: Whether this listener loads the GitHub and GitLab
            credentials. Defaults to ``background``; the GitHub relay needs them
            without owning any background work.
    """
    from http.cookiejar import CookieJar, DefaultCookiePolicy

    import httpx

    from cloud_agent.application.profiling_control import (
        PolicySnapshots,
        ProfilingControlService,
    )
    from cloud_agent.mcp.catalog import McpCatalog
    from cloud_agent.mcp.runtime import close_host
    from cloud_agent.measurement.measurement_writer import MeasurementWriter, reset_writer
    from cloud_agent.profiling.profiling_control_config import profiling_control_deployment
    from cloud_agent.sandbox_manager.sandbox_manager_routing import close_sandbox_manager_clients
    from cloud_agent.settings import initialize_settings, reset_settings
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.workers.profiling_control import ProfilingPolicyWorker

    dsn = os.environ.get(ENV_DATABASE_URL, "")
    if not dsn:
        raise RuntimeError(f"{ENV_DATABASE_URL} must be set")
    # Unreadable, it would refuse every model provider, MCP server and alert webhook later.
    protected_cidrs()

    pool = await create_database_pool(dsn)
    loops = BackgroundLoops()
    http = None
    writer = None
    entered = False
    primary: BaseException | None = None
    try:
        # Wakes this process's streams at commit, and the others' through the outbox. A relay
        # serves no stream, so it has no listening connection to send an outbox through.
        outbox = NotifyOutbox()
        wakes = ProcessWakes(outbox)
        storage = Storage(pool, wakes=wakes if background else None)
        await initialize_settings(storage.settings, seed=background)
        from cloud_agent.bootstrap.identity import attach_owner_directory, bind_identity_source

        await bind_identity_source(pool)

        app.state.storage = storage
        app.state.background_loops = loops
        app.state.readiness = Readiness(partial(ask_database, pool), loops)
        # One outbound pool for web search, the MCP catalog and CloudLab, whose
        # requests each pass their own deadline. It keeps no cookies: one answer's
        # cookie would go out with later requests that carry the deployment's
        # credentials.
        http = httpx.AsyncClient(cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])))
        app.state.http = http
        attach_owner_directory(app, storage)
        app.state.source_control = None
        if background if source_control is None else source_control:
            from cloud_agent.source_control.source_control_runtime import SourceControlRuntime

            app.state.source_control = SourceControlRuntime.from_env()

        app.state.mcp_catalog = None
        app.state.compute_commands = None
        if background:
            from cloud_agent.bootstrap.compute import build_compute_runtime

            app.state.compute_commands, compute_worker = build_compute_runtime(
                repository=storage.compute_resources,
                host_pool=storage.host_pool,
                http=http,
            )
            app.state.mcp_catalog = McpCatalog(storage.mcp_catalog, http)
            # Only here: file and terminal requests are rooted in this process alone.
            profiling_service = ProfilingControlService(
                control=storage.profiling_control,
                deployment=profiling_control_deployment(),
            )
            profiling_worker = ProfilingPolicyWorker(service=profiling_service)
            app.state.profiling_policy_worker = profiling_worker
            app.state.host_policy_snapshots = PolicySnapshots()
            app.state.work_signal = WorkSignal()
            app.state.job_event_signal = JobEventSignal()
            app.state.owner_change_signal = OwnerChangeSignal()
            wakes.serve(
                job_events=app.state.job_event_signal,
                owner_changes=app.state.owner_change_signal,
                work=app.state.work_signal,
            )
            needs = MainNeeds(
                storage=storage,
                owners=app.state.owners,
                github_app=app.state.source_control.github,
                mailer=getattr(app.state, "account_mailer", None),
                mcp_catalog=app.state.mcp_catalog,
                compute_worker=compute_worker,
                profiling_policy_worker=profiling_worker,
                database_url=dsn,
                receivers=(
                    app.state.work_signal,
                    app.state.job_event_signal,
                    app.state.owner_change_signal,
                ),
                outbox=outbox,
            )
            for loop in MAIN_LOOPS:
                loops.start(loop, needs)
            logger.info("cloud agent control plane started")
        else:
            app.state.profiling_policy_worker = None
            app.state.host_policy_snapshots = None
            app.state.work_signal = None
            app.state.job_event_signal = None
            app.state.owner_change_signal = None
            for relay_loop in RELAY_LOOPS:
                loops.start(relay_loop, ListenerNeeds(storage=storage))
            logger.info("cloud agent relay listener started")

        entered = True
        started_writer = MeasurementWriter()
        reset_writer(started_writer)
        writer = started_writer
        with _startup_heap_frozen(), STOP_NOTICE.given_by_signals():
            yield
    except BaseException as exc:
        primary = exc
        raise
    finally:
        try:
            errors = await _shutdown_lifespan(
                app,
                loops=loops,
                pool=pool,
                http=http,
                writer=writer,
                log_stopped=entered,
                close_host=close_host,
                close_sandbox_manager_clients=close_sandbox_manager_clients,
                reset_writer=reset_writer,
                reset_settings=reset_settings,
            )
        except BaseException as exc:
            # Cancelled during cleanup: must not replace an error already propagating.
            if primary is None:
                raise
            _surface_cleanup_errors(primary, [exc])
        else:
            _surface_cleanup_errors(primary, errors)
