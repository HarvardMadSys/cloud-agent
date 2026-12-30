"""Serialize retained environment preparation without persisting user values."""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
import re
import threading
import time
from concurrent.futures import Future
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.atomic_file import atomic_replace_bytes
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment.setup import run_setup
from cloud_agent_host.host_credential import credential_path
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.retained_backend import RetainedChatBackend
    from cloud_agent_host.container.sandbox_markers import SandboxMarkers
    from cloud_agent_host.environment.setup import SetupResult
    from cloud_agent_shared.environment import BoundEnvironment

logger = get_logger("cloud_agent_host.environment_preparation")

# A running receipt is a recovery checkpoint, not a terminal stream; transitions and final
# output are saved without delay.
RUNNING_PROGRESS_INTERVAL_S = 5.0

#: How much of a failed script's output its error quotes. The runner cuts a failure at 1,000
#: characters from its start, so the whole message stays under that.
SCRIPT_ERROR_OUTPUT_CHARS = 800
#: The most of a line cut at its start that is dropped, so the quote begins with a whole one.
_CUT_LINE_CHARS = 200

#: A terminal's escape sequences: CSI, OSC up to its end or its line's, and the two-character ones.
_TERMINAL_ESCAPE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b\n]*(?:\x07|\x1b\\)?|[ -/]*[0-Z\\^-~])"
)
_CONTROL = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


#: What a step says that did not come to its script's own end. The cause goes to this host's log.
_STEP_NOT_RUN = "The script could not be run to its end."
_STEP_STOPPED = "The script was stopped."
#: The most of such a cause that one log record holds.
_LOGGED_CAUSE_CHARS = 2000


class EnvironmentStepFailed(SandboxError):
    """A step of an environment failed; the message is written for the environment's user."""


class EnvironmentScriptFailed(EnvironmentStepFailed):
    """An environment's own script failed; the message is written for the environment's user.

    It holds the phase, the exit code and the masked end of the script's output, and nothing
    the host or Docker said. A :class:`SandboxError` that is no :class:`EnvironmentStepFailed`
    keeps its message on the host.
    """

    def __init__(self, phase: str, result: SetupResult, *, timeout_s: float, output: str) -> None:
        said = [f"It ran longer than {timeout_s:.0f} seconds."] if result.timed_out else []
        said.append(output or "It wrote no output.")
        super().__init__(f"Environment {phase} failed ({result.exit_code}): " + "\n".join(said))


def script_error_output(output: str, redactor: SecretRedactor) -> str:
    """The end of ``output`` as plain masked text, from the start of a line where one is near.

    Of a line rewritten in place, such as a progress bar, only the last state is kept.
    """
    plain = _TERMINAL_ESCAPE.sub("", output)
    lines = (line.rstrip("\r").rpartition("\r")[2].rstrip() for line in plain.split("\n"))
    # Masked again, and before the cut: an escape sequence inside a value hid it until here.
    text = redactor.text(_CONTROL.sub("", "\n".join(lines))).strip()
    if len(text) <= SCRIPT_ERROR_OUTPUT_CHARS:
        return text
    kept = text[-SCRIPT_ERROR_OUTPUT_CHARS:]
    if text[-SCRIPT_ERROR_OUTPUT_CHARS - 1] != "\n":
        # A longer rest of a line may be the error itself.
        kept = kept[kept.find("\n", 0, _CUT_LINE_CHARS) + 1 :]
    return kept.strip()


def step_state(result: SetupResult, cancel: threading.Event | None) -> str:
    """The state a finished step is recorded in; a script stopped by ``cancel`` exits 130."""
    if result.exit_code == 0:
        return "succeeded"
    if result.exit_code == 130 and cancel is not None and cancel.is_set():
        return "cancelled"
    return "failed"


