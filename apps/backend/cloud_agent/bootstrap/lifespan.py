"""The control plane's internal assembly: resources, providers, lifecycle.

`app.py` keeps the two listeners and what they are made of; this module builds
what they need. It ran inline in `app.py` before, in the same order, setting the
same ``app.state`` names, and it still does — the move is about where the code
lives, not about when it runs. The database is required: a control plane without
one cannot claim, fence or record anything, so it refuses to start rather than
serving an API that fails at every call.
"""

from __future__ import annotations

import asyncio
import gc
import inspect
import os
from contextlib import asynccontextmanager, contextmanager
from functools import partial
from typing import TYPE_CHECKING, Any

from cloud_agent.bootstrap.background_loops import BackgroundLoops
from cloud_agent.bootstrap.readiness import Readiness, ask_database
from cloud_agent.logging_utils import get_logger
from cloud_agent.workers.agent_memory import maintain_agent_memories
from cloud_agent.workers.attempts import reap_expired_attempts
from cloud_agent.workers.change_wakes import NotifyOutbox, ProcessWakes
from cloud_agent.workers.environment_maintenance import run_environment_maintenance
from cloud_agent.workers.job_event_signal import JobEventSignal
from cloud_agent.workers.mcp_decision_signal import McpDecisionSignal
from cloud_agent.workers.notification_maintenance import run_notification_maintenance
from cloud_agent.workers.notifications import listen
from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
from cloud_agent.workers.recovery_maintenance import (
    run_goal_scheduling_maintenance,
    run_goal_wakeup_maintenance,
    run_pending_message_maintenance,
    run_queued_follow_up_maintenance,
)
from cloud_agent.workers.sandbox_deletion import coordinate_sandbox_deletions
from cloud_agent.workers.sandbox_move_out import coordinate_move_out
from cloud_agent.workers.work_signal import WorkSignal

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Coroutine, Iterator

    import asyncpg
    from fastapi import FastAPI


#: The moved lifespan keeps logging under the module it came from: the
#: deployment's log selection is on ``cloud_agent.app``.
logger = get_logger("cloud_agent.app")


ENV_DATABASE_URL = "AGENT_DATABASE_URL"


#: What every database session the service opens sets for itself.
#:
#: No JIT compilation. It pays off for statements that process millions of
#: rows, and the largest reads here, the admin usage selection among them, stop
#: at tens of thousands. But the planner prices a correlated subquery once per
#: outer row, so a statement reading a few hundred indexed rows can be
#: estimated past ``jit_above_cost``, and then compiles itself on every call.
#: At a thousand hosts the admin host list spent 1.9 s compiling a statement
#: that ran in 85 ms, and each reaper pass spent 170 ms compiling a check that
#: ran in under one.
DATABASE_SESSION_SETTINGS = {"jit": "off"}

#: The connections the control plane holds open to its database: asyncpg's own
#: default, written down so that changing it is a decision.
#:
#: It is the floor as well as the ceiling. Since asyncpg 0.32 the pool reopens,
#: in the background, any connection that closes under it -- all of them, after
#: a database restart -- and a connection the server ends while it sits idle
#: gives its slot back. Before 0.32 a statement that met such a connection kept
#: its slot taken for good (MagicStack/asyncpg#1324), so every restart could
#: leave the pool smaller, until it had nothing left to hand out. There is no
#: ping on acquire: a connection asyncpg has seen close is replaced anyway, and
#: a ping is the round trip per repository call that `_release_as_is` saves.
DATABASE_POOL_SIZE = 10


async def _release_as_is(_connection: asyncpg.Connection) -> None:
    """Return a pooled connection to the pool without asyncpg's reset query.

    The default reset runs ``SELECT pg_advisory_unlock_all(); CLOSE ALL;
    UNLISTEN *; RESET ALL;`` on every release: one more round trip for every
    repository call, since each acquires a connection per call. asyncpg still
    rolls back a transaction left open, and drops its listeners, before this.

    **No session state on a pooled connection.** That is what makes this safe.
    Settings are ``SET LOCAL``; LISTEN has its own connection
    (``workers/notifications.py``); and the one session advisory lock
    (``storage/repositories/source_control.py``) is released, or its
    connection reset, before the connection goes back. A session-level
    ``SET``, LISTEN, advisory lock or cursor taken on a pooled connection would
    outlive the caller that took it.
    """


