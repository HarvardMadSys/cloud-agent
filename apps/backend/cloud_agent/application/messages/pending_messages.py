"""Sending the owner's pending messages, in order, as the turns in front of them end.

:func:`settle_queue` is the messages' half of `application.turns.advance`, which every place
that can move a queue calls. The settlement is one transaction in the store. Checking the first
message against the turn it would follow can reach the source-control provider, which a thread's
lock must not be held across, so it happens here, and applies only if made for exactly the
message and turn the transaction then finds.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.application.conversation_access import (
    Denied,
    Unknown,
    account_access,
    require_allowed,
)
from cloud_agent.application.messages.follow_ups import PreparedFollowUp, prepare_follow_up
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.pending_messages import PreparedHead, SettleOutcome
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.logging_utils import get_logger
from cloud_agent.settings import integer_setting
from cloud_agent.source_control.entitlement import RepoAccessUnavailable

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.application.pending_messages")

#: How many times one settlement re-checks a first message that changed under it. Every
#: edit triggers another settlement anyway.
_SETTLE_ROUNDS = 3

#: A configured GitHub App this process cannot load just now, unlike having no App.
APP_UNAVAILABLE = object()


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
    store: Storage,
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
    store: Storage,
    *,
    thread_id: str,
    owners: Any,
    app_credentials: Any | None,
    prepared: PreparedHead | None = None,
) -> SettleOutcome:
    """Act on the newest turn's ending, and send the first waiting message if it may go.

    Idempotent under the thread's lock. ``prepared`` is a check the caller already made. With
    :data:`APP_UNAVAILABLE` for ``app_credentials`` no other message goes: without the App the
    repository check would hold one that its owner may send. A message that is due but could not be
    checked, or changed at every look, is reported as ``unchecked``.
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
        if app_credentials is APP_UNAVAILABLE:
            break
        prepared = await prepare_message(
            store,
            message=outcome.head,
            parent_job_id=outcome.parent_job_id,
            owners=owners,
            app_credentials=app_credentials,
        )
        if prepared is None:
            break
    return SettleOutcome(unchecked=True)