def _unfinished(
    phase: str,
    cause: str,
    *,
    error_type: str,
    stopped: bool,
    environment: BoundEnvironment,
    redactor: SecretRedactor,
) -> str:
    """What the step says of a script that did not come to its own end, whose cause is logged.

    The cause may quote Docker, the host's files or an internal address.
    """
    logger.warning(
        "environment step not finished: phase=%s binding_id=%s %s: %r",
        phase,
        environment.binding_id,
        error_type,
        redactor.head(cause, _LOGGED_CAUSE_CHARS),
        extra={"event": "environment_step_not_finished", "error_type": error_type},
    )
    return _STEP_STOPPED if stopped else _STEP_NOT_RUN


def runs_no_script(
    receipt: dict[str, Any], environment: BoundEnvironment, container_id: str
) -> bool:
    """Whether preparing exactly this container runs none of the environment's scripts.

    Both facts of its ``receipt`` hold for the container's life once true. A container that has no
    receipt yet runs none if the environment has none.
    """
    if environment.start_script.strip() and not environment.skip_start:
        return False
    if "container_id" not in receipt:
        return not environment.setup_script.strip() and not environment.update_script.strip()
    return (
        receipt["container_id"] == container_id
        and receipt.get("setup_done") is True
        and not receipt.get("update_pending")
    )


def prepared_in(receipt: dict[str, Any], inspection: Any) -> bool:
    """Whether ``receipt`` prepared exactly the boot ``inspection`` saw running.

    :meth:`EnvironmentPreparation.status` answers from an inspection up to 15 s old, so its
    ``ready`` can name the boot before a restart; ``inspection`` must be newer than the start.
    """
    return bool(
        inspection.running
        and receipt.get("container_id") == inspection.container_id
        and receipt.get("boot_id") == inspection.started_at
    )


def run_step(
    backend: RetainedChatBackend,
    environment: BoundEnvironment,
    step: dict[str, Any],
    *,
    script: str,
    values: Literal["setup", "runtime"],
    timeout_s: float,
    on_output: Callable[[dict[str, Any]], None],
    cancel: threading.Event | None,
) -> SetupResult:
    """Run one environment script in ``/workspace`` as ``step``.

    The step keeps the last 64 KiB of output and is passed to ``on_output`` at each chunk.
    """

    def output(chunk: str) -> None:
        step["output"] = (step["output"] + chunk)[-65536:]
        on_output(step)

    started = time.monotonic()
    result = run_setup(
        script=script,
        backend=backend,
        timeout_s=timeout_s,
        env=environment.values(values),
        secrets=environment.secrets(),
        on_output=output,
        cancel=cancel,
        phase=step["phase"],
    )
    step.update(
        state=step_state(result, cancel),
        exit_code=result.exit_code,
        duration_seconds=time.monotonic() - started,
    )
    return result


def write_setup_marker(
    markers: SandboxMarkers,
    spec: ChatSandboxSpec,
    container_id: str,
    *,
    setup_fingerprint: str,
    binding_id: str,
    snapshot_id: str | None = None,
) -> None:
    """Write the root-only "installation done" marker."""
    payload = json.dumps(
        {
            "v": 1,
            "setup_fingerprint": setup_fingerprint,
            "binding_id": binding_id,
            **({"snapshot_id": snapshot_id} if snapshot_id else {}),
        },
        separators=(",", ":"),
        sort_keys=True,
    ).encode()
    markers.write_environment_setup_marker(spec, payload, expected_container_id=container_id)


