"""The registry of interactive terminals inside retained chat containers."""

from __future__ import annotations

import contextlib
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from typing import TYPE_CHECKING, Any

from cloud_agent_host.action_receipts import ActionReceipts
from cloud_agent_host.bounded_output import ReadyThread
from cloud_agent_host.container.environment_process import tool_environment
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError, SandboxSpec, TerminalNotSupportedError
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.refused_call import Refused
from cloud_agent_host.subscription_sign_in import sign_in_spec
from cloud_agent_host.terminal_session import _TerminalLimits, _TerminalSession
from cloud_agent_shared.contract.call import CONFLICT, INVALID, NOT_FOUND, UNAVAILABLE
from cloud_agent_shared.contract.manager_workspaces import FAILED, TERMINAL_MISSING
from cloud_agent_shared.host_settings import SANDBOX_MANAGER_SETTING_KEYS, default_values
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.sandbox import SandboxBackend, TerminalProcess
    from cloud_agent_shared.contract.manager_terminals import TerminalSignIn
    from cloud_agent_shared.environment import BoundEnvironment, EnvironmentAction
    from cloud_agent_shared.log_context import LogIds

logger = get_logger("cloud_agent_host.sandbox_manager")

_DEFAULT_SETTINGS = default_values(SANDBOX_MANAGER_SETTING_KEYS)
MAX_TERMINAL_SESSIONS_PER_WORKSPACE = _DEFAULT_SETTINGS["terminal_max_sessions_per_workspace"]

#: How long input still being written may hold up a pause, whatever the number of terminals.
_INPUT_PAUSE_S = 3.0
#: How long an ending sandbox manager waits for all its terminals, before it stops the sandboxes.
#: One close takes well under a second, and 3 s more when its program ignores the hangup.
CLOSE_ALL_S = 5.0
#: How many terminals it closes at once. Each close starts a ``docker exec`` or two.
MAX_CLOSES_AT_ONCE = 16


@contextlib.contextmanager
def _input_hurried(sessions: list[_TerminalSession]) -> Iterator[None]:
    """Give the input being written in all of ``sessions`` one common end while they are paused."""
    by = time.monotonic() + _INPUT_PAUSE_S
    for session in sessions:
        session.hurry_input(by)
    try:
        yield
    finally:
        for session in sessions:
            session.hurry_input(None)


