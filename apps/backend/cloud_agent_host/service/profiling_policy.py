"""Getting the deployment's collection configuration onto the machine that collects.

The runner reads it from the control plane, publishes it into this process's
policy store, and hands the same answer to the sandbox manager, which shares no
memory with it. A version never goes backwards: the store ignores an answer older
than the applied one, so a delayed reply cannot restart a stopped experiment. A
control plane that cannot be reached leaves the last configuration in place.
"""

from __future__ import annotations

import json
import logging
import random
import threading
from collections.abc import Mapping
from typing import Any

from cloud_agent_host.control_plane_client import keepalive_client
from cloud_agent_shared.operation_profiling import (
    MODE_ADMIN,
    SOURCE_ADMIN,
    ControlState,
    ProfilingRun,
    parse_run,
    policy_store,
    profile_mode,
)

logger = logging.getLogger("cloud_agent_host.profiling_policy")

#: The admin page tells an operator to allow 30 seconds for a change to land everywhere.
ACTIVE_INTERVAL_S = 5.0
IDLE_INTERVAL_S = 30.0
ERROR_INTERVAL_S = 10.0

#: Shorter than the active interval, so one slow answer cannot make the loop run late.
REQUEST_TIMEOUT_S = 2.0

#: Added to each wait, so hosts that started together do not ask in lockstep.
JITTER_FRACTION = 0.1

SANDBOX_MANAGER_PUSH_ATTEMPTS = 2


