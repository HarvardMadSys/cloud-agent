"""The write paths that add a turn to an existing chat: a message, its queue, and a fork.

A message is sent through one route whatever the conversation is doing: idle, it becomes the
next turn in the same request; busy, it waits in the thread's queue
(`application.pending_messages`). Fork's own orchestration is `application.session_fork`.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import TYPE_CHECKING, Annotated, Any, Protocol

from fastapi import (
    APIRouter,
    Depends,
    Header,
    HTTPException,
    Query,
    Request,
    Response,
)
from pydantic import ValidationError

from cloud_agent.api._job_views import (
    _job_response,
    _pending_response,
    mid_turn_input_supported,
)
from cloud_agent.api._owner_auth import _owned_job, require_agent_owner
from cloud_agent.api._parameters import IdempotencyKey  # noqa: TC001 — FastAPI resolves it.
from cloud_agent.api._progress_answer import answer_with_progress
from cloud_agent.api.deps import (
    get_agent_app_credentials,
    get_job_event_signal,
    get_owner_directory,
    get_source_control,
    get_storage,
    require_store,
)
from cloud_agent.api.errors import error_detail, no_such_thread_error, typed_error
from cloud_agent.api.workspace_errors import _sandbox_manager_http_error
from cloud_agent.application import send_now as send_now_delivery
from cloud_agent.application.follow_ups import prepare_follow_up, refuse_session_reset
from cloud_agent.application.pending_messages import (
    prepared_head,
    settle_queue,
    settle_queue_when_possible,
)
from cloud_agent.application.session_fork import ForkHostFailed, fork_settled_turn
from cloud_agent.domain.conversation_refusals import ClientRequestConflict, PendingMessageConflict
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.execution import RUNNING, TERMINAL_STATES
from cloud_agent.domain.pending_messages import PreparedHead, SettleOutcome
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.domain.requests import request_fingerprint
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_attempt
from cloud_agent.schemas.conversations import AgentForkRequest, AgentForkResponse
from cloud_agent.schemas.messages import (
    AgentPendingMessageSendNow,
    AgentPendingMessageUpdate,
    AgentQuestionAnswer,
    AgentQuestionAnswerResponse,
    AgentThreadMessageCreate,
    AgentThreadMessageResult,
    AgentThreadQuestionsResponse,
    AgentThreadQueueResponse,
)
from cloud_agent.settings import integer_setting
from cloud_agent.source_control.source_control_runtime import (
    SourceControlRuntime,  # noqa: TC001 — FastAPI resolves it.
)
from cloud_agent.workers.job_event_signal import (  # noqa: TC001 — FastAPI resolves it.
    JobEventSignal,
)
from cloud_agent_shared import log_context
from cloud_agent_shared.storable_fields import DbInteger

if TYPE_CHECKING:
    from collections.abc import Awaitable, Iterator

    from cloud_agent.application.model_connection_check import ReportProgress
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import (
        AttachmentRepository,
        ConversationCommands,
        ConversationQueries,
        HostPoolRepository,
        ModelConnectionRepository,
        PendingMessageRepository,
        ResidencyRepository,
        SandboxRepository,
        SessionForkRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.ports.environments import EnvironmentBindingRepository


router = APIRouter(prefix="/v1/agent")

logger = get_logger("cloud_agent.api.routes")


class _TurnsStorage(Protocol):
    attachments: AttachmentRepository
    conversation_commands: ConversationCommands
    conversation_queries: ConversationQueries
    host_pool: HostPoolRepository
    model_connections: ModelConnectionRepository
    pending_messages: PendingMessageRepository
    residency: ResidencyRepository
    sandbox: SandboxRepository
    session_fork: SessionForkRepository
    skills: SkillRepository
    source_control: SourceControlPort

    @property
    def environments(self) -> EnvironmentBindingRepository:
        """Environment persistence needed by this flow."""
        ...


@contextmanager
def _attaching_the_current_message() -> Iterator[None]:
    """Answer a write to a message that moved on with the message as it is now."""
    try:
        yield
    except PendingMessageConflict as exc:
        raise HTTPException(
            status_code=409,
            detail=error_detail(
                exc.type,
                exc.message,
                current=_pending_response(exc.current).model_dump(mode="json"),
            ),
        ) from exc


async def _owned_latest_turn(
    job_store: _TurnsStorage, thread_id: str, user: dict[str, Any]
) -> JobRow:
    """The owner's conversation's newest turn, or 404 for anyone else's or a deleted one."""
    latest = await job_store.conversation_queries.latest_turn(thread_id=thread_id)
    if latest is None or latest["user_id"] != user["user_id"] or latest.get("deleted_at"):
        raise no_such_thread_error(thread_id)
    log_context.add(thread_id=thread_id)
    return latest


