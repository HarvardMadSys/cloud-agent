"""Disposable pre-task CLI sign-in sandboxes for kept-login subscription agents.

Only agents whose vendor sign-in this deployment may keep across chats
(:func:`cloud_agent_shared.kept_logins.keepable_vendor` — Codex, Grok Build, Muse Code) may
run here. Claude Code and Antigravity are refused unconditionally.

Each session boots a single disposable sandbox container under the host's network guard,
runs the unmodified official CLI login command in a PTY as member slot 0 with credentials on
tmpfs only, and removes the container when the control plane says that the login is stored, on a
cancel, or past its hard TTL. One that a crash or a failed removal left behind is found by its label and removed.
"""

from __future__ import annotations

import contextlib
import secrets
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import HTTPException

from cloud_agent_host.bounded_output import ReadyThread
from cloud_agent_host.container.chat_sandbox_models import (
    EPHEMERAL_SIGN_IN_LABEL,
    MEMBER_UID_BASE,
    ChatSandboxSpec,
)
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.kept_logins import KeptLoginCopy, read_kept_login
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.loops import HostLoops
from cloud_agent_host.manager_api.models import TerminalSignIn
from cloud_agent_host.member_setup.runtime_install import ensure_downloaded_runtime_once
from cloud_agent_host.subscription_sign_in import member_vendor_home, sign_in_spec
from cloud_agent_host.terminal_session import _TerminalLimits, _TerminalSession
from cloud_agent_shared.kept_logins import SIGN_IN_SANDBOX_MAX_S, keepable_vendor
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.container.sandbox import TerminalProcess

logger = get_logger("cloud_agent_host.sandbox_manager")

#: Maximum concurrent disposable sign-in sandboxes on one host.
MAX_EPHEMERAL_SIGN_INS = 8
#: How often the background reaper checks for expired sign-in containers.
_REAP_INTERVAL_S = 15.0
#: How long after a failed removal of leftover containers it is tried again.
_LEFTOVER_RETRY_S = 60.0
#: Member slot inside the disposable container (only one member ever runs in it).
_EPHEMERAL_SLOT = 0


def _sandbox_id(session_id: str) -> str:
    return f"asgn_{session_id}"


class _PreparedSignIn(Protocol):
    """Test seam: one running disposable sign-in sandbox and its PTY process."""

    process: TerminalProcess

    def harvest(self) -> KeptLoginCopy | None: ...

    def cleanup(self) -> None: ...


class EphemeralSignInRunner(Protocol):
    """Creates one disposable sandbox + PTY running the agent CLI's own login command."""

    def start(
        self,
        *,
        session_id: str,
        runtime_id: str,
        runtime_version: str | None,
        rows: int,
        cols: int,
    ) -> _PreparedSignIn:
        """Start one disposable sandbox and return its PTY and cleanup handle."""
        ...

    def containers(self) -> dict[str, str]:
        """Every sign-in container on this host, whoever started it: its session id by its id."""
        ...

    def remove_leftover(self, container_id: str) -> None:
        """Remove one container that no session of this process owns."""
        ...


@dataclass
class _DockerPreparedSignIn:
    """One live disposable sign-in container managed through ``ChatSandboxManager``."""

    manager: ChatSandboxManager
    spec: ChatSandboxSpec
    container_id: str
    runtime_id: str
    thread_id: str
    process: TerminalProcess
    _cleaned: bool = False

    def harvest(self) -> KeptLoginCopy | None:
        return read_kept_login(
            self.manager,
            self.spec,
            runtime_id=self.runtime_id,
            slot_id=_EPHEMERAL_SLOT,
            thread_id=self.thread_id,
            user_uid=MEMBER_UID_BASE + _EPHEMERAL_SLOT,
            user_gid=self.manager.backend.gid,
            new_only=True,
        )

    def cleanup(self) -> None:
        if self._cleaned:
            return
        self._cleaned = True
        self.manager.remove_ephemeral_sign_in(self.spec, container_id=self.container_id)


def _resolve_runtime_version(
    manager: ChatSandboxManager, runtime_id: str, requested: str | None
) -> tuple[str | None, bool]:
    """Resolve ``requested`` against the host's image and downloaded versions.

    Returns ``(version_for_path, needs_download_copy)``.
    """
    bundled = set(manager.backend.image_menu().get(runtime_id, ()))
    if requested:
        return requested, requested not in bundled
    if bundled:
        return None, False
    available = manager.backend.version_stamp().get("runtime_versions_available") or {}
    versions = available.get(runtime_id) or []
    if not versions:
        raise SandboxError(f"{runtime_id} is not installed on this host")
    version = str(versions[0])
    return version, version not in bundled


