"""Prove a host's Kata runtime once, and again only when something changes.

The full probe boots a throwaway Kata guest (``sandbox_preflight.preflight``), so the host
service runs it, not every turn's child: at start, when the installer's runtime epoch or
the sandbox image changes, and at least every half hour. Each child receives the verdict
in its turn payload. The network rules are mutable, so they travel as a verification of
their own (``network_guard.VERIFICATION_KEY``).
"""

from __future__ import annotations

import logging
import os
import subprocess
import threading
import time
from typing import Any

from cloud_agent_host.container.runtime_epoch import RUNTIME_STATE_PATH, check_runtime_state
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxBackend
from cloud_agent_host.container.sandbox_preflight import preflight
from cloud_agent_host.network.network_guard import GUARD_RENEW_S, VERIFICATION_KEY
from cloud_agent_host.service.host_runtime import LAUNCH_BACKOFF_CAP_S, LAUNCH_BACKOFF_S
from cloud_agent_shared.errors import SandboxError

#: The turn-payload key a verdict travels under, added after the claim's underscore keys
#: are stripped, so a claim can never supply one.
VERDICT_KEY = "_runtime"
#: How long a verdict stands: a change made outside the installer leaves no marker.
RECHECK_S = 1800.0
#: How often the host looks at its network verification between claims, and the age at
#: which it renews it, so that no handover has to renew it inside a claim.
NETWORK_RENEW_CHECK_S = 5.0
NETWORK_RENEW_AGE_S = GUARD_RENEW_S - 2 * NETWORK_RENEW_CHECK_S

logger = logging.getLogger(__name__)


def _image_id(backend: ContainerBackend) -> str:
    """The image a new sandbox would start from, as Docker resolves it now."""
    try:
        result = subprocess.run(
            [backend.docker_binary, "image", "inspect", "--format", "{{.Id}}", backend.image],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise SandboxError(f"the sandbox image could not be inspected: {exc}") from exc
    image_id = result.stdout.strip()
    if result.returncode != 0 or not image_id.startswith("sha256:"):
        raise SandboxError(
            "the sandbox image could not be inspected: "
            + (result.stderr.strip()[:200] or "no image id")
        )
    return image_id


class HostQualification:
    """The host service's proof that its Kata runtime is sound, renewed on change."""

    def __init__(
        self,
        backend: ContainerBackend,
        *,
        runtime_state_path: str = RUNTIME_STATE_PATH,
        renew_network: bool = False,
    ) -> None:
        """Hold ``backend``'s proofs; ``renew_network`` keeps its network one fresh too."""
        self.backend = backend
        self.runtime_state_path = runtime_state_path
        self._verdict: dict[str, Any] | None = None
        self._image_id = ""
        self._checked_at = 0.0
        # Retried on a backoff, so a broken runtime does not boot a guest on every poll.
        self._failure = ""
        self._failures = 0
        self._retry_at = 0.0
        if renew_network and backend.sandbox_network is not None:
            threading.Thread(
                target=self.renew_network_ahead,
                args=(threading.Event(),),
                daemon=True,
                name="network-guard-renewal",
            ).start()

    def renew_network_ahead(self, stop: threading.Event) -> None:
        """Renew the network verification a handover carries until ``stop`` is set.

        The host service's startup check has just verified the rules, so the first look
        waits. A handover still checks for itself, and declines the turn on a failure.
        """
        guard = self.backend.network_guard()
        failing = False
        wait = NETWORK_RENEW_AGE_S
        while not stop.wait(wait):
            try:
                guard.ensure(max_age_s=NETWORK_RENEW_AGE_S)
            except Exception as exc:
                if not failing:
                    logger.warning(
                        "agent_network_guard_renewal_failed",
                        extra={
                            "event": "agent_network_guard_renewal_failed",
                            "detail": str(exc)[:300],
                        },
                    )
                failing, wait = True, GUARD_RENEW_S
            else:
                failing, wait = False, NETWORK_RENEW_CHECK_S

    def refresh(self) -> bool:
        """Keep the proof current before a claim.

        ``False`` leaves every child to its own full probe: the backend is not Kata, or has
        no runtime epoch. Raises while the runtime is being updated or its probe is failing.
        """
        if self.backend.runtime != KATA_RUNTIME:
            return False
        epoch = check_runtime_state(self.runtime_state_path)
        if epoch is None:
            self._verdict = None
            return False
        now = time.monotonic()
        if (
            self._verdict is not None
            and self._verdict["epoch"] == epoch
            and now < self._checked_at + RECHECK_S
        ):
            return True
        self._verdict = None
        if self._failure and now < self._retry_at:
            raise SandboxError(self._failure)
        try:
            self._prove(epoch)
        except SandboxError as exc:
            self._failures += 1
            self._failure = str(exc) or "runtime qualification failed"
            self._retry_at = now + min(
                LAUNCH_BACKOFF_S * 2 ** min(self._failures - 1, 16), LAUNCH_BACKOFF_CAP_S
            )
            raise
        self._failure, self._failures = "", 0
        return True

    def _prove(self, epoch: dict[str, Any]) -> None:
        image = _image_id(self.backend)
        preflight(self.backend, check_network=False)
        # An update during the probe would leave the verdict describing the old runtime.
        if (
            check_runtime_state(self.runtime_state_path) != epoch
            or _image_id(self.backend) != image
        ):
            raise SandboxError("runtime changed while it was being checked")
        guest_kernel = self.backend.validate_guest_kernel(
            self.backend.version_stamp().get("guest_kernel")
        )
        self.backend._version_stamp = None
        self._verdict = {"guest_kernel": guest_kernel, "epoch": epoch}
        self._image_id = image
        self._checked_at = time.monotonic()

    def verdict(self) -> dict[str, Any] | None:
        """The verdict for a turn handed over now, or ``None`` for a full child probe."""
        if self._verdict is None:
            return None
        try:
            current = (
                check_runtime_state(self.runtime_state_path) == self._verdict["epoch"]
                and _image_id(self.backend) == self._image_id
            )
        except SandboxError:
            current = False
        if not current:
            self._verdict = None
            return None
        return dict(self._verdict)

    def handover(self) -> dict[str, Any]:
        """This host's proofs for a turn handed over now.

        A child whose network verification aged out installs and reads back the rules
        itself; one handed a failed verification declines the turn.
        """
        handed: dict[str, Any] = {}
        verdict = self.verdict()
        if verdict is not None:
            handed[VERDICT_KEY] = verdict
        if self.backend.sandbox_network is not None:
            handed[VERIFICATION_KEY] = self.backend.network_guard().handover()
        return handed


def adopt_verdict(
    backend: SandboxBackend,
    verdict: object,
    *,
    runtime_state_path: str = RUNTIME_STATE_PATH,
) -> bool:
    """Take the host's verdict for this turn, or return ``False`` for a full probe.

    The epoch is read once more: an update that began since the host's check raises.
    """
    if not isinstance(backend, ContainerBackend) or backend.runtime != KATA_RUNTIME:
        return False
    if not isinstance(verdict, dict):
        return False
    epoch = check_runtime_state(runtime_state_path)
    if epoch is None or verdict.get("epoch") != epoch:
        return False
    try:
        guest_kernel = backend.validate_guest_kernel(verdict.get("guest_kernel"))
    except SandboxError:
        return False
    backend._kernel_probe = {"host_kernel": os.uname().release, "guest_kernel": guest_kernel}
    backend._version_stamp = None
    return True
