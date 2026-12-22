"""Named admin tokens: ``/admin/agent/admin-tokens``.

An administrator creates a token for automation that calls the admin API,
with a name, a purpose, a scope and an expiry, and is its owner. The secret is
in the answer that creates it and nowhere else: the database keeps only its
keyed hash, and the fingerprint of the key that hash was made with, so a
token made before ``AGENT_LOCAL_SESSION_SECRET`` was rotated is listed as
``key_rotated``. Revoking a token refuses its next request. Revoked and
expired tokens stay listed. Creating and revoking each write an audit row in
the same transaction as the change, and fail with 500
``admin_token_audit_failed``, changing nothing, when it cannot be written.

Managing tokens needs a person: an administrator's session, or the
deployment's recovery ``ADMIN_TOKEN``, which belongs to no account and so
names the administrator who will own a token it creates. No named token
reaches these routes (:data:`cloud_agent.domain.admin_tokens.NEVER`).
"""

from __future__ import annotations

from typing import Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Path, Request, Response

from cloud_agent.accounts.tokens import (
    admin_token_hash,
    admin_token_key_fingerprint,
    new_account_id,
    new_admin_token,
)
from cloud_agent.api.deps import (
    get_client_ip,
    get_owner_directory,
    get_storage,
    require_store,
    resolve_agent_access,
    verify_admin_access,
)
from cloud_agent.api.errors import typed_error
from cloud_agent.domain.admin_tokens import SHARED_ADMIN_TOKEN_ACTOR, AdminTokenState
from cloud_agent.domain.audit import actor_account_id
from cloud_agent.ports.admin_tokens import (
    AdminTokenAuditFailed,
    AdminTokenNameTaken,
    AdminTokenRepository,
)
from cloud_agent.schemas.admin_tokens import (
    AdminTokenCreateRequest,
    AdminTokenEntry,
    AdminTokenListResponse,
    AdminTokenOwner,
    CreatedAdminTokenResponse,
)


class _Storage(Protocol):
    admin_tokens: AdminTokenRepository


def get_admin_tokens(store: _Storage | None = Depends(get_storage)) -> AdminTokenRepository:
    """Expose only the admin tokens to these routes."""
    return require_store(store).admin_tokens


def _no_store(response: Response) -> None:
    """A token list is current-state information; never serve it from a cache."""
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/admin/agent/admin-tokens",
    tags=["admin-tokens"],
    dependencies=[Depends(_no_store), Depends(verify_admin_access)],
)


async def _is_admin(owners: Any, account_id: str) -> bool | None:
    """Whether the account holds ``agent.admin`` now; ``None`` when that cannot be read."""
    try:
        decision = await resolve_agent_access(owners, account_id)
    except Exception:
        return None
    return decision.permits("agent.admin")


def _state(row: dict[str, Any], owner_is_admin: bool | None, key: bytes) -> AdminTokenState | None:
    """Whether the token works now, and if not, why; ``None`` when that cannot be read."""
    if row["revoked_at"] is not None:
        return "revoked"
    if row["expires_at"] <= row["now"]:
        return "expired"
    if bytes(row["key_fingerprint"]) != key:
        # Its hash was made under the key before AGENT_LOCAL_SESSION_SECRET
        # was rotated: no request can present it any more.
        return "key_rotated"
    if owner_is_admin is None:
        return None
    return "active" if owner_is_admin else "owner_not_admin"


def _entry(row: dict[str, Any], owner_is_admin: bool | None, key: bytes) -> AdminTokenEntry:
    return AdminTokenEntry(
        id=row["id"],
        name=row["name"],
        purpose=row["purpose"],
        scope=row["scope"],
        owner=AdminTokenOwner(
            account_id=row["owner_account_id"],
            label=row.get("owner_label"),
            deleted=bool(row.get("owner_deleted")),
        ),
        created_at=row["created_at"],
        created_by=row["created_by"],
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
        revoked_by=row["revoked_by"],
        last_used_at=row["last_used_at"],
        last_used_ip=row["last_used_ip"],
        state=_state(row, owner_is_admin, key),
    )