class ProfilingPolicySync:
    """Keeps this host's collection configuration in step with the control plane.

    Only its one daemon thread writes the policy store.
    """

    def __init__(
        self,
        *,
        base_url: str,
        credential: str,
        host: str,
        sandbox_manager: Any = None,
    ) -> None:
        """Bind the sync to one host's credential and its sandbox manager client, if any.

        The client is owned here, and closed by :meth:`stop`.
        """
        self._base_url = base_url.rstrip("/")
        self._credential = credential
        self._host = host
        self._sandbox_manager = sandbox_manager
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        #: The control plane's own description of the applied run, re-offered to
        #: the sandbox manager when a later answer is refused.
        self._applied_run_payload: Mapping[str, Any] | None = None
        #: The last revision refused, so the warning is written once for it.
        self._refused_revision: int | None = None
        self._client = keepalive_client(timeout=REQUEST_TIMEOUT_S)

    def start(self) -> None:
        """Start the background loop."""
        if self._thread is not None:
            return
        self._thread = threading.Thread(
            target=self._run, name="agent-profiling-policy", daemon=True
        )
        self._thread.start()

    def stop(self, timeout: float = 2.0) -> None:
        """Stop the loop and close what this object owns."""
        self._stop.set()
        thread, self._thread = self._thread, None
        if thread is not None:
            thread.join(timeout)
        self._client.close()
        close = getattr(self._sandbox_manager, "close", None)
        if callable(close):
            close()

    def _run(self) -> None:
        """Sync until stopped, never letting an exception end the thread."""
        while not self._stop.is_set():
            try:
                interval = self._sync_once()
            except Exception:
                # A thread that dies is never restarted.
                logger.warning("agent_profiling_policy_sync_crashed", exc_info=True)
                interval = ERROR_INTERVAL_S
            self._stop.wait(interval * (1 + JITTER_FRACTION * random.random()))

    def _sync_once(self) -> float:
        """Read once, apply the answer, hand it on, and say when to read again."""
        if profile_mode() != MODE_ADMIN:
            # The deployment's own configuration applies; do not overwrite it.
            return IDLE_INTERVAL_S
        try:
            answer = self._fetch()
        except Exception:
            logger.debug("agent_profiling_policy_unreachable", exc_info=True)
            return ERROR_INTERVAL_S
        # Every pass, not only every change: a first push can fail, and the
        # sandbox manager's own restart empties the configuration it holds in
        # memory. Its route is idempotent by revision.
        self._push_to_sandbox_manager(answer)
        return ACTIVE_INTERVAL_S if answer["run_id"] else IDLE_INTERVAL_S

    def _fetch(self) -> dict[str, Any]:
        """Read this host's configuration, publish it, and describe what the store applied.

        Not always what the control plane just said: forwarding a refused answer
        would claim a Stop that never happened while the old run still selects.
        """
        response = self._client.post(
            f"{self._base_url}/v1/agent/hosts/profiling-policy",
            json={"host": self._host},
            headers={"Authorization": f"Bearer {self._credential}"},
        )
        if response.is_error:
            raise RuntimeError(f"configuration exchange refused with {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("configuration exchange returned invalid data")
        mode = str(payload.get("mode") or MODE_ADMIN)
        revision = max(0, int(payload.get("revision") or 0))
        run_payload = payload.get("run")
        parsed: ProfilingRun | None = None
        if mode == MODE_ADMIN and isinstance(run_payload, Mapping):
            parsed = _parse_policy_run(run_payload)
        offered = ControlState(
            mode=mode,
            config_version=revision,
            run=parsed,
            stop_reason="" if parsed is not None else "stopped",
        )
        applied = policy_store().publish(offered)
        refused = applied is not offered
        run_id = applied.run.run_id if applied.run is not None else None
        if refused:
            self._report_refused(offered=revision, applied=applied.config_version)
        else:
            self._applied_run_payload = run_payload if parsed is not None else None
            self._refused_revision = None
        return {
            "mode": applied.mode,
            "revision": applied.config_version,
            "run_id": run_id,
            "run": self._applied_run_payload if run_id is not None else None,
        }

    def _report_refused(self, *, offered: int, applied: int) -> None:
        """Say, once per refused revision, that the control plane is behind.

        Revisions only order the answers of one control row. One that now reads
        another row (a renamed deployment, a rebuilt database) is ignored until
        its revision passes the applied one.
        """
        if self._refused_revision == offered:
            return
        self._refused_revision = offered
        logger.warning(
            "agent_profiling_policy_revision_behind: the control plane answered revision "
            "%d, below the %d this runner applied; the applied configuration stays in "
            "force. If the profiling deployment changed or its database was rebuilt, "
            "restart the runner and its sandbox manager to accept the new control row.",
            offered,
            applied,
            extra={
                "event": "agent_profiling_policy_revision_behind",
                "offered_revision": offered,
                "applied_revision": applied,
            },
        )

    def _push_to_sandbox_manager(self, answer: Mapping[str, Any]) -> None:
        if self._sandbox_manager is None:
            return
        message = {key: answer[key] for key in ("mode", "revision", "run")}
        for attempt in range(1, SANDBOX_MANAGER_PUSH_ATTEMPTS + 1):
            try:
                self._sandbox_manager.apply_profiling_policy(message)
                return
            except Exception:
                if attempt == SANDBOX_MANAGER_PUSH_ATTEMPTS:
                    logger.warning(
                        "agent_profiling_sandbox_manager_policy_failed",
                        extra={"event": "agent_profiling_sandbox_manager_policy_failed"},
                        exc_info=True,
                    )


def _parse_policy_run(run: Mapping[str, Any]) -> ProfilingRun | None:
    """Build a run descriptor through the collector's own parser; ``None`` if it refuses it."""
    descriptor = {
        "run_id": str(run.get("run_id") or ""),
        "operations": [str(item) for item in run.get("operations") or ()],
        "expires_at": str(run.get("expires_at") or ""),
        "config_version": run.get("config_version", 1),
        "max_operations": run.get("max_operations", 100),
        "target": dict(run.get("target") or {}),
        "admission_instances": [],
    }
    if run.get("continuous") is True:
        if "expires_at" not in run:
            return None
        descriptor.update(continuous=True, expires_at=run.get("expires_at"), max_operations=0)
    try:
        return parse_run(
            json.dumps(descriptor),
            allow_continuous=True,
            source=SOURCE_ADMIN,
        )
    except ValueError:
        logger.warning(
            "agent_profiling_policy_descriptor_unusable",
            extra={"event": "agent_profiling_policy_descriptor_unusable"},
        )
        return None