class EnvironmentPreparation:
    """One host-private receipt per exact container and frozen binding."""

    def __init__(self, root: Path | None = None) -> None:
        """Keep receipts outside all container mounts and source archives."""
        self.root = root or credential_path().parent / "environment-preparation"
        self._inspections: dict[str, tuple[float, Any]] = {}
        #: The inspections that wait for Docker now, one for each container.
        self._inspecting: dict[str, Future[Any]] = {}
        self._inspection_lock = threading.Lock()

    def prepare(
        self,
        backend: RetainedChatBackend,
        environment: BoundEnvironment,
        *,
        callback: Callable[[dict[str, Any]], None] | None = None,
        cancel: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Run installation once and startup once per actual Docker boot."""
        from cloud_agent_host.container.environment_process import prepare_tool_home

        prepare_tool_home(backend.manager, backend.spec, 30000)
        inspection = backend.manager.inspect(backend.spec.container_name)
        if inspection is None or not inspection.running:
            raise SandboxError("Environment container is not running")
        with self._inspection_lock:
            self._remember_locked(backend.spec.container_name, inspection)
        container_id = inspection.container_id
        boot_id = inspection.started_at
        if not boot_id:
            raise SandboxError("Container boot identity is unavailable")
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        path, lock_path = self._receipt(container_id)
        with lock_path.open("a+") as lock:
            os.chmod(lock_path, 0o600)
            fcntl.flock(lock, fcntl.LOCK_EX)
            receipt = json.loads(path.read_text()) if path.exists() else {}
            if receipt and receipt.get("binding_id") != environment.binding_id:
                raise SandboxError("Workspace is already bound to another environment")
            receipt.setdefault("binding_id", environment.binding_id)
            receipt.setdefault("container_id", container_id)
            receipt.setdefault("steps", [])
            if not receipt.get("setup_done") and environment.setup_script:
                self._adopt_installation(backend, environment, receipt, container_id, callback)
                self._save(path, receipt)
            redactor = SecretRedactor(environment.secrets())
            for phase, script, timeout in (
                ("setup", environment.setup_script, 900),
                ("update", environment.update_script, 900),
                ("start", environment.start_script, 120),
            ):
                if self._phase_done(phase, receipt, boot_id):
                    continue
                if phase == "start" and environment.skip_start:
                    skipped = {
                        "phase": "start",
                        "state": "skipped",
                        "output": "",
                        "detail": "Startup explicitly skipped for this turn",
                    }
                    self._put_step(receipt, skipped)
                    self._save(path, receipt)
                    if callback:
                        callback(dict(skipped))
                    continue
                self._run_phase(
                    backend,
                    environment,
                    phase,
                    script=script,
                    timeout=timeout,
                    path=path,
                    receipt=receipt,
                    boot_id=boot_id,
                    container_id=container_id,
                    redactor=redactor,
                    callback=callback,
                    cancel=cancel,
                )
            return {
                "binding_id": environment.binding_id,
                "container_id": container_id,
                "boot_id": boot_id,
                "steps": receipt["steps"],
            }

    @staticmethod
    def _phase_done(phase: str, receipt: dict[str, Any], boot_id: str) -> bool:
        """Whether the receipt already records this phase for this boot."""
        if phase == "update":
            return not receipt.get("update_pending")
        if phase == "setup":
            return bool(receipt.get("setup_done"))
        return bool(receipt.get("start_done") and receipt.get("boot_id") == boot_id)

    @staticmethod
    def _put_step(receipt: dict[str, Any], step: dict[str, Any]) -> None:
        receipt["steps"] = [s for s in receipt["steps"] if s["phase"] != step["phase"]] + [step]

    def _run_phase(
        self,
        backend: RetainedChatBackend,
        environment: BoundEnvironment,
        phase: str,
        *,
        script: str,
        timeout: int,
        path: Path,
        receipt: dict[str, Any],
        boot_id: str,
        container_id: str,
        redactor: SecretRedactor,
        callback: Callable[[dict[str, Any]], None] | None,
        cancel: threading.Event | None,
    ) -> None:
        """Run one phase's script under the receipt's lock, failing on a non-zero exit."""
        step: dict[str, Any] = {
            "phase": phase,
            "state": "running",
            "output": "",
            "duration_seconds": 0,
        }
        self._put_step(receipt, step)
        self._save(path, receipt)
        started = last_saved = time.monotonic()

        def output(step: dict[str, Any]) -> None:
            nonlocal last_saved
            now = time.monotonic()
            if now - last_saved >= RUNNING_PROGRESS_INTERVAL_S:
                self._save(path, receipt)
                last_saved = now
            if callback:
                callback(dict(step))

        try:
            result = run_step(
                backend,
                environment,
                step,
                script=script,
                values="runtime" if phase == "start" else "setup",
                timeout_s=timeout,
                on_output=output,
                cancel=cancel,
            )
        except BaseException as exc:
            stopped = cancel is not None and cancel.is_set()
            step.update(
                state="cancelled" if stopped else "failed",
                detail=_unfinished(
                    phase,
                    str(exc),
                    error_type=type(exc).__name__,
                    stopped=stopped,
                    environment=environment,
                    redactor=redactor,
                ),
                duration_seconds=time.monotonic() - started,
            )
            # Neither may hide why the script could not be run to its end.
            with contextlib.suppress(Exception):
                self._save(path, receipt)
            with contextlib.suppress(Exception):
                if callback:
                    callback(dict(step))
            raise
        detail = redactor.text(result.detail)
        if result.exit_code and result.script_output is None:
            detail = _unfinished(
                phase,
                result.detail,
                error_type="exec failed",
                stopped=step["state"] == "cancelled",
                environment=environment,
                redactor=redactor,
            )
        step.update(ran=result.ran, detail=detail)
        receipt[phase + "_done"] = result.exit_code == 0
        if phase == "start":
            # ``start_done`` is about this boot; an installation says nothing of the start script.
            receipt["boot_id"] = boot_id
        if phase == "update" and result.exit_code == 0:
            receipt["update_pending"] = False
        if phase in ("setup", "update") and result.exit_code == 0:
            self._mark_installed(backend, environment, container_id)
        self._save(path, receipt)
        if callback:
            callback(dict(step))
        if result.script_output is not None and step["state"] == "failed":
            raise EnvironmentScriptFailed(
                phase,
                result,
                timeout_s=timeout,
                output=script_error_output(result.script_output, redactor),
            )
        if result.exit_code:
            raise EnvironmentStepFailed(
                f"Environment {phase} failed ({result.exit_code}): {step['detail']}"
            )

    @staticmethod
    def _adopt_installation(
        backend: RetainedChatBackend,
        environment: BoundEnvironment,
        receipt: dict[str, Any],
        container_id: str,
        callback: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        """Count an installation this container's layer already holds as done.

        The container was created from an installation snapshot, restored from a checkpoint or
        kept through an update that lost the receipt. The same fingerprint means the same script
        and setup values; without one, only this binding's own marker does. A snapshot was built
        for another workspace, so its update script still runs here.
        """
        try:
            raw = backend.manager.markers.read_environment_setup_marker(
                backend.spec, expected_container_id=container_id
            )
            marker = json.loads(raw) if raw else None
        except (SandboxError, ValueError):
            return
        if (
            not isinstance(marker, dict)
            or marker.get("v") != 1
            or marker.get("setup_fingerprint") != environment.setup_fingerprint
        ):
            return
        from_snapshot = marker.get("binding_id") != environment.binding_id
        if from_snapshot and not environment.setup_fingerprint:
            return
        snapshot_id = marker.get("snapshot_id") if from_snapshot else None
        step: dict[str, Any] = {
            "phase": "setup",
            "state": "succeeded",
            "output": "",
            "duration_seconds": 0,
            "ran": False,
            "detail": (
                "Installed from a snapshot" if from_snapshot else "Installed before a restore"
            ),
            **({"snapshot_id": snapshot_id} if isinstance(snapshot_id, str) else {}),
        }
        EnvironmentPreparation._put_step(receipt, step)
        receipt["setup_done"] = True
        receipt["update_pending"] = from_snapshot
        if callback:
            callback(dict(step))

    @staticmethod
    def _mark_installed(
        backend: RetainedChatBackend, environment: BoundEnvironment, container_id: str
    ) -> None:
        """Record in the layer that this binding's installation is complete."""
        if not environment.setup_script:
            return
        try:
            write_setup_marker(
                backend.manager.markers,
                backend.spec,
                container_id,
                setup_fingerprint=environment.setup_fingerprint,
                binding_id=environment.binding_id,
            )
        except SandboxError:
            # The script succeeded and the receipt says so. Failing here would only repeat it.
            logger.warning(
                "environment_setup_marker_not_written",
                exc_info=True,
                extra={"binding_id": environment.binding_id, "container_id": container_id},
            )

    def status(self, backend: RetainedChatBackend, binding_id: str) -> dict[str, Any]:
        """Read a masked receipt for this exact running container only."""
        inspection = self._inspected(backend)
        if inspection is None:
            raise SandboxError("Environment container is unavailable")
        path, _ = self._receipt(inspection.container_id)
        receipt = json.loads(path.read_text()) if path.exists() else {}
        if receipt and receipt.get("binding_id") != binding_id:
            raise SandboxError("Workspace binding does not match preparation")
        return {
            **receipt,
            "ready": bool(
                receipt.get("setup_done")
                and not receipt.get("update_pending")
                and receipt.get("start_done")
                and receipt.get("boot_id") == inspection.started_at
            ),
        }

    def _inspected(self, backend: RetainedChatBackend) -> Any:
        """The container as Docker showed it in the last 15 s, or as it shows it now.

        A container that does not answer holds up only its own callers. One of them asks, and the
        others take its answer.
        """
        name = backend.spec.container_name
        with self._inspection_lock:
            cached = self._inspections.get(name)
            if cached is not None and cached[0] > time.monotonic():
                return cached[1]
            running = self._inspecting.get(name)
            asks = running is None
            if running is None:
                running = self._inspecting[name] = Future()
        if not asks:
            return running.result()
        try:
            inspection = backend.manager.inspect(name)
        except BaseException as exc:
            with self._inspection_lock:
                del self._inspecting[name]
            running.set_exception(exc)
            raise
        with self._inspection_lock:
            del self._inspecting[name]
            newer = self._inspections.get(name)
            if newer is None or newer is cached:
                self._remember_locked(name, inspection)
            else:
                # A preparation inspected the container after this call did.
                inspection = newer[1]
        running.set_result(inspection)
        return inspection

    def _remember_locked(self, name: str, inspection: Any) -> None:
        if len(self._inspections) >= 256:
            self._inspections.clear()
        self._inspections[name] = (time.monotonic() + 15, inspection)

    def forget_installation(self, backend: RetainedChatBackend, container_id: str) -> None:
        """Let the next preparation install again, for a turn that empties the workspace.

        What the start script started still runs, so that one keeps to once per boot.
        """
        backend.manager.markers.clear_environment_setup_marker(
            backend.spec, expected_container_id=container_id
        )
        path, lock_path = self._receipt(container_id)
        if not path.exists():
            return
        with lock_path.open("a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            receipt = json.loads(path.read_text())
            receipt["setup_done"] = False
            receipt["steps"] = [step for step in receipt["steps"] if step["phase"] == "start"]
            self._save(path, receipt)

    def forget(self, container_id: str) -> None:
        """Drop the receipt of a container that has been removed."""
        for path in self._receipt(container_id):
            with contextlib.suppress(FileNotFoundError):
                path.unlink()

    def _receipt(self, container_id: str) -> tuple[Path, Path]:
        """The receipt of one exact container, and the lock that serializes it."""
        key = hashlib.sha256(container_id.encode()).hexdigest()
        return self.root / f"{key}.json", self.root / f"{key}.lock"

    @staticmethod
    def _save(path: Path, receipt: dict[str, Any]) -> None:
        # The receipt follows scripts with side effects: a directory-sync error must not
        # report the script as failed and invite a replay.
        atomic_replace_bytes(path, json.dumps(receipt).encode(), directory_sync="best_effort")
