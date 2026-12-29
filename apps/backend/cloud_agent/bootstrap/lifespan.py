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
from cloud_agent.bootstrap.readiness import Readiness, ask_database
from cloud_agent.logging_utils import get_logger
from cloud_agent.workers.agent_memory import maintain_agent_memories
from cloud_agent.workers.attempt_summaries import convert_trajectories, keep_attempt_summaries
from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.environment_maintenance import run_environment_maintenance
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.notification_maintenance import run_notification_maintenance
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.recovery_maintenance import (
    run_goal_scheduling_maintenance,
    run_goal_wakeup_maintenance,
    run_pending_message_maintenance,
    run_queued_follow_up_maintenance,
)
from cloud_agent.workers.residency_ends import run_residency_ends
from cloud_agent.workers.sandbox_deletion import coordinate_sandbox_deletions
from cloud_agent.workers.sandbox_move_out import coordinate_move_out
from cloud_agent.workers.stop_notice import STOP_NOTICE
from cloud_agent.workers.work_signal import WorkSignal
from cloud_agent_shared.egress import protected_cidrs

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine, Iterator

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


#: Held so the event loop cannot collect a running background task.
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _forget_background_task(task: asyncio.Task[Any]) -> None:
    """Drop a finished background task, and say so when it died rather than stopped."""
    _BACKGROUND_TASKS.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logger.error(
            "background task stopped with an error",
            exc_info=error,
            extra={
                "event": "agent_background_task_failed",
                "task": getattr(task.get_coro(), "__qualname__", task.get_name()),
            },
        )


#: Every background task the lifespan starts, by its ``app.state`` attribute, in
#: shutdown order. Only a name listed here can be started, so shutdown stops all.
_SHUTDOWN_TASK_ATTRS: tuple[str, ...] = (
    "settings_task",
    "mcp_maintenance_task",
    "mcp_catalog_task",
    "reaper_task",
    "residency_ends_task",
    "environment_maintenance_task",
    "notification_maintenance_task",
    "queued_follow_up_maintenance_task",
    "goal_wakeup_maintenance_task",
    "goal_scheduling_maintenance_task",
    "pending_message_maintenance_task",
    "sandbox_deletion_task",
    "sandbox_move_out_task",
    "capacity_task",
    "attempt_summaries_task",
    "trajectory_conversion_task",
    "agent_memory_task",
    "queue_monitor_task",
    "profiling_policy_task",
    "compute_resource_task",
    "account_access_task",
    "account_broadcast_task",
    "running_turn_exceptions_task",
    "notification_listener_task",
)


