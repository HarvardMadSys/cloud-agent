"""Sensitive request policy shared by compute-management API routes."""

from __future__ import annotations

from typing import ClassVar

from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from cloud_agent.api._sensitive_routes import SensitiveRoute
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError

# These storage refusals have intentionally public meaning. Every other conflict or
# ValueError remains a server fault whose text never reaches an HTTP body.
_STORAGE_ERRORS: dict[ConflictCode, str] = {
    ConflictCode.DEPLOYMENT_PROFILE_IN_USE: (
        "The deployment profile is already used by another managed resource."
    ),
    ConflictCode.DEPLOYMENT_PROFILE_EXISTS: "A deployment profile with this ID already exists.",
    ConflictCode.DEPLOYMENT_PROFILE_HAS_SERVER: (
        "A server that has not ended, or is still being deployed, uses this setup; "
        "release it first."
    ),
    ConflictCode.DEPLOYMENT_PROFILE_PENDING: (
        "This setup is still being prepared; under Server setup, try again or prepare with "
        "other settings first."
    ),
    ConflictCode.DEPLOYMENT_PROFILE_REMOVED: "This server setup was removed; choose another one.",
    ConflictCode.CONNECTION_IN_USE: (
        "A server or autoscaling still uses this account; remove the server, "
        "or choose another account for autoscaling, first."
    ),
    ConflictCode.SETUP_CONNECTION_IN_USE: (
        "Server setup's saved settings reach the control-plane machine with this "
        "SSH key, for a setup still being prepared and for the next run; "
        "prepare again with another key first."
    ),
    ConflictCode.DEFAULTS_CONNECTION_IN_USE: (
        "Every server signs in with this SSH key; choose another under SSH key in "
        "Settings → Servers first."
    ),
    ConflictCode.RESOURCE_ALREADY_MANAGED: "This resource already belongs to a managed allocation.",
    ConflictCode.OPERATION_NOT_RESOLVABLE: "This operation can no longer adopt an external result.",
    ConflictCode.ABSENCE_NOT_CONFIRMABLE: (
        "Only a manual acquisition that recorded no resource can be closed as never created."
    ),
    ConflictCode.PROVIDER_NODE_REGISTERED: (
        "A node of this request registered, so a machine was created; adopt its experiment."
    ),
    ConflictCode.RECORD_NOT_FOUND: "The resource no longer exists.",
    ConflictCode.ALLOCATION_NOT_FOUND: "The allocation does not exist.",
    ConflictCode.ALLOCATION_WITHOUT_ITS_HOST: (
        "This node belongs to a server that is on its other node. Change the lease there: it goes "
        "along when the server moves."
    ),
    ConflictCode.OPERATION_NOT_FOUND: "The operation does not exist.",
    ConflictCode.REVISION_CONFLICT: "The resource changed; review its current configuration.",
    ConflictCode.IDEMPOTENCY_CONFLICT: "This request ID belongs to different parameters.",
    ConflictCode.RELEASE_COMMITTED: "Release is committed and can no longer be cancelled.",
    ConflictCode.RESOURCE_RETIRING: (
        "This server is being released. To keep it, cancel the release first. Once the release "
        "has started on the node, it cannot be cancelled: wait until it has finished. A move of "
        "this server that is still open can be cancelled then."
    ),
    ConflictCode.EXTERNAL_OPERATION_UNRESOLVED: (
        "The external operation is unresolved; reconcile its result before continuing."
    ),
    ConflictCode.DELETION_NOT_CONFIRMED: (
        "The provider did not confirm that it deleted this server, so Cloud Agent still looks for "
        "it there. Its records are removed by themselves afterwards, usually within an hour."
    ),
    ConflictCode.OPERATION_IN_FLIGHT: "The operation is running; wait for its result.",
    ConflictCode.RESOURCE_RELEASE_REQUIRED: (
        "Release this server first. If it is an attached one that cannot be released, use Remove "
        "server first."
    ),
    ConflictCode.HOST_STILL_REPORTING: (
        "A Host on this server reported in the last 10 minutes, so its machine is not gone. "
        "Release the server instead, or stop its host agent and try again later."
    ),
    ConflictCode.PLACEMENT_PINNED: "Choose another default location for new sandboxes first.",
    ConflictCode.DEPLOYMENT_DRAIN_ACTIVE: "Finish the server deployment drain before removal.",
    ConflictCode.RETAINED_GROUPS_PRESENT: (
        "Delete the server's retained sandboxes and wait for cleanup before removal."
    ),
    ConflictCode.ACTIVE_ATTEMPTS_PRESENT: (
        "Wait for the server's active runs to finish before removal."
    ),
    ConflictCode.AUTOSCALING_MEMBER_ACTIVE: (
        "Release the autoscaling server before removing its records."
    ),
    ConflictCode.OPERATION_NOT_CANCELLABLE: (
        "The operation cannot be cancelled in its current state."
    ),
    ConflictCode.OPERATION_NOT_RETRYABLE: "The operation cannot be retried in its current state.",
    ConflictCode.OPERATION_LEASE_LOST: "Another worker owns this operation.",
    ConflictCode.RESOURCE_IDENTITY_CHANGED: "The resource identity changed and requires review.",
    ConflictCode.HOST_IDENTITY_CONFLICT: "This Host identity is already bound to another resource.",
    ConflictCode.INVALID_OPERATION_STATE: "The operation state no longer allows this action.",
    ConflictCode.ROTATION_IN_PROGRESS: (
        "This server is moving to a replacement node. Cancel the move first, or wait for it. If "
        "the creation of the replacement is not confirmed, resolve that acquisition before you "
        "cancel the move."
    ),
    ConflictCode.ROTATION_SWITCHING: (
        "The old node is stopped or the Host already moved. Wait for the move or its rollback. "
        "If the move is blocked, retry it, or release the old server. Once that release has "
        "started, wait until it has finished, then cancel the move: the replacement stays as a "
        "server of its own."
    ),
    ConflictCode.ROTATION_SOURCE_ENDED: (
        "The old server has ended. Retry the move first: it says whether the replacement "
        "holds the last copy of the Host's files."
    ),
    ConflictCode.ROTATION_HOST_REMOVED: (
        "The Host was removed during this move. The move first checks that the old server still "
        "has the Host's files. Wait for it, or retry the move if it has stopped."
    ),
    ConflictCode.ROTATION_COPY_UNACKNOWLEDGED: (
        "This move's replacement may hold the last copy of the Host's files. Cancelling the move "
        "deletes that copy. Read the move again, then cancel it and confirm the deletion."
    ),
    ConflictCode.DEPLOYMENT_PROFILE_RESERVED: "The deployment profile is reserved for autoscaling.",
    ConflictCode.AUTOSCALING_PROFILE_IN_USE: (
        "A selected deployment profile is already used by a manual resource."
    ),
    ConflictCode.AUTOSCALING_PROFILE_UNAVAILABLE: (
        "No reserved deployment profile is available for another host."
    ),
    ConflictCode.AUTOSCALING_PROVIDER_IN_USE: (
        "Release every autoscaled server before the pool grows with another provider."
    ),
    ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED: (
        "The autoscaling account and the SSH key every server signs in with must be verified."
    ),
    ConflictCode.AUTOSCALING_CONNECTION_IN_USE: (
        "Pause autoscaling and resolve any running acquisition before changing this connection."
    ),
    ConflictCode.AUTOSCALING_PLACEMENT_PINNED: (
        "Set the server for new sandboxes to Any server before auto-scaling is on."
    ),
    ConflictCode.AUTOSCALING_RUNTIME_CONFLICT: (
        "Autoscaling state changed; the controller will retry from a fresh snapshot."
    ),
    ConflictCode.AUTOSCALING_DISABLED: "Autoscaling is paused.",
    ConflictCode.AUTOSCALING_NOTHING_TO_RETRY: (
        "There is nothing to try again: no server of the pool failed since it last started anew."
    ),
    ConflictCode.AUTOSCALING_ACQUIRE_BLOCKED: (
        "A previous autoscaling acquisition needs administrator attention."
    ),
    ConflictCode.AUTOSCALING_OPERATION_IN_FLIGHT: (
        "An autoscaling lifecycle operation is already in progress."
    ),
    ConflictCode.AUTOSCALING_AT_CAPACITY: "Autoscaling is already at maximum capacity.",
    ConflictCode.AUTOSCALING_SCALE_DOWN_DISABLED: "Automatic scale-down is disabled.",
    ConflictCode.AUTOSCALING_MEMBER_NOT_FOUND: "The autoscaling member no longer exists.",
    ConflictCode.AUTOSCALING_MEMBER_NOT_RETIRABLE: (
        "The autoscaling member is not in a safe state for retirement."
    ),
    ConflictCode.AUTOSCALING_MEMBER_NOT_IDLE: (
        "The autoscaling member became busy and cannot be retired."
    ),
    ConflictCode.AUTOSCALING_MINIMUM_CAPACITY: (
        "Retirement would reduce the pool below its configured minimum."
    ),
}
_NOT_FOUND = {
    ConflictCode.RECORD_NOT_FOUND,
    ConflictCode.ALLOCATION_NOT_FOUND,
    ConflictCode.OPERATION_NOT_FOUND,
    ConflictCode.AUTOSCALING_MEMBER_NOT_FOUND,
}


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        content={"detail": {"code": code, "message": message}},
    )


def compute_storage_error_message(code: ConflictCode) -> str:
    """Return the stable public explanation for a known storage refusal."""
    return _STORAGE_ERRORS[code]


class ComputeSensitiveRoute(SensitiveRoute):
    """Redact credential validation and map safe compute-domain failures."""

    validation_exceptions: ClassVar[tuple[type[Exception], ...]] = (
        RequestValidationError,
        ValidationError,
    )

    def validation_response(self, exc: Exception) -> JSONResponse:
        return _error(
            422,
            "invalid_configuration",
            "Check the required fields and configuration values.",
        )

    def domain_response(self, exc: Exception) -> JSONResponse | None:
        if isinstance(exc, ComputeRefusal):
            return _error(exc.status, exc.code, str(exc))
        if isinstance(exc, ProviderError):
            return _error(503 if exc.retryable else 422, exc.code, str(exc))
        if isinstance(exc, ComputeSecretError):
            return _error(
                503,
                "credential_unavailable",
                "The control plane cannot access this credential. Check the secret store and connection configuration.",
            )
        if isinstance(exc, StorageConflict):
            message = _STORAGE_ERRORS.get(exc.code)
            if message is not None:
                return _error(404 if exc.code in _NOT_FOUND else 409, exc.code.value, message)
        return None
