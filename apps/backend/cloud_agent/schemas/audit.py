"""Administrative audit-trail response models."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Any, Literal

from pydantic import BaseModel, Field

AuditCategoryName = Literal[
    "accounts",
    "settings",
    "servers",
    "sandboxes",
    "measurements",
    "sensitive_access",
    "access_control",
    "admin_access",
]
AuditActorType = Literal[
    "admin", "named_token", "break_glass", "service", "system", "user", "anonymous"
]


class AuditActorToken(BaseModel):
    """The named admin token behind a ``named_token`` actor, whose label is the owner's name."""

    id: str
    name: str | None = Field(None, description="The token's name; null if it cannot be found.")
    owner_account_id: str | None = Field(
        None, description="The administrator who owns it; null if it cannot be found."
    )


class AdminAuditActor(BaseModel):
    """Who acted, as a recorded row and the present state of the account tell it."""

    actor_id: str | None = Field(
        None, description="``admin:<account id>``, ``token:<token id>``, ``admin-token`` ..."
    )
    actor_type: AuditActorType = Field(
        description="``break_glass`` is access belonging to no account, such as ADMIN_TOKEN."
    )
    actor_account_id: str | None = Field(
        None, description="The acting account, for ``admin`` and ``user`` actors."
    )
    actor_label: str | None = Field(
        None, description="The acting account's name when the row was written."
    )
    actor_deleted: bool = Field(False, description="The acting account has since been deleted.")
    actor_erased: bool = Field(
        False,
        description="The acting account has since been erased; ``actor_deleted`` is then true too.",
    )
    actor_token: AuditActorToken | None = Field(
        None, description="The named admin token that acted, for ``named_token`` actors."
    )


class AuditedChange(BaseModel):
    """A field that a recorded action changed."""

    key: str
    has_previous: bool = Field(description="A row of an earlier release may not say it.")
    previous: Any
    value: Any
    secret: bool = Field(description="Then the values say only whether there was one.")


class AdminAuditLogEntry(AdminAuditActor):
    """One recorded action, as the Audit log page shows it."""

    id: int
    action: str = Field(description="Dotted action name, e.g. ``agent.runner_host.drain``.")
    category: AuditCategoryName | None = Field(
        None, description="The Audit log filter this action falls under, or null for none."
    )
    kind: Literal["change", "access", "self_service"] | None = Field(
        None,
        description="Changed the platform or someone else's data, opened it, or changed oneself.",
    )
    admin_ip: str = Field(description="The caller's address, best effort.")
    target_user_id: str | None = Field(
        None, description="The user affected: the account acted on, or the owner of what was."
    )
    subject_label: str | None = Field(
        None, description="The affected user's name when the row was written."
    )
    subject_deleted: bool = Field(False, description="The affected user has since been deleted.")
    subject_erased: bool = Field(
        False, description="Since erased; ``subject_deleted`` is then true too."
    )
    target_type: str = Field(
        description="What was acted on: ``account``, ``host``, ``sandbox`` ..."
    )
    target_id: str = Field(description="Its id: an account id, a host name, a sandbox id ...")
    target_label: str | None = Field(None, description="Its name when the row was written.")
    details: dict[str, Any] | None = None
    changes: list[AuditedChange] = Field(
        default_factory=list,
        description="What ``details`` say was changed, whichever release wrote them.",
    )
    success: bool
    outcome: Literal["applied", "requested", "refused", "failed", "replayed"] = Field(
        description="``requested`` runs later; ``refused`` and ``replayed`` changed nothing."
    )
    result: Literal["applied", "failed", "cancelled", "unrecorded"] | None = Field(
        None,
        description=(
            "A ``requested`` row's final result; null while it still runs. ``unrecorded``: its "
            "operation was removed with its server, and what came of it was not kept."
        ),
    )
    result_at: datetime | None = None
    progress_at: datetime | None = Field(
        None,
        description="When a requested operation with no result yet last changed; null otherwise.",
    )
    reason: str | None = Field(None, description="Why, in the administrator's words.")
    created_at: datetime


class AuditWriteFailures(BaseModel):
    """Audit writes that failed recently. Recording never fails the action itself."""

    count: int = Field(description="Failed writes in the last seven days.")
    latest_at: datetime | None = None


class AdminAuditLogResponse(BaseModel):
    """A page of the admin audit trail, newest first."""

    entries: list[AdminAuditLogEntry]
    next_before: int | None = Field(
        None, description="Pass as ``before`` for the next, older page; null when there is none."
    )
    write_failures: AuditWriteFailures = Field(default_factory=lambda: AuditWriteFailures(count=0))
