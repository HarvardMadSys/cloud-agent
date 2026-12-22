"""The long-lived host-rule helper: one ``docker run`` that takes a guard's steps in turn.

Starting a container costs about 264 ms on runc, against milliseconds for the ``nft`` calls a step
makes. So a guard process that outlives its steps keeps one helper running and hands it one step at
a time on its standard input. A turn's own process does not: the runner's first process, which would
inherit the helper's client, reaps nothing.

The helper is a per-run helper, flag for flag (``HostNetworkGuard._command``), but for ``--name``
and its program (:func:`serve_program`), which runs the per-run helper's own program afresh for each
request line. A step that finds the helper busy runs on a per-run helper instead of waiting.

**Security.** The helper's stdin is a close-on-exec pipe from the guard's process and it listens on
no socket. Whoever else could write to it (root in the guard's container or on the host, or a holder
of the Docker socket) could start a privileged container outright; a sandbox member can do neither.
So requests carry no secret, only a random id that the answer must echo: the guard never takes an
answer for another request's. Rules are decided by the guard's requests alone. Each request runs
with fresh globals and streams, every listing comes from an ``nft`` call made for that request, and
those calls have ``/dev/null`` as stdin, so nothing a step starts can read the next step's request.

**Lifetime.** The helper exits after :data:`SERVE_IDLE_S` without a request, or once a request runs
past :data:`SERVE_REQUEST_S`. If the guard's process dies, even by SIGKILL, the client's pipe
closes; the daemon then closes the container's stdin (``StdinOnce``), the helper reads EOF, and
``--rm`` removes the container.

**Failure, and no late write.** A step that the helper does not finish with an accepted answer runs
again on a per-run helper, whose answer is final. Before that the guard kills and reaps the helper's
client, and only then removes the container by name and confirms that it is gone. The client goes
first because ``docker rm -f`` succeeds for a name that no container has yet too: a client still
creating its container would start it after the removal, and its request would run after all. A
create the daemon had under way can leave a container that never starts; later steps remove its name
again for :data:`LEFTOVER_S`. If the client is not reaped or the removal not confirmed in time, the
step fails and nothing runs it again, since what that helper held may still land. After a failure
every step runs on per-run helpers for :data:`COOLDOWN_S`.

**One minute for a step.** The limits below add up to less than the step's minute, take-down
included, and the per-run helper that runs the step again gets what is left.

**A step applied in part** is safe to run again: each ``nft -f`` transaction is atomic, the install
is idempotent (:func:`cloud_agent_shared.egress.render_ruleset`), and an update applies only what
differs from what it wants.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
import selectors
import subprocess
import tempfile
import threading
import time
import weakref
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import IO, Protocol, TypeVar

from cloud_agent_host.logging_utils import get_logger

logger = get_logger(__name__)

#: How long the helper waits for a request before it exits by itself. The sweep reads the tables
#: every five seconds while groups run.
SERVE_IDLE_S = 15
#: How long the helper gives one request before it exits.
SERVE_REQUEST_S = 10
#: How long the guard keeps using an idle helper: well inside :data:`SERVE_IDLE_S`, so a request
#: does not meet a helper on its way out.
RETIRE_IDLE_S = 10.0
#: How long the guard keeps using one helper: the daemon logs a container's output until it is
#: removed, and this bounds that log.
RETIRE_AGE_S = 300.0
#: How long the guard waits for an answer beyond :data:`SERVE_REQUEST_S`.
ANSWER_MARGIN_S = 2.0
#: How much longer a step may take on a helper that has not answered yet, whose container may still
#: be starting.
START_ALLOWANCE_S = 15.0
#: How long the guard waits for a failed helper's client to exit once killed.
KILL_REAP_S = 2.0
#: How long removing a failed helper, and confirming it is gone, may take before the step fails.
REMOVE_TIMEOUT_S = 10.0
#: How long to wait before trying an unconfirmed removal again: another, such as the daemon's own
#: for ``--rm``, may be under way.
RETRY_S = 0.2
#: How long later steps remove a failed helper's name again: a create the daemon still had under way
#: has settled by then.
LEFTOVER_S = 30.0
#: How much of a step removing those names again may take.
SWEEP_S = 2.0
#: How long later steps put off a removal that was not confirmed; doubles each time, up to
#: :data:`COOLDOWN_S`.
BACKOFF_S = 30.0
#: How long the guard waits for a helper to end on its own when it closes.
CLOSE_GRACE_S = 2.0
#: How long stopping the helper at interpreter exit waits for a step under way.
SHUTDOWN_WAIT_S = 5.0
#: How long every step runs on per-run helpers after the long-lived one failed.
COOLDOWN_S = 300.0
#: The most an answer may hold, far above any listing of this deployment's tables.
ANSWER_MAX = 16 << 20
#: The helper's exit statuses: idle past :data:`SERVE_IDLE_S`, and a request past
#: :data:`SERVE_REQUEST_S`.
IDLE_EXIT = 4
OVERDUE_EXIT = 3
#: How much of a failed helper's client's stderr a warning repeats.
_STDERR_TAIL = 600

_Accepted = TypeVar("_Accepted")

# ``PROGRAM`` is the per-run helper's own. Requests come on a descriptor of their own, and fd 0
# becomes /dev/null, which the nft calls inherit. Each alarm is set before its handler, so an idle
# alarm that fires while a request is being read ends the helper with IDLE_EXIT and the request
# unrun.
_SERVE = """
import io
import json
import os
import signal
import sys