def _prepare_member_home(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    runtime_id: str,
    thread_id: str,
) -> None:
    """Create slot 0's private vendor home inside the disposable container."""
    home = member_vendor_home(runtime_id, _EPHEMERAL_SLOT, thread_id)
    result = manager.exec_capture(
        spec,
        ["/bin/sh", "-c", 'umask 077; mkdir -p -- "$1" && chmod 0700 -- "$1"', "sh", home],
        timeout_s=30.0,
        user_uid=MEMBER_UID_BASE + _EPHEMERAL_SLOT,
        user_gid=manager.backend.gid,
    )
    if result.returncode != 0:
        raise SandboxError("ephemeral sign-in home could not be prepared")


class _DockerEphemeralSignInRunner:
    """Starts disposable sign-in containers on ``ChatSandboxManager``."""

    def __init__(self, manager: ChatSandboxManager) -> None:
        self._manager = manager

    def start(
        self,
        *,
        session_id: str,
        runtime_id: str,
        runtime_version: str | None,
        rows: int,
        cols: int,
    ) -> _PreparedSignIn:
        version, needs_copy = _resolve_runtime_version(self._manager, runtime_id, runtime_version)
        thread_id = f"athr_signin_{session_id}"
        spec = ChatSandboxSpec(
            thread_id=thread_id,
            sandbox_id=_sandbox_id(session_id),
            generation=1,
            runtime_id=runtime_id,
            runtime_version=version,
            labels={EPHEMERAL_SIGN_IN_LABEL: session_id},
        )
        container_id: str | None = None
        try:
            created = self._manager.create(spec)
            container_id = created.container_id
            inspection = self._manager.start(spec)
            container_id = inspection.container_id
            self._manager.files.ensure_private_member_collections(spec)
            if needs_copy and version:
                ensure_downloaded_runtime_once(self._manager.commands, spec, runtime_id, version)
            _prepare_member_home(self._manager, spec, runtime_id=runtime_id, thread_id=thread_id)
            backend = RetainedChatBackend(self._manager, spec)
            sign_in = TerminalSignIn(
                runtime_id=runtime_id,
                runtime_version=version,
                slot_id=_EPHEMERAL_SLOT,
                thread_id=thread_id,
                keep=True,
            )
            process = backend.spawn_terminal(
                sign_in_spec(backend.base_env(), sign_in), rows=rows, cols=cols
            )
            return _DockerPreparedSignIn(
                manager=self._manager,
                spec=spec,
                container_id=container_id,
                runtime_id=runtime_id,
                thread_id=thread_id,
                process=process,
            )
        except Exception:
            if container_id is not None:
                with contextlib.suppress(SandboxError):
                    self._manager.remove_ephemeral_sign_in(spec, container_id=container_id)
            raise

    def containers(self) -> dict[str, str]:
        return self._manager.ephemeral_sign_in_containers()

    def remove_leftover(self, container_id: str) -> None:
        self._manager.remove_leftover_sign_in(container_id)


@dataclass
class _ActiveSignIn:
    """One active disposable pre-task sign-in session."""

    session_id: str
    runtime_id: str
    terminal: _TerminalSession
    prepared: _PreparedSignIn
    created_at: float
    cleanup_lock: threading.Lock


