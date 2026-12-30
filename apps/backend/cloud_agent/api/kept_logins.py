"""Owners' own vendor sign-ins kept across their chats: the host's copy and the owner's list.

No route answers the file itself; :mod:`cloud_agent_shared.kept_logins` has the protocol.
"""

from __future__ import annotations

import asyncio
import secrets
from typing import TYPE_CHECKING, Any

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._pre_task_sign_in import (
    PRE_TASK_SIGN_INS,
    SIGN_IN_SLOT_MAX_S,
    SIGN_IN_STREAM_SLOTS,
    SSE_HEADERS,
    relay_sign_in_stream,
    sign_in_stream_guard,
)
from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.api.worker import _lease_lost, _worker_claims
from cloud_agent.api.workspace_errors import sandbox_manager_status
from cloud_agent.application.detached_work import start_detached
from cloud_agent.application.models.kept_logins import (
    keep_chat_login,
    keep_new_sign_in,
    keeps_sign_in,
    owner_kept_logins,
    sign_in_host_candidates,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_host
from cloud_agent_shared.contract.call import NoFields, Unread
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    FOLLOW_SIGN_IN,
    HARVEST_SIGN_IN,
    START_SIGN_IN,
    TYPE_INTO_SIGN_IN,
    EphemeralSignInCreateRequest,
    FinishedSignIn,
    SignInScreen,
    TerminalFollowRequest,
    TerminalInputRequest,
)
from cloud_agent_shared.kept_logins import DIGEST_PATTERN, KEPT_LOGIN_MAX_CHARS, keepable_vendor

if TYPE_CHECKING:
    from cloud_agent.api._pre_task_sign_in import SignInBinding
    from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
    from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerClient
    from cloud_agent.storage.assembly import Storage

logger = get_logger("cloud_agent.app")

#: How long a request waits for the sandbox of a sign-in that is over to go; it goes on without.
_REMOVAL_WAIT_S = 10.0


class _WorkerKeptLoginRoute(HostBodyLimitRoute, SensitiveRoute):
    """A host's bounded body; a refusal never repeats what was sent."""


worker_router = APIRouter(prefix="/v1/agent", route_class=_WorkerKeptLoginRoute)
router = APIRouter(
    prefix="/v1/agent/subscription-logins", tags=["subscription-logins"], route_class=SensitiveRoute
)


class WorkerKeepLoginRequest(BaseModel):
    """A chat's login file, which changed since the chat last took or gave one."""

    model_config = ConfigDict(extra="forbid")

    runtime: str = Field(..., pattern=r"^[a-z][a-z0-9-]{0,31}$")
    #: The login file in base64: the owner's credential.
    content: str = Field(..., min_length=1, max_length=KEPT_LOGIN_MAX_CHARS, repr=False)
    #: The SHA-256 of the file this chat last took or gave, or first sent this sign-in as; ``None``
    #: for a sign-in sent for the first time.
    base_digest: str | None = Field(None, pattern=DIGEST_PATTERN)
    #: When its owner signed in, in whole seconds since 1970; ``None`` for a refresh.
    signed_in_at: int | None = Field(None, ge=0, le=253_402_300_799)


class WorkerKeepLoginResponse(BaseModel):
    """Whether to mark the chat's login with the copy's digest; ``false`` if another came first."""

    kept: bool


class KeptSignIn(BaseModel):
    """One agent whose sign-in is kept for the owner; never the sign-in itself."""

    runtime: str
    agent: str
    account: str


class KeptSignInList(BaseModel):
    """The owner's kept sign-ins, in runtime order."""

    kept: list[KeptSignIn]


class PreTaskSignInCreateRequest(BaseModel):
    """Dimensions for one disposable pre-task CLI sign-in terminal."""

    model_config = ConfigDict(extra="forbid")

    rows: int = Field(24, ge=2, le=200)
    cols: int = Field(80, ge=20, le=500)


class PreTaskSignInSessionResponse(BaseModel):
    """Public descriptor for one disposable pre-task CLI sign-in session."""

    id: str
    runtime: str
    state: str
    rows: int
    cols: int
    last_seq: int


class PreTaskSignInInputRequest(BaseModel):
    """One bounded base64-encoded input chunk for a running pre-task sign-in PTY."""

    model_config = ConfigDict(extra="forbid")

    data: str = Field(..., min_length=1, max_length=88_000)