PROGRAM = {program}
requests, answers = os.fdopen(os.dup(0), "rb"), sys.stdout.buffer
null = os.open(os.devnull, os.O_RDONLY)
os.dup2(null, 0)
os.close(null)


def idle(signum, frame):
    os._exit({idle_exit})


def overdue(signum, frame):
    os._exit({overdue_exit})


while True:
    signal.alarm({idle_s})
    signal.signal(signal.SIGALRM, idle)
    line = requests.readline()
    signal.alarm({request_s})
    signal.signal(signal.SIGALRM, overdue)
    if not line:
        break
    frame = json.loads(line)
    sys.stdin, sys.stdout, sys.stderr = io.StringIO(frame["stdin"]), io.StringIO(), io.StringIO()
    try:
        exec(PROGRAM, dict(__name__="__main__"))
        code = 0
    except SystemExit as exit_:
        code = exit_.code if isinstance(exit_.code, int) else int(exit_.code is not None)
    finally:
        output, errors = sys.stdout.getvalue(), sys.stderr.getvalue()
        sys.stdin, sys.stdout, sys.stderr = sys.__stdin__, sys.__stdout__, sys.__stderr__
    answer = dict(id=frame["id"], returncode=code, stdout=output, stderr=errors)
    answers.write(json.dumps(answer).encode() + b"\\n")
    answers.flush()
"""


def serve_program(
    program: str, *, idle_s: int = SERVE_IDLE_S, request_s: int = SERVE_REQUEST_S
) -> str:
    """The long-lived helper's program: ``program`` run afresh for each request on its stdin."""
    # alarm(0) would cancel a deadline rather than set one.
    return _SERVE.format(
        program=repr(program),
        idle_s=max(1, int(idle_s)),
        request_s=max(1, int(request_s)),
        idle_exit=IDLE_EXIT,
        overdue_exit=OVERDUE_EXIT,
    )


class HelperProcess(Protocol):
    """The helper's ``docker run`` client, as :class:`subprocess.Popen` presents it."""

    stdin: IO[bytes] | None
    stdout: IO[bytes] | None

    def poll(self) -> int | None:
        """Its exit status, or ``None`` while it runs."""
        ...

    def wait(self, timeout: float | None = None) -> int:
        """Wait for it to exit."""
        ...

    def kill(self) -> None:
        """Kill it."""
        ...


#: Starts a helper's client from its command line and the descriptor its stderr goes to.
Spawn = Callable[[list[str], int], HelperProcess]
#: Removes the named helper container within that many seconds; says whether it is gone.
Remove = Callable[[str, float], bool]


def spawn_helper(argv: list[str], errors: int) -> HelperProcess:
    """Start a helper's ``docker run`` client, its stdin and stdout pipes to this process."""
    return subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=errors,
        bufsize=0,
    )


