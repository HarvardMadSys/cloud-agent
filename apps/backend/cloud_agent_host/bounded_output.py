"""Byte-bounded pipe reads and command captures, and cancellable producer backpressure."""

from __future__ import annotations

import codecs
import os
import queue
import select
import selectors
import subprocess
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Generic, TypeVar

from cloud_agent_shared.errors import SandboxError

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence
    from typing import IO

    from cloud_agent_host.container.sandbox import SandboxProcess

OUTPUT_CHUNK_BYTES = 64 * 1024
MAX_PROTOCOL_LINE_BYTES = 8 * 1024 * 1024
STDERR_TAIL_BYTES = 256 * 1024
OUTPUT_QUEUE_ITEMS = 4
#: What :class:`OutputLimitExceeded` keeps of the stream that passed its limit.
OVERFLOW_TAIL_BYTES = 4096
#: Input goes to a captured command in pieces no larger than one atomic pipe
#: write, as ``subprocess`` sends it, so a write the selector allowed never
#: blocks the read of the command's output.
_INPUT_PIECE_BYTES = select.PIPE_BUF
_T = TypeVar("_T")


def byte_chunks(pipe: IO[str]) -> Iterator[bytes]:
    """Read a pipe in bounded chunks of the bytes it carries, before any decoding."""
    while data := os.read(pipe.fileno(), OUTPUT_CHUNK_BYTES):
        yield data


def text_chunks(pipe: IO[str]) -> Iterator[str]:
    """Read pipes without readline's unlimited accumulation before a newline."""
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    for data in byte_chunks(pipe):
        chunk = decoder.decode(data)
        if chunk:
            yield chunk
    if final := decoder.decode(b"", final=True):
        yield final


def protocol_lines(
    chunks: Iterator[str], *, max_bytes: int = MAX_PROTOCOL_LINE_BYTES
) -> Iterator[str]:
    """Preserve line framing while refusing an oversized native CLI record."""
    pending: list[str] = []
    pending_bytes = 0
    for chunk in chunks:
        # NDJSON is LF-framed. Unicode line separators, VT, and FF can occur
        # inside JSON strings and must never become extra protocol records.
        pieces = chunk.split("\n")
        for index, piece in enumerate(pieces):
            terminated = index < len(pieces) - 1
            if terminated:
                piece += "\n"
            if not piece:
                continue
            pending_bytes += len(piece.encode("utf-8"))
            if pending_bytes > max_bytes:
                raise SandboxError("sandbox output record exceeds the byte limit")
            pending.append(piece)
            if terminated:
                line = "".join(pending)
                yield line[:-2] + "\n" if line.endswith("\r\n") else line
                pending = []
                pending_bytes = 0
    if pending:
        yield "".join(pending)


def utf8_tail(text: str, limit: int = STDERR_TAIL_BYTES) -> str:
    """The longest end of ``text`` that fits in ``limit`` UTF-8 bytes, as :class:`TextTail` counts.

    Text that fits is returned as it is. A longer one is cut between two
    characters, never through one. A ``limit`` of zero or less keeps nothing,
    as ``TextTail(limit=0)`` keeps nothing.

    A lone surrogate counts as one byte, the ``?`` that :class:`TextTail`
    encodes it as. It is kept as is when the text fits, and when the last
    ``limit`` characters do; only an end cut from the encoded bytes holds that
    ``?`` in its place. A turn frame's JSON carries a surrogate as an escape,
    which the runner reads back, so the runner's :class:`TextTail` is what
    turns it into ``?``. Raw lines hold none anyway: :func:`text_chunks`
    decodes with ``replace``.
    """
    if limit <= 0:
        # Slicing from ``-0`` below would keep the whole text.
        return ""
    if len(text) * 4 <= limit:
        # No character takes more than four bytes.
        return text
    # Every character takes at least one byte, so no more than ``limit`` fit.
    end = text[-limit:]
    encoded = end.encode("utf-8", "replace")
    if len(encoded) <= limit:
        return end
    return encoded[-limit:].decode("utf-8", "ignore")