def _question_unreachable() -> HTTPException:
    """Keep a transport failure distinct from an agent with no questions."""
    return typed_error(
        503, "question_unreachable", "Could not reach the agent's questions. Try again."
    )


@router.get("/threads/{thread_id}/questions", response_model=AgentThreadQuestionsResponse)
async def get_thread_questions(
    thread_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
) -> AgentThreadQuestionsResponse:
    """Read the live attempt's native questions, including after a page reload."""
    job_store = require_store(store)
    latest = await _owned_latest_turn(job_store, thread_id, user)
    attempt_id = latest.get("current_attempt_id")
    result = AgentThreadQuestionsResponse(job_id=str(latest["id"]), attempt_id=attempt_id)
    if latest.get("state") != RUNNING or latest.get("cancel_requested") or attempt_id is None:
        return result
    sandbox_manager = await sandbox_manager_for_attempt(job_store.host_pool, int(attempt_id))
    if sandbox_manager is None:
        raise _question_unreachable()
    try:
        pending = await sandbox_manager.pending_shared_questions(
            thread_id, owner=f"attempt:{attempt_id}"
        )
    except SandboxManagerError as exc:
        raise _question_unreachable() from exc
    try:
        return AgentThreadQuestionsResponse.model_validate(
            {"job_id": result.job_id, "attempt_id": attempt_id, "questions": pending["questions"]}
        )
    except (KeyError, TypeError, ValidationError) as exc:
        raise typed_error(
            502, "invalid_question_response", "The agent returned an invalid question. Try again."
        ) from exc


@router.post("/threads/{thread_id}/questions", response_model=AgentQuestionAnswerResponse)
async def answer_thread_question(
    thread_id: str,
    body: AgentQuestionAnswer,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
) -> AgentQuestionAnswerResponse:
    """Answer only the native request belonging to the attempt the owner saw."""
    job_store = require_store(store)
    latest = await _owned_latest_turn(job_store, thread_id, user)
    if (
        latest.get("state") != RUNNING
        or latest.get("cancel_requested")
        or str(latest["id"]) != body.job_id
        or latest.get("current_attempt_id") != body.attempt_id
    ):
        raise typed_error(
            409,
            "question_expired",
            "This question's turn has ended or changed. Refresh the questions.",
        )
    sandbox_manager = await sandbox_manager_for_attempt(job_store.host_pool, body.attempt_id)
    if sandbox_manager is None:
        raise _question_unreachable()
    try:
        answer = await sandbox_manager.answer_shared_question(
            thread_id,
            owner=f"attempt:{body.attempt_id}",
            request_id=body.request_id,
            answers=body.answers,
            reject=body.reject,
        )
    except SandboxManagerError as exc:
        raise _question_unreachable() from exc
    return AgentQuestionAnswerResponse(
        accepted=answer.get("accepted") is True,
        reason=answer.get("reason") if answer.get("accepted") is not True else None,
    )


