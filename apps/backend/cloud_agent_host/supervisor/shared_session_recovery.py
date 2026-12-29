"""Owned recovery keeps slow final archives off observational request workers."""

from __future__ import annotations

import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_host.container.chat_sandbox import ChatSandboxInspection
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionDescriptor,
        SharedSessionState,
        _LifecycleCheck,
    )

    #: Recover one reserved group: ``(check, inspection, *, discovered, read_marker)``.
    RecoverGroup = Callable[..., list[SharedSessionDescriptor]]

logger = logging.getLogger(__name__)


class SharedSessionRecovery:
    """Drain finalization before closing archive services, never on ASGI's pool.

    The reconciler reserves each group's lifecycle check before submit, which
    deduplicates listings and fences mutations until recovery finishes.
    """

    def __init__(self, state: SharedSessionState, recover: RecoverGroup) -> None:
        self._state = state
        self._recover_group = recover
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._closed = False

    def start(self) -> None:
        """Allow recovery again when the supervisor restarts."""
        with self._lock:
            self._closed = False

    def quiesce(self) -> None:
        """Seal admission and drain every reserved group before returning."""
        with self._lock:
            self._closed = True
            executor = self._executor
        if executor is not None:
            executor.shutdown(wait=True)
        with self._lock:
            self._executor = None

    def reconcile(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        *,
        discovered: bool,
        read_marker: bool,
        background: bool,
    ) -> list[SharedSessionDescriptor] | None:
        """Run or enqueue one already-reserved group recovery."""
        if not background:
            return self._recover(check, inspection, discovered, read_marker)
        try:
            with self._lock:
                if self._closed:
                    raise SessionBusy("shared sandbox recovery is shutting down")
                if self._executor is None:
                    self._executor = ThreadPoolExecutor(
                        max_workers=1, thread_name_prefix="shared-sandbox-recovery"
                    )
                self._executor.submit(
                    self._recover_background, check, inspection, discovered, read_marker
                )
        except BaseException:
            self._finish(check)
            raise
        return None

    def _recover_background(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        discovered: bool,
        read_marker: bool,
    ) -> None:
        with bind(sandbox_id=check.spec.sandbox_id):
            try:
                self._recover(check, inspection, discovered, read_marker)
            except Exception:
                logger.exception("shared sandbox background recovery failed")

    def _recover(
        self,
        check: _LifecycleCheck,
        inspection: ChatSandboxInspection,
        discovered: bool,
        read_marker: bool,
    ) -> list[SharedSessionDescriptor] | None:
        try:
            return self._recover_group(
                check, inspection, discovered=discovered, read_marker=read_marker
            )
        except SandboxError as exc:
            # One changed group must not cost the others their observations.
            logger.warning(
                "shared sandbox group was not reconciled",
                extra={
                    "event": "shared_sandbox_reconcile_group_failed",
                    "sandbox_id": check.spec.sandbox_id,
                    "generation": check.spec.generation,
                    "detail": str(exc)[:300],
                },
            )
            return None
        finally:
            self._finish(check)

    def _finish(self, check: _LifecycleCheck) -> None:
        with self._state.lock:
            self._state.end_lifecycle_check_locked(check)
