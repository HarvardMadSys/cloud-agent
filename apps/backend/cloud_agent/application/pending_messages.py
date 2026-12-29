"""Sending the owner's pending messages, in order, as the turns in front of them end.

:func:`settle_queue` serves every place a queue can move. The settlement is one
transaction in the store. Checking the first message against the turn it would follow
can reach the source-control provider, which a thread's lock must not be held across, so
it happens here, and applies only if made for exactly the message and turn the
transaction then finds.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.conversation_access import (
    Denied,
    Unknown,
    account_access,
    require_allowed,
)
from cloud_agent.application.follow_ups import PreparedFollowUp, prepare_follow_up
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.pending_messages import PreparedHead, SettleOutcome
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import integer_setting
from cloud_agent.source_control.entitlement import RepoAccessUnavailable
from cloud_agent.source_control.source_control_runtime import SourceControlUnavailable
from cloud_agent_shared.log_context import bind

if TYPE_CHECKING:
    from cloud_agent.ports import (
        AttachmentRepository,
        ConversationQueries,
        ModelConnectionRepository,
        PendingMessageRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.source_control.source_control_runtime import GitHubAppSource

logger = get_logger(__name__)

#: How many times one settlement re-checks a first message that changed under it. Every
#: edit triggers another settlement anyway.
_SETTLE_ROUNDS = 3

#: A configured GitHub App this process cannot load just now, unlike having no App.
_APP_UNAVAILABLE = object()


class QueueStorage(Protocol):
    """What settling a queue reaches for."""

    pending_messages: PendingMessageRepository
    conversation_queries: ConversationQueries
    attachments: AttachmentRepository
    skills: SkillRepository
    source_control: SourceControlPort
    model_connections: ModelConnectionRepository


def prepared_head(
    message: dict[str, Any], *, parent_job_id: str, resolved: PreparedFollowUp
) -> PreparedHead:
    """A message's check result, in the form the settling transaction accepts."""
    return PreparedHead(
        message_id=str(message["id"]),
        revision=int(message["revision"]),
        parent_job_id=parent_job_id,
        model=resolved.model,
        model_connection_id=resolved.model_connection_id,
        reasoning_effort=resolved.reasoning_effort,
        reset_reasoning_effort=resolved.reset_reasoning_effort,
        skills=resolved.skills,
        attachments=resolved.attachments,
    )


def _refused(message: dict[str, Any], parent_job_id: str, error: str) -> PreparedHead:
    return PreparedHead(
        message_id=str(message["id"]),
        revision=int(message["revision"]),
        parent_job_id=parent_job_id,
        error=error,
    )


def _check_failed(event: str, message: dict[str, Any], exc: Exception, **why: str) -> None:
    logger.warning(
        event,
        extra={
            "event": event,
            "thread_id": message.get("thread_id"),
            "message_id": message.get("id"),
            **why,
        },
        exc_info=exc,
    )


async def prepare_message(
    store: QueueStorage,
    *,
    message: dict[str, Any],
    parent_job_id: str,
    owners: Any,
    app_credentials: Any | None,
) -> PreparedHead | None:
    """Check one waiting message against the turn it would follow.

    The checks a person's submission passes, plus the owner's Agent access: the message is
    sent with no request of theirs behind it, so nothing else would notice it was
    withdrawn. A refusal comes back with its reason, and the settlement holds the message.
    ``None`` means the check could not be made, and the next settlement asks again.
    """
    parent = await store.conversation_queries.get_job(parent_job_id)
    if parent is None:
        return None
    access = await account_access(owners, str(message["user_id"]))
    if isinstance(access, Unknown):
        _check_failed(
            "agent_pending_message_check_unavailable",
            message,
            access.reason,
            reason="agent_access_unavailable",
        )
        return None
    if isinstance(access, Denied):
        return _refused(message, parent_job_id, str(access.reason))
    require_allowed(access)
    try:
        resolved = await prepare_follow_up(
            parent,
            user={"user_id": str(message["user_id"])},
            prompt=str(message["prompt"]),
            skill_ids=message.get("skill_ids"),
            attachment_ids=message.get("attachment_ids"),
            model=message.get("model"),
            model_connection_id=message.get("model_connection_id"),
            reasoning_effort=message.get("reasoning_effort"),
            store=store,
            app_credentials=app_credentials,
        )
    except RepoAccessUnavailable as exc:
        # Not the event below: the log reports this one as a failed check, without a type.
        _check_failed("agent_pending_message_check_failed", message, exc)
        return None
    except Unavailable as exc:
        _check_failed(
            "agent_pending_message_check_unavailable", message, exc, error_type=str(exc.type)
        )
        return None
    except Refused as exc:
        return _refused(message, parent_job_id, exc.message)
    except Exception as exc:
        # An outage is not a verdict on the message.
        _check_failed("agent_pending_message_check_failed", message, exc)
        return None
    return prepared_head(message, parent_job_id=parent_job_id, resolved=resolved)