async def _queue_result(
    job_store: _TurnsStorage,
    *,
    thread_id: str,
    user: dict[str, Any],
    outcome: SettleOutcome,
    message_id: str | None = None,
    client_request_id: str | None = None,
    fingerprint: str | None = None,
) -> AgentThreadMessageResult:
    """What a queue action left behind: the turn it started and the message still waiting."""
    job = (
        _job_response(
            await _owned_job(job_store.conversation_queries, str(outcome.job["id"]), user)
        )
        if outcome.job is not None
        else None
    )
    state = await job_store.pending_messages.queue_state(
        thread_id=thread_id, user_id=user["user_id"]
    )
    pending = None
    if message_id is not None and state is not None:
        pending = next((row for row in state["messages"] if row["id"] == message_id), None)
    if job is None and pending is None and client_request_id is not None:
        # Sent by a settlement that ran between this request's own and the read above.
        try:
            replayed = await job_store.conversation_commands.replayed_submission(
                user_id=user["user_id"],
                client_request_id=client_request_id,
                fingerprint=fingerprint,
            )
        except ClientRequestConflict:
            # The message was accepted; this only looks for what it became.
            replayed = None
        if replayed is not None:
            job = _job_response(
                await _owned_job(job_store.conversation_queries, str(replayed["id"]), user)
            )
    return AgentThreadMessageResult(
        pending=_pending_response(pending) if pending is not None else None,
        job=job,
        queue_paused_reason=(state or {}).get("queue_paused_reason"),
    )


async def _settled(settling: Awaitable[SettleOutcome], thread_id: str) -> SettleOutcome:
    """Settle after an owner's queue change; a failure leaves it for the sweep.

    The change has committed, so a failure must not become a 500 the owner would retry.
    """
    try:
        return await settling
    except Exception:
        logger.warning(
            "agent_pending_queue_settle_failed",
            extra={"event": "agent_pending_queue_settle_failed", "thread_id": thread_id},
            exc_info=True,
        )
        return SettleOutcome()


async def _settle(
    job_store: _TurnsStorage,
    *,
    thread_id: str,
    owners: Any,
    app_credentials: Any | None,
    prepared: PreparedHead | None = None,
) -> SettleOutcome:
    settling = settle_queue(
        job_store,
        thread_id=thread_id,
        owners=owners,
        app_credentials=app_credentials,
        prepared=prepared,
    )
    return await _settled(settling, thread_id)


async def _settle_without_app(
    job_store: _TurnsStorage,
    *,
    thread_id: str,
    owners: Any,
    source_control: SourceControlRuntime | None,
) -> SettleOutcome:
    """Settle after a queue change that must not wait for the GitHub App.

    Withdrawing or holding a message needs no App: refused, it would be sent once the App is
    back. While the App is unavailable the turn's ending is acted on, but nothing is sent.
    """
    settling = settle_queue_when_possible(
        job_store,
        thread_id=thread_id,
        owners=owners,
        github_app=None if source_control is None else source_control.github,
    )
    return await _settled(settling, thread_id)


async def _made_by_key(
    job_store: _TurnsStorage,
    *,
    user: dict[str, Any],
    client_request_id: str | None,
    fingerprint: str | None,
) -> AgentThreadMessageResult | None:
    """The message an earlier send under this key left waiting, or the turn that has it."""
    if client_request_id is None:
        return None
    key = {
        "user_id": user["user_id"],
        "client_request_id": client_request_id,
        "fingerprint": fingerprint,
    }
    # The message first: it leaves in the commit that makes its turn, so one that is gone by
    # this read has a turn by the next.
    made = await job_store.pending_messages.replayed_message(**key)
    if made is not None and "message" in made:
        return AgentThreadMessageResult(pending=_pending_response(made["message"]))
    if made is None:
        job = await job_store.conversation_commands.replayed_submission(**key)
        if job is None:
            return None
        made = {"job_id": job["id"]}
    return AgentThreadMessageResult(
        job=_job_response(
            await _owned_job(job_store.conversation_queries, str(made["job_id"]), user)
        )
    )