class PreTaskSignInCompleteResponse(BaseModel):
    """Whether the finished pre-task sign-in was stored encrypted for the owner's chats."""

    kept: bool


@worker_router.post(
    "/worker/jobs/{job_id}/subscription-login", response_model=WorkerKeepLoginResponse
)
async def worker_keep_login(
    job_id: str,
    body: WorkerKeepLoginRequest,
    authorization: str | None = Header(None),
    store: Storage | None = Depends(get_storage),
) -> WorkerKeepLoginResponse:
    """Keep a chat's changed login for its owner, unless a newer one is kept.

    A copy that lost that race is ``kept: false``, not a 409, which a host takes for a lost lease.
    """
    storage = require_store(store)
    claims = _worker_claims(authorization, job_id)
    try:
        outcome = await keep_chat_login(
            storage,
            job_id=job_id,
            **claims,
            runtime=body.runtime,
            content=body.content,
            base_digest=body.base_digest,
            signed_in_at=body.signed_in_at,
        )
    except ValueError as exc:
        raise typed_error(422, "kept_login_invalid", str(exc)) from None
    if outcome == "lease_lost":
        raise _lease_lost()
    if outcome == "not_subscription":
        raise typed_error(
            422,
            "kept_login_not_subscription",
            "This job does not run on that agent's subscription.",
        )
    return WorkerKeepLoginResponse(kept=outcome == "kept")


