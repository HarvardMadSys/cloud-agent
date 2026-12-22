"""Named admin tokens, as Admin → Settings → Admin tokens reads and creates them."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cloud_agent.domain.admin_tokens import (
    DEFAULT_EXPIRY_DAYS,
    MAX_EXPIRY_DAYS,
    MAX_NAME_CHARS,
    MAX_PURPOSE_CHARS,
    NAME_PATTERN,
)

AdminTokenScopeName = Literal["read", "deploy", "servers"]


class AdminTokenOwner(BaseModel):
    """The administrator a token belongs to."""

    account_id: str
    label: str | None = Field(None, description="The owner's name, as the Audit log gives it.")
    deleted: bool = Field(
        False, description="The owner's account has been closed (or erased since)."
    )


class AdminTokenEntry(BaseModel):
    """One named admin token. Never its secret, which is shown only when it is created."""

    id: str
    name: str
    purpose: str
    scope: AdminTokenScopeName = Field(
        description=(
            "``read`` reads the admin API except accounts, account mail, admin tokens, "
            "pgAdmin, conversations and sandbox trajectories; ``deploy`` also pauses and "
            "resumes new work on a server; ``servers`` also manages servers."
        )
    )
    owner: AdminTokenOwner
    created_at: datetime
    created_by: str = Field(description="Who created it, as the audit trail names actors.")
    expires_at: datetime
    revoked_at: datetime | None = None
    revoked_by: str | None = None
    last_used_at: datetime | None = None
    last_used_ip: str | None = Field(None, description="Where it was last used from, best effort.")
    state: Literal["active", "expired", "revoked", "key_rotated", "owner_not_admin"] | None = Field(
        description=(
            "``active`` works; ``expired`` and ``revoked`` are refused; ``key_rotated`` is "
            "refused because it was made before ``AGENT_LOCAL_SESSION_SECRET`` was rotated; "
            "``owner_not_admin`` is refused while its owner holds no administrator access. "
            "Null when the owner's access could not be read."
        )
    )


class AdminTokenListResponse(BaseModel):
    """Every named admin token, newest first, revoked and expired ones included."""

    tokens: list[AdminTokenEntry]
    default_expiry_days: int = DEFAULT_EXPIRY_DAYS
    max_expiry_days: int = MAX_EXPIRY_DAYS


class AdminTokenCreateRequest(BaseModel):
    """A new named admin token."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_CHARS, pattern=NAME_PATTERN)
    purpose: str = Field(min_length=1, max_length=MAX_PURPOSE_CHARS)
    scope: AdminTokenScopeName
    expires_in_days: int = Field(DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    owner_account_id: str | None = Field(
        None,
        max_length=64,
        description=(
            "Only with the deployment's recovery token, which belongs to no account: the "
            "administrator who will own the token. An administrator's own tokens are theirs."
        ),
    )

    @field_validator("purpose")
    @classmethod
    def _purpose_has_text(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Say what the token is for.")
        return value


class CreatedAdminTokenResponse(BaseModel):
    """A new token and its secret. No other answer carries the secret."""

    token: AdminTokenEntry
    secret: str = Field(description="The token itself. Store it now: it is not shown again.")
