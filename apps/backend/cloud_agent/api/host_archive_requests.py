"""The one way a host reaches archive objects: requests the control plane signs for it.

A host holds no S3 credential. For each archive operation, its sandbox manager
asks through the host's archive relay, which adds the host's ``aht.``
credential, and receives a presigned request for exactly that operation on
exactly that object, valid for minutes. What a host may ask for, and what each
request may say, is :mod:`cloud_agent.sandbox_archive.archive_requests`; this
module authenticates the host, applies those rules to the whole batch, and
signs only a batch it allows in full.

A sibling of :mod:`cloud_agent.api.hosts`, under the same prefix and the same
credential: revoking or removing a host ends its archive access with
everything else, and there is no second secret to rotate.
"""

from __future__ import annotations

import asyncio
import logging
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Response

from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api.deps import get_storage
from cloud_agent.api.errors import typed_error
from cloud_agent.api.hosts import authenticate_host
from cloud_agent.sandbox_archive.archive_requests import (
    ArchiveRequestRefused,
    first_refusal,
    plan_operation,
)
from cloud_agent.sandbox_archive.archive_signer import (
    ArchiveSigner,
    ArchiveStorageUnavailable,
    ArchiveVersioningDisabled,
)
from cloud_agent.schemas.archive_requests import (
    ArchiveRequestsRequest,
    ArchiveRequestsResponse,
    PresignedArchiveRequest,
)
from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicyError

if TYPE_CHECKING:
    from cloud_agent.ports import HostPoolRepository
    from cloud_agent.sandbox_archive.archive_requests import PlannedOperation
    from cloud_agent_shared.sandbox_archive_settings import SandboxArchivePolicy

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/v1/agent/host", tags=["agent-hosts"], route_class=HostBodyLimitRoute)

_SIGNER = ArchiveSigner()


def get_archive_signer() -> ArchiveSigner:
    """The process's signer, which keeps one SDK client and the versioning answer."""
    return _SIGNER


class _ArchiveStorage(Protocol):
    """The capability this module's handler reaches the store for."""

    host_pool: HostPoolRepository


def _refused(host: str, action: str, key: str, reason: str) -> None:
    """Log one refused operation; the batch it came in is refused whole."""
    logger.warning(
        "archive_request_refused",
        extra={
            "event": "archive_request_refused",
            "host": host,
            "action": action,
            "key": key,
            "reason": reason,
        },
    )


def _plan(
    host: str, body: ArchiveRequestsRequest, policy: SandboxArchivePolicy
) -> list[PlannedOperation]:
    planned = []
    for index, operation in enumerate(body.operations):
        try:
            planned.append(plan_operation(operation, policy))
        except ArchiveRequestRefused as exc:
            _refused(host, operation.action, operation.key, exc.reason)
            raise typed_error(
                403, "archive_request_refused", f"Operation {index} was refused: {exc.reason}."
            ) from None
    return planned


async def _current_policy(store: _ArchiveStorage, bucket: str) -> SandboxArchivePolicy:
    try:
        policy = await store.host_pool.sandbox_archive_policy()
    except SandboxArchivePolicyError:
        raise typed_error(
            503, "archive_policy_unreadable", "The stored archive policy cannot be read."
        ) from None
    if not policy.enabled:
        raise typed_error(409, "archives_disabled", "Sandbox archives are disabled.")
    if bucket != policy.bucket:
        # The host's receipts name the bucket it asked for. Signing for this
        # policy's would store objects where those receipts do not say. An
        # older revision in the same bucket is signed as it is.
        raise typed_error(
            409, "archive_policy_changed", "The archive policy now names another bucket."
        )
    return policy


@router.post("/archive-requests", response_model=ArchiveRequestsResponse)
async def sign_archive_requests(
    body: ArchiveRequestsRequest,
    response: Response,
    host: dict[str, Any] = Depends(authenticate_host),
    store: _ArchiveStorage | None = Depends(get_storage),
    signer: ArchiveSigner = Depends(get_archive_signer),
) -> ArchiveRequestsResponse:
    """Sign each operation for the authenticated host, or refuse the batch.

    Every operation is checked against its key and the policy, then against
    what this host holds now; the first that fails is logged and refuses the
    whole batch with 403, and nothing is signed. A write that could replace a
    stored version needs bucket versioning, which is confirmed here rather
    than by the host.
    """
    if store is None:
        # Host authentication has refused already; this names the type.
        raise HTTPException(503, "Agent jobs are not configured for this deployment.")
    name = str(host["host"])
    policy = await _current_policy(store, body.bucket)
    planned = _plan(name, body, policy)
    refused = await first_refusal(store.host_pool, name, planned)
    if refused is not None:
        operation, reason = refused
        _refused(name, operation.action, operation.target.key, reason)
        raise typed_error(403, "archive_request_refused", f"Refused: {reason}.")
    try:
        if any(operation.signing.needs_versioning for operation in planned):
            await asyncio.to_thread(signer.require_versioning, policy)
        signed = await asyncio.to_thread(
            lambda: [signer.sign(policy, operation.signing) for operation in planned]
        )
    except ArchiveVersioningDisabled:
        raise typed_error(
            409,
            "archive_versioning_disabled",
            "The archive bucket must keep object versions before archives are written.",
        ) from None
    except ArchiveStorageUnavailable as exc:
        logger.warning(
            "archive_request_signing_failed",
            extra={"event": "archive_request_signing_failed", "host": name, "error": str(exc)},
        )
        raise typed_error(
            503, "archive_storage_unavailable", "The archive bucket cannot be reached."
        ) from None
    # Each URL is a capability for its object until it expires.
    response.headers["Cache-Control"] = "no-store"
    return ArchiveRequestsResponse(
        requests=[
            PresignedArchiveRequest(
                method=item.method,
                url=item.url,
                headers=item.headers,
                expires_in=item.expires_in,
            )
            for item in signed
        ]
    )