async def settle_queue(
    store: QueueStorage,
    *,
    thread_id: str,
    owners: Any,
    app_credentials: Any | None,
    prepared: PreparedHead | None = None,
) -> SettleOutcome:
    """Act on the newest turn's ending, and send the first waiting message if it may go.

    Idempotent under the thread's lock. ``prepared`` is a check the caller already made.
    """
    for _ in range(_SETTLE_ROUNDS):
        outcome = await store.pending_messages.settle_queue(
            thread_id=thread_id,
            prepared=prepared,
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
        )
        if outcome.head is None or outcome.parent_job_id is None:
            if outcome.job is not None:
                logger.info(
                    "agent_pending_message_sent",
                    extra={
                        "event": "agent_pending_message_sent",
                        "thread_id": thread_id,
                        "message_id": outcome.message_id,
                        "job_id": outcome.job.get("id"),
                    },
                )
            return outcome
        prepared = await prepare_message(
            store,
            message=outcome.head,
            parent_job_id=outcome.parent_job_id,
            owners=owners,
            app_credentials=app_credentials,
        )
        if prepared is None:
            return SettleOutcome()
    return SettleOutcome()


def _app_credentials(github_app: GitHubAppSource | None) -> Any:
    """The App's credentials now, ``None`` without an App, or the unavailable marker."""
    try:
        return github_app.get() if github_app is not None else None
    except SourceControlUnavailable:
        return _APP_UNAVAILABLE


async def _settle_with(
    store: QueueStorage, *, thread_id: str, owners: Any, app_credentials: Any
) -> SettleOutcome:
    if app_credentials is _APP_UNAVAILABLE:
        # Unprepared, the store records the ending but sends nothing. Without the App the
        # repository check would hold a message its owner may send.
        return await store.pending_messages.settle_queue(thread_id=thread_id, prepared=None)
    return await settle_queue(
        store, thread_id=thread_id, owners=owners, app_credentials=app_credentials
    )


async def settle_queue_when_possible(
    store: QueueStorage,
    *,
    thread_id: str,
    owners: Any,
    github_app: GitHubAppSource | None,
) -> SettleOutcome:
    """Settle one queue for a caller that holds no App credentials of its own.

    While the App cannot be loaded nothing is sent; the periodic sweep sends it later.
    """
    return await _settle_with(
        store,
        thread_id=thread_id,
        owners=owners,
        app_credentials=_app_credentials(github_app),
    )


@dataclass
class QueueSweep:
    """Where the next periodic sweep starts: past the last queue one reached."""

    after: str | None = None


async def settle_waiting_queues(
    store: QueueStorage,
    *,
    owners: Any,
    github_app: GitHubAppSource | None,
    limit: int = 50,
    sweep: QueueSweep | None = None,
) -> int:
    """Settle every queue a settlement could move or pause; return how many were settled.

    For the endings that reach no route: the reaper failing an attempt, a control plane
    restarted between a turn's end and its settlement, a message that waited while the
    GitHub App could not be loaded. A queue whose owner is at the limit on queued turns
    does not count toward ``limit``, so it holds up no other owner's.
    """
    if limit < 1:
        raise ValueError("limit must be at least 1")
    app_credentials = _app_credentials(github_app)
    settled = 0
    after = sweep.after if sweep is not None else None
    left = limit
    while left:
        page = await store.pending_messages.threads_to_settle(
            limit=left,
            after=after,
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
        )
        reached_end = len(page) < left
        for thread_id in page:
            over_limit = False
            with bind(thread_id=thread_id):
                try:
                    outcome = await _settle_with(
                        store, thread_id=thread_id, owners=owners, app_credentials=app_credentials
                    )
                    over_limit = outcome.over_limit
                    settled += 1
                except Exception:
                    logger.warning(
                        "agent_pending_queue_settle_failed",
                        extra={
                            "event": "agent_pending_queue_settle_failed",
                            "thread_id": thread_id,
                        },
                        exc_info=True,
                    )
            if not over_limit:
                left -= 1
            after = thread_id
            if sweep is not None:
                sweep.after = after
        if reached_end:
            if sweep is not None:
                sweep.after = None
            break
    return settled
