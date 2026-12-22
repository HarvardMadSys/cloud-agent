"""The runtime settings this host applies from the admin settings page.

Every heartbeat answers with the values an admin set for this host. Once the
first one arrives, a setting is an admin value or its built-in default, never the
host's environment. The runner hands its share to each turn as it starts; the
sandbox manager, a separate container, is told its share after every beat, which
also corrects one that restarted. What the host reports is what it applies, not
what it was sent.

The sandbox archive policy has no environment fallback: claims stay blocked until
the sandbox manager confirms one complete database revision.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.host_settings import (
    RUNNER_SETTING_KEYS,
    SANDBOX_MANAGER_SETTING_KEYS,
    admin_values,
    default_values,
    reported_values,
    resolve,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

if TYPE_CHECKING:
    from collections.abc import Mapping

logger = logging.getLogger(__name__)

SandboxManagerPush = Callable[[dict[str, int]], dict[str, Any]]
ArchiveSandboxManagerPush = Callable[[dict[str, Any]], dict[str, Any]]


class RuntimeSettings:
    """What this host applies for each runtime setting, and what it reports."""

    def __init__(
        self, local: Mapping[str, float], *, sandbox_manager: SandboxManagerPush | None = None
    ) -> None:
        self._local = {key: value for key, value in local.items() if key in RUNNER_SETTING_KEYS}
        self._sandbox_manager = sandbox_manager
        self._lock = threading.Lock()
        self._admin: dict[str, int] = {}
        self._sandbox_manager_applied: dict[str, int | float] = {}
        self._sandbox_manager_local: dict[str, int | float] = {}
        self._sandbox_manager_error: str | None = None
        self._adopted = threading.Event()

    @property
    def adopted(self) -> bool:
        """Whether a heartbeat answer has been applied since this process started."""
        return self._adopted.is_set()

    def apply(self, admin: Mapping[str, Any]) -> bool:
        """Adopt the admin values from a heartbeat answer and hand the sandbox manager its share.

        The runner's share is in force before the sandbox manager is asked.
        Returns whether the report changed. Never raises: a sandbox manager that
        cannot be reached costs its settings' confirmation, not the heartbeat.
        """
        runner_admin = {
            **default_values(RUNNER_SETTING_KEYS),
            **admin_values(admin, RUNNER_SETTING_KEYS),
        }
        with self._lock:
            was = resolve(self._admin, self._local)
            self._admin = runner_admin
            now = resolve(self._admin, self._local)
            changed = was != now
        self._adopted.set()
        if was != now:
            logger.info(
                "agent_host_settings_changed",
                extra={"event": "agent_host_settings_changed", "was": was, "now": now},
            )
        if self._sandbox_manager is None:
            return changed
        sandbox_manager_applied: dict[str, int | float] = {}
        sandbox_manager_local: dict[str, int | float] = {}
        error: str | None = None
        try:
            answer = self._sandbox_manager(
                {
                    **default_values(SANDBOX_MANAGER_SETTING_KEYS),
                    **admin_values(admin, SANDBOX_MANAGER_SETTING_KEYS),
                }
            )
            sandbox_manager_applied = reported_values(answer.get("applied")) or {}
            sandbox_manager_local = reported_values(answer.get("local")) or {}
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
        with self._lock:
            changed = changed or (self._sandbox_manager_applied, self._sandbox_manager_local) != (
                sandbox_manager_applied,
                sandbox_manager_local,
            )
            self._sandbox_manager_applied = sandbox_manager_applied
            self._sandbox_manager_local = sandbox_manager_local
            previous_error, self._sandbox_manager_error = self._sandbox_manager_error, error
        if error is not None and error != previous_error:
            logger.warning(
                "agent_host_settings_sandbox_manager_unconfirmed",
                extra={"event": "agent_host_settings_sandbox_manager_unconfirmed", "error": error},
            )
        return changed

    def turn_settings(self) -> dict[str, float]:
        """The runner's share, resolved: what the next turn will run with."""
        with self._lock:
            return resolve(self._admin, self._local)

    def report(self) -> tuple[dict[str, int | float], dict[str, int | float]]:
        """``(applied, local)`` for the next heartbeat.

        A setting both processes apply is reported at the sandbox manager's
        confirmed value, and not at all while it has not answered, so the page
        keeps showing it as applying.
        """
        with self._lock:
            runner = resolve(self._admin, self._local)
            applied: dict[str, int | float] = {**self._sandbox_manager_applied, **runner}
            if self._sandbox_manager is not None:
                for key in RUNNER_SETTING_KEYS & SANDBOX_MANAGER_SETTING_KEYS:
                    confirmed = self._sandbox_manager_applied.get(key)
                    if confirmed is None:
                        applied.pop(key, None)
                    elif confirmed != runner.get(key):
                        applied[key] = confirmed
            local = {**self._sandbox_manager_local, **self._local}
        return reported_values(applied) or {}, reported_values(local) or {}


class SandboxArchiveRuntimeSettings:
    """Relay the desired archive policy and report the sandbox manager's exact confirmation.

    Re-offered after every answered heartbeat: the sandbox manager keeps it in memory.
    """

    def __init__(self, sandbox_manager: ArchiveSandboxManagerPush | None) -> None:
        self._sandbox_manager = sandbox_manager
        self._lock = threading.Lock()
        self._applied_revision: int | None = None
        self._ready = threading.Event()

    @property
    def ready(self) -> bool:
        """Whether this sandbox manager confirmed the first complete desired policy."""
        return self._ready.is_set()

    def apply(self, settings: Mapping[str, Any]) -> bool:
        """Offer a complete policy to the sandbox manager and verify its exact revision."""
        policy = SandboxArchivePolicy.from_mapping(settings)
        before = self.invalidate()
        if self._sandbox_manager is None:
            raise RuntimeError("sandbox manager is unavailable for sandbox archive policy")
        # Without an access key: the control plane signs the S3 requests.
        answer = self._sandbox_manager(policy.as_dict())
        applied = answer.get("applied_revision")
        if isinstance(applied, bool) or not isinstance(applied, int):
            raise RuntimeError("sandbox manager returned no sandbox archive policy revision")
        if applied != policy.revision:
            raise RuntimeError(
                "sandbox manager applied a different sandbox archive policy revision"
            )
        with self._lock:
            self._applied_revision = applied
            self._ready.set()
        return before != applied

    def invalidate(self) -> int | None:
        """Forget the confirmation, which a restarted sandbox manager no longer holds."""
        with self._lock:
            before = self._applied_revision
            self._applied_revision = None
            self._ready.clear()
            return before

    def report(self) -> int | None:
        """Return the last exact revision confirmed by the sandbox manager."""
        with self._lock:
            return self._applied_revision
