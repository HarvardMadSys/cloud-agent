"""Pull requests GitHub created through the relay, written down for their conversations.

GitHub has created the pull request by the time it is recorded, so a failed write must not reach
the agent, which would create it again. It is written by a task of its own and tried again within
a bound. The write is idempotent, so a try whose outcome is unknown is repeated too. Per process:
one that stops tries each record it holds once more, and one never written is logged.
"""

from __future__ import annotations

import asyncio
from contextlib import suppress
from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.logging_utils import get_logger

if TYPE_CHECKING:
    from collections.abc import Sequence

    from cloud_agent.ports import GitHubRelayRepository

logger = get_logger("cloud_agent.github_relay")

#: Seconds before each further try, about nine minutes in all: a database restart is over sooner.
RETRY_DELAYS = (1.0, 2.0, 5.0, 10.0, 30.0, 60.0, 120.0, 300.0)
#: How long one try may take, so a database that does not answer cannot stop the next.
_TRY_S = 30.0
#: How long the agent's answer waits for the record, which an owner's page then shows at once.
_ANSWER_WAIT_S = 2.0
#: How long a stopping process gives the last try of every waiting record, and then the ones it
#: cancels. The service's `stop_grace_period` in deploy/control-plane/docker-compose.yml covers both.
LAST_TRY_S = 5.0
CANCEL_WAIT_S = 1.0

_RECORDED = "agent_github_relay_pull_request_recorded"
_RETRY = "agent_github_relay_pull_request_retry"
_LOST = "agent_github_relay_pull_request_lost"


class _RecordStorage(Protocol):
    github_relay: GitHubRelayRepository


@dataclass(frozen=True)
class CreatedPullRequest:
    """One pull request, as its conversation records it."""

    thread_id: str
    job_id: str
    user_id: str
    repo: str
    number: int
    url: str
    head_ref: str
    base_ref: str
    draft: bool


class PullRequestRecords:
    """The records not written yet."""

    def __init__(
        self, *, delays: Sequence[float] = RETRY_DELAYS, answer_wait_s: float = _ANSWER_WAIT_S
    ) -> None:
        """Wait ``delays`` before each further try, then give the record up."""
        self._delays = tuple(delays)
        self._answer_wait_s = answer_wait_s
        self._tasks: set[asyncio.Task[None]] = set()
        self._stopping = asyncio.Event()

    @property
    def count(self) -> int:
        """How many records are waiting to be written."""
        return len(self._tasks)

    async def record(self, store: _RecordStorage, created: CreatedPullRequest) -> None:
        """Write ``created``, and return once it is written or has taken a moment too long.

        Raises nothing for a failed write, which is tried again after this returns.
        """
        task = asyncio.get_running_loop().create_task(self._write(store, created))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        await asyncio.wait({task}, timeout=self._answer_wait_s)

    async def close(self, timeout: float = LAST_TRY_S) -> None:
        """Before the process stops: try every waiting record once more now."""
        waiting = set(self._tasks)
        if not waiting:
            return
        self._stopping.set()
        try:
            _done, left = await asyncio.wait(waiting, timeout=timeout)
            for task in left:
                task.cancel()
            if left:
                await asyncio.wait(left, timeout=CANCEL_WAIT_S)
        finally:
            self._stopping.clear()

    async def _write(self, store: _RecordStorage, created: CreatedPullRequest) -> None:
        try:
            for delay in (*self._delays, None):
                if await self._try(store, created):
                    return
                if delay is None or self._stopping.is_set():
                    break
                with suppress(TimeoutError):
                    async with asyncio.timeout(delay):
                        await self._stopping.wait()
        except asyncio.CancelledError:
            logger.error(_LOST, extra=_facts(_LOST, created))
            raise
        logger.error(_LOST, extra=_facts(_LOST, created))

    async def _try(self, store: _RecordStorage, created: CreatedPullRequest) -> bool:
        """Write ``created`` once; whether it was written."""
        try:
            async with asyncio.timeout(_TRY_S):
                await store.github_relay.record_pull_request(**asdict(created))
        except Exception:
            logger.warning(_RETRY, extra=_facts(_RETRY, created), exc_info=True)
            return False
        logger.info(_RECORDED, extra=_facts(_RECORDED, created))
        return True


def _facts(event: str, created: CreatedPullRequest) -> dict[str, Any]:
    """What a log line says of a record: enough to write it by hand."""
    return {
        "event": event,
        "thread_id": created.thread_id,
        "job_id": created.job_id,
        "pr_number": created.number,
    }
