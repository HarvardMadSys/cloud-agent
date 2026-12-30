"""The one place that starts a chat's next turn when a request has changed what may run.

A chat has one turn at a time. While one runs, the owner's messages wait and an active goal waits
to be judged. After a commit that can let one of them go, its caller calls :func:`advance`.
`application.turns.sweep` finds the chats that no caller advanced.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.goals.controller import consume_or_retry
from cloud_agent.application.messages.pending_messages import APP_UNAVAILABLE, settle_queue
from cloud_agent.domain.pending_messages import SettleOutcome
from cloud_agent.logging_utils import get_logger
from cloud_agent.source_control.source_control_runtime import SourceControlUnavailable
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable
    from datetime import datetime

    from cloud_agent.domain.pending_messages import PreparedHead
    from cloud_agent.source_control.source_control_runtime import GitHubAppSource
    from cloud_agent.storage.assembly import Storage

logger = get_logger(__name__)

#: How many wakeups one call consumes at most.
_WAKEUPS_PER_CALL = 8
#: How long a request waits until its chat's goal waits for the live turn. That takes a few
#: statements, and more only if the turn ends at that moment.
_PARKING_WAIT_S = 1.0

_T = TypeVar("_T")


async def advance(
    store: Storage,
    *,
    thread_id: str,
    owners: Any,
    github_app: GitHubAppSource | None,
    prepared: PreparedHead | None = None,
    wait_for_goal: bool = False,
) -> SettleOutcome:
    """Start the chat's next turn if none runs: its first waiting message, or its goal's round.

    Call it after the commit, never inside its transaction. Returns what became of the messages.
    Nothing is raised: the change that the caller made stands, and must not be answered with an
    error that asks for it again. What fails here is logged and left to the periodic sweep.

    Whether a goal may go on can be a question to GitHub, and a request about something else must
    not wait for that. So its round follows the return, unless ``wait_for_goal``. A goal that has to
    wait for a live turn does so by the return, for the end of that turn to find it.

    ``prepared`` is a check of the first message that the caller has already made. While the GitHub
    App cannot be loaded, only a message with one can go, and no goal is judged: without the App,
    both would look as if their owner had no access to the repository.
    """
    with bind(thread_id=thread_id):
        chat = _Chat(store, thread_id, owners, _app_credentials_now(github_app))
        # Claimed before the messages are looked at. The other way round, a turn that ends in
        # between lets its goal go on ahead of the message that waited behind it.
        wakeup = await chat.claim_wakeup()
        async with chat.given_back_if_cut_short(wakeup):
            settled = await chat.settle_messages(prepared)
        if wakeup is not None:
            judging = chat.judge_goal(wakeup, settled)
            if wait_for_goal:
                await judging
            else:
                judged = start_detached(judging)
                if settled is not None and (settled.live or settled.job is not None):
                    await asyncio.wait({judged}, timeout=_PARKING_WAIT_S)
        return settled or SettleOutcome()


@dataclass(frozen=True)
class _Chat:
    """The steps of one call. A step that fails is logged, and has ``None`` as its answer."""

    store: Storage
    thread_id: str
    owners: Any
    app_credentials: Any

    async def claim_wakeup(self, unchanged_since: datetime | None = None) -> dict[str, Any] | None:
        if self.app_credentials is APP_UNAVAILABLE:
            return None
        claiming = self.store.goal_wakeups.claim_wakeups(
            thread_id=self.thread_id, limit=1, unchanged_since=unchanged_since
        )
        claimed = await _tried(claiming, "agent_goal_continuation_failed", self.thread_id)
        return claimed[0] if claimed else None

    async def settle_messages(self, prepared: PreparedHead | None = None) -> SettleOutcome | None:
        settling = settle_queue(
            self.store,
            thread_id=self.thread_id,
            owners=self.owners,
            app_credentials=self.app_credentials,
            prepared=prepared,
        )
        return await _tried(settling, "agent_pending_queue_settle_failed", self.thread_id)

    async def judge_goal(self, wakeup: dict[str, Any], settled: SettleOutcome | None) -> None:
        """Judge a claimed wakeup, and then the chat's others.

        ``settled`` is how the messages were left after the claim.
        """
        # One armed or put back from here on is for the sweep, or for whoever armed it.
        began = wakeup["updated_at"]
        for left in reversed(range(_WAKEUPS_PER_CALL)):
            consuming = consume_or_retry(
                store=self.store,
                wakeup=wakeup,
                app_credentials=self.app_credentials,
                owners=self.owners,
                settled=settled,
            )
            async with self.given_back_if_cut_short(wakeup):
                await _tried(consuming, "agent_goal_continuation_failed", self.thread_id)
            if settled is not None and settled.unchecked:
                # The others would ask about the same message again.
                break
            another = await self.claim_wakeup(began) if left else None
            if another is None:
                break
            wakeup = another
            async with self.given_back_if_cut_short(wakeup):
                settled = await self.settle_messages()

    @contextlib.asynccontextmanager
    async def given_back_if_cut_short(self, wakeup: dict[str, Any] | None) -> AsyncIterator[None]:
        """Release ``wakeup`` with its attempt if the work is cancelled, as at a pass's deadline.

        Its lease would keep the goal from being judged for two minutes, and a few long passes
        would spend the attempts that are for the goal's own failures.
        """
        try:
            yield
        except asyncio.CancelledError:
            if wakeup is not None:
                releasing = self.store.goal_wakeups.release_wakeup(
                    wakeup_id=wakeup["id"], lease_owner=wakeup["lease_owner"]
                )
                await _tried(releasing, "agent_goal_continuation_failed", self.thread_id)
            raise


def _app_credentials_now(github_app: GitHubAppSource | None) -> Any:
    """The App's credentials now, ``None`` without an App, or the unavailable marker."""
    try:
        return github_app.get() if github_app is not None else None
    except SourceControlUnavailable:
        return APP_UNAVAILABLE


async def _tried(work: Awaitable[_T], event: str, thread_id: str) -> _T | None:
    """What ``work`` answers, or ``None`` if it failed, which ``event`` logs."""
    try:
        return await work
    except Exception:
        logger.warning(event, extra={"event": event, "thread_id": thread_id}, exc_info=True)
        return None


__all__ = ["advance"]
