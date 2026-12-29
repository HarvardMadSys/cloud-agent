"""When each loop of this process last succeeded, and what is logged while one fails.

A loop keeps its thread and its schedule, and says where a pass begins and ends::

    with self._loops.run("network_guard") as this_pass:
        if unproven := self.guard_network().unproven:
            this_pass.failed(unproven)

A pass fails when it raises an ``Exception``, which ends there so that the loop goes on, or when its
work says so. Logged are the first failed pass, a failure of another kind, a failure that goes on
every ten minutes, and the first success after it. A record names the types of the errors and the
lines of code they came from. Their messages can quote Docker or an archive provider, so none is
ever logged.
"""

from __future__ import annotations

import math
import threading
import time
import traceback
from collections import defaultdict
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Final, Self

from cloud_agent_host.logging_utils import get_logger
from cloud_agent_shared.host_loops import MAX_LOOP_AGE_S

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable
    from types import TracebackType

    from cloud_agent_shared.host_loops import HostLoop, HostLoopReport

logger = get_logger("cloud_agent_host.loops")

#: How often a failure that goes on is logged again.
REPEAT_S: Final = 600.0
#: How long one record is not repeated for a loop whose passes fail and succeed in turn.
QUIET_S: Final = 60.0
#: The most that one record names: errors of a chain, and lines of code of each, the innermost.
MAX_ERRORS: Final = 8
MAX_LINES: Final = 12

#: What a failed pass is told apart by: the types of its errors, or the reason its work gave.
_Kind = tuple[str, ...]


@dataclass(frozen=True)
class _Failure:
    """What the log says of one failed pass. It holds no error, which would keep its frames."""

    kind: _Kind = ()
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class _Record:
    """What is known of one loop. Every time is on the monotonic clock."""

    #: ``None`` until the first success in this process.
    succeeded_at: float | None = None
    #: Since the last success that was logged.
    failed_passes: int = 0
    last_failure: _Failure = _Failure()
    #: Whether the log last said that the loop fails.
    said_failing: bool = False
    #: When each kind of failure was last logged, and when a recovery was.
    failures_said: dict[_Kind, float] = field(default_factory=dict)
    recovery_said: float = -math.inf


class HostLoops:
    """The loops of one process, by name. Safe to use from several threads."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        #: Never held while a record is logged: a slow log must not hold up :meth:`since_success`.
        self._lock = threading.Lock()
        self._records: defaultdict[HostLoop, _Record] = defaultdict(_Record)
        self._stopping = False

    def run(self, name: HostLoop) -> LoopPass:
        """One pass of the loop, as a context manager around its work."""
        return LoopPass(self, name)

    def since_success(self, name: HostLoop) -> float | None:
        """Seconds since the loop's last success; ``None`` without one in this process."""
        with self._lock:
            if self._stopping:
                return 0.0
            at = self._records[name].succeeded_at
            return None if at is None else self._clock() - at

    def report(self, names: Iterable[HostLoop]) -> HostLoopReport:
        """What the heartbeat says of ``names``: every loop of the process, started or not."""
        ages = {name: self.since_success(name) for name in names}
        return {
            name: None if age is None else min(max(0, int(age)), MAX_LOOP_AGE_S)
            for name, age in ages.items()
        }

    def stopping(self) -> None:
        """From now on every loop counts as passing: the process ends them on purpose.

        It can go on for as long as its last turn, and reports until it is gone.
        """
        with self._lock:
            self._stopping = True

    def _succeeded(self, name: HostLoop) -> None:
        with self._lock:
            record, now = self._records[name], self._clock()
            record.succeeded_at = now
            if not record.said_failing or now - record.recovery_said < QUIET_S:
                return
            record.said_failing, record.recovery_said = False, now
            failed_passes, record.failed_passes = record.failed_passes, 0
        event = "host_loop_recovered"
        logger.info(event, extra={"event": event, "loop": name, "failed_passes": failed_passes})

    def _failed(self, name: HostLoop, failure: _Failure | None) -> None:
        """Count a failed pass; ``None`` for one in which the last failure still stands."""
        with self._lock:
            record, now = self._records[name], self._clock()
            failure = record.last_failure = failure or record.last_failure
            kind = failure.kind
            record.failed_passes += 1
            failed_passes = record.failed_passes
            wait_s = REPEAT_S if record.said_failing else QUIET_S
            if now - record.failures_said.get(kind, -math.inf) < wait_s:
                return
            record.said_failing, record.failures_said[kind] = True, now
        event = "host_loop_failed"
        logger.warning(
            event,
            extra={"event": event, "loop": name, "failed_passes": failed_passes, **failure.fields},
        )


class LoopPass:
    """One pass of a loop: the block of its ``with`` statement."""

    def __init__(self, loops: HostLoops, name: HostLoop) -> None:
        self._loops = loops
        self._name = name
        self._failed = False
        self._failure: _Failure | None = None

    def failed(self, reason: str) -> None:
        """Have the pass count as failed although it raises nothing; ``reason`` is logged."""
        self._failed, self._failure = True, _Failure((reason,), {"reason": reason})

    def still_failed(self) -> None:
        """Have the pass count as failed because what failed last was not tried again yet."""
        self._failed = True

    def succeeded(self) -> None:
        """Count what the pass finished so far as a success, as the rest can take minutes more."""
        self._loops._succeeded(self._name)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        _type: type[BaseException] | None,
        error: BaseException | None,
        _traceback: TracebackType | None,
    ) -> bool:
        if isinstance(error, Exception):
            chain = _chain(error)
            types = tuple(type(link).__name__ for link in chain)
            fields = {"error_type": types[0], "errors": [_where(link) for link in chain]}
            self._loops._failed(self._name, _Failure(types, fields))
            return True
        if error is not None:
            return False
        if self._failed:
            self._loops._failed(self._name, self._failure)
        else:
            self._loops._succeeded(self._name)
        return False


def _chain(error: BaseException) -> list[BaseException]:
    """The error and what it came from, as a traceback would show them."""
    chain: list[BaseException] = []
    current: BaseException | None = error
    while current is not None and len(chain) < MAX_ERRORS:
        if any(current is link for link in chain):
            break
        chain.append(current)
        cause = current.__cause__
        hidden = cause is not None or current.__suppress_context__
        current = cause if hidden else current.__context__
    return chain


def _where(error: BaseException) -> str:
    """The error's type and the lines of code it passed, the one that raised it last."""
    lines = [
        f"{frame.f_globals.get('__name__')}:{line} {frame.f_code.co_name}"
        for frame, line in traceback.walk_tb(error.__traceback__)
    ][-MAX_LINES:]
    name = type(error).__name__
    return f"{name} at {' > '.join(lines)}" if lines else name
