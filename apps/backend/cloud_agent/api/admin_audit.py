"""The admin audit trail (:mod:`cloud_agent.domain.audit`), read back for the Audit log page."""

from __future__ import annotations

from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

from fastapi import Depends, HTTPException, Query

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api.deps import get_required_storage
from cloud_agent.application.audit_view import audit_actor
from cloud_agent.domain.audit import (
    PEOPLE,
    AuditCategory,
    AuditKind,
    actions_in,
    audit_action,
)
from cloud_agent.domain.configuration import (
    WHAT_NAMES_ONE,
    DocumentName,
    names_one,
)
from cloud_agent.schemas._datetimes import (
    UtcDatetime,  # noqa: TC001 — FastAPI resolves this at runtime.
)
from cloud_agent.schemas.audit import (
    AdminAuditLogEntry,
    AdminAuditLogResponse,
    AuditedChange,
    AuditWriteFailures,
)
from cloud_agent.schemas.hosts import HOST_NAME_PATTERN
from cloud_agent_shared.storable_fields import NO_NUL_PATTERN, DbBigint

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

MAX_PAGE = 100

FAILURE_WINDOW = timedelta(days=7)

MAX_TEXT = 200


router = admin_router("/admin/agent/audit-log")


def _text(value: str | None) -> str | None:
    """A text filter as typed, or ``None`` for one left blank."""
    return (value or "").strip() or None


def _actions(category: AuditCategory | None, kind: AuditKind | None) -> tuple[str, ...]:
    """The actions two filters leave; none narrows nothing, and no match is a name no row has."""
    if category is None and kind is None:
        return ()
    return actions_in(category, kind) or ("",)


def _setting(
    document: DocumentName | None, host: str | None, allocation_id: str | None, key: str | None
) -> tuple[DocumentName, str | None, str] | None:
    """The setting to keep to, or ``None`` when none is asked for."""
    if not names_one(document, host=host, allocation_id=allocation_id):
        raise HTTPException(422, WHAT_NAMES_ONE)
    if document is None and key is None:
        return None
    if document is None or key is None:
        raise HTTPException(422, "Pass document and setting together.")
    return document, host or allocation_id, key


def _entry(row: dict[str, Any]) -> AdminAuditLogEntry:
    declared = audit_action(row["action"])
    return AdminAuditLogEntry(
        id=row["id"],
        action=row["action"],
        category=declared.category if declared is not None else None,
        kind=declared.kind if declared is not None else None,
        **audit_actor(row),
        admin_ip=row["admin_ip"],
        target_user_id=row.get("target_user_id"),
        subject_label=row.get("subject_label"),
        subject_deleted=bool(row.get("subject_deleted")),
        subject_erased=bool(row.get("subject_erased")),
        target_type=row["target_type"],
        target_id=row["target_id"],
        target_label=row.get("target_label"),
        details=row["details"],
        changes=[AuditedChange(**asdict(change)) for change in row["changes"]],
        success=row["success"],
        outcome=row["outcome"],
        result=row.get("result"),
        result_at=row.get("result_at"),
        progress_at=row.get("progress_at"),
        reason=row.get("reason"),
        created_at=row["created_at"],
    )


@router.get("", response_model=AdminAuditLogResponse)
async def list_admin_audit_log(
    category: AuditCategory | None = None,
    kind: AuditKind | None = Query(
        None,
        description=(
            "Only actions of this kind: ``change`` leaves out those that only opened someone's "
            "data, ``access``, and accounts changing themselves, ``self_service``."
        ),
    ),
    actors: Literal["people", "all"] = Query(
        "people",
        description=(
            "``people``: administrators' sessions, their named admin tokens and break-glass "
            "access. ``all`` adds services, the control plane's own policy and accounts "
            "changing themselves."
        ),
    ),
    user: str | None = Query(
        None, max_length=128, description="Only rows about this account or what it owns."
    ),
    target_type: str | None = Query(None, max_length=64),
    target_id: str | None = Query(None, max_length=512),
    document: DocumentName | None = Query(
        None, description="The document of the configuration that has ``setting``."
    ),
    setting: str | None = Query(
        None,
        min_length=1,
        max_length=128,
        pattern=NO_NUL_PATTERN,
        description=(
            "Only the saves that changed this setting, by its key: the records of "
            "``/admin/agent/configuration/history``. With ``actors=all`` they are all there."
        ),
    ),
    host: str | None = Query(
        None,
        max_length=253,
        pattern=HOST_NAME_PATTERN,
        description="The server whose own ``setting`` it is, with the document ``server``.",
    ),
    allocation_id: str | None = Query(
        None,
        min_length=1,
        max_length=128,
        pattern=NO_NUL_PATTERN,
        description="The allocation whose ``setting`` it is, with the document ``lease``.",
    ),
    action: str | None = Query(
        None,
        max_length=MAX_TEXT,
        description="Only this exact action, e.g. ``agent.runner_host.drain``.",
    ),
    actor: str | None = Query(
        None,
        max_length=MAX_TEXT,
        description="Only rows whose actor id or name contains this text.",
    ),
    target: str | None = Query(
        None,
        max_length=MAX_TEXT,
        description=(
            "Only rows whose target type, id or name, or the affected user's id or name, "
            "contains this text. ``target_type`` with ``target_id`` match one target exactly."
        ),
    ),
    q: str | None = Query(
        None,
        max_length=MAX_TEXT,
        description=(
            "Only rows that contain this text in the action, the actor, the target, the "
            "affected user, the caller's address, the reason or the details."
        ),
    ),
    since: UtcDatetime | None = Query(
        None, description="Only rows recorded at or after this instant (UTC when no zone is given)."
    ),
    until: UtcDatetime | None = Query(
        None, description="Only rows recorded before this instant (UTC when no zone is given)."
    ),
    before: DbBigint | None = Query(None, ge=1, description="Return entries older than this id."),
    limit: int = Query(50, ge=1, le=MAX_PAGE),
    store: Storage = Depends(get_required_storage),
) -> AdminAuditLogResponse:
    """Return recorded actions, newest first, a page at a time."""
    if (target_type is None) != (target_id is None):
        raise HTTPException(
            status_code=422, detail="Pass target_type and target_id together, or neither."
        )
    if since is not None and until is not None and since >= until:
        raise HTTPException(status_code=422, detail="since must be before until.")
    rows = await store.audit_log.list_admin_actions(
        actions=_actions(category, kind),
        actor_types=PEOPLE if actors == "people" else (),
        subject_user_id=user,
        target=(target_type, target_id) if target_type and target_id else None,
        setting=_setting(document, host, allocation_id, setting),
        action=_text(action),
        actor=_text(actor),
        target_text=_text(target),
        text=_text(q),
        since=since,
        until=until,
        before_id=before,
        # One more than asked for says whether an older page exists.
        limit=limit + 1,
    )
    page = rows[:limit]
    failures, latest = await store.audit_log.write_failures_since(
        datetime.now(UTC) - FAILURE_WINDOW
    )
    return AdminAuditLogResponse(
        entries=[_entry(row) for row in page],
        next_before=page[-1]["id"] if len(rows) > limit else None,
        write_failures=AuditWriteFailures(count=failures, latest_at=latest),
    )