def _spawn(
    app: FastAPI, name: str, work: Callable[[], Coroutine[Any, Any, Any]]
) -> asyncio.Task[Any]:
    """Start a background loop and store it where shutdown finds it.

    ``work`` makes a new coroutine at every start, restarts after a crash included.
    """
    if name not in _SHUTDOWN_TASK_ATTRS:
        raise ValueError(f"{name} is not in the shutdown order")

    def run(coroutine: Coroutine[Any, Any, Any]) -> asyncio.Task[Any]:
        task = asyncio.create_task(coroutine)
        _BACKGROUND_TASKS.add(task)
        task.add_done_callback(_forget_background_task)
        setattr(app.state, name, task)
        return task

    loops: BackgroundLoops = app.state.background_loops
    return loops.start(name, work, run)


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
    # First, so that no loop starts again once the tasks below are collected.
    loops = getattr(app.state, "background_loops", None)
    if loops is not None:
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
    tasks = [
        task
        for name in _SHUTDOWN_TASK_ATTRS
        if isinstance((task := getattr(app.state, name, None)), asyncio.Task)
    ]
    # Cancel all before joining any, so a resistant one leaves no sibling running.
    for task in tasks:
        task.cancel()
    for task in tasks:
        try:
            await task
        except asyncio.CancelledError as exc:
            # The task's own expected stop, unless shutdown itself was cancelled.
            cancelled = owner is not None and owner.cancelling() > cancels_before
            if cancelled and not any(isinstance(e, asyncio.CancelledError) for e in errors):
                errors.append(exc)
        except BaseException as exc:
            errors.append(exc)
        finally:
            _BACKGROUND_TASKS.discard(task)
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
    from cloud_agent.deployment.operational_health import monitor_queue
    from cloud_agent.mcp.catalog import McpCatalog
    from cloud_agent.mcp.runtime import close_host, maintain_host_sessions
    from cloud_agent.measurement.measurement_writer import MeasurementWriter, reset_writer
    from cloud_agent.profiling.profiling_control_config import profiling_control_deployment
    from cloud_agent.sandbox_manager.sandbox_manager_routing import close_sandbox_manager_clients
    from cloud_agent.settings import (
        initialize_settings,
        reset_settings,
        synchronize_settings,
    )
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.workers.capacity_history import prune_host_capacity_history
    from cloud_agent.workers.profiling_control import ProfilingPolicyWorker

    dsn = os.environ.get(ENV_DATABASE_URL, "")
    if not dsn:
        raise RuntimeError(f"{ENV_DATABASE_URL} must be set")
    # Unreadable, it would refuse every model provider, MCP server and alert webhook later.
    protected_cidrs()

    pool = await create_database_pool(dsn)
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
        from cloud_agent.bootstrap.identity import (
            account_tasks,
            attach_owner_directory,
            bind_identity_source,
        )

        await bind_identity_source(pool)

        app.state.storage = storage
        for name in _SHUTDOWN_TASK_ATTRS:
            setattr(app.state, name, None)
        app.state.background_loops = BackgroundLoops()
        app.state.readiness = Readiness(partial(ask_database, pool), app.state.background_loops)
        _spawn(app, "settings_task", partial(synchronize_settings, storage.settings))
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
            _spawn(app, "compute_resource_task", compute_worker.run)
            app.state.mcp_catalog = McpCatalog(storage.mcp_catalog, http)
            _spawn(app, "mcp_catalog_task", app.state.mcp_catalog.run)
            _spawn(app, "reaper_task", partial(reap_expired_attempts, storage))
            _spawn(app, "residency_ends_task", partial(run_residency_ends, storage))
            _spawn(
                app,
                "environment_maintenance_task",
                partial(
                    run_environment_maintenance, storage.environments, storage.environment_snapshots
                ),
            )
            _spawn(
                app,
                "notification_maintenance_task",
                partial(run_notification_maintenance, storage.notification_maintenance),
            )
            _spawn(
                app,
                "queued_follow_up_maintenance_task",
                partial(run_queued_follow_up_maintenance, storage),
            )
            _spawn(
                app,
                "goal_wakeup_maintenance_task",
                partial(
                    run_goal_wakeup_maintenance,
                    storage,
                    github_app=app.state.source_control.github,
                    owners=app.state.owners,
                ),
            )
            _spawn(
                app,
                "goal_scheduling_maintenance_task",
                partial(run_goal_scheduling_maintenance, storage),
            )
            _spawn(
                app,
                "pending_message_maintenance_task",
                partial(
                    run_pending_message_maintenance,
                    storage,
                    github_app=app.state.source_control.github,
                    owners=app.state.owners,
                ),
            )
            _spawn(app, "sandbox_deletion_task", partial(coordinate_sandbox_deletions, storage))
            _spawn(app, "sandbox_move_out_task", partial(coordinate_move_out, storage))
            _spawn(
                app, "capacity_task", partial(prune_host_capacity_history, storage.host_capacity)
            )
            _spawn(
                app,
                "attempt_summaries_task",
                partial(keep_attempt_summaries, storage.attempt_summaries),
            )
            _spawn(
                app,
                "trajectory_conversion_task",
                partial(convert_trajectories, storage.trajectory_conversion),
            )
            _spawn(app, "agent_memory_task", partial(maintain_agent_memories, storage.agent_memory))
            for name, work in account_tasks(
                storage, mailer=getattr(app.state, "account_mailer", None)
            ):
                _spawn(app, name, work)
            # Only here: file and terminal requests are rooted in this process alone.
            profiling_service = ProfilingControlService(
                control=storage.profiling_control,
                deployment=profiling_control_deployment(),
            )
            profiling_worker = ProfilingPolicyWorker(service=profiling_service)
            app.state.profiling_policy_worker = profiling_worker
            _spawn(app, "profiling_policy_task", profiling_worker.run)
            app.state.host_policy_snapshots = PolicySnapshots()
            _spawn(app, "queue_monitor_task", partial(monitor_queue, storage.host_pool))
            # The one connection that hears every wake-up, and sends the outbox.
            app.state.work_signal = WorkSignal()
            app.state.job_event_signal = JobEventSignal()
            app.state.owner_change_signal = OwnerChangeSignal()
            wakes.serve(
                job_events=app.state.job_event_signal,
                owner_changes=app.state.owner_change_signal,
                work=app.state.work_signal,
            )
            _spawn(
                app,
                "notification_listener_task",
                partial(
                    listen,
                    dsn,
                    (
                        app.state.work_signal,
                        app.state.job_event_signal,
                        app.state.owner_change_signal,
                    ),
                    outbox,
                ),
            )
            logger.info("cloud agent control plane started")
        else:
            app.state.profiling_policy_worker = None
            app.state.host_policy_snapshots = None
            app.state.work_signal = None
            app.state.job_event_signal = None
            app.state.owner_change_signal = None
            logger.info("cloud agent relay listener started")

        entered = True
        # Every listener owns upstream MCP sockets and reaps them.
        _spawn(app, "mcp_maintenance_task", partial(maintain_host_sessions, storage))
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
