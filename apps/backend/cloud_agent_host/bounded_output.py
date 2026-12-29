"""Byte-bounded pipe reads and command captures, and cancellable producer backpressure."""

from __future__ import annotations

import array
import codecs
import fcntl
import os
import queue
import select
import selectors
import subprocess
import termios
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Generic, TypeVar

from cloud_agent_host.driver_errors import DriverError
from cloud_agent_host.shortened_record import ShortenedRecord
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.log_context import LogIds, bind

if TYPE_CHECKING:
    from collections.abc import Callable, Container, Iterator, Mapping, Sequence
    from typing import IO

    from cloud_agent_host.container.sandbox import SandboxProcess

OUTPUT_CHUNK_BYTES = 64 * 1024
MAX_PROTOCOL_LINE_BYTES = 8 * 1024 * 1024
#: The most that is read of a line past that limit to keep a part of it.
MAX_SHORTENED_LINE_BYTES = 256 * 1024 * 1024
STDERR_TAIL_BYTES = 256 * 1024
OUTPUT_QUEUE_ITEMS = 4
OVERFLOW_TAIL_BYTES = 4096
#: The most of a CLI's output one accumulator keeps in memory: far past any honest answer.
MAX_HELD_OUTPUT_BYTES = 32 * 1024 * 1024
#: What keeping one more text costs besides its bytes, so countless empty ones count too.
_HELD_ENTRY_BYTES = 64
#: No larger than one atomic pipe write, so a write the selector allowed never blocks.
_INPUT_PIECE_BYTES = select.PIPE_BUF
#: How much of the start of a line past the limit tells what it is.
_LINE_START_CHARS = 256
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


class _StandIn:
    """A line past the limit, whose own text is read and not kept."""

    def __init__(self, line: str | ShortenedRecord, read: list[str]) -> None:
        self._line = line
        self._bytes = 0
        for piece in read:
            self.feed(piece)

    def feed(self, piece: str) -> None:
        if not isinstance(self._line, ShortenedRecord):
            return
        self._bytes += _utf8_bytes(piece)
        if self._bytes > MAX_SHORTENED_LINE_BYTES:
            raise SandboxError("sandbox output record exceeds the byte limit")
        self._line.feed(piece)

    def line(self) -> str:
        line = self._line
        return (line.finish() if isinstance(line, ShortenedRecord) else line) + "\n"


def protocol_lines(
    chunks: Iterator[str],
    *,
    max_bytes: int = MAX_PROTOCOL_LINE_BYTES,
    shorten: Callable[[str], str | ShortenedRecord | None] | None = None,
) -> Iterator[str]:
    """Preserve line framing while refusing an oversized native CLI record.

    ``shorten`` is given the start of such a record. It returns the line that stands in for
    it, a :class:`ShortenedRecord` to read the whole of it, or ``None`` to refuse it. One read
    whole is refused past :data:`MAX_SHORTENED_LINE_BYTES`.
    """
    pending: list[str] = []
    pending_bytes = 0
    stand_in: _StandIn | None = None
    for chunk in chunks:
        # NDJSON is LF-framed; Unicode line separators, VT and FF can occur in JSON strings.
        pieces = chunk.split("\n")
        for index, piece in enumerate(pieces):
            terminated = index < len(pieces) - 1
            if terminated:
                piece += "\n"
            if stand_in is not None:
                stand_in.feed(piece)
                if terminated:
                    yield stand_in.line()
                    stand_in = None
                continue
            if not piece:
                continue
            pending_bytes += len(piece.encode("utf-8"))
            if pending_bytes > max_bytes:
                start = "".join([*pending[:_LINE_START_CHARS], piece])[:_LINE_START_CHARS]
                shortened = None if shorten is None else shorten(start)
                if shortened is None:
                    raise SandboxError("sandbox output record exceeds the byte limit")
                stand_in = _StandIn(shortened, [*pending, piece])
                pending = []
                pending_bytes = 0
                if terminated:
                    yield stand_in.line()
                    stand_in = None
                continue
            pending.append(piece)
            if terminated:
                line = "".join(pending)
                yield line[:-2] + "\n" if line.endswith("\r\n") else line
                pending = []
                pending_bytes = 0
    if pending:
        yield "".join(pending)


def utf8_tail(text: str, limit: int = STDERR_TAIL_BYTES) -> str:
    """The longest end of ``text`` that fits in ``limit`` UTF-8 bytes, cut between characters."""
    if limit <= 0:
        return ""
    if len(text) * 4 <= limit:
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


def _utf8_bytes(text: str) -> int:
    return len(text) if text.isascii() else len(text.encode("utf-8", "replace"))


class HeldOutput:
    """Counts the output one accumulator keeps of a CLI, and refuses more than the limit.

    The sandbox chooses how much a CLI prints. Passing the limit fails the session.
    """

    def __init__(self, what: str) -> None:
        """``what`` names the output in the error its owner reads."""
        self._what = what
        self._bytes = 0

    def hold(self, text: str) -> None:
        """Count one more kept text."""
        self._add(_utf8_bytes(text) + _HELD_ENTRY_BYTES)

    def hold_new(self, text: str, kept: Container[str]) -> None:
        """Count ``text``, which is about to join ``kept``, unless it is there already."""
        if text not in kept:
            self.hold(text)

    def release(self, text: str) -> None:
        """Stop counting a text :meth:`hold` counted."""
        self._bytes -= _utf8_bytes(text) + _HELD_ENTRY_BYTES

    def change(self, *, added: str, dropped: str = "") -> None:
        """Count a change to the texts already kept."""
        self._add(_utf8_bytes(added) - _utf8_bytes(dropped))

    def clear(self) -> None:
        """Nothing is kept any more."""
        self._bytes = 0

    def _add(self, size: int) -> None:
        self._bytes += size
        if self._bytes > MAX_HELD_OUTPUT_BYTES:
            limit = MAX_HELD_OUTPUT_BYTES // (1024 * 1024)
            raise DriverError(f"the agent's {self._what} passed the {limit} MiB limit")