class _TerminalManager:
    """Ephemeral registry of terminals inside retained chat containers."""

    def __init__(
        self,
        *,
        idle_ttl_s: float,
        hard_ttl_s: float,
        max_sessions: int,
        max_sessions_per_workspace: int = MAX_TERMINAL_SESSIONS_PER_WORKSPACE,
        limits: _TerminalLimits | None = None,
        action_receipts: ActionReceipts | None = None,
        loops: HostLoops | None = None,
    ) -> None:
        self._action_receipts = action_receipts or ActionReceipts()
        self._loops = loops or HostLoops()
        self._idle_ttl_s = idle_ttl_s
        self._hard_ttl_s = hard_ttl_s
        self._max_sessions = max_sessions
        self._max_sessions_per_workspace = max_sessions_per_workspace
        self._limits = limits or _TerminalLimits()
        self._sessions: dict[str, dict[str, _TerminalSession]] = {}
        self._suspended_workspaces: set[str] = set()
        self._workspace_suspensions: dict[str, set[str]] = {}
        #: Suspended workspaces that nothing at work needs, whose resume ended before it was done.
        self._partly_resumed: set[str] = set()
        self._lock = threading.RLock()
        # One workspace's suspensions, resumptions and creations run one at a time, under a
        # lock kept only while a caller holds or waits for it: all three wait on Docker, and
        # every terminal request takes ``_lock``.
        self._workspace_locks: dict[str, tuple[threading.Lock, int]] = {}
        # Terminals admitted but not listed yet: each counts against the global cap.
        self._spawning = 0
        self._stop = threading.Event()
        self._reaper: threading.Thread | None = None

    def configure(
        self,
        *,
        idle_ttl_s: float,
        hard_ttl_s: float,
        max_sessions: int,
        max_sessions_per_workspace: int,
        limits: _TerminalLimits,
    ) -> None:
        """Change the limits at runtime; a lower session limit closes no open terminal."""
        if idle_ttl_s <= 0 or hard_ttl_s <= 0:
            raise ValueError("terminal TTL values must be positive")
        if not 1 <= max_sessions <= 4096:
            raise ValueError("terminal global session limit must be between 1 and 4096")
        if not 1 <= max_sessions_per_workspace <= MAX_TERMINAL_SESSIONS_PER_WORKSPACE:
            raise ValueError("terminal workspace session limit must be between 1 and 4")
        with self._lock:
            self._idle_ttl_s = idle_ttl_s
            self._hard_ttl_s = hard_ttl_s
            self._max_sessions = max_sessions
            self._max_sessions_per_workspace = max_sessions_per_workspace
            self._limits = limits
            for group in self._sessions.values():
                for session in group.values():
                    session.configure_limits(limits)

    @property
    def max_sessions_per_workspace(self) -> int:
        """Advertise the current creation limit to workspace clients."""
        with self._lock:
            return self._max_sessions_per_workspace

    def start(self) -> None:
        """Start periodic TTL cleanup once the app lifespan begins."""
        with self._lock:
            if self._reaper is not None:
                return
            self._reaper = threading.Thread(
                target=self._reap_loop,
                daemon=True,
                name="workspace-terminal-reaper",
            )
            self._reaper.start()

    def close(self) -> None:
        """Stop cleanup and close every live terminal, several at once and for a limited time.

        The sandboxes are stopped after this, because a hangup lets an editor save its text and a
        shell its history. What is still open after :data:`CLOSE_ALL_S` ends with its sandbox.
        """
        ends_at = time.monotonic() + CLOSE_ALL_S
        self._stop.set()
        with self._lock:
            sessions = [session for group in self._sessions.values() for session in group.values()]
            self._sessions.clear()
            self._suspended_workspaces.clear()
            self._workspace_suspensions.clear()
            self._partly_resumed.clear()
        closes = ThreadPoolExecutor(
            max_workers=MAX_CLOSES_AT_ONCE, thread_name_prefix="workspace-terminal-close"
        )
        closing = [closes.submit(self._close_at_end, session) for session in sessions]
        if left := wait(closing, timeout=CLOSE_ALL_S).not_done:
            logger.warning(
                "terminals are still open and end with their sandboxes",
                extra={"event": "workspace_terminals_left_open", "count": len(left)},
            )
        closes.shutdown(wait=False, cancel_futures=True)
        if self._reaper is not None:
            self._reaper.join(timeout=max(0.0, ends_at - time.monotonic()))

    @staticmethod
    def _close_at_end(session: _TerminalSession) -> None:
        try:
            session.close(mark_activity=False)
        except Exception:
            logger.exception("workspace_terminal_shutdown_cleanup_failed")

    @contextlib.contextmanager
    def _serialized(self, workspace_id: str) -> Iterator[None]:
        """Run one suspension, resumption or creation of a workspace at a time.

        A delete that finds no terminal waits here too, for a creation that may be spawning it.
        """
        with self._lock:
            lock, holders = self._workspace_locks.get(workspace_id) or (threading.Lock(), 0)
            self._workspace_locks[workspace_id] = (lock, holders + 1)
        try:
            with lock:
                yield
        finally:
            with self._lock:
                lock, holders = self._workspace_locks.pop(workspace_id)
                if holders > 1:
                    self._workspace_locks[workspace_id] = (lock, holders - 1)

    def create(
        self,
        workspace_id: str,
        *,
        rows: int,
        cols: int,
        backend: SandboxBackend,
        idle_ttl_s: float | None = None,
        on_closed: Callable[[float], None] | None = None,
        environment: BoundEnvironment | None = None,
        action_id: str | None = None,
        run_id: str | None = None,
        sign_in: TerminalSignIn | None = None,
        on_sign_in_end: Callable[[dict[str, Any]], None] | None = None,
        log_ids: LogIds | None = None,
    ) -> dict[str, Any]:
        """Create one PTY while atomically enforcing the per-workspace cap.

        ``sign_in`` runs a member's own agent CLI login instead of a shell, and
        ``on_sign_in_end`` is given its result. ``log_ids`` are for the log lines of the
        terminal's own thread. The Docker calls run under this workspace's own lock; ``_lock``
        covers only admission and listing.
        """
        self.reap(workspace_id)
        terminal_id = "term_" + (run_id or secrets.token_urlsafe(18))
        now = time.monotonic()
        evicted: list[_TerminalSession] = []
        try:
            with self._serialized(workspace_id):
                with self._lock:
                    if workspace_id in self._suspended_workspaces:
                        raise Refused(CONFLICT, "terminal workspace is not ready")
                    group = self._sessions.setdefault(workspace_id, {})
                    if terminal_id in group:
                        if on_closed is not None:
                            on_closed(now)
                        return group[terminal_id].descriptor()
                    self._refuse_over_limit_locked(workspace_id, group)
                    action = (
                        next((a for a in environment.actions if a.id == action_id), None)
                        if environment and action_id
                        else None
                    )
                    if action_id and action is None:
                        raise Refused(NOT_FOUND, "Action not found in workspace binding")
                    operation_uids = {session.operation_uid for session in group.values()}
                    self._spawning += 1
                spawning = True
                try:
                    workdir = "/workspace"
                    if action is not None:
                        workdir = self._action_workdir(backend, action)
                    spec = (
                        sign_in_spec(backend.base_env(), sign_in)
                        if sign_in
                        else SandboxSpec(
                            argv=["/bin/sh", "-lc", action.command] if action else ["/bin/sh"],
                            workdir=workdir,
                            env={
                                **backend.base_env(),
                                "GIT_CONFIG_NOSYSTEM": "1",
                                "TERM": "xterm-256color",
                                **(tool_environment() if environment else {}),
                                **(environment.values("runtime") if environment else {}),
                                **(
                                    {
                                        "AGENT_ACTION_UID": str(
                                            31000
                                            + next(
                                                i
                                                for i in range(64)
                                                if 31000 + i not in operation_uids
                                            )
                                        )
                                    }
                                    if action
                                    else {}
                                ),
                            },
                        )
                    )
                    with self._pump_thread(terminal_id) as pump_thread:
                        previous = self._reserve_action_run(
                            workspace_id,
                            terminal_id,
                            environment,
                            action,
                            on_closed=on_closed,
                            now=now,
                        )
                        if previous is not None:
                            return previous
                        process = self._spawn_terminal_process(backend, spec, rows=rows, cols=cols)
                        session = _TerminalSession(
                            terminal_id=terminal_id,
                            process=process,
                            rows=rows,
                            cols=cols,
                            now=now,
                            idle_ttl_s=idle_ttl_s,
                            on_closed=on_closed,
                            secrets=environment.secrets() if environment else {},
                            limits=self._limits,
                            on_result=(
                                lambda result: self._action_receipts.finish(
                                    workspace_id, terminal_id, result
                                )
                            )
                            if action
                            else on_sign_in_end,
                            log_ids=log_ids,
                        )
                        session.operation_uid = (
                            int(spec.env["AGENT_ACTION_UID"]) if action else None
                        )
                        # Draining before it is listed: whoever finds it listed may close it,
                        # and closing joins the pump.
                        session.start(pump_thread)
                        with self._lock:
                            self._spawning -= 1
                            spawning = False
                            # A reap or a delete may have unlisted this workspace.
                            group = self._sessions.setdefault(workspace_id, {})
                            evicted.extend(self._unlist_exited_locked(workspace_id))
                            group[terminal_id] = session
                finally:
                    if spawning:
                        with self._lock:
                            self._spawning -= 1
        finally:
            for stale in evicted:
                try:
                    stale.close(mark_activity=False)
                except (SandboxError, OSError):
                    logger.exception("workspace_terminal_eviction_cleanup_failed")
        return session.descriptor()

    def _refuse_over_limit_locked(
        self, workspace_id: str, group: dict[str, _TerminalSession]
    ) -> None:
        """Refuse a terminal over the sandbox manager's or the workspace's limit."""
        global_active = self._spawning + sum(
            session.holds_process
            for sessions in self._sessions.values()
            for session in sessions.values()
        )
        if global_active >= self._max_sessions:
            if not group:
                self._sessions.pop(workspace_id, None)
            raise Refused(UNAVAILABLE, "sandbox manager terminal limit reached")
        active = sum(session.holds_process for session in group.values())
        if active >= self._max_sessions_per_workspace:
            raise Refused(CONFLICT, "workspace terminal limit reached")

    @staticmethod
    def _action_workdir(backend: SandboxBackend, action: EnvironmentAction) -> str:
        """Resolve an action's directory, refusing one that escapes the workspace."""
        workdir = "/workspace/" + action.cwd
        if isinstance(backend, RetainedChatBackend):
            resolved = backend.manager.exec_capture(
                backend.spec,
                # The dot fails for a file.
                ["realpath", "-e", "--", workdir + "/."],
                workdir="/workspace",
                timeout_s=10,
            )
            if resolved.returncode:
                raise Refused(
                    INVALID, f"The action's folder {action.cwd!r} cannot be opened in the workspace"
                )
            normalized = resolved.stdout.decode().strip()
            if not (normalized == "/workspace" or normalized.startswith("/workspace/")):
                raise Refused(INVALID, "Action directory escapes workspace")
            workdir = normalized
        return workdir

    def _reserve_action_run(
        self,
        workspace_id: str,
        terminal_id: str,
        environment: BoundEnvironment | None,
        action: EnvironmentAction | None,
        *,
        on_closed: Callable[[float], None] | None,
        now: float,
    ) -> dict[str, Any] | None:
        """Persist an action run's identity, or return the receipt of the run it repeats."""
        if action is not None and environment is not None:
            previous = self._action_receipts.reserve(
                workspace_id, terminal_id, environment.binding_id, action.id
            )
            if previous is not None:
                if on_closed is not None:
                    on_closed(now)
                return previous
        return None

    @staticmethod
    def _pump_thread(terminal_id: str) -> ReadyThread:
        """Start the thread that will drain a terminal, before anything it could leave behind."""
        try:
            return ReadyThread(f"workspace-terminal-{terminal_id[-8:]}")
        except RuntimeError as exc:
            raise Refused(FAILED, "terminal could not be started") from exc

    @staticmethod
    def _spawn_terminal_process(
        backend: SandboxBackend, spec: SandboxSpec, *, rows: int, cols: int
    ) -> TerminalProcess:
        """Spawn the PTY, reporting why the backend could not."""
        try:
            return backend.spawn_terminal(spec, rows=rows, cols=cols)
        except TerminalNotSupportedError as exc:
            raise Refused(
                CONFLICT, "Interactive terminals require the container or kata sandbox backend."
            ) from exc
        except (OSError, SandboxError) as exc:
            raise Refused(FAILED, "terminal could not be started") from exc

    def _unlist_exited_locked(self, workspace_id: str) -> list[_TerminalSession]:
        """Unlist the oldest exited shells so one more terminal fits both limits.

        An exited shell keeps up to a full output buffer for replay. The workspace gives up its
        own oldest first; then the oldest anywhere go. The caller closes the returned sessions
        outside the lock.
        """
        group = self._sessions[workspace_id]
        exited = sorted(
            (
                (owner, session)
                for owner, sessions in self._sessions.items()
                for session in sessions.values()
                if session.has_exited
            ),
            key=lambda candidate: candidate[1].created_at,
        )
        unlisted: list[_TerminalSession] = []

        def unlist(candidate: tuple[str, _TerminalSession]) -> None:
            owner, session = candidate
            sessions = self._sessions[owner]
            unlisted.append(sessions.pop(session.id))
            if not sessions and owner != workspace_id:
                self._sessions.pop(owner)

        own = [candidate for candidate in exited if candidate[0] == workspace_id]
        while own and len(group) >= self._max_sessions_per_workspace:
            candidate = own.pop(0)
            exited.remove(candidate)
            unlist(candidate)
        retained = sum(
            not session.is_closed
            for sessions in self._sessions.values()
            for session in sessions.values()
        )
        for candidate in exited[: max(0, retained + 1 - self._max_sessions)]:
            unlist(candidate)
        return unlisted

    def suspend(self, workspace_id: str, *, job_id: str) -> dict[str, Any]:
        """Freeze PTYs and retain one independent token per protected turn."""
        with self._serialized(workspace_id):
            with self._lock:
                self._workspace_suspensions.setdefault(workspace_id, set()).add(job_id)
                self._suspended_workspaces.add(workspace_id)
                self._partly_resumed.discard(workspace_id)
                sessions = list(self._sessions.get(workspace_id, {}).values())
            try:
                with _input_hurried(sessions):
                    for session in sessions:
                        session.suspend()
            except (SandboxError, OSError) as exc:
                raise Refused(
                    UNAVAILABLE, "terminal suspension could not be confirmed; retry suspension"
                ) from exc
        return {"ok": True, "suspended": len(sessions)}

    def resume(
        self, workspace_id: str, *, job_id: str, go_on: Callable[[], bool] | None = None
    ) -> dict[str, Any]:
        """Release one turn token and resume PTYs only after the last release.

        ``go_on`` comes from a caller that knows of no work the suspension still protects. It is
        asked before each PTY. Once it says no, or a PTY fails, those already resumed stay so and take input,
        the token stays, and a repeated request does the rest. Suspending them again would take an
        exec for each while somebody waits for the workspace.
        """
        with self._serialized(workspace_id):
            with self._lock:
                suspensions = self._workspace_suspensions.get(workspace_id)
                if not suspensions or job_id not in suspensions:
                    return {"ok": True, "resumed": 0}
                suspensions.remove(job_id)
                if suspensions:
                    return {"ok": True, "resumed": 0}
                self._partly_resumed.discard(workspace_id)
                sessions = list(self._sessions.get(workspace_id, {}).values())
            attempted: list[_TerminalSession] = []
            try:
                for session in sessions:
                    if go_on is not None and not go_on():
                        with self._lock:
                            suspensions.add(job_id)
                            self._partly_resumed.add(workspace_id)
                        return {"ok": False, "resumed": len(attempted)}
                    attempted.append(session)
                    session.resume()
            except (SandboxError, OSError) as exc:
                # Suspend every PTY already resumed, and the one that failed, whose CONT may have
                # worked: one shell could otherwise mutate the shared tree inside a quiescent
                # capture.
                again = attempted if go_on is None else []
                with _input_hurried(again):
                    for session in again:
                        with contextlib.suppress(SandboxError, OSError):
                            session.suspend()
                with self._lock:
                    suspensions.add(job_id)
                    if go_on is not None:
                        self._partly_resumed.add(workspace_id)
                raise Refused(
                    UNAVAILABLE, "terminal resume could not be confirmed; retry resume"
                ) from exc
            with self._lock:
                self._workspace_suspensions.pop(workspace_id, None)
                self._suspended_workspaces.discard(workspace_id)
            return {"ok": True, "resumed": len(sessions)}

    def list(self, workspace_id: str) -> list[dict[str, Any]]:
        """List visible terminals for one workspace only."""
        now = time.monotonic()
        with self._lock:
            sessions = [
                session
                for session in self._sessions.get(workspace_id, {}).values()
                if not self._lapsed_locked(session, now)
            ]
        return [session.descriptor() for session in sessions if not session.is_closed]

    def get(self, workspace_id: str, terminal_id: str) -> _TerminalSession:
        """Resolve an opaque id inside its workspace namespace."""
        with self._lock:
            return self._find_locked(workspace_id, terminal_id)

    def _find_locked(self, workspace_id: str, terminal_id: str) -> _TerminalSession:
        """The open terminal a request names; closing a lapsed one is the reaper's."""
        session = self._sessions.get(workspace_id, {}).get(terminal_id)
        if session is None or session.is_closed or self._lapsed_locked(session, time.monotonic()):
            raise Refused(TERMINAL_MISSING, "terminal does not exist")
        return session

    def _lapsed_locked(self, session: _TerminalSession, now: float) -> bool:
        return session.lapsed(now=now, idle_ttl_s=self._idle_ttl_s, hard_ttl_s=self._hard_ttl_s)

    def output(self, workspace_id: str, terminal_id: str) -> dict[str, Any]:
        """Read a live summary or the action's durable terminal result."""
        # Closing an expired action's terminal is what records the result this read returns.
        self.reap(workspace_id)
        try:
            session = self.get(workspace_id, terminal_id)
        except Refused as exc:
            if exc.refusal is not TERMINAL_MISSING:
                raise
            receipt = self._action_receipts.read(workspace_id, terminal_id)
            if receipt is None:
                raise
            return receipt
        output = session.safe_output()
        if session.suspended:
            output["state"] = "paused"
        return output

    def get_for_control(self, workspace_id: str, terminal_id: str) -> _TerminalSession:
        """Resolve a terminal only while its workspace-level fence is open."""
        with self._lock:
            session = self._find_locked(workspace_id, terminal_id)
            runs = workspace_id in self._partly_resumed and not session.suspended
            if workspace_id in self._suspended_workspaces and not runs:
                raise Refused(CONFLICT, "terminal workspace is not ready")
            return session

    def delete(
        self,
        workspace_id: str,
        terminal_id: str,
        *,
        sandbox_held: contextlib.AbstractContextManager[bool] | None = None,
    ) -> dict[str, Any]:
        """Close a terminal, retaining it when cleanup needs to be retried.

        ``sandbox_held`` says whether the workspace's sandbox still exists, and keeps it so.
        """
        with self._lock:
            session = self._sessions.get(workspace_id, {}).get(terminal_id)
        if session is None:
            # A creation may have reserved this action's receipt and still be spawning its
            # terminal; the tombstone below leaves a reserved receipt alone.
            with self._serialized(workspace_id):
                with self._lock:
                    session = self._sessions.get(workspace_id, {}).get(terminal_id)
                if session is None:
                    # Action run ids are UUIDs; ephemeral interactive terminal ids are not.
                    if re.fullmatch(
                        r"term_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
                        terminal_id,
                    ):
                        # A tombstone of a deleted sandbox would never be removed.
                        with sandbox_held or contextlib.nullcontext(True) as held:
                            if held:
                                self._action_receipts.stop(workspace_id, terminal_id)
                    return {
                        "id": terminal_id,
                        "shell": "sh",
                        "state": "closed",
                        "cwd": "/workspace",
                        "rows": 24,
                        "cols": 80,
                        "last_seq": 0,
                    }
        try:
            descriptor = session.close()
        except (SandboxError, OSError) as exc:
            raise Refused(
                UNAVAILABLE, "terminal cleanup could not be confirmed; retry kill"
            ) from exc
        with self._lock:
            remaining = self._sessions.get(workspace_id)
            if remaining is not None and remaining.get(terminal_id) is session:
                remaining.pop(terminal_id, None)
                if not remaining:
                    self._sessions.pop(workspace_id, None)
        return descriptor

    def reap(self, only: str | None = None) -> None:
        """Close sessions that exceeded either configured lifetime.

        A close waits for programs in its sandbox, so a request reaps ``only`` its own workspace.
        """
        now = time.monotonic()
        with self._lock:
            expired = [
                (workspace_id, terminal_id, session)
                for workspace_id, group in self._sessions.items()
                if only is None or workspace_id == only
                for terminal_id, session in group.items()
                if session.expired(
                    now=now,
                    idle_ttl_s=self._idle_ttl_s,
                    hard_ttl_s=self._hard_ttl_s,
                )
            ]
        for workspace_id, terminal_id, session in expired:
            with bind(**session.log_ids):
                try:
                    session.close(mark_activity=False)
                except (SandboxError, OSError):
                    logger.exception("workspace_terminal_reap_cleanup_failed")
                    # The sandbox can then go idle, and stopping it ends what this close could not.
                    session.release_activity()
                    continue
            with self._lock:
                group = self._sessions.get(workspace_id)
                if group is not None and group.get(terminal_id) is session:
                    group.pop(terminal_id, None)
                    if not group:
                        self._sessions.pop(workspace_id, None)

    def _reap_loop(self) -> None:
        # Recomputed each pass: the lifetimes can change at runtime, and an
        # interval fixed at start would sweep a shortened one late.
        while not self._stop.wait(self._reap_interval()):
            with self._loops.run("terminal_reaper"):
                self.reap()

    def _reap_interval(self) -> float:
        with self._lock:
            return max(0.1, min(30.0, self._idle_ttl_s / 2, self._hard_ttl_s / 2))
