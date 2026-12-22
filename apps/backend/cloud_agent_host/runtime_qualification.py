"""Prove a host's Kata runtime once, and again only when something changes.

The full probe boots a throwaway Kata guest (``ContainerBackend.preflight``), so the host
service runs it, not every turn's child: at start, when the installer's runtime epoch or
the sandbox image changes, and at least every half hour. Each child receives the verdict
in its turn payload. The network rules are mutable, so they travel as a verification of
their own (``network_guard.VERIFICATION_KEY``).
"""

from __future__ import annotations

import json
import logging
import os
import pathlib
import stat
import subprocess
import threading
import time
import uuid
from typing import Any

from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxBackend
from cloud_agent_host.network.network_guard import GUARD_RENEW_S, VERIFICATION_KEY
from cloud_agent_host.service.host_runtime import LAUNCH_BACKOFF_CAP_S, LAUNCH_BACKOFF_S
from cloud_agent_shared.errors import SandboxError

RUNTIME_STATE_PATH = "/run/agent-kata-runtime/epoch.json"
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


def _file_identity(observed: os.stat_result) -> list[int]:
    return [
        observed.st_dev,
        observed.st_ino,
        observed.st_size,
        observed.st_mtime_ns,
        observed.st_ctime_ns,
    ]


def _require_safe_mode(observed: os.stat_result, *, directory: bool, root: bool) -> None:
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if (
        not expected(observed.st_mode)
        or observed.st_mode & (stat.S_IWGRP | stat.S_IWOTH)
        or (root and observed.st_uid != 0)
    ):
        raise SandboxError("runtime qualification marker has unsafe ownership or permissions")


def _read_marker(path: str, *, root: bool) -> tuple[str, list[int]] | None:
    """Read a bounded regular marker without following its file or directory symlink."""
    target = pathlib.Path(path)
    try:
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise SandboxError("runtime qualification marker directory cannot be trusted") from exc
    try:
        if root:
            _require_safe_mode(os.fstat(directory), directory=True, root=True)
        try:
            descriptor = os.open(
                target.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
            )
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise SandboxError("runtime qualification marker cannot be trusted") from exc
        with os.fdopen(descriptor, "rb") as source:
            before = os.fstat(source.fileno())
            _require_safe_mode(before, directory=False, root=root)
            raw = source.read(4097)
            after = os.fstat(source.fileno())
            if len(raw) > 4096 or _file_identity(before) != _file_identity(after):
                raise SandboxError("runtime qualification marker changed while being read")
            try:
                return raw.decode("utf-8").strip(), _file_identity(after)
            except UnicodeDecodeError as exc:
                raise SandboxError("runtime qualification marker is not UTF-8") from exc
    except OSError as exc:
        raise SandboxError("runtime qualification marker could not be read") from exc
    finally:
        os.close(directory)


def check_runtime_state(path: str = RUNTIME_STATE_PATH) -> dict[str, Any] | None:
    """Refuse an unsafe or changing runtime; absence permits only a full probe."""
    marker = _read_marker(path, root=True)
    if marker is None:
        return None
    raw, identity = marker
    try:
        state = json.loads(raw)
        if not isinstance(state, dict) or type(state.get("version")) is not int:
            raise ValueError("invalid version")
        if state["version"] != 1 or state.get("state") not in {"ready", "updating"}:
            raise ValueError("invalid state")
        if not isinstance(state.get("generation"), str):
            raise ValueError("invalid generation")
        generation = str(uuid.UUID(state["generation"]))
    except (KeyError, TypeError, ValueError) as exc:
        raise SandboxError("runtime qualification epoch is malformed") from exc
    if state["state"] == "updating":
        raise SandboxError("Kata runtime is being updated; refusing to accept a turn")
    return {"generation": generation, "identity": identity}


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
                LAUNCH_BACKOFF_S * 2 ** (self._failures - 1), LAUNCH_BACKOFF_CAP_S
            )
            raise
        self._failure, self._failures = "", 0
        return True

    def _prove(self, epoch: dict[str, Any]) -> None:
        image = _image_id(self.backend)
        self.backend.preflight(check_network=False)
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