class OutputLimitExceeded(SandboxError):
    """A captured command wrote more to one stream than its caller holds, and was stopped.

    The message quotes the end of stderr only: stdout may carry a workspace file's content.
    """

    def __init__(self, stream: str, limit: int, tail: bytes) -> None:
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
        """Hold ``data``, or raise past the limit; ``False`` at the end of the stream."""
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
        # The command stopped reading; what it did not take is dropped.
        written = len(pending)
    return pending[written:]


def _read_until_closed(
    process: subprocess.Popen[bytes],
    input_bytes: bytes | memoryview | None,
    streams: tuple[_HeldStream, _HeldStream],
    *,
    keep_input_open: bool,
    deadline: float,
    timeout: float,
) -> None:
    """Send ``input_bytes`` and hold the command's output until both its pipes close."""
    assert process.stdout is not None and process.stderr is not None
    pending = memoryview(input_bytes or b"")
    with selectors.PollSelector() as selector:
        if process.stdin is not None:
            if pending:
                selector.register(process.stdin, selectors.EVENT_WRITE, process.stdin)
            elif not keep_input_open:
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
                    if not keep_input_open:
                        key.data.close()


def capture_bounded(
    argv: Sequence[str],
    *,
    env: Mapping[str, str] | None,
    timeout: float,
    max_stdout_bytes: int,
    max_stderr_bytes: int,
    input: bytes | memoryview | None = None,
    stdin: IO[bytes] | None = None,
    keep_input_open: bool = False,
) -> subprocess.CompletedProcess[bytes]:
    """``subprocess.run(argv, capture_output=True)`` that holds at most a limit of each stream.

    With ``keep_input_open`` the end of ``input`` is not passed on before both outputs have ended,
    so the command has to know its size.

    A stream that passes its limit kills the command and raises :class:`OutputLimitExceeded`.
    Killing a ``docker exec`` client stops the client only; the command it started is left to
    its container's own limits.
    """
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
            _read_until_closed(
                process,
                input,
                streams,
                keep_input_open=keep_input_open,
                deadline=deadline,
                timeout=timeout,
            )
            if process.stdin is not None:
                process.stdin.close()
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


def begins_output(
    process: subprocess.Popen[bytes], tail: bytearray, *, deadline: float, timeout: float
) -> bool:
    """Wait for ``process``'s stdout, which stays unread; whether any came before its end.

    The end of its stderr goes to ``tail`` meanwhile, which :func:`stderr_tails` continues.
    """
    assert process.stdout is not None and process.stderr is not None
    with selectors.PollSelector() as selector:
        selector.register(process.stdout, selectors.EVENT_READ)
        selector.register(process.stderr, selectors.EVENT_READ, tail)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(process.args, timeout)
            for key, _events in selector.select(remaining):
                if key.data is None:
                    waiting = array.array("i", [0])
                    fcntl.ioctl(key.fd, termios.FIONREAD, waiting)
                    return waiting[0] > 0
                if not _take_tail(key.fd, tail):
                    selector.unregister(key.fileobj)


def _take_tail(fd: int, tail: bytearray) -> bool:
    """Read once from ``fd`` onto ``tail``, kept to its limit; ``False`` at the end."""
    data = os.read(fd, OUTPUT_CHUNK_BYTES)
    tail.extend(data)
    del tail[:-OVERFLOW_TAIL_BYTES]
    return bool(data)


def stderr_tails(
    processes: Sequence[subprocess.Popen[bytes]],
    *,
    deadline: float,
    timeout: float,
    first: bytearray | None = None,
) -> list[bytes]:
    """Read each process's stderr until it closes; the last ``OVERFLOW_TAIL_BYTES`` of each.

    All are read side by side: processes that a pipe joins wait for one another. ``first`` is what
    was read of the first one's before.
    """
    tails = [bytearray() for _process in processes]
    if first is not None:
        tails[0] = first
    with selectors.PollSelector() as selector:
        for process, tail in zip(processes, tails, strict=True):
            assert process.stderr is not None
            selector.register(process.stderr, selectors.EVENT_READ, tail)
        while selector.get_map():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired(processes[0].args, timeout)
            for key, _events in selector.select(remaining):
                if not _take_tail(key.fd, key.data):
                    selector.unregister(key.fileobj)
    return [bytes(tail) for tail in tails]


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

    A host that can start no more threads then fails while nothing runs yet. Leaving the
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
    """A bounded producer whose consumer can abandon it without leaking memory.

    Its thread starts without ids. ``log_ids`` are for its lines, for as long as it runs.
    """

    def __init__(self, values: Iterator[_T], *, name: str, log_ids: LogIds | None = None) -> None:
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

        def run() -> None:
            with bind(**(log_ids or {})):
                pump()

        self.thread = threading.Thread(target=run, daemon=True, name=name)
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


def pump_process(
    process: SandboxProcess, values: Iterator[_T], *, name: str, log_ids: LogIds | None = None
) -> OutputPump[_T]:
    """Read ``process`` through an :class:`OutputPump`, stopping it if none can start."""
    try:
        return OutputPump(values, name=name, log_ids=log_ids)
    except BaseException:
        process.abandon()
        raise
