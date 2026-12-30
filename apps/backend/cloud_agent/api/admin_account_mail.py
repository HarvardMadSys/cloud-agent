"""Administrator mail to accounts: ``/v1/admin/account-mail``.

Adapted from HybridInference ``routers/admin/broadcast.py`` at
``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License, Copyright (c)
2026 Harvard SEAS). Only verified addresses receive it; see
:mod:`cloud_agent.accounts.broadcast`.
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from cloud_agent.accounts.broadcast import RenderedBroadcast, broadcast_mail, render_broadcast
from cloud_agent.accounts.delivery import delivery_refusal, mail_sender
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    account_mailer,
    require_json,
    required_storage,
)
from cloud_agent.api.deps import get_client_ip, verify_admin_access
from cloud_agent.api.errors import typed_error
from cloud_agent.schemas.accounts import (
    AudienceCount,
    AudienceResponse,
    BroadcastDetailResponse,
    BroadcastEntry,
    BroadcastPreviewRequest,
    BroadcastPreviewResponse,
    BroadcastRecipientEntry,
    BroadcastsResponse,
    CreateBroadcastRequest,
    OkResponse,
)

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

router = APIRouter(
    prefix="/v1/admin/account-mail",
    tags=["admin-accounts"],
    route_class=LocalAuthRoute,
)


def _render(body: BroadcastPreviewRequest) -> RenderedBroadcast:
    try:
        return render_broadcast(
            template_key=body.template_key,
            template_vars=body.template_vars,
            subject=body.subject,
            body_markdown=body.body_markdown,
        )
    except ValueError as exc:
        raise typed_error(422, "invalid_message", str(exc)) from None


#: What a preview says when sending would answer 503 (:func:`_require_mail`).
NO_TRANSPORT = (
    "Account mail is not configured, so this message cannot be sent, scheduled or tested. "
    "Set up account email under Admin → Settings → Email and SMS."
)


def _require_mail(request: Request) -> None:
    if not account_mailer(request).configured:
        raise typed_error(503, "email_unavailable", "Account mail is not configured.")


def _require_deliverable(rendered: RenderedBroadcast) -> None:
    """Refuse what the selected transport would refuse for every recipient."""
    problem = delivery_refusal(broadcast_mail(rendered, to="preview@invalid"))
    if problem is not None:
        raise typed_error(422, "undeliverable_message", problem)


#: The skew between the browser's clock and this server's, and the time spent confirming.
SCHEDULE_GRACE = timedelta(minutes=1)


def _require_to_come(body: CreateBroadcastRequest) -> None:
    """Refuse a time already past: the next pass would send it at once, not then."""
    scheduled_at = body.scheduled_at
    if scheduled_at is not None and scheduled_at < datetime.now(UTC) - SCHEDULE_GRACE:
        raise typed_error(
            422,
            "scheduled_in_past",
            "Choose a time in the future, or leave Send at empty to send now.",
        )


@router.post(
    "/preview", response_model=BroadcastPreviewResponse, dependencies=[Depends(require_json)]
)
async def preview(
    body: BroadcastPreviewRequest, request: Request, _admin: str = Depends(verify_admin_access)
) -> BroadcastPreviewResponse:
    """How many accounts it would reach now, and the rendered message; sends nothing."""
    rendered = _render(body)
    count = await required_storage(request).local_accounts.broadcast_audience(
        statuses=list(body.target_statuses), admissions=list(body.target_admissions)
    )
    return BroadcastPreviewResponse(
        recipient_count=count,
        subject=rendered.subject,
        html=rendered.html,
        text=rendered.text,
        delivery_problem=(
            delivery_refusal(broadcast_mail(rendered, to="preview@invalid"))
            if account_mailer(request).configured
            else NO_TRANSPORT
        ),
        sender=mail_sender(),
    )


@router.get("/audience", response_model=AudienceResponse)
async def audience(
    request: Request, _admin: str = Depends(verify_admin_access)
) -> AudienceResponse:
    """How many accounts each choice of state and access would reach now."""
    rows = await required_storage(request).local_accounts.broadcast_audience_counts()
    return AudienceResponse(counts=[AudienceCount(**row) for row in rows])


@router.post("/test", response_model=OkResponse, dependencies=[Depends(require_json)])
async def send_test(
    body: BroadcastPreviewRequest,
    request: Request,
    admin: str = Depends(verify_admin_access),
) -> OkResponse:
    """Send the message to the requesting administrator's own verified address only."""
    _require_mail(request)
    rendered = _render(body)
    _require_deliverable(rendered)
    account_id = admin.removeprefix("admin:") if admin.startswith("admin:") else None
    account = (
        await required_storage(request).local_accounts.get_account(account_id)
        if account_id
        else None
    )
    if account is None or not (account.email and account.email_verified):
        raise typed_error(
            400,
            "no_address",
            "Your account has no verified email address to send a test to.",
        )
    sent = await account_mailer(request).send(
        broadcast_mail(rendered, to=account.email, subject=f"[TEST] {rendered.subject}")
    )
    if not sent:
        raise typed_error(502, "send_failed", "The test message was not accepted for delivery.")
    return OkResponse()