class TextTail:
    """Keep at most a fixed number of encoded diagnostic bytes."""

    def __init__(self, limit: int = STDERR_TAIL_BYTES) -> None:
        self.limit = limit
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._lock = threading.Lock()

    def append(self, text: str) -> None:
        """Append diagnostic text while trimming older bytes."""
        if not text:
            return
        chunk = text.encode("utf-8", "replace")[-self.limit :]
        with self._lock:
            self._chunks.append(chunk)
            self._size += len(chunk)
            while self._size > self.limit:
                first = self._chunks.popleft()
                excess = self._size - self.limit
                if len(first) > excess:
                    self._chunks.appendleft(first[excess:])
                    self._size = self.limit
                else:
                    self._size -= len(first)

    def text(self) -> str:
        """Return the retained diagnostic tail."""
        with self._lock:
            return b"".join(self._chunks).decode("utf-8", "replace")


class OutputLimitExceeded(SandboxError):
    """A captured command wrote more to one stream than its caller holds, and was stopped.

    ``tail`` keeps the stream's last :data:`OVERFLOW_TAIL_BYTES` for
    diagnostics; it is never parsed. The message quotes the end of a stderr
    tail only: stdout carries what the command read, a workspace file's
    content for one, and an error's message travels further than its caller.
    """

    def __init__(self, stream: str, limit: int, tail: bytes) -> None:
        self.stream = stream
        self.limit = limit
        self.tail = tail
        message = f"command wrote more than {limit} bytes to {stream} and was stopped"
        if stream == "stderr":
            message += ": " + tail[-300:].decode("utf-8", "replace")
        super().__init__(message)


class _HeldStream:
    """One output pipe's bytes, held up to a limit."""

    def __init__(self, name: str, limit: int) -> None:
        self.name = name
        self.limit = limit
        self.held = bytearray()

    def take(self, data: bytes) -> bool:
        """Hold ``data``; ``False`` at the end of the stream.

        Raises :class:`OutputLimitExceeded` instead once the stream passes its
        limit, keeping only its last :data:`OVERFLOW_TAIL_BYTES`.
        """
        if not data:
            return False
        if len(self.held) + len(data) > self.limit:
            tail = (bytes(self.held[-OVERFLOW_TAIL_BYTES:]) + data)[-OVERFLOW_TAIL_BYTES:]
            raise OutputLimitExceeded(self.name, self.limit, tail)
        self.held += data
        return True


def _send_piece(pending: memoryview, fd: int) -> memoryview:
    """What is left of a command's input once its next piece is written to ``fd``."""
    try:
        written = os.write(fd, pending[:_INPUT_PIECE_BYTES])
    except BrokenPipeError:
        # The command stopped reading. What it did not take is dropped, as
        # ``subprocess.run`` drops it; its exit status says how it ended.
        written = len(pending)
    return pending[written:]


def _read_until_closed(
    process: subprocess.Popen[bytes],
    input_bytes: bytes | None,
    streams: tuple[_HeldStream, _HeldStream],
    *,
    deadline: float,
    timeout: float,
) -> None:
    """Send ``input_bytes`` and hold the command's output until both its pipes close."""
    assert process.stdout is not None and process.stderr is not None
    pending = memoryview(input_bytes or b"")
    with selectors.PollSelector() as selector:
        if process.stdin is not None:
            if pending:
                # The key's data is the pipe itself: closing it ends the input.
                selector.register(process.stdin, selectors.EVENT_WRITE, process.stdin)
            else:
                process.stdin.close()
        selector.register(process.stdout, selectors.EVENT_READ, streams[0])
        selector.register(process.stderr, selectors.EVENT_READ, streams[1])
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, timeout)
            for key, _events in selector.select(remaining):
                if isinstance(key.data, _HeldStream):
                    if not key.data.take(os.read(key.fd, OUTPUT_CHUNK_BYTES)):
                        selector.unregister(key.fileobj)
                    continue
                pending = _send_piece(pending, key.fd)
                if not pending:
                    selector.unregister(key.fileobj)
                    key.data.close()