async def create_database_pool(dsn: str) -> asyncpg.Pool:
    """Open the control plane's connection pool, which times each wait for a connection."""
    import asyncpg

    from cloud_agent.metrics.database_pool import time_acquires

    pool: asyncpg.Pool = await asyncpg.create_pool(
        dsn,
        min_size=DATABASE_POOL_SIZE,
        max_size=DATABASE_POOL_SIZE,
        server_settings=DATABASE_SESSION_SETTINGS,
        reset=_release_as_is,
    )
    time_acquires(pool)
    return pool


#: Held so the event loop cannot collect a running background task. Without
#: this the reaper and the other loops are eligible for garbage collection the moment
#: nothing else references them, and they stop without a word.
_BACKGROUND_TASKS: set[asyncio.Task[Any]] = set()


def _forget_background_task(task: asyncio.Task[Any]) -> None:
    """Drop a finished background task, and say so when it died rather than stopped.

    Every loop started here is meant to run until shutdown cancels it. One that
    ends with an exception has stopped doing its work -- reaping, renewing,
    maintaining -- while the process goes on serving. ``BackgroundLoops`` starts
    it again after a delay; shutdown re-raises the error of one still waiting.
    """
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


#: Every background task the lifespan starts, by its ``app.state`` attribute,
#: in shutdown order. Each is cancelled and awaited on its own, so one task
#: that already failed cannot skip the ones after it. A task can only be
#: started under a name listed here, so shutdown stops all of them.
_SHUTDOWN_TASK_ATTRS: tuple[str, ...] = (
    "settings_task",
    "mcp_maintenance_task",
    "mcp_catalog_task",
    "reaper_task",
    "environment_maintenance_task",
    "notification_maintenance_task",
    "queued_follow_up_maintenance_task",
    "goal_wakeup_maintenance_task",
    "goal_scheduling_maintenance_task",
    "pending_message_maintenance_task",
    "sandbox_deletion_task",
    "sandbox_move_out_task",
    "capacity_task",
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
    """Start a background loop, keep it referenced, and store it where shutdown finds it.

    ``work`` is called for a new coroutine at every start: a loop that crashes
    is started again (``bootstrap/background_loops.py``).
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


def _build_source_control(app: FastAPI) -> None:
    """Attach the source-control runtime: GitHub App and GitLab OAuth.

    Each is optional and each failure is contained: a partial config disables
    that provider rather than booting with a credential path that cannot be
    secured. Disabled is not the same as absent, though, and a GitHub App that
    failed to load is loaded again (issue #47) — so what is attached is the
    runtime, never a client captured at startup.
    """
    from cloud_agent.source_control.source_control_runtime import SourceControlRuntime

    app.state.source_control = SourceControlRuntime.from_env()


async def _invoke(action: Any, errors: list[BaseException]) -> None:
    """Run one shutdown step. Remember a failure and let the next step run."""
    try:
        result = action()
        if inspect.isawaitable(result):
            await result
    except BaseException as exc:
        errors.append(exc)


async def _stop_background_task(
    task: asyncio.Task[Any] | None,
    *,
    cancel: bool = True,
    owner_cancellation_recorded: bool = False,
    owner_cancellation_baseline: int = 0,
) -> None:
    """Cancel one task and wait for it.

    Cancellation is a normal stop. Any other error — including one the task
    already finished with — propagates so the caller can record it and continue.
    """
    if task is None:
        return
    if cancel:
        task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        owner = asyncio.current_task()
        if (
            not owner_cancellation_recorded
            and owner is not None
            and owner.cancelling() > owner_cancellation_baseline
        ):
            raise
        return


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


async def _shutdown_writer(writer: Any, reset_writer: Any, errors: list[BaseException]) -> None:
    """Flush the measurement writer, log its summary, and uninstall it."""
    # The writer reports its own drops. A failure here is not a reason to
    # skip the pool, and it never was: shutdown used to suppress it.
    try:
        counts = await writer.shutdown()
        if any(counts.as_dict().get(name) for name in counts.as_dict() if name != "reasons"):
            logger.info(
                "operation_measurement_writer_summary",
                extra={
                    "event": "operation_measurement_writer_summary",
                    **counts.as_dict(),
                },
            )
    except Exception:
        # Measurement collection is best-effort and was already non-fatal.
        logger.warning("Measurement writer shutdown failed", exc_info=True)
    except BaseException as exc:
        errors.append(exc)
    await _invoke(lambda: reset_writer(None), errors)


async def _shutdown_lifespan(
    app: FastAPI,
    *,
    pool: Any,
    http: Any,
    writer: Any,
    writer_installed: bool,
    log_stopped: bool,
    close_host: Any,
    close_sandbox_manager_clients: Any,
    reset_writer: Any,
    reset_settings: Any,
) -> list[BaseException]:
    """Release everything opened after the pool, in the historical order.

    Returns every step that failed. The caller raises them only when the
    lifespan itself did not already fail.
    """
    errors: list[BaseException] = []
    owner = asyncio.current_task()
    owner_cancellation_baseline = owner.cancelling() if owner is not None else 0
    # First, so that no loop starts again once the tasks below are collected.
    loops = getattr(app.state, "background_loops", None)
    if loops is not None:
        loops.stop()
    # Eager request waiters share the store, signal, and sandbox manager clients. Their
    # durable rows are the recovery owner, so join them before those resources.
    try:
        from cloud_agent.application.send_now import close_send_now_handovers

        await close_send_now_handovers()
    except BaseException as exc:
        # The handoff join shields its children, then restores the owner's
        # cancellation. Record it so every later resource still closes;
        # _surface_cleanup_errors re-raises it after shutdown is complete.
        errors.append(exc)
    if writer_installed and writer is not None:
        await _shutdown_writer(writer, reset_writer, errors)
    tasks = [
        task
        for name in _SHUTDOWN_TASK_ATTRS
        if isinstance((task := getattr(app.state, name, None)), asyncio.Task)
    ]
    # Cancel every child before joining any one of them. A resistant child
    # cannot otherwise leave its later siblings running.
    for task in tasks:
        try:
            task.cancel()
        except BaseException as exc:
            errors.append(exc)
    cancellation_recorded = any(isinstance(error, asyncio.CancelledError) for error in errors)
    for task in tasks:
        try:
            await _stop_background_task(
                task,
                cancel=False,
                owner_cancellation_recorded=cancellation_recorded,
                owner_cancellation_baseline=owner_cancellation_baseline,
            )
        except BaseException as exc:
            errors.append(exc)
            cancellation_recorded = cancellation_recorded or isinstance(exc, asyncio.CancelledError)
        finally:
            _BACKGROUND_TASKS.discard(task)
    await _invoke(close_host, errors)
    # Close what was opened, innermost first: the per-sandbox-manager pools, the
    # GitHub App's own client, then the shared outbound pool.
    await _invoke(close_sandbox_manager_clients, errors)
    source_control = getattr(app.state, "source_control", None)
    if source_control is not None:
        # A token rotation in flight may have spent its single-use refresh
        # token, and needs the App's client and the pool to keep the new one.
        # The loops that start them have stopped; the wait is bounded.
        await _invoke(source_control.drain_token_rotations, errors)
        await _invoke(source_control.aclose, errors)
    if http is not None:
        await _invoke(http.aclose, errors)
    await _invoke(pool.close, errors)
    await _invoke(reset_settings, errors)
    if log_stopped:
        await _invoke(lambda: logger.info("cloud agent control plane stopped"), errors)
    return errors


@contextmanager
def _startup_heap_frozen() -> Iterator[None]:
    """Leave what startup built out of every full garbage collection until shutdown.

    A full (generation-2) collection walks every tracked object while it holds
    the GIL, on whichever thread runs it, so each one stalls every request in
    flight. About 226,000 of the objects it walked are startup's: the modules,
    the routes and their models, the pool, the clients. They last as long as the
    process and are never garbage, yet walking them was half of each pass. The
    pass inside a Context read of 50 turns of 1,000 tool calls fell from about
    200 ms to under 100 ms with them frozen.

    What it costs: a frozen object is never reclaimed as cyclic garbage.
    Reference counting still frees it, and only what exists now is frozen, so
    whatever is allocated later is collected as before; something built here
    and later dropped inside a reference cycle would stay until shutdown. Startup
    pays one full collection, about 0.1 s, which also clears its own garbage
    first. Frozen objects leave the long-lived count that paces full passes, so
    those come about a third more often, each half as long: total collection
    time fell by about a quarter under mixed load.

    Released at shutdown, so a process that starts the application more than
    once, as the test suite does, keeps nothing frozen between runs.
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
    """Open the store, optionally start the reaper and maintenance, tear down.

    Args:
        app: The application whose state is being built.
        background: Whether this process owns the reaper and the maintenance loops.
            False for a second listener sharing the database — see the comment
            below for why that is not merely wasteful.
        source_control: Whether this listener loads the GitHub and GitLab
            credentials. Defaults to ``background``; the GitHub relay needs the
            App's (to renew an owner's token) without owning any background work.

    The database is required. A control plane without one cannot claim, fence
    or record anything, so it refuses to start rather than serving an API that
    fails at every call.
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

    # One region after the pool exists: any later failure still releases what
    # startup opened, and a cleanup error must not replace that failure.
    pool = await create_database_pool(dsn)
    http = None
    local_measurement_writer = None
    writer_installed = False
    entered = False
    primary: BaseException | None = None
    try:
        # What this process stores that a stream waits on wakes this process's
        # streams the moment it commits, and other processes' through the
        # outbox the listening connection below sends.
        outbox = NotifyOutbox()
        wakes = ProcessWakes(outbox)
        storage = Storage(pool, wakes=wakes)
        await initialize_settings(storage.settings, seed=background)
        # Schema is Alembic's. There is no initialize step to run: the store's
        # no-op one went with the store, and the DDL and backfills it used to
        # carry have been migrations since 0001.
        from cloud_agent.bootstrap.identity import (
            account_tasks,
            attach_owner_directory,
            bind_identity_source,
        )

        # A database whose owners are not this service's accounts refuses
        # startup before any worker runs.
        await bind_identity_source(pool)

        app.state.storage = storage
        # A task this process does not start stays None.
        for name in _SHUTDOWN_TASK_ATTRS:
            setattr(app.state, name, None)
        app.state.background_loops = BackgroundLoops()
        app.state.readiness = Readiness(partial(ask_database, pool), app.state.background_loops)
        _spawn(app, "settings_task", partial(synchronize_settings, storage.settings))
        # One outbound pool. Web search, the MCP catalog and CloudLab borrow it,
        # each at a bounded rate, rather than each paying a connect and a TLS
        # handshake per call. The relays, whose calls last as long as a clone or
        # a streamed answer, forward with clients of their own. Every borrower
        # passes its own deadline per request, so this one carries no default
        # timeout of its own.
        #
        # It keeps no cookies. A cookie one answer set would go out with every
        # later request to that host, and these requests carry the deployment's
        # credentials; the per-call clients they replaced kept none.
        #
        # Idle connections expire at httpx's five seconds: no upstream here
        # documents a longer idle timeout.
        http = httpx.AsyncClient(cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])))
        app.state.http = http
        # Identity and admission are answered from this database.
        attach_owner_directory(app, storage)
        if background if source_control is None else source_control:
            _build_source_control(app)
        else:
            app.state.source_control = None

        # **The background work belongs to exactly one process.** The attempt
        # maintenance task supersedes lapsed attempts. A second listener on this
        # same database — the MCP and GitHub relays are two — running its own
        # copies would reap every lease twice and race the other maintenance.
        #
        # So this is a parameter of the lifespan rather than a property of it, and
        # `create_mcp_app` says no.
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
            _spawn(
                app,
                "reaper_task",
                partial(reap_expired_attempts, storage),
            )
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
            # Host capacity history keeps filling whether or not anybody has the
            # admin page open — that is the whole reason it is stored at all rather
            # than accumulated in the browser. The points are written by the
            # heartbeats that accept them; what runs here is the retention that
            # bounds the table, in its own task, so a slow delete cannot delay a
            # heartbeat or the reaper.
            _spawn(
                app, "capacity_task", partial(prune_host_capacity_history, storage.host_capacity)
            )
            _spawn(app, "agent_memory_task", partial(maintain_agent_memories, storage.agent_memory))
            for name, work in account_tasks(
                storage, mailer=getattr(app.state, "account_mailer", None)
            ):
                _spawn(app, name, work)
            # The profiling policy loop runs only here, in the one main process
            # that owns the reaper: file and terminal requests are rooted in this
            # process alone (the relay listener roots none, see below), so this is
            # the process that has to know what it is allowed to collect. It polls
            # the control row, which is why an idle deployment now has a small,
            # stated background cost instead of claiming zero I/O.
            profiling_service = ProfilingControlService(
                control=storage.profiling_control,
                deployment=profiling_control_deployment(),
            )
            profiling_worker = ProfilingPolicyWorker(service=profiling_service)
            app.state.profiling_policy_worker = profiling_worker
            _spawn(app, "profiling_policy_task", profiling_worker.run)
            # Every host asks for the same configuration every few seconds; the
            # asks that come within a second of one read share it.
            app.state.host_policy_snapshots = PolicySnapshots()
            _spawn(app, "queue_monitor_task", partial(monitor_queue, storage.host_pool))
            # One connection to Postgres answers what waits on a change: idle hosts
            # parked on the worker wait endpoint (a job was queued, requeued or
            # ended, or an environment run was queued), owners' event streams
            # (their job stored an event or changed state), owners' change streams
            # (one of their jobs, conversations, usage, queue or tool approvals
            # changed), and this process's own usage workers. It also sends the
            # outbox, so the events this process stores reach the streams of any
            # other process too.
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
            # This listener holds no tool call for its owner's decision.
            app.state.mcp_decision_signal = None
            logger.info("cloud agent control plane started")
        else:
            # The relay listener roots no file or terminal request, so it has no
            # configuration to apply and nothing to collect.
            app.state.profiling_policy_worker = None
            app.state.host_policy_snapshots = None
            app.state.work_signal = None
            app.state.job_event_signal = None
            app.state.owner_change_signal = None
            # The relay holds tool calls for their owners' decisions, and a
            # decision wakes the call it names: its own connection, on that one
            # channel. It sends this process's outbox too, which a relay that
            # stores no job events leaves empty.
            app.state.mcp_decision_signal = McpDecisionSignal()
            _spawn(
                app,
                "notification_listener_task",
                partial(listen, dsn, (app.state.mcp_decision_signal,), outbox),
            )
            logger.info("cloud agent relay listener started")

        # Reached only after the start log. Shutdown then logs the stop line,
        # including when a later setup step fails.
        entered = True
        # Each listener owns upstream sockets in its own process, even when it
        # does not run the control plane's grant reaper or maintenance, and
        # reaps them; only the background one expires and applies approvals.
        _spawn(
            app,
            "mcp_maintenance_task",
            partial(maintain_host_sessions, storage, background=background),
        )
        # Created per process, but worker tasks remain lazy until a selected
        # file/terminal record is actually offered.
        local_measurement_writer = MeasurementWriter()
        reset_writer(local_measurement_writer)
        writer_installed = True
        # The last step of startup: everything long-lived is built.
        with _startup_heap_frozen():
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
                writer=local_measurement_writer,
                writer_installed=writer_installed,
                log_stopped=entered,
                close_host=close_host,
                close_sandbox_manager_clients=close_sandbox_manager_clients,
                reset_writer=reset_writer,
                reset_settings=reset_settings,
            )
        except BaseException as exc:
            # Cancellation during cleanup is a cleanup failure. It must not
            # replace a startup or request error that is already propagating.
            if primary is None:
                raise
            _surface_cleanup_errors(primary, [exc])
        else:
            _surface_cleanup_errors(primary, errors)