def _audit_failed(what_happened: str) -> HTTPException:
    """A change undone because its audit row could not be written."""
    return typed_error(
        500,
        "admin_token_audit_failed",
        f"{what_happened}: its audit record could not be written. Try again, and if it "
        "fails again, check the control plane's logs.",
    )


@router.get("", response_model=AdminTokenListResponse)
async def list_admin_tokens(
    owners: Any = Depends(get_owner_directory),
    tokens: AdminTokenRepository = Depends(get_admin_tokens),
) -> AdminTokenListResponse:
    """Every named admin token, newest first, with whether each works now."""
    rows = await tokens.list_tokens()
    admins = {
        owner: await _is_admin(owners, owner) for owner in {row["owner_account_id"] for row in rows}
    }
    key = admin_token_key_fingerprint()
    return AdminTokenListResponse(
        tokens=[_entry(row, admins[row["owner_account_id"]], key) for row in rows]
    )


def _owner(actor: str, body: AdminTokenCreateRequest) -> str:
    """The administrator who will own the token: the session's own account, or the one named."""
    account = actor_account_id(actor)
    if account is not None:
        if body.owner_account_id not in (None, account):
            raise typed_error(
                422, "admin_token_owner", "A token you create is yours: leave out its owner."
            )
        return account
    if actor == SHARED_ADMIN_TOKEN_ACTOR and body.owner_account_id:
        return body.owner_account_id
    raise typed_error(
        422,
        "admin_token_owner",
        "The recovery token belongs to no account: name the administrator who will own the token.",
    )


@router.post("", response_model=CreatedAdminTokenResponse, status_code=201)
async def create_admin_token(
    body: AdminTokenCreateRequest,
    request: Request,
    actor: str = Depends(verify_admin_access),
    owners: Any = Depends(get_owner_directory),
    tokens: AdminTokenRepository = Depends(get_admin_tokens),
) -> CreatedAdminTokenResponse:
    """Create a named admin token. Its secret is in this answer and no other."""
    owner = _owner(actor, body)
    if not (await resolve_agent_access(owners, owner)).permits("agent.admin"):
        raise typed_error(
            409, "admin_token_owner_not_admin", "A token's owner must be an administrator."
        )
    secret = new_admin_token()
    token_hash = admin_token_hash(secret)
    if token_hash is None:  # pragma: no cover - a token just minted has the shape
        raise RuntimeError("a new admin token does not have the admin token's shape")
    key = admin_token_key_fingerprint()
    try:
        row = await tokens.create_token(
            token_id=f"atk_{new_account_id()}",
            name=body.name,
            purpose=body.purpose,
            scope=body.scope,
            owner_account_id=owner,
            token_hash=token_hash,
            key_fingerprint=key,
            expires_in_days=body.expires_in_days,
            actor_id=actor,
            admin_ip=get_client_ip(request),
        )
    except AdminTokenNameTaken:
        raise typed_error(
            409,
            "admin_token_name_taken",
            f"A token named {body.name} is still in use. Choose another name, or revoke it first.",
        ) from None
    except AdminTokenAuditFailed:
        raise _audit_failed("The token was not created") from None
    return CreatedAdminTokenResponse(token=_entry(row, True, key), secret=secret)


@router.post("/{token_id}/revoke", response_model=AdminTokenEntry)
async def revoke_admin_token(
    request: Request,
    token_id: str = Path(max_length=64),
    actor: str = Depends(verify_admin_access),
    owners: Any = Depends(get_owner_directory),
    tokens: AdminTokenRepository = Depends(get_admin_tokens),
) -> AdminTokenEntry:
    """Revoke a token: its next request is refused. Revoking it again changes nothing."""
    try:
        row = await tokens.revoke_token(
            token_id=token_id, actor_id=actor, admin_ip=get_client_ip(request)
        )
    except AdminTokenAuditFailed:
        raise _audit_failed("The token was not revoked") from None
    if row is None:
        raise typed_error(404, "not_found", "No such admin token.")
    return _entry(
        row, await _is_admin(owners, row["owner_account_id"]), admin_token_key_fingerprint()
    )