def capture_bounded(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None,
    timeout: float,
    max_stdout_bytes: int,
    max_stderr_bytes: int,
    input: bytes | None = None,
    stdin: IO[bytes] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    """``subprocess.run(argv, capture_output=True)`` that holds at most a limit of each stream.

    A stream that passes its limit stops the command at once: it is killed
    and reaped, and :class:`OutputLimitExceeded` keeps that stream's last
    :data:`OVERFLOW_TAIL_BYTES` to explain the stop. A command still running
    at ``timeout`` is killed and reaped and :class:`subprocess.TimeoutExpired`
    is raised, as ``subprocess.run`` raises it.

    ``input`` is written to the command's stdin while its output is read, as
    ``subprocess.run`` writes it; a ``stdin`` file is handed to the command
    instead. With neither, the command inherits this process's stdin, as it
    does under ``subprocess.run``.

    Killing a ``docker exec`` client stops the client only, as a timeout
    always has: the command it started is left to its container, whose own
    limits bound it. Nothing it writes after the stop reaches this process.
    """
    if input is not None and stdin is not None:
        raise ValueError("stdin and input arguments may not both be used")
    deadline = time.monotonic() + timeout
    streams = (_HeldStream("stdout", max_stdout_bytes), _HeldStream("stderr", max_stderr_bytes))
    with subprocess.Popen(
        list(argv),
        env=env,
        stdin=subprocess.PIPE if input is not None else stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            _read_until_closed(process, input, streams, deadline=deadline, timeout=timeout)
            try:
                returncode = process.wait(timeout=max(0.0, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                raise subprocess.TimeoutExpired(process.args, timeout) from None
        except BaseException:
            process.kill()
            process.wait()
            raise
    return subprocess.CompletedProcess(
        process.args, returncode, bytes(streams[0].held), bytes(streams[1].held)
    )


def put_until_stopped(into: queue.Queue[_T], value: _T, stop: threading.Event) -> bool:
    """Bound queues without leaving abandoned producer threads blocked on put."""
    while not stop.is_set():
        try:
            into.put(value, timeout=0.1)
            return True
        except queue.Full:
            continue
    return False


class ReadyThread:
    """A daemon thread started before the process it will serve.

    A host that can start no more threads then fails while nothing runs yet,
    instead of leaving a process that no caller has a handle for. Leaving the
    ``with`` block ends the thread, unless :meth:`give` handed it its work.
    """

    def __init__(self, name: str) -> None:
        self._work: queue.SimpleQueue[Callable[[], None] | None] = queue.SimpleQueue()
        self.thread = threading.Thread(target=self._run, daemon=True, name=name)
        self.thread.start()

    def _run(self) -> None:
        work = self._work.get()
        if work is not None:
            work()

    def give(self, work: Callable[[], None]) -> threading.Thread:
        """Run ``work`` on the waiting thread, and return the thread."""
        self._work.put(work)
        return self.thread

    def __enter__(self) -> ReadyThread:
        return self

    def __exit__(self, *_exc: object) -> None:
        self._work.put(None)


class OutputPump(Generic[_T]):
    """A bounded producer whose consumer can abandon it without leaking memory."""

    def __init__(self, values: Iterator[_T], *, name: str) -> None:
        self.queue: queue.Queue[_T | Exception | None] = queue.Queue(OUTPUT_QUEUE_ITEMS)
        self.stop = threading.Event()
        self.drain = threading.Event()

        def pump() -> None:
            try:
                for value in values:
                    if (
                        not put_until_stopped(self.queue, value, self.stop)
                        and not self.drain.is_set()
                    ):
                        break
            except Exception as exc:
                put_until_stopped(self.queue, exc, self.stop)
            finally:
                put_until_stopped(self.queue, None, self.stop)

        self.thread = threading.Thread(target=pump, daemon=True, name=name)
        self.thread.start()

    def get(self, timeout: float | None) -> _T | None:
        """Read the next item, propagating a producer failure to its consumer."""
        value = self.queue.get(timeout=timeout)
        if isinstance(value, Exception):
            raise value
        return value

    def close(self, *, drain: bool = False) -> None:
        """Stop queueing; optionally discard output through a graceful EOF flush."""
        if drain:
            self.drain.set()
        self.stop.set()


def pump_process(process: SandboxProcess, values: Iterator[_T], *, name: str) -> OutputPump[_T]:
    """Read ``process`` through an :class:`OutputPump`, stopping it if none can start."""
    try:
        return OutputPump(values, name=name)
    except BaseException:
        process.abandon()
        raise