def _asked(
    subject: str,
    text: str,
    template_key: str | None,
    statuses: list[str],
    admissions: list[str],
    scheduled_at: datetime | None,
) -> tuple[object, ...]:
    """What makes two requests the same message. The HTML follows from these and the release."""
    return subject, text, template_key, set(statuses), set(admissions), scheduled_at


async def _already_created(
    store: Storage, body: CreateBroadcastRequest, rendered: RenderedBroadcast
) -> dict[str, Any] | None:
    """The message an earlier request with this key created, or ``None``."""
    if body.request_key is None:
        return None
    found = await store.local_accounts.broadcast_of_request(body.request_key)
    if found is None:
        return None
    row, text = found
    if _asked(
        row["subject"],
        text,
        row["template_key"],
        row["target_statuses"],
        row["target_admissions"],
        row["scheduled_at"],
    ) != _asked(
        rendered.subject,
        rendered.text,
        body.template_key,
        list(body.target_statuses),
        list(body.target_admissions),
        body.scheduled_at,
    ):
        raise typed_error(
            409,
            "request_key_reused",
            "This announcement was already accepted, with other content than now.",
        )
    return row


@router.post(
    "", response_model=BroadcastEntry, status_code=201, dependencies=[Depends(require_json)]
)
async def create(
    body: CreateBroadcastRequest,
    request: Request,
    background: BackgroundTasks,
    admin: str = Depends(verify_admin_access),
) -> BroadcastEntry:
    """Fix the recipients now and send at ``scheduled_at``, or within the next pass.

    A ``request_key`` that is known answers with its message as it stands now, before
    anything that would refuse a new one: its time may have passed since.
    """
    rendered = _render(body)
    store = required_storage(request)
    accounts = store.local_accounts
    if (existing := await _already_created(store, body, rendered)) is not None:
        return BroadcastEntry(**existing)
    if body.repeat_only:
        raise typed_error(404, "not_created", "No earlier request created this announcement.")
    _require_mail(request)
    _require_deliverable(rendered)
    _require_to_come(body)
    broadcast_id = secrets.token_hex(16)
    count = await accounts.create_broadcast(
        broadcast_id=broadcast_id,
        subject=rendered.subject,
        body_html=rendered.html,
        body_text=rendered.text,
        template_key=body.template_key,
        statuses=list(body.target_statuses),
        admissions=list(body.target_admissions),
        scheduled_at=body.scheduled_at,
        created_by=admin,
        admin_ip=get_client_ip(request),
        request_key=body.request_key,
    )
    if count is None:
        # Another request with this key created it since the look above.
        existing = await _already_created(store, body, rendered)
        assert existing is not None
        return BroadcastEntry(**existing)
    detail = await accounts.broadcast_detail(broadcast_id=broadcast_id, limit=1, offset=0)
    assert detail is not None
    return BroadcastEntry(**detail[0])


@router.get("", response_model=BroadcastsResponse)
async def list_all(
    request: Request,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
    _admin: str = Depends(verify_admin_access),
) -> BroadcastsResponse:
    """Every broadcast, newest first."""
    rows, total = await required_storage(request).local_accounts.list_broadcasts(
        limit=limit, offset=offset
    )
    return BroadcastsResponse(broadcasts=[BroadcastEntry(**row) for row in rows], total=total)


@router.get("/{broadcast_id}", response_model=BroadcastDetailResponse)
async def detail(
    broadcast_id: str,
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=1_000_000),
    _admin: str = Depends(verify_admin_access),
) -> BroadcastDetailResponse:
    """One broadcast, its text and each recipient's outcome."""
    found = await required_storage(request).local_accounts.broadcast_detail(
        broadcast_id=broadcast_id, limit=limit, offset=offset
    )
    if found is None:
        raise typed_error(404, "not_found", "No such message.")
    row, recipients, total = found
    return BroadcastDetailResponse(
        broadcast=BroadcastEntry(**row),
        html=row["body_html"],
        text=row["body_text"],
        recipients=[BroadcastRecipientEntry(**recipient) for recipient in recipients],
        total_recipients=total,
    )


@router.delete("/{broadcast_id}", response_model=OkResponse)
async def cancel(
    broadcast_id: str, request: Request, admin: str = Depends(verify_admin_access)
) -> OkResponse:
    """Cancel a message that is still waiting to be sent."""
    status = await required_storage(request).local_accounts.cancel_broadcast(
        broadcast_id=broadcast_id, actor_id=admin, admin_ip=get_client_ip(request)
    )
    if status is None:
        raise typed_error(404, "not_found", "No such message.")
    if status != "cancelled":
        raise typed_error(409, "not_cancellable", f"A {status} message cannot be cancelled.")
    return OkResponse()