def remove_helper(docker_binary: str, name: str, timeout: float) -> bool:
    """Remove a helper container with one ``docker rm -f``, and say whether it is gone.

    The command succeeds for a name that no container has, too, so it cannot tell a container that
    is gone from one not created yet: the helper's client must be dead first. Another removal under
    way, or a process in uninterruptible sleep, leaves it unconfirmed.
    """
    if timeout <= 0:
        return False
    try:
        removed = subprocess.run(
            [docker_binary, "rm", "-f", name],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return removed.returncode == 0 or "no such container" in removed.stderr.lower()


class HelperStuck(Exception):
    """A helper failed a step and could not be shown removed: nothing may rerun the step."""


class _Failed(Exception):
    """The long-lived helper did not finish a step with one readable answer."""


class _Ended(_Failed):
    """The helper's output ended, or its stdin closed, before it answered."""


class _Retired(Exception):
    """The helper idled out before it read the request, which never ran: no failure."""


@dataclass(eq=False)
class _Helper:
    """One helper container: its ``docker run`` client and its name."""

    process: HelperProcess
    name: str
    argv: list[str]
    #: The unlinked file its client's stderr goes to; ``None`` once closed.
    errors: int | None
    started_at: float
    #: When it last answered, or started.
    used_at: float
    answered: bool = False


@dataclass
class _Leftover:
    """The name of a helper that failed a step, which later steps remove again."""

    #: Once a create still under way has settled: a name shown gone after this is forgotten.
    settled_at: float
    due: float = 0.0
    backoff: float = 0.0


@dataclass
class _Running:
    """The guard's helpers, kept apart from :class:`LongLivedHelper` for its finalizer."""

    #: The helper that takes the next step, if one is running.
    helper: _Helper | None = None
    #: Stopped helpers whose clients are not yet reaped.
    retiring: list[_Helper] = field(default_factory=list)
    leftovers: dict[str, _Leftover] = field(default_factory=dict)


class LongLivedHelper:
    """One guard process's long-lived helper: started when first needed, one step at a time."""

    def __init__(self, spawn: Spawn, remove: Remove, *, name_prefix: str) -> None:
        self._spawn = spawn
        self._remove = remove
        self._name_prefix = name_prefix
        #: Held for one step, and while the helper is started or stopped. No step waits for it.
        self._slot = threading.Lock()
        self._running = _Running()
        #: Until when every step runs on per-run helpers, after a failure.
        self._resume_at = 0.0
        self._closed = False
        # A client left to outlive this process would be inherited by its parent, which in a
        # container may reap nothing.
        self._stop = weakref.finalize(self, _shutdown, self._running, remove, self._slot)

    def run(
        self,
        argv: list[str],
        stdin: str,
        *,
        deadline: float,
        accept: Callable[[subprocess.CompletedProcess[str]], _Accepted],
    ) -> _Accepted | None:
        """Run one step on the helper, or return ``None`` for a per-run helper to run it.

        ``argv`` is the helper's command line without its name, ``stdin`` the step's request, and
        ``deadline`` the monotonic time by which the step must be done, on whichever helper.
        ``accept`` reads a successful answer, raising if it cannot, and its result is returned.
        ``None`` means that the helper was busy, closed or cooling down, or failed the step and was
        removed. Raises :class:`HelperStuck` when a helper that failed the step could not be shown
        removed.
        """
        if not self._slot.acquire(blocking=False):
            return None
        try:
            self._reap()
            if self._closed:
                return None
            # Also while cooling down: the failure that started it is what leaves names.
            _sweep(self._running, self._remove, min(time.monotonic() + SWEEP_S, deadline))
            if time.monotonic() < self._resume_at:
                return None
            return self._serve(argv, stdin, deadline, accept)
        finally:
            self._slot.release()

    def warm(self, argv: list[str]) -> None:
        """Start the helper for ``argv`` now, if none is waiting, for a step that comes soon.

        An activation calls this so that the container starts beside its Docker work, not inside the
        step. Never waits or raises for the helper's sake; one that cannot be started is taken down
        as one that failed a step.
        """
        if not self._slot.acquire(blocking=False):
            return
        try:
            self._reap()
            if self._closed or time.monotonic() < self._resume_at:
                return
            try:
                self._ready(argv)
            except BaseException as exc:
                with contextlib.suppress(HelperStuck):
                    self._abandon(
                        "could not be started ahead of its step: "
                        + (str(exc) or type(exc).__name__),
                        time.monotonic() + KILL_REAP_S + REMOVE_TIMEOUT_S,
                    )
                if not isinstance(exc, Exception):
                    raise
        finally:
            self._slot.release()

    def close(self) -> None:
        """Stop the helper, after any step it is running, and start no other."""
        with self._slot:
            self._closed = True
        self._stop()

    def _serve(
        self,
        argv: list[str],
        stdin: str,
        deadline: float,
        accept: Callable[[subprocess.CompletedProcess[str]], _Accepted],
    ) -> _Accepted | None:
        # Twice only after a helper that idled out before it read the request.
        for _attempt in range(2):
            try:
                helper = self._ready(argv)
                answer_by = time.monotonic() + SERVE_REQUEST_S + ANSWER_MARGIN_S
                answer_by += 0.0 if helper.answered else START_ALLOWANCE_S
                answer = _exchange(helper.process, argv, stdin, min(answer_by, deadline))
                result = accept(answer)
            except _Retired:
                self._retire()
                continue
            except Exception as exc:
                self._abandon(str(exc) or type(exc).__name__, deadline)
                return None
            except BaseException:
                # The helper may still be running the step.
                with contextlib.suppress(HelperStuck):
                    self._abandon("was interrupted", deadline)
                raise
            helper.used_at = time.monotonic()
            helper.answered = True
            return result
        return None

    def _ready(self, argv: list[str]) -> _Helper:
        """A helper waiting for the next step, started now if none is."""
        helper = self._running.helper
        now = time.monotonic()
        if helper is not None and (
            argv != helper.argv
            or now - helper.used_at >= RETIRE_IDLE_S
            or now - helper.started_at >= RETIRE_AGE_S
            # Output it was not asked for, or the end of its output, is never read as an answer.
            or not _waiting(helper.process)
        ):
            self._retire()
            helper = None
        if helper is not None:
            return helper
        return self._start(argv)

    def _start(self, argv: list[str]) -> _Helper:
        errors, path = tempfile.mkstemp(prefix="network-guard-helper-")
        os.unlink(path)
        name = f"{self._name_prefix}-{secrets.token_hex(6)}"
        try:
            process = self._spawn([*argv[:2], "--name", name, *argv[2:]], errors)
        except BaseException:
            _close(errors)
            raise
        now = time.monotonic()
        helper = self._running.helper = _Helper(process, name, list(argv), errors, now, now)
        for stream in (process.stdin, process.stdout):
            if stream is None:
                raise _Failed("started without its pipes")
            os.set_blocking(stream.fileno(), False)
        return helper

    def _retire(self) -> None:
        """Stop a helper with nothing under way: close its pipes, and reap its client later."""
        running = self._running
        if running.helper is not None:
            _close_pipes(running.helper.process)
            running.retiring.append(running.helper)
        running.helper = None

    def _reap(self) -> None:
        """Reap clients that have exited, the running one's included, without waiting for any."""
        running = self._running
        if running.helper is not None and running.helper.process.poll() is not None:
            self._retire()
        still = []
        for helper in running.retiring:
            if helper.process.poll() is None:
                still.append(helper)
            else:
                # A take-down that was interrupted may have left them open.
                _close_pipes(helper.process)
                _close(helper.errors)
        running.retiring[:] = still

    def _abandon(self, failure: str, deadline: float) -> None:
        """Take down a helper that failed a step, and confirm it, before the step runs again."""
        running = self._running
        helper, running.helper = running.helper, None
        self._resume_at = time.monotonic() + COOLDOWN_S
        status: int | None = None
        removed = True
        if helper is not None:
            status, removed = _take_down(running, self._remove, helper, deadline)
        logger.warning(
            "network_guard_helper_discarded",
            extra={
                "event": "network_guard_helper_discarded",
                "detail": failure[:300],
                "helper": helper.name if helper else "",
                "removed": removed,
                "exit_status": status,
                "stderr": _tail(helper.errors) if helper else "",
                "cooldown_s": COOLDOWN_S,
            },
        )
        if helper is None:
            return
        _close(helper.errors)
        helper.errors = None
        if not removed:
            what = "its client did not exit" if status is None else "its removal was not confirmed"
            raise HelperStuck(
                f"the long-lived helper {helper.name} {failure}, and could not be shown removed: "
                + what
            )


def _take_down(
    running: _Running, remove: Remove, helper: _Helper, deadline: float
) -> tuple[int | None, bool]:
    """Kill a helper's client and reap it, then remove its container, both by ``deadline``.

    Returns the client's exit status, if reaped, and whether both are confirmed. The client goes
    first: once dead it creates, attaches and starts nothing more, so a removal that found no
    container stays true. The name and the client are recorded first, so an interruption here leaves
    neither behind.
    """
    running.leftovers[helper.name] = _Leftover(time.monotonic() + LEFTOVER_S)
    running.retiring.append(helper)
    with contextlib.suppress(OSError):
        helper.process.kill()
    status = _reaped(helper.process, _within(KILL_REAP_S, deadline))
    if status is not None:
        running.retiring.remove(helper)
    _close_pipes(helper.process)
    removed = _removed_within(remove, helper.name, _within(REMOVE_TIMEOUT_S, deadline))
    # A create under way when the client died can still leave a container that never starts.
    leftover = running.leftovers[helper.name] = _Leftover(time.monotonic() + LEFTOVER_S)
    if not removed:
        _put_off(leftover)
    return status, removed and status is not None


def _sweep(running: _Running, remove: Remove, until: float) -> None:
    """Remove failed helpers' names that are due again, until ``until``.

    A name is forgotten once it is shown gone and has settled; one that never comes off is put off,
    so it costs the steps in between nothing.
    """
    for name, leftover in list(running.leftovers.items()):
        now = time.monotonic()
        if leftover.due > now:
            continue
        if until <= now:
            return
        # To the back, and kept until shown gone, so an interrupted removal loses no name.
        running.leftovers[name] = running.leftovers.pop(name)
        if not _removed(remove, name, until - now):
            _put_off(leftover)
        elif time.monotonic() >= leftover.settled_at:
            del running.leftovers[name]
        else:
            leftover.due = leftover.backoff = 0.0


def _put_off(leftover: _Leftover) -> None:
    leftover.backoff = min(max(2 * leftover.backoff, BACKOFF_S), COOLDOWN_S)
    leftover.due = time.monotonic() + leftover.backoff


def _removed_within(remove: Remove, name: str, timeout: float) -> bool:
    """Whether ``remove`` shows the container gone within ``timeout``, trying again till then."""
    until = time.monotonic() + timeout
    while not _removed(remove, name, max(0.0, until - time.monotonic())):
        left = until - time.monotonic()
        if left <= 0:
            return False
        time.sleep(min(RETRY_S, left))
    return True


def _removed(remove: Remove, name: str, timeout: float) -> bool:
    """Whether ``remove`` shows the container gone; anything it raises counts as not."""
    try:
        return remove(name, timeout)
    except Exception as exc:
        logger.warning(
            "network_guard_helper_removal_failed",
            extra={
                "event": "network_guard_helper_removal_failed",
                "helper": name,
                "detail": f"{type(exc).__name__}: {exc}"[:300],
            },
        )
        return False


def _shutdown(running: _Running, remove: Remove, slot: threading.Lock) -> None:
    """Stop the helper and reap every client: at close, or when this process exits.

    At interpreter exit the thread of a step that holds ``slot`` may never run again, so the wait is
    bounded, and that step's helper ends once this process's end of its stdin closes.
    """
    if not slot.acquire(timeout=SHUTDOWN_WAIT_S):
        return
    try:
        helper, running.helper = running.helper, None
        if helper is not None:
            _close_pipes(helper.process)
            if _reaped(helper.process, CLOSE_GRACE_S) is None:
                # It did not end at EOF on its stdin.
                until = time.monotonic() + KILL_REAP_S + REMOVE_TIMEOUT_S
                _take_down(running, remove, helper, until)
            _close(helper.errors)
            helper.errors = None
        for retired in running.retiring:
            _ended(retired.process)
            _close(retired.errors)
        running.retiring.clear()
        _sweep(running, remove, time.monotonic() + SWEEP_S)
        running.leftovers.clear()
    finally:
        slot.release()


def _close_pipes(process: HelperProcess) -> None:
    for stream in (process.stdin, process.stdout):
        if stream is not None:
            with contextlib.suppress(OSError):
                stream.close()


def _reaped(process: HelperProcess, timeout: float) -> int | None:
    """A client's exit status, once it exits within ``timeout``; ``None`` if it does not."""
    try:
        return process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return None


def _ended(process: HelperProcess) -> int | None:
    """Reap a client whose container is stopped or gone, killing it if it lingers."""
    try:
        return process.wait(timeout=CLOSE_GRACE_S)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(OSError):
            process.kill()
        with contextlib.suppress(subprocess.TimeoutExpired):
            return process.wait(timeout=CLOSE_GRACE_S)
    return None


def _waiting(process: HelperProcess) -> bool:
    """Whether the helper is alive and has written nothing since its last answer."""
    if process.poll() is not None or process.stdout is None:
        return False
    with selectors.DefaultSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        return not selector.select(0)


def _tail(errors: int | None) -> str:
    """The last of what a failed helper's client wrote to stderr."""
    if errors is None:
        return ""
    with contextlib.suppress(OSError):
        size = os.lseek(errors, 0, os.SEEK_END)
        os.lseek(errors, max(0, size - _STDERR_TAIL), os.SEEK_SET)
        return os.read(errors, _STDERR_TAIL).decode("utf-8", "replace").strip()
    return ""


def _close(fd: int | None) -> None:
    if fd is not None:
        with contextlib.suppress(OSError):
            os.close(fd)


def _exchange(
    process: HelperProcess, argv: list[str], stdin: str, deadline: float
) -> subprocess.CompletedProcess[str]:
    """Send the helper one request and read its one answer, as a per-run helper's result."""
    if process.stdin is None or process.stdout is None:
        raise _Failed("has no pipes")
    request_id = secrets.token_hex(8)
    frame = json.dumps({"id": request_id, "stdin": stdin}).encode() + b"\n"
    try:
        _send(process.stdin, frame, deadline)
        line = _receive(process.stdout, deadline)
    except _Ended as exc:
        # Its exit status says whether it left before reading the request.
        with contextlib.suppress(subprocess.TimeoutExpired):
            if process.wait(timeout=min(CLOSE_GRACE_S, _left(deadline))) == IDLE_EXIT:
                raise _Retired from exc
        raise
    output, errors = _answer(line, request_id)
    return subprocess.CompletedProcess(argv, 0, output, errors)


def _answer(line: bytes, request_id: str) -> tuple[str, str]:
    """A successful step's output and errors from its answer line; raises on anything else."""
    try:
        answer = json.loads(line)
    except ValueError as exc:
        raise _Failed("answered with unreadable JSON") from exc
    if not isinstance(answer, dict) or answer.get("id") != request_id:
        raise _Failed("answered something other than this request")
    code, output, errors = answer.get("returncode"), answer.get("stdout"), answer.get("stderr")
    if type(code) is not int or not isinstance(output, str) or not isinstance(errors, str):
        raise _Failed("answered without a status, output and errors")
    if code:
        raise _Failed(f"failed the step: {errors.strip()[:200]}")
    return output, errors


def _send(stream: IO[bytes], data: bytes, deadline: float) -> None:
    """Write all of ``data`` before ``deadline``, however slowly the client reads it."""
    fd = stream.fileno()
    view = memoryview(data)
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_WRITE)
        while view:
            if not selector.select(_left(deadline)):
                raise _Failed("did not take its request in time")
            try:
                view = view[os.write(fd, view) :]
            except BlockingIOError:
                continue
            except BrokenPipeError as exc:
                raise _Ended("closed its stdin before it took its request") from exc
            except OSError as exc:
                raise _Failed(f"could not take its request: {exc}") from exc


def _receive(stream: IO[bytes], deadline: float) -> bytes:
    """One answer line, read before ``deadline``; raises on an end, a delay or a second line."""
    fd = stream.fileno()
    received = bytearray()
    with selectors.DefaultSelector() as selector:
        selector.register(fd, selectors.EVENT_READ)
        while True:
            if not selector.select(_left(deadline)):
                raise _Failed("did not answer in time")
            try:
                chunk = os.read(fd, 1 << 16)
            except BlockingIOError:
                continue
            if not chunk:
                raise _Ended("exited before it answered")
            received += chunk
            end = chunk.find(b"\n")
            if end != -1:
                if end != len(chunk) - 1:
                    raise _Failed("wrote more than one answer")
                return bytes(received)
            if len(received) > ANSWER_MAX:
                raise _Failed(f"answered more than {ANSWER_MAX} bytes")


def _within(limit: float, deadline: float) -> float:
    """``limit`` seconds, cut short at ``deadline``."""
    return max(0.0, min(limit, deadline - time.monotonic()))


def _left(deadline: float) -> float:
    return max(0.0, deadline - time.monotonic())