class EphemeralSignInManager:
    """Registry of disposable pre-task subscription sign-in sessions on one host."""

    def __init__(
        self,
        *,
        retained_manager: ChatSandboxManager | None = None,
        runner: EphemeralSignInRunner | None = None,
        max_sessions: int = MAX_EPHEMERAL_SIGN_INS,
        ttl_s: float = SIGN_IN_SANDBOX_MAX_S,
        limits: _TerminalLimits | None = None,
        loops: HostLoops | None = None,
    ) -> None:
        self._loops = loops or HostLoops()
        self._runner: EphemeralSignInRunner | None = (
            runner
            if runner is not None
            else (
                _DockerEphemeralSignInRunner(retained_manager)
                if retained_manager is not None
                else None
            )
        )
        self._max_sessions = max_sessions
        self._ttl_s = ttl_s
        self._limits = limits or _TerminalLimits()
        self._sessions: dict[str, _ActiveSignIn] = {}
        self._spawning = 0
        #: The sessions whose container this process still starts, runs or removes.
        self._owned: set[str] = set()
        #: When to look for containers nobody owns, on the monotonic clock; ``None`` for never.
        #: The first pass finds what an earlier process left.
        self._leftovers_due: float | None = 0.0
        #: Whether the last listing of them failed. The next one is some passes away.
        self._leftovers_unlisted = False
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._reaper: threading.Thread | None = None

    def start(self) -> None:
        """Start periodic expiry cleanup."""
        with self._lock:
            if self._reaper is not None:
                return
            self._reaper = threading.Thread(
                target=self._reap_loop,
                daemon=True,
                name="ephemeral-sign-in-reaper",
            )
            self._reaper.start()

    def close(self) -> None:
        """Stop reaping and tear down every remaining ephemeral sign-in container."""
        self._stop.set()
        with self._lock:
            active = list(self._sessions.values())
            self._sessions.clear()
        for entry in active:
            self._teardown(entry)
        if self._reaper is not None:
            self._reaper.join(timeout=5.0)

    def create(
        self,
        *,
        runtime_id: str,
        runtime_version: str | None = None,
        rows: int = 24,
        cols: int = 80,
    ) -> dict[str, Any]:
        """Boot one disposable sign-in sandbox and return its initial descriptor."""
        if keepable_vendor(runtime_id) is None:
            raise HTTPException(
                status_code=422,
                detail="This agent does not support pre-task kept subscription sign-in.",
            )
        if self._runner is None:
            raise HTTPException(
                status_code=503,
                detail="This host cannot start ephemeral subscription sign-ins.",
            )
        self.reap()
        with self._lock:
            if self._stop.is_set():
                raise HTTPException(
                    status_code=503,
                    detail="This host is shutting down and cannot start new sign-ins.",
                )
            if len(self._sessions) + self._spawning >= self._max_sessions:
                raise HTTPException(
                    status_code=429,
                    detail="Too many subscription sign-ins are running on this host.",
                )
            self._spawning += 1
            session_id = "sgn_" + secrets.token_urlsafe(18)
            self._owned.add(session_id)
        prepared: _PreparedSignIn | None = None
        entry: _ActiveSignIn | None = None
        reserved = True
        try:
            prepared = self._runner.start(
                session_id=session_id,
                runtime_id=runtime_id,
                runtime_version=runtime_version,
                rows=rows,
                cols=cols,
            )
            now = time.monotonic()
            ready = ReadyThread(name=f"ephemeral-signin-{session_id[-8:]}")
            terminal = _TerminalSession(
                terminal_id=session_id,
                process=prepared.process,
                rows=rows,
                cols=cols,
                now=now,
                idle_ttl_s=self._ttl_s,
                limits=self._limits,
            )
            terminal.start(ready)
            entry = _ActiveSignIn(
                session_id=session_id,
                runtime_id=runtime_id,
                terminal=terminal,
                prepared=prepared,
                created_at=now,
                cleanup_lock=threading.Lock(),
            )
            with self._lock:
                self._spawning = max(0, self._spawning - 1)
                reserved = False
                if self._stop.is_set():
                    stopping = True
                else:
                    self._sessions[session_id] = entry
                    stopping = False
            if stopping:
                self._teardown(entry)
                entry = None
                prepared = None
                raise HTTPException(
                    status_code=503,
                    detail="This host is shutting down and cannot start new sign-ins.",
                )
            return {**terminal.descriptor(), "runtime_id": runtime_id}
        except Exception:
            if reserved:
                with self._lock:
                    self._spawning = max(0, self._spawning - 1)
            if entry is not None:
                self._teardown(entry)
            else:
                if prepared is not None:
                    with contextlib.suppress(Exception):
                        prepared.cleanup()
                # A start or a cleanup that failed may have left its container.
                self._disown(session_id, removed=False)
            raise

    def get(self, session_id: str) -> _TerminalSession:
        """Return one live or recently exited sign-in terminal session.

        Removing the container of an expired one is the reaper's: it can wait for Docker.
        """
        with self._lock:
            entry = self._sessions.get(session_id)
        if entry is None or time.monotonic() - entry.created_at >= self._ttl_s:
            raise HTTPException(status_code=404, detail="Sign-in session not found.")
        return entry.terminal

    def write(self, session_id: str, data: bytes) -> dict[str, Any]:
        """Forward keystrokes to one running sign-in PTY."""
        session = self.get(session_id)
        return session.write(data, now=time.monotonic())

    def harvest(self, session_id: str) -> KeptLoginCopy | None:
        """Read the completed sign-in file once the CLI has exited with 0.

        The container keeps the file until :meth:`delete`, so that an answer that was lost can be
        asked for again.
        """
        self.reap()
        with self._lock:
            entry = self._sessions.get(session_id)
        if entry is None:
            raise HTTPException(status_code=404, detail="Sign-in session not found.")
        snapshot = entry.terminal.safe_output()
        if snapshot["state"] == "running":
            raise HTTPException(status_code=409, detail="Sign-in has not finished yet.")
        return entry.prepared.harvest() if snapshot["exit_code"] == 0 else None

    def delete(self, session_id: str) -> dict[str, Any]:
        """Cancel and remove one sign-in session and its disposable container."""
        with self._lock:
            entry = self._sessions.pop(session_id, None)
        if entry is None:
            raise HTTPException(status_code=404, detail="Sign-in session not found.")
        self._teardown(entry)
        return {"id": session_id, "state": "closed"}

    def reap(self) -> None:
        """Close and remove any sign-in session past its hard TTL."""
        now = time.monotonic()
        with self._lock:
            expired_ids = [
                sid
                for sid, entry in self._sessions.items()
                if now - entry.created_at >= self._ttl_s
            ]
            expired = [self._sessions.pop(sid) for sid in expired_ids]
        for entry in expired:
            with bind(sandbox_id=_sandbox_id(entry.session_id)):
                self._teardown(entry)

    def remove_leftovers(self) -> None:
        """Remove the sign-in containers no session here owns, when some may exist.

        A process that crashed or was killed leaves its own, each perhaps holding a finished
        login. One that cannot be removed now is tried again later.
        """
        with self._lock:
            due = self._leftovers_due
            if self._runner is None or due is None or time.monotonic() < due:
                return
            # Before the listing: a removal that fails from here on asks for another pass.
            self._leftovers_due = None
        failed = True
        try:
            # Listed first: a container is always owned before it exists.
            self._leftovers_unlisted = True
            found = self._runner.containers()
            self._leftovers_unlisted = False
            with self._lock:
                leftovers = [ref for ref, session in found.items() if session not in self._owned]
            kept = [ref for ref in leftovers if not self._remove_leftover(ref)]
            failed = bool(kept)
        finally:
            if failed:
                self._look_for_leftovers(after_s=_LEFTOVER_RETRY_S)

    def _remove_leftover(self, container_id: str) -> bool:
        assert self._runner is not None
        extra = {"container_id": container_id[:12]}
        try:
            self._runner.remove_leftover(container_id)
        except Exception:
            logger.exception("ephemeral_sign_in_leftover_not_removed", extra=extra)
            return False
        logger.warning("ephemeral_sign_in_leftover_removed", extra=extra)
        return True

    def _look_for_leftovers(self, *, after_s: float = 0.0) -> None:
        due = time.monotonic() + after_s
        with self._lock:
            self._leftovers_due = (
                due if self._leftovers_due is None else min(due, self._leftovers_due)
            )

    def _disown(self, session_id: str, *, removed: bool) -> None:
        with self._lock:
            self._owned.discard(session_id)
        if not removed:
            self._look_for_leftovers()

    def _reap_loop(self) -> None:
        while True:
            with self._loops.run("sign_in_reaper") as this_pass:
                try:
                    self.reap()
                finally:
                    self.remove_leftovers()
                if self._leftovers_unlisted:
                    this_pass.still_failed()
            if self._stop.wait(_REAP_INTERVAL_S):
                return

    def _teardown(self, entry: _ActiveSignIn) -> None:
        with entry.cleanup_lock:
            with contextlib.suppress(Exception):
                entry.terminal.close(mark_activity=False)
            removed = False
            try:
                entry.prepared.cleanup()
                removed = True
            except Exception:
                logger.exception(
                    "ephemeral_sign_in_cleanup_failed",
                    extra={"session_id": entry.session_id, "runtime_id": entry.runtime_id},
                )
            finally:
                self._disown(entry.session_id, removed=removed)