@router.get("", response_model=KeptSignInList)
async def list_kept_sign_ins(
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> KeptSignInList:
    """The agents whose sign-in this deployment keeps for the owner."""
    kept = await owner_kept_logins(require_store(store), user_id=user["user_id"])
    return KeptSignInList(kept=[KeptSignIn(**item) for item in kept])


@router.delete("/{runtime}", status_code=204)
async def forget_kept_sign_in(
    runtime: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> Response:
    """Forget the owner's kept sign-in to ``runtime``; chats holding it drop it at their next start."""
    if keepable_vendor(runtime) is None:
        raise HTTPException(status_code=404, detail="No sign-in of this agent is kept.")
    forgotten = await require_store(store).subscription_logins.forget_login(
        user_id=user["user_id"], runtime=runtime
    )
    if not forgotten:
        raise HTTPException(status_code=404, detail="No sign-in of this agent is kept.")
    return Response(status_code=204)


def _may_have_started(exc: SandboxManagerError) -> bool:
    """Whether a start that failed this way may leave a sandbox: sent, and not refused."""
    never_sent = isinstance(exc.__cause__, httpx.ConnectError | httpx.ConnectTimeout)
    return exc.unreadable or not (exc.answered or never_sent)


def _another_host_may_start(exc: SandboxManagerError) -> bool:
    """Whether what failed is this host's own trouble, and nothing started on it."""
    return not _may_have_started(exc) and (
        exc.credential_refused or exc.status_code == 429 or exc.status_code >= 500
    )


async def _start_on_a_host(
    storage: Storage, *, runtime: str, slot_id: str, rows: int, cols: int
) -> tuple[SandboxManagerClient, SignInScreen]:
    """Start a sign-in on the best host with a slot free that can: its manager and the session."""
    hosts, pinned, selected_versions, _ = await storage.host_pool.runner_pool()
    logins = storage.subscription_logins
    busy = False
    failure: SandboxManagerError | None = None
    for host, version in sign_in_host_candidates(
        hosts, runtime=runtime, pinned=pinned, selected_version=selected_versions.get(runtime)
    ):
        manager = sandbox_manager_for_host(host)
        if manager is None:
            continue
        if not await logins.hold_sign_in_slot(
            slot_id=slot_id, host=host["host"], max_s=SIGN_IN_SLOT_MAX_S
        ):
            busy = True
            continue
        try:
            asked = EphemeralSignInCreateRequest.model_construct(
                runtime_id=runtime, runtime_version=version, rows=rows, cols=cols
            )
            return manager, await manager.send(START_SIGN_IN, asked, reading=SignInScreen)
        except SandboxManagerError as exc:
            failure = exc
            # One that may have started keeps its slot until it expires.
            if not _may_have_started(exc):
                await logins.release_sign_in_slot(slot_id=slot_id)
            if not _another_host_may_start(exc):
                break
    if failure is not None:
        raise typed_error(
            sandbox_manager_status(failure), "subscription_sign_in_failed", failure.message
        )
    raise typed_error(
        503,
        "workspace_unavailable",
        "Every server is busy right now. Try again in a few minutes."
        if busy
        else "No online host is available to run this sign-in right now.",
    )


async def _remove_sandbox(logins: SubscriptionLoginRepository, binding: SignInBinding) -> None:
    """Remove a sign-in's sandbox, then give its slot back. Raises when the host does not say so."""
    try:
        await binding.sandbox_manager.send(
            CANCEL_SIGN_IN, NoFields(), reading=Unread, session_id=binding.session_id
        )
    except SandboxManagerError as exc:
        if exc.status_code != 404:
            raise
    PRE_TASK_SIGN_INS.removed(binding)
    await logins.release_sign_in_slot(slot_id=binding.slot_id)


async def _remove_ended_sandbox(
    logins: SubscriptionLoginRepository, binding: SignInBinding
) -> None:
    """Remove the sandbox of a sign-in that is over, and wait for it only so long.

    One that cannot be removed now goes at its own time limit, and its slot with it. It counts as
    one of its owner's until then.
    """

    async def remove() -> None:
        try:
            await _remove_sandbox(logins, binding)
        except SandboxManagerError:
            logger.warning(
                "agent_sign_in_sandbox_not_removed", extra={"session_id": binding.session_id}
            )

    await asyncio.wait({start_detached(remove())}, timeout=_REMOVAL_WAIT_S)


@router.post("/{runtime}/sign-in", response_model=PreTaskSignInSessionResponse)
async def start_pre_task_sign_in(
    runtime: str,
    body: PreTaskSignInCreateRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> PreTaskSignInSessionResponse:
    """Start a disposable CLI sign-in container so the owner can connect before sending a task.

    At the limit it takes the place of one of the owner's own, which a reloaded or closed page may
    have left behind.
    """
    if not keeps_sign_in(runtime):
        raise typed_error(
            404,
            "subscription_sign_in_unavailable",
            "This agent does not support signing in before starting a task.",
        )
    user_id = str(user["user_id"])
    storage = require_store(store)
    # It ends before the new one starts, also if that then fails: an account never has more sandboxes
    # than its limit, and with every server full the slot it gives back is the only one free.
    if (replaced := PRE_TASK_SIGN_INS.make_room(user_id)) is not None:
        with PRE_TASK_SIGN_INS.replacing(replaced), PRE_TASK_SIGN_INS.reserve(user_id):
            await _remove_ended_sandbox(storage.subscription_logins, replaced)
    with PRE_TASK_SIGN_INS.reserve(user_id):
        slot_id = "sslot_" + secrets.token_urlsafe(18)
        sandbox_manager, created = await _start_on_a_host(
            storage, runtime=runtime, slot_id=slot_id, rows=body.rows, cols=body.cols
        )
        session_id = created.id
        PRE_TASK_SIGN_INS.put(
            session_id=session_id,
            user_id=user_id,
            runtime=runtime,
            sandbox_manager=sandbox_manager,
            slot_id=slot_id,
        )
    return PreTaskSignInSessionResponse(
        id=session_id,
        runtime=runtime,
        state=created.state,
        rows=created.rows,
        cols=created.cols,
        last_seq=created.last_seq,
    )


@router.get("/{runtime}/sign-in/{session_id}/stream")
async def stream_pre_task_sign_in(
    runtime: str,
    session_id: str,
    request: Request,
    after: int = Query(0, ge=0, le=2**63 - 1),
    user: dict[str, Any] = Depends(require_agent_owner),
) -> StreamingResponse:
    """Stream the disposable CLI sign-in output as server-sent events."""
    user_id = str(user["user_id"])
    binding = PRE_TASK_SIGN_INS.require(session_id=session_id, user_id=user_id, runtime=runtime)
    slot = SIGN_IN_STREAM_SLOTS.acquire(user_id)
    try:
        upstream = await binding.sandbox_manager.open_stream(
            FOLLOW_SIGN_IN,
            TerminalFollowRequest.model_construct(after=after),
            session_id=session_id,
        )
    except SandboxManagerError as exc:
        slot.release()
        raise typed_error(
            sandbox_manager_status(exc), "subscription_sign_in_failed", exc.message
        ) from None
    except BaseException:
        slot.release()
        raise
    guard = sign_in_stream_guard(request, user_id)
    return StreamingResponse(
        slot.hold(relay_sign_in_stream(upstream, request, guard, binding)),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/{runtime}/sign-in/{session_id}/input", status_code=204)
async def send_pre_task_sign_in_input(
    runtime: str,
    session_id: str,
    body: PreTaskSignInInputRequest,
    user: dict[str, Any] = Depends(require_agent_owner),
) -> Response:
    """Send one base64-encoded input chunk to a running pre-task sign-in PTY."""
    binding = PRE_TASK_SIGN_INS.require(
        session_id=session_id, user_id=str(user["user_id"]), runtime=runtime
    )
    try:
        await binding.sandbox_manager.send(
            TYPE_INTO_SIGN_IN,
            TerminalInputRequest.model_construct(data=body.data),
            reading=Unread,
            session_id=session_id,
        )
    except SandboxManagerError as exc:
        raise typed_error(
            sandbox_manager_status(exc), "subscription_sign_in_failed", exc.message
        ) from None
    return Response(status_code=204)


@router.post(
    "/{runtime}/sign-in/{session_id}/complete",
    response_model=PreTaskSignInCompleteResponse,
)
async def complete_pre_task_sign_in(
    runtime: str,
    session_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> PreTaskSignInCompleteResponse:
    """Store the finished sign-in encrypted for future chats, then remove its sandbox.

    The sandbox keeps the login until it is stored, so a request whose answer was lost, or that
    failed on the way, is sent again.
    """
    user_id = str(user["user_id"])
    if PRE_TASK_SIGN_INS.was_kept(session_id=session_id, user_id=user_id, runtime=runtime):
        return PreTaskSignInCompleteResponse(kept=True)
    storage = require_store(store)
    logins = storage.subscription_logins
    binding = PRE_TASK_SIGN_INS.require(session_id=session_id, user_id=user_id, runtime=runtime)
    with binding.stores_login():
        try:
            harvested = await binding.sandbox_manager.send(
                HARVEST_SIGN_IN, NoFields(), reading=FinishedSignIn, session_id=session_id
            )
        except SandboxManagerError as exc:
            if PRE_TASK_SIGN_INS.was_kept(session_id=session_id, user_id=user_id, runtime=runtime):
                # Another request stored it meanwhile, and removed the sandbox.
                return PreTaskSignInCompleteResponse(kept=True)
            if exc.status_code == 404:
                PRE_TASK_SIGN_INS.finish(binding, kept=False)
                PRE_TASK_SIGN_INS.removed(binding)
                await logins.release_sign_in_slot(slot_id=binding.slot_id)
            raise typed_error(
                sandbox_manager_status(exc), "subscription_sign_in_failed", exc.message
            ) from None
        kept = False
        invalid = None
        if harvested.changed and harvested.content is not None:
            try:
                outcome = await keep_new_sign_in(
                    storage,
                    user_id=user_id,
                    job_id=None,
                    runtime=runtime,
                    content=harvested.content,
                )
                kept = outcome == "kept"
            except ValueError as exc:
                invalid = typed_error(422, "kept_login_invalid", str(exc))
    PRE_TASK_SIGN_INS.finish(binding, kept=kept)
    await _remove_ended_sandbox(logins, binding)
    if invalid is not None:
        raise invalid
    return PreTaskSignInCompleteResponse(kept=kept)


@router.delete("/{runtime}/sign-in/{session_id}", status_code=204)
async def cancel_pre_task_sign_in(
    runtime: str,
    session_id: str,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: Storage | None = Depends(get_storage),
) -> Response:
    """Cancel and destroy a disposable pre-task sign-in session."""
    binding = PRE_TASK_SIGN_INS.cancel(
        session_id=session_id, user_id=str(user["user_id"]), runtime=runtime
    )
    if binding is None:
        return Response(status_code=204)
    try:
        await _remove_sandbox(require_store(store).subscription_logins, binding)
    except SandboxManagerError as exc:
        raise typed_error(
            sandbox_manager_status(exc), "subscription_sign_in_failed", exc.message
        ) from None
    return Response(status_code=204)