@router.post(
    "/threads/{thread_id}/messages",
    response_model=AgentThreadMessageResult,
    status_code=201,
    responses={429: {"description": "The owner has as many turns waiting to start as allowed."}},
)
async def submit_thread_message(
    thread_id: str,
    body: AgentThreadMessageCreate,
    idempotency_key: IdempotencyKey | None = Header(None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    owners: Any = Depends(get_owner_directory),
) -> AgentThreadMessageResult:
    """Send a message: the next turn now if nothing is running, otherwise queued.

    The answer is ``job`` or ``pending``. A resend with the same ``Idempotency-Key`` answers
    with what the first send made, or with the running turn that took it; the same key under
    different content, or for a message deleted since, is a 409 ``idempotency_conflict``. If only the model, level or skills differ, the error's ``made``
    has the message the key made, in this answer's form. ``require_idle`` binds the send to ``expected_latest_job_id`` and
    refuses it with ``conversation_changed`` if any chat sharing the workspace is active. A
    message that would become a turn now is refused with 429 ``queued_turn_limit`` past the
    owner's limit.
    """
    job_store = require_store(store)
    try:
        return await _submit_message(
            thread_id,
            body,
            idempotency_key,
            user=user,
            job_store=job_store,
            app_credentials=app_credentials,
            owners=owners,
        )
    except ClientRequestConflict as exc:
        assert idempotency_key is not None
        made = await _same_message_under_key(
            job_store, thread_id=thread_id, body=body, key=idempotency_key, user=user
        )
        if made is None:
            raise
        raise HTTPException(
            status_code=409,
            detail=error_detail(exc.type, exc.message, made=made.model_dump(mode="json")),
        ) from exc


async def _same_message_under_key(
    job_store: _TurnsStorage,
    *,
    thread_id: str,
    body: AgentThreadMessageCreate,
    key: str,
    user: dict[str, Any],
) -> AgentThreadMessageResult | None:
    """The message a key was used for, if it has the text and files of ``body``.

    Its other choices differ, so its sender has to see what it runs on. A guarded message is
    left out: under a new key its guard lets it through only if the conversation is as its sender
    saw it, so it is not made twice.
    """
    if body.require_idle:
        return None
    held = await job_store.pending_messages.key_holder(
        user_id=user["user_id"], client_request_id=key
    )
    if held is None:
        return None
    files = sorted(body.attachment_ids or [])
    if "message" in held:
        pending = _pending_response(held["message"])
        same = (pending.thread_id, pending.prompt) == (thread_id, body.prompt)
        if same and sorted(pending.attachment_ids or []) == files:
            return AgentThreadMessageResult(pending=pending)
        return None
    job = _job_response(await _owned_job(job_store.conversation_queries, held["job_id"], user))
    if "inputs" in held:
        # Only a message without files goes into a running turn.
        same = body.prompt in held["inputs"] and not files
    else:
        same = job.task_prompt == body.prompt and sorted(f.id for f in job.attachments) == files
    return AgentThreadMessageResult(job=job) if same and job.thread_id == thread_id else None


async def _submit_message(
    thread_id: str,
    body: AgentThreadMessageCreate,
    idempotency_key: str | None,
    *,
    user: dict[str, Any],
    job_store: _TurnsStorage,
    app_credentials: Any | None,
    owners: Any,
) -> AgentThreadMessageResult:
    """Make the message, or answer with what an earlier send under this key made."""
    latest = await _owned_latest_turn(job_store, thread_id, user)
    fingerprint = (
        request_fingerprint(
            "thread_message",
            {"thread_id": thread_id, **body.model_dump(mode="json")},
        )
        if idempotency_key is not None
        else None
    )
    # Before the checks that can change between two sends: a first send whose response was lost
    # must still reach what it made.
    replayed = await _made_by_key(
        job_store, user=user, client_request_id=idempotency_key, fingerprint=fingerprint
    )
    if replayed is not None:
        return replayed
    try:
        prepared = await prepare_follow_up(
            latest,
            user=user,
            prompt=body.prompt,
            skill_ids=body.skill_ids,
            attachment_ids=body.attachment_ids,
            model=body.model,
            model_connection_id=body.model_connection_id,
            reasoning_effort=body.reasoning_effort,
            store=job_store,
            app_credentials=app_credentials,
        )
    except Refused:
        # The first send may have made its turn since that look, and the turn has the uploads.
        replayed = await _made_by_key(
            job_store, user=user, client_request_id=idempotency_key, fingerprint=fingerprint
        )
        if replayed is None:
            raise
        return replayed
    submitted = await job_store.pending_messages.submit_message(
        thread_id=thread_id,
        user_id=user["user_id"],
        prompt=body.prompt,
        skill_ids=body.skill_ids,
        attachment_ids=body.attachment_ids,
        # The canonical id the check resolved, never the alias typed.
        model=prepared.model,
        model_connection_id=prepared.model_connection_id,
        reasoning_effort=prepared.reasoning_effort if body.require_idle else body.reasoning_effort,
        client_request_id=idempotency_key,
        client_request_fingerprint=fingerprint,
        require_idle=body.require_idle,
        expected_latest_job_id=body.expected_latest_job_id,
        reset_reasoning_effort=prepared.reset_reasoning_effort,
        skills=prepared.skills,
        attachments=prepared.attachments,
        max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
    )
    if submitted.get("job_id") is not None:
        # A guarded action created its turn atomically, or a concurrent send with this key got
        # there first.
        return AgentThreadMessageResult(
            job=_job_response(
                await _owned_job(job_store.conversation_queries, str(submitted["job_id"]), user)
            )
        )
    message = submitted["message"]
    logger.info(
        "agent_message_submitted",
        extra={
            "event": "agent_message_submitted",
            "thread_id": thread_id,
            "message_id": message["id"],
        },
    )
    outcome = await _settle(
        job_store,
        thread_id=thread_id,
        owners=owners,
        app_credentials=app_credentials,
        prepared=prepared_head(message, parent_job_id=str(latest["id"]), resolved=prepared),
    )
    return await _queue_result(
        job_store,
        thread_id=thread_id,
        user=user,
        outcome=outcome,
        message_id=str(message["id"]),
        client_request_id=idempotency_key,
        fingerprint=fingerprint,
    )


@router.get("/threads/{thread_id}/messages", response_model=AgentThreadQueueResponse)
async def get_thread_queue(
    thread_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
) -> AgentThreadQueueResponse:
    """The conversation's waiting messages and its newest turn, without the transcript."""
    job_store = require_store(store)
    latest = await _owned_latest_turn(job_store, thread_id, user)
    state = await job_store.pending_messages.queue_state(
        thread_id=thread_id, user_id=user["user_id"]
    )
    if state is None:
        raise no_such_thread_error(thread_id)
    return AgentThreadQueueResponse(
        thread_id=thread_id,
        pending_messages=[_pending_response(message) for message in state["messages"]],
        queue_paused_reason=state["queue_paused_reason"],
        latest_job_id=str(latest["id"]),
        latest_turn_no=latest.get("turn_no"),
        latest_job_state=latest.get("state"),
        mid_turn_input_supported=mid_turn_input_supported(latest),
    )


async def _waiting_message(
    job_store: _TurnsStorage, thread_id: str, message_id: str, user_id: str
) -> dict[str, Any] | None:
    """The message as it waits now, or ``None`` once it does not."""
    queue = await job_store.pending_messages.queue_state(thread_id=thread_id, user_id=user_id)
    messages = queue["messages"] if queue is not None else []
    return next((message for message in messages if message["id"] == message_id), None)


@router.patch("/threads/{thread_id}/messages/{message_id}", response_model=AgentThreadMessageResult)
async def edit_thread_message(
    thread_id: str,
    message_id: str,
    body: AgentPendingMessageUpdate,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
    owners: Any = Depends(get_owner_directory),
) -> AgentThreadMessageResult:
    """Change a waiting message, at the revision the caller read.

    ``state: held`` stops the queue at this message; ``state: queued`` lets it go again. A stale
    ``revision`` is a 409 ``revision_conflict`` carrying the message as it is now. Only a
    changed skill, upload, model or effort needs the GitHub App (503
    ``source_control_unavailable``).
    """
    job_store = require_store(store)
    latest = await _owned_latest_turn(job_store, thread_id, user)
    changes = {
        field: getattr(body, field) for field in body.model_fields_set if field != "revision"
    }
    if "prompt" in changes:
        refuse_session_reset(latest, changes["prompt"])
    checked = changes.keys() & {"skill_ids", "attachment_ids", "model", "reasoning_effort"}
    waiting = (
        await _waiting_message(job_store, thread_id, message_id, user["user_id"])
        if checked
        else None
    )
    # A message no longer waiting is refused below, by the edit itself.
    if waiting is not None:
        # A changed choice is checked now, while its author is still looking at it, together
        # with what the message keeps. A source always comes from where its model does.
        source = changes if "model" in changes else waiting
        prepared = await prepare_follow_up(
            latest,
            user=user,
            prompt={**waiting, **changes}["prompt"],
            skill_ids=changes.get("skill_ids"),
            attachment_ids=changes.get("attachment_ids"),
            model=source.get("model"),
            model_connection_id=source.get("model_connection_id"),
            reasoning_effort={**waiting, **changes}["reasoning_effort"],
            store=job_store,
            # Strict: without the App the repository check would see only the allowlist.
            app_credentials=get_agent_app_credentials(source_control),
        )
        if changes.get("model"):
            changes["model"] = prepared.model
    with _attaching_the_current_message():
        await job_store.pending_messages.edit_message(
            thread_id=thread_id,
            user_id=user["user_id"],
            message_id=message_id,
            revision=body.revision,
            changes=changes,
        )
    outcome = await _settle_without_app(
        job_store, thread_id=thread_id, owners=owners, source_control=source_control
    )
    return await _queue_result(
        job_store, thread_id=thread_id, user=user, outcome=outcome, message_id=message_id
    )


@router.delete(
    "/threads/{thread_id}/messages/{message_id}", response_model=AgentThreadMessageResult
)
async def delete_thread_message(
    thread_id: str,
    message_id: str,
    revision: Annotated[DbInteger, Query(ge=1)],
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
    source_control: SourceControlRuntime | None = Depends(get_source_control),
    owners: Any = Depends(get_owner_directory),
) -> AgentThreadMessageResult:
    """Withdraw a waiting message, at the revision the caller read.

    Its uploads go back to being staged. A stale ``revision`` is a 409 ``revision_conflict``
    carrying the message as it is now.
    """
    job_store = require_store(store)
    await _owned_latest_turn(job_store, thread_id, user)
    with _attaching_the_current_message():
        await job_store.pending_messages.delete_message(
            thread_id=thread_id, user_id=user["user_id"], message_id=message_id, revision=revision
        )
    # The message may have been what stopped the line.
    outcome = await _settle_without_app(
        job_store, thread_id=thread_id, owners=owners, source_control=source_control
    )
    return await _queue_result(job_store, thread_id=thread_id, user=user, outcome=outcome)


def _mid_turn_input_unsupported() -> HTTPException:
    return typed_error(
        409,
        "mid_turn_input_unsupported",
        "This conversation's turn cannot take a message while it "
        "runs; the message stays in line and goes when the turn ends.",
    )


async def _hand_over_in_order(
    job_store: _TurnsStorage,
    *,
    thread_id: str,
    job_id: str,
    message: dict[str, Any] | None,
    owners: Any,
    app_credentials: Any | None,
    signal: JobEventSignal | None = None,
) -> None:
    """Deliver ``message`` once a host has the turn, and then those sent into it later.

    Without one, only the later ones. The durable worker remains the crash backstop.
    """
    outcomes: list[send_now_delivery.HandoffOutcome] = []
    try:
        try:
            if message is not None:
                outcomes.append(
                    await send_now_delivery.wait_for_handoff(
                        job_store, job_id=job_id, message=message, signal=signal
                    )
                )
            if message is None or outcomes[0].claimed:
                await send_now_delivery.deliver_waiting(job_store, job_id=job_id, outcomes=outcomes)
        finally:
            if any(outcome.requeued for outcome in outcomes):
                await _settle(
                    job_store,
                    thread_id=thread_id,
                    owners=owners,
                    app_credentials=app_credentials,
                )
    except Exception:
        logger.warning(
            "agent_send_now_hand_over_failed",
            extra={"event": "agent_send_now_hand_over_failed", "thread_id": thread_id},
            exc_info=True,
        )


@router.post(
    "/threads/{thread_id}/messages/{message_id}/send-now",
    response_model=AgentThreadMessageResult,
)
async def send_pending_message_now(
    thread_id: str,
    message_id: str,
    body: AgentPendingMessageSendNow,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
    owners: Any = Depends(get_owner_directory),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    signal: JobEventSignal | None = Depends(get_job_event_signal),
) -> AgentThreadMessageResult:
    """Send one waiting message into the live turn.

    It goes in front of the model before its next tool call, and is ``sending`` until the turn
    takes it. A turn that answers without another tool call never does, and it goes as the next
    turn. A turn that cannot have it leaves it waiting, and ``not_delivered_reason`` says why.
    With nothing live, this is an ordinary send.
    """
    job_store = require_store(store)
    latest = await _owned_latest_turn(job_store, thread_id, user)
    # A turn being stopped is refused below, as one that is not running.
    takes_nothing_more = latest.get("state") in TERMINAL_STATES or latest.get("cancel_requested")
    if not takes_nothing_more and not mid_turn_input_supported(latest):
        raise _mid_turn_input_unsupported()
    with _attaching_the_current_message():
        began = await job_store.pending_messages.begin_send_now(
            thread_id=thread_id,
            user_id=user["user_id"],
            message_id=message_id,
            revision=body.revision,
        )
    if began.get("idle"):
        outcome = await _settle(
            job_store, thread_id=thread_id, owners=owners, app_credentials=app_credentials
        )
        return await _queue_result(
            job_store, thread_id=thread_id, user=user, outcome=outcome, message_id=message_id
        )
    message = began["message"]
    if began["attempt_id"] is None:
        send_now_delivery.start_send_now_handover(
            _hand_over_in_order(
                job_store,
                thread_id=thread_id,
                job_id=str(began["job_id"]),
                message=message,
                owners=owners,
                app_credentials=app_credentials,
                signal=signal,
            )
        )
        return await _queue_result(
            job_store,
            thread_id=thread_id,
            user=user,
            outcome=SettleOutcome(),
            message_id=message_id,
        )
    try:
        handoff = await send_now_delivery.deliver_handoff(
            job_store,
            message_id=message_id,
            revision=int(message["revision"]),
        )
    except Exception:
        # The durable row has committed and the recovery worker owns it, so an error here must
        # not make the owner retry.
        logger.warning(
            "agent_send_now_hand_over_failed",
            extra={"event": "agent_send_now_hand_over_failed", "thread_id": thread_id},
            exc_info=True,
        )
        handoff = send_now_delivery.HandoffOutcome()
    if handoff.claimed:
        # One sent while this one was on its way had to wait for it.
        send_now_delivery.start_send_now_handover(
            _hand_over_in_order(
                job_store,
                thread_id=thread_id,
                job_id=str(began["job_id"]),
                message=None,
                owners=owners,
                app_credentials=app_credentials,
            )
        )
    if handoff.reason is None:
        return await _queue_result(
            job_store,
            thread_id=thread_id,
            user=user,
            outcome=SettleOutcome(),
            message_id=message_id,
        )
    # The turn may have ended meanwhile. If this owner put the message back, settle it now.
    outcome = (
        await _settle(
            job_store,
            thread_id=thread_id,
            owners=owners,
            app_credentials=app_credentials,
        )
        if handoff.requeued
        else SettleOutcome()
    )
    result = await _queue_result(
        job_store, thread_id=thread_id, user=user, outcome=outcome, message_id=message_id
    )
    result.not_delivered_reason = handoff.reason
    return result


@router.post("/threads/{thread_id}/queue/resume", response_model=AgentThreadMessageResult)
async def resume_thread_queue(
    thread_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
    app_credentials: Any | None = Depends(get_agent_app_credentials),
    owners: Any = Depends(get_owner_directory),
) -> AgentThreadMessageResult:
    """Continue a paused queue from its first message."""
    job_store = require_store(store)
    await _owned_latest_turn(job_store, thread_id, user)
    await job_store.pending_messages.resume_queue(thread_id=thread_id, user_id=user["user_id"])
    logger.info(
        "agent_pending_queue_resumed",
        extra={"event": "agent_pending_queue_resumed", "thread_id": thread_id},
    )
    outcome = await _settle(
        job_store, thread_id=thread_id, owners=owners, app_credentials=app_credentials
    )
    return await _queue_result(job_store, thread_id=thread_id, user=user, outcome=outcome)


@router.post(
    "/jobs/{job_id}/fork",
    response_model=AgentForkResponse,
    status_code=201,
    responses={
        201: {
            "description": (
                "The new chat. A client that accepts `text/event-stream` is sent, once the files "
                'are being copied, a `progress` event `{"state": "making"}`, and then one '
                "`answer` event with the `status` and `body` of the answer."
            ),
            "content": {"text/event-stream": {"schema": {"type": "string"}}},
        }
    },
)
async def fork_agent_job(
    job_id: str,
    request: Request,
    body: AgentForkRequest | None = None,
    idempotency_key: IdempotencyKey | None = Header(None, alias="Idempotency-Key"),
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _TurnsStorage | None = Depends(get_storage),
) -> AgentForkResponse | Response:
    """Fork one settled turn into a new chat, with a copy of the files unless they are shared.

    Copying takes seconds, minutes for a large workspace, and is refused while another chat works
    in the same sandbox. The owner's lists leave out a ``side_chat`` child, and a ``rewind`` child
    is titled as an Edit & rewind. A replay of an ``Idempotency-Key`` returns the child that key made.
    """
    job_store = require_store(store)
    job = await _owned_job(job_store.conversation_queries, job_id, user)
    asked = body or AgentForkRequest.model_validate({})

    async def fork(report: ReportProgress | None) -> AgentForkResponse:
        try:
            forked = await fork_settled_turn(
                job_store,
                job,
                job_id=job_id,
                user_id=user["user_id"],
                idempotency_key=idempotency_key,
                side_chat=asked.side_chat,
                rewind=asked.rewind,
                own_workspace=asked.workspace == "own" and not asked.side_chat,
                started=None if report is None else lambda: report({"state": "making"}),
            )
        except ForkHostFailed as exc:
            raise _sandbox_manager_http_error(exc.failure) from exc.failure
        return AgentForkResponse(**dict(_job_response(forked.job)), fork_files=forked.files)

    # A proxy in front may give up a request that is not answered within a minute or two.
    return await answer_with_progress(request, fork, status_code=201)
