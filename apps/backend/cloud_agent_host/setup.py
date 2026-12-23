"""Run a repository setup script inside its retained chat container.

Setup runs on the group's own network, and its filesystem changes land directly in the
container layer the live Agent CLI will use.
"""

from __future__ import annotations

import codecs
import queue
import threading
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.bounded_output import OutputPump, TextTail, pump_process
from cloud_agent_host.container.sandbox import SandboxSpec
from cloud_agent_shared.secret_redaction import SecretRedactor

if TYPE_CHECKING:
    from collections.abc import Callable

#: How often the loop looks for a stop, its deadline and a script's receipt.
CHECK_INTERVAL_S = 0.05
#: How long to wait for the bytes a start's receipt counts, which are at most still crossing the
#: exec, before the service gets the stream. Time spent consuming them does not count.
SCRIPT_OUTPUT_WAIT_S = 1.0
#: How long the rest of a killed phase's stream may take to reach its end.
REST_OUTPUT_S = 5.0


#: What the Docker CLI writes when an exec fails, rather than the script in it. It shares the
#: script's stderr.
_EXEC_FAILURES = (
    "Error response from daemon: ",
    "OCI runtime exec failed: ",
    "Cannot connect to the Docker daemon",
    "error during connect: ",
)


@dataclass(frozen=True)
class SetupResult:
    """What the retained-container setup phase did."""

    ran: bool
    exit_code: int = 0
    detail: str = ""
    timed_out: bool = False
    #: The masked end of what an environment script wrote, once its own receipt said that it
    #: failed or its time ran out. None when only its exec failed: what Docker or the helper
    #: said of that is in ``detail`` and names the host's own parts.
    script_output: str | None = None

    def quotes_docker(self) -> bool:
        """Whether a failed script's ``detail`` ends with Docker's own words.

        Docker writes them last; earlier in the output they are the script's own.
        """
        last = self.detail.rstrip().rpartition("\n")[2]
        return self.exit_code != 0 and any(said in last for said in _EXEC_FAILURES)


def _spawn(
    backend: Any, script: str, workdir: str, env: dict[str, str], phase: str | None
) -> tuple[Any, bool]:
    """Start ``script``, an environment phase as its own identity; say which it is."""
    if phase and hasattr(backend, "spawn_environment_script"):
        return backend.spawn_environment_script(phase=phase, script=script, env=env), True
    spec = SandboxSpec(argv=["/bin/sh", "-c", script], workdir=workdir, env=env)
    return backend.spawn(spec), False


def _drain_service(output: OutputPump[bytes]) -> None:
    """Keep a started service's pipe flowing, discarding what it writes."""
    try:
        while True:
            try:
                chunk = output.get(timeout=1)
            except queue.Empty:
                continue
            if chunk is None:
                break
    finally:
        output.close()


class _Output:
    """One script's output: counted as read, then decoded, masked, kept and reported.

    What the decoder and the redactor hold back is shown only once the stream has ended: on
    its own, a held-back start of a secret would be unmasked.
    """

    def __init__(
        self,
        pump: OutputPump[bytes],
        redactor: SecretRedactor,
        tail: TextTail,
        on_output: Callable[[str], None] | None,
    ) -> None:
        self.pump = pump
        self.redactor = redactor
        self.tail = tail
        self.on_output = on_output
        self.decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self.read = 0
        self.ended = False
        self.finished = False
        self.handed_over = False
        self.reaped = False

    def get(self, timeout: float) -> bytes | None:
        """Take the next raw chunk, or None once the stream has ended."""
        data = self.pump.get(timeout=timeout)
        if data is None:
            self.ended = True
        return data

    def consume(self, data: bytes) -> None:
        """Count, decode, mask, keep and report one piece of raw output."""
        self.read += len(data)
        self.show(self.redactor.feed(self.decoder.decode(data)))

    def finish(self) -> None:
        """Show what the decoder and the redactor held back, if the stream has ended."""
        if self.ended and not self.finished:
            self.finished = True
            self.show(self.redactor.feed(self.decoder.decode(b"", final=True), final=True))

    def show(self, safe: str) -> None:
        """Keep and report text that is already masked."""
        self.tail.append(safe)
        if self.on_output and safe:
            self.on_output(safe)

    def read_rest(self, deadline: float) -> None:
        """Consume what a reaped phase's stream still holds, to its end or the deadline."""
        waited = 0.0
        while waited < REST_OUTPUT_S and (left := deadline - time.monotonic()) > 0:
            asked = time.monotonic()
            try:
                data = self.get(timeout=min(left, REST_OUTPUT_S - waited))
            except queue.Empty:
                return
            waited += time.monotonic() - asked
            if data is None:
                return
            self.consume(data)

    def read_to(self, count: int, stopped: Callable[[], bool], deadline: float) -> None:
        """Consume the stream up to its ``count``-th byte, or until its wait, deadline or stop."""
        waited = 0.0
        while self.read < count and not self.ended:
            if waited >= SCRIPT_OUTPUT_WAIT_S or stopped() or time.monotonic() >= deadline:
                return
            asked = time.monotonic()
            try:
                data = self.get(timeout=CHECK_INTERVAL_S)
            except queue.Empty:
                data = b""
            waited += time.monotonic() - asked
            if data:
                # What follows the count, in this chunk and after it, is the service's.
                self.consume(data[: count - self.read])

    def hand_over(self) -> None:
        """Give the stream to a started service, whose output is drained, not kept."""
        threading.Thread(
            target=_drain_service, args=(self.pump,), daemon=True, name="environment-service-output"
        ).start()
        # Only once something drains it: a service nothing reads is stopped.
        self.handed_over = True

    def abandon(self, process: Any) -> None:
        """Stop a script that nothing holds to its limit or a stop any more."""
        if not (self.reaped or self.handed_over or self.ended):
            self.pump.close(drain=True)
            process.abandon()


