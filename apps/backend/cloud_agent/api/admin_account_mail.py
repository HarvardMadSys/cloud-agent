"""Administrator mail to accounts: ``/v1/admin/account-mail`` (local mode).

Adapted from HybridInference ``routers/admin/broadcast.py`` at
``8b49872d1dcbed5c4bc8132b026b6740c3437aa7`` (MIT License, Copyright (c)
2026 Harvard SEAS): preview the audience and the message, send it to
yourself as a test, create it (now or at a time), list it, read each
recipient's outcome, and cancel it while it waits. The audience is chosen
by account state and Agent application state, and only verified addresses
receive it; see :mod:`cloud_agent.accounts.broadcast`.
"""

from __future__ import annotations

import secrets
from datetime import MINYEAR, UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Request

from cloud_agent.accounts.broadcast import RenderedBroadcast, broadcast_mail, render_broadcast
from cloud_agent.accounts.delivery import delivery_refusal
from cloud_agent.api._local_auth import (
    LocalAuthRoute,
    account_mailer,
    local_accounts,
    require_json,
)
from cloud_agent.api.deps import get_client_ip, verify_admin_access
from cloud_agent.api.errors import typed_error
from cloud_agent.schemas.accounts import (
    SCHEDULED_TOO_LATE,
    BroadcastDetailResponse,
    BroadcastEntry,
    BroadcastPreviewRequest,
    BroadcastPreviewResponse,
    BroadcastRecipientEntry,
    BroadcastsResponse,
    CreateBroadcastRequest,
    OkResponse,
)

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


#: What a preview says when sending would answer 503: the same condition as
#: :func:`_require_mail`, which needs a transport and nothing else, since an
#: announcement carries no sign-in link.
NO_TRANSPORT = (
    "Account mail is not configured, so this message cannot be sent, scheduled or tested. "
    "Set up account email under Admin → Settings → Accounts."
)


def _require_mail(request: Request) -> None:
    if not account_mailer(request).configured:
        raise typed_error(503, "email_unavailable", "Account mail is not configured.")


def _require_deliverable(rendered: RenderedBroadcast) -> None:
    """Refuse what the selected transport would refuse for every recipient."""
    problem = delivery_refusal(broadcast_mail(rendered, to="preview@invalid"))
    if problem is not None:
        raise typed_error(422, "undeliverable_message", problem)


#: How long ago a ``scheduled_at`` may be: the skew between the browser's
#: clock and this server's, and the time spent confirming.
SCHEDULE_GRACE = timedelta(minutes=1)


def _require_to_come(scheduled_at: datetime | None) -> None:
    """Refuse a time already past: the next pass would send it at once, not then."""
    if scheduled_at is None:
        return
    try:
        # A time without an offset is this server's local time, as the store reads it.
        passed = scheduled_at.astimezone(UTC) < datetime.now(UTC) - SCHEDULE_GRACE
    except (OverflowError, ValueError):
        # Too near an end of what a datetime holds to convert. An offset is
        # less than a day, so the time is in the year 1, long past, or in the
        # year 9999. CreateBroadcastRequest refuses one at that far end before
        # the route runs; a caller whose model lets one through is refused
        # here, as later than the store can hold, not as past.
        if scheduled_at.year != MINYEAR:
            raise typed_error(422, "scheduled_too_late", SCHEDULED_TOO_LATE) from None
        passed = True
    if passed:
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
    count = await local_accounts(request).broadcast_audience(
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
    )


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
    account = await local_accounts(request).get_account(account_id) if account_id else None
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


@router.post(
    "", response_model=BroadcastEntry, status_code=201, dependencies=[Depends(require_json)]
)
async def create(
    body: CreateBroadcastRequest,
    request: Request,
    background: BackgroundTasks,
    admin: str = Depends(verify_admin_access),
) -> BroadcastEntry:
    """Fix the recipients now and send at ``scheduled_at``, or within the next pass."""
    _require_mail(request)
    rendered = _render(body)
    _require_deliverable(rendered)
    _require_to_come(body.scheduled_at)
    accounts = local_accounts(request)
    broadcast_id = secrets.token_hex(16)
    await accounts.create_broadcast(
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
    )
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
    rows, total = await local_accounts(request).list_broadcasts(limit=limit, offset=offset)
    return BroadcastsResponse(broadcasts=[BroadcastEntry(**row) for row in rows], total=total)


@router.get("/{broadcast_id}", response_model=BroadcastDetailResponse)
async def detail(
    broadcast_id: str,
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0, le=1_000_000),
    _admin: str = Depends(verify_admin_access),
) -> BroadcastDetailResponse:
    """One broadcast and each recipient's outcome."""
    found = await local_accounts(request).broadcast_detail(
        broadcast_id=broadcast_id, limit=limit, offset=offset
    )
    if found is None:
        raise typed_error(404, "not_found", "No such message.")
    row, recipients, total = found
    return BroadcastDetailResponse(
        broadcast=BroadcastEntry(**row),
        recipients=[BroadcastRecipientEntry(**recipient) for recipient in recipients],
        total_recipients=total,
    )


@router.delete("/{broadcast_id}", response_model=OkResponse)
async def cancel(
    broadcast_id: str, request: Request, admin: str = Depends(verify_admin_access)
) -> OkResponse:
    """Cancel a message that is still waiting to be sent."""
    status = await local_accounts(request).cancel_broadcast(
        broadcast_id=broadcast_id, actor_id=admin, admin_ip=get_client_ip(request)
    )
    if status is None:
        raise typed_error(404, "not_found", "No such message.")
    if status != "cancelled":
        raise typed_error(409, "not_cancellable", f"A {status} message cannot be cancelled.")
    return OkResponse()


__all__ = ["router"]