def _hand_over(
    process: Any,
    output: _Output,
    *,
    code: int,
    start: bool,
    stopped: Callable[[], bool],
    deadline: float,
) -> None:
    """Split a finished environment script's output from what follows it.

    Any phase but a successful start is reaped at once. A started service keeps the stream once
    the host has read the bytes the receipt counts.
    """
    if code != 0 or not start:
        process.kill()
        output.reaped = True
        output.read_rest(deadline)
        return
    count = getattr(process, "script_bytes", None)
    try:
        if count is not None:
            output.read_to(count, stopped, deadline)
    finally:
        if not output.ended:
            output.hand_over()


def run_setup(
    *,
    script: str,
    workdir: str,
    backend: Any,
    timeout_s: float = 900.0,
    stop: Callable[[], bool] | None = None,
    env: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
    on_output: Callable[[str], None] | None = None,
    cancel: threading.Event | None = None,
    cleanup_background: bool = False,
    phase: str | None = None,
) -> SetupResult:
    """Run one bounded setup command in the retained container.

    ``stop`` is polled while the script runs; it or ``cancel`` kills the script, which reads as
    stopped rather than as out of time.
    """
    if not script.strip():
        return SetupResult(ran=False)

    process, environment = _spawn(backend, script, workdir, env or {}, phase)
    deadline = time.monotonic() + timeout_s
    tail = TextTail()
    redactor = SecretRedactor(secrets or {})
    pump = pump_process(process, process.byte_chunks(), name="retained-setup-output")
    output = _Output(pump, redactor, tail, on_output)

    def stopped() -> bool:
        return (cancel is not None and cancel.is_set()) or (stop is not None and stop())

    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                output.pump.close(drain=True)
                process.kill()
                process.wait()
                return SetupResult(
                    ran=True,
                    exit_code=124,
                    detail=f"setup exceeded {timeout_s:.0f}s",
                    timed_out=True,
                    script_output=tail.text() if environment else None,
                )
            if stopped():
                output.pump.close(drain=True)
                process.kill()
                process.wait()
                return SetupResult(ran=True, exit_code=130, detail="setup was stopped")
            if environment and (code := process.poll()) is not None:
                _hand_over(
                    process,
                    output,
                    code=code,
                    start=phase == "start",
                    stopped=stopped,
                    deadline=deadline,
                )
                break
            try:
                chunk = output.get(timeout=min(CHECK_INTERVAL_S, remaining))
            except queue.Empty:
                continue
            if chunk is None:
                break
            output.consume(chunk)
    except BaseException:
        output.abandon(process)
        raise
    finally:
        if not output.handed_over:
            output.pump.close()

    output.finish()
    exit_code = process.wait()
    # A successful start's services keep running; a plain setup's leftovers go only when asked.
    reap = (phase != "start" or exit_code != 0) if environment else cleanup_background
    if reap and not output.reaped:
        process.kill()
    reported = environment and getattr(process, "script_bytes", None) is not None
    script_output = tail.text() if reported and exit_code != 0 else None
    output.show(redactor.text(process.stderr_text()))
    if exit_code != 0:
        return SetupResult(
            ran=True,
            exit_code=exit_code,
            detail=tail.text()[-500:],
            script_output=script_output,
        )
    return SetupResult(ran=True, detail="setup completed")
