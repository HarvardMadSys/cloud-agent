"""Administrator resource lifecycle endpoints, independent of Host commands.

Only identifiers and safe public projections cross this boundary. Provider
credentials enter through connection writes; request-validation errors must
never echo those inputs into a response or log.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request

from cloud_agent.api._compute_route_policy import (
    ComputeSensitiveRoute,
    compute_storage_error_message,
)
from cloud_agent.api.deps import app_storage, get_client_ip, log_admin_action, verify_admin_access
from cloud_agent.application.compute_resources import (
    ComputeCommands,  # noqa: TC001 - FastAPI resolves annotations.
)
from cloud_agent.domain.audit import actor_account_id
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.schemas.compute import (  # noqa: TC001 - FastAPI request models.
    AddComputeConnection,
    AddDeploymentProfile,
    AddServerRequest,
    AutomaticDeploymentSetup,
    ChameleonDefaults,
    CheckServerRequest,
    CloudLabDefaults,
    ComputeOperationAction,
    ExtendComputeRequest,
    GenerateSshKey,
    ImportComputeRequest,
    RemoveComputeRequest,
    ResolveComputeOperation,
    RetireComputeRequest,
    RotateComputeRequest,
    SignInKey,
    UpdateCloudLabAutoscaling,
    UpdateComputeConnection,
    UpdateComputePolicy,
)

logger = get_logger(__name__)

# The guard is on the router, not only on each route: a route added to this
# surface inherits it, so the next compute action cannot ship without one by
# omission. Mutating routes keep their per-route ``actor`` parameter for the
# audit trail — FastAPI runs a shared dependency once per request, so the two
# do not check the caller twice.
router = APIRouter(
    prefix="/admin/agent",
    route_class=ComputeSensitiveRoute,
    dependencies=[Depends(verify_admin_access)],
)


def get_compute_commands(request: Request) -> ComputeCommands:
    """The stable control plane owns adapters, encrypted credentials and workers."""
    commands = getattr(request.app.state, "compute_commands", None)
    if commands is None:
        raise HTTPException(
            status_code=503, detail="Compute resource management is not configured."
        )
    return commands


async def _audit(request: Request, actor: str, action: str, **identifiers: str) -> None:
    # Never audit request bodies, provider parameters, secret material or user
    # supplied connection names. IDs are enough to correlate durable intent.
    # Only changes are audited: the Servers page polls the reads below every
    # 30 seconds, and recording each one buried every change on the Audit log.
    await log_admin_action(
        app_storage(request),
        get_client_ip(request),
        f"agent.compute.{action}",
        details=identifiers,
        actor_id=actor,
    )


async def _with_added_by(request: Request, connections: list[dict[str, Any]]) -> None:
    """Name who added each account and SSH key, as ``added_by``.

    A connection's own row does not record it; the audit trail's
    ``connection.create`` row does, with the actor as the Audit log shows it.
    A connection without one (its audit write failed) gets ``None``.

    Never raises. The routes that call this have already saved or read the
    connection, so a failed audit read is logged and every connection gets
    ``None``, as :func:`log_admin_action` treats a failed audit write. Raising
    would report a saved key as not saved, and Generate SSH key retried would
    save a second one.
    """
    store = app_storage(request)
    rows: dict[str, dict[str, Any]] = {}
    if store is not None and connections:
        try:
            rows = await store.audit_log.first_actions(
                action="agent.compute.connection.create",
                target_type="compute_connection",
                target_ids=[connection["id"] for connection in connections],
            )
        except Exception:
            logger.warning(
                "compute_connection_added_by_read_failed",
                exc_info=True,
                extra={"event": "compute_connection_added_by_read_failed"},
            )
    for connection in connections:
        row = rows.get(connection["id"])
        connection["added_by"] = (
            None
            if row is None
            else {
                "actor_id": row["actor_id"],
                "actor_type": row["actor_type"],
                "actor_account_id": actor_account_id(row["actor_id"]),
                "actor_label": row["actor_label"],
                "actor_deleted": bool(row["actor_deleted"]),
                "actor_erased": bool(row["actor_erased"]),
            }
        )


@router.get("/compute-providers")
async def providers(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List enabled resource providers and public deployment choices."""
    return await commands.catalog()


@router.post("/compute-deployment-profiles", status_code=201)
async def create_deployment_profile(
    request: Request,
    payload: AddDeploymentProfile,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Save a write-only deployment bundle and encrypted Host inputs."""
    profile = await commands.create_deployment_profile(payload)
    await _audit(request, actor, "profile.create", profile_id=profile["id"])
    return {"profile": profile}


@router.get("/compute-deployment-profiles")
async def setups(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List every saved setup and what still keeps it; never a bundle, input or key."""
    return await commands.setups()


@router.delete("/compute-deployment-profiles/{profile_id}")
async def remove_setup(
    profile_id: str,
    request: Request,
    payload: RemoveComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Forget an unused setup and name the tunnel accounts it left on the control plane."""
    result = await commands.remove_setup(profile_id, expected_revision=payload.expected_revision)
    await _audit(request, actor, "profile.remove", profile_id=profile_id)
    return result


@router.get("/compute-automatic-setup")
async def automatic_setup_status(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Expose deployed-release readiness without exposing generated setup inputs."""
    return await commands.automatic_setup_status()


@router.post("/compute-deployment-profiles/automatic", status_code=201)
async def create_automatic_setup(
    request: Request,
    payload: AutomaticDeploymentSetup,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Generate recoverable encrypted setups through explicitly selected SSH access."""
    result = await commands.create_automatic_setup(payload)
    await _audit(
        request,
        actor,
        "profile.automatic_create",
        profile_id=",".join(profile["id"] for profile in result["profiles"]),
    )
    return result


@router.put("/compute-ssh-key")
async def set_sign_in_key(
    request: Request,
    payload: SignInKey,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Name the saved SSH key every server and Server setup's machine sign in with.

    The catalog (``GET /compute-providers``) reports it as ``ssh_connection_id``.
    """
    result = await commands.set_sign_in_key(payload)
    await _audit(request, actor, "ssh_key.set", connection_id=payload.ssh_connection_id)
    return result


@router.get("/compute-defaults/cloudlab")
async def cloudlab_defaults(
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read non-secret defaults for new CloudLab servers."""
    return {"defaults": await commands.provider_defaults("cloudlab")}


@router.put("/compute-defaults/cloudlab")
async def set_cloudlab_defaults(
    request: Request,
    payload: CloudLabDefaults,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Replace non-secret defaults for new CloudLab servers."""
    defaults = await commands.set_provider_defaults("cloudlab", payload)
    await _audit(request, actor, "cloudlab_defaults.set")
    return {"defaults": defaults}


@router.get("/compute-defaults/chameleon")
async def chameleon_defaults(
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read non-secret defaults for new Chameleon servers and auto-scaling policies."""
    return {"defaults": await commands.provider_defaults("chameleon")}


@router.put("/compute-defaults/chameleon")
async def set_chameleon_defaults(
    request: Request,
    payload: ChameleonDefaults,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Replace non-secret defaults for new Chameleon servers and auto-scaling policies."""
    defaults = await commands.set_provider_defaults("chameleon", payload)
    await _audit(request, actor, "chameleon_defaults.set")
    return {"defaults": defaults}


@router.get("/compute-autoscaling/cloudlab")
async def cloudlab_autoscaling(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read the safe autoscaling policy, controller status and owned members."""
    return await commands.cloudlab_autoscaling()


@router.get("/compute-availability/cloudlab")
async def cloudlab_preferred_nodes(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List newer CloudLab node types with more than 20 total nodes, in order."""
    return await commands.cloudlab_preferred_nodes()


@router.put("/compute-autoscaling/cloudlab")
async def set_cloudlab_autoscaling(
    request: Request,
    payload: UpdateCloudLabAutoscaling,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Compare and replace the singleton autoscaling policy."""
    result = await commands.set_cloudlab_autoscaling(payload, actor=actor)
    await _audit(request, actor, "cloudlab_autoscaling.set")
    return result


@router.get("/compute-connections")
async def connections(
    request: Request,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List connection metadata without plaintext credentials or ciphertext."""
    listing = await commands.connections()
    await _with_added_by(request, listing["connections"])
    return listing


@router.post("/compute-connections", status_code=201)
async def create_connection(
    request: Request,
    payload: AddComputeConnection,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Save a write-only credential in the configured encrypted store."""
    connection = await commands.create_connection(payload)
    await _audit(request, actor, "connection.create", connection_id=connection["id"])
    await _with_added_by(request, [connection])
    return {"connection": connection}


@router.post("/compute-connections/ssh-key", status_code=201)
async def generate_ssh_key(
    request: Request,
    payload: GenerateSshKey,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Make and save a new SSH key; its private half never leaves the encrypted store."""
    connection = await commands.generate_ssh_key(payload.name)
    await _audit(request, actor, "connection.create", connection_id=connection["id"])
    await _with_added_by(request, [connection])
    return {"connection": connection}


@router.patch("/compute-connections/{connection_id}")
async def update_connection(
    connection_id: str,
    request: Request,
    payload: UpdateComputeConnection,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Replace connection metadata or credentials against the observed revision."""
    connection = await commands.update_connection(connection_id, payload)
    await _audit(request, actor, "connection.update", connection_id=connection_id)
    await _with_added_by(request, [connection])
    return {"connection": connection}


@router.delete("/compute-connections/{connection_id}")
async def remove_connection(
    connection_id: str,
    request: Request,
    payload: RemoveComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, bool]:
    """Forget an unused account or SSH key together with its encrypted credential."""
    await commands.remove_connection(connection_id, expected_revision=payload.expected_revision)
    await _audit(request, actor, "connection.remove", connection_id=connection_id)
    return {"removed": True}


@router.post("/compute-connections/{connection_id}/validate")
async def validate_connection(
    connection_id: str,
    request: Request,
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Validate a configured connection without allocating resources.

    A check changes nothing an administrator would look for later, so it is
    not audited, as the reads above are not.
    """
    connection = await commands.validate_connection(connection_id)
    await _with_added_by(request, [connection])
    return {"connection": connection}


@router.get("/servers")
async def servers(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read current allocations, Host bindings, and global placement from storage."""
    return await commands.servers()


@router.post("/servers", status_code=202)
async def add_server(
    request: Request,
    payload: AddServerRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Queue an idempotent resource acquisition and shared Host deployment."""
    operation = await commands.add_server(payload, actor=actor)
    await _audit(request, actor, "server.add", operation_id=operation["id"])
    return {"operation": operation}


@router.post("/servers/check")
async def check_server(
    payload: CheckServerRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Check a machine against server setup before it is added, recording nothing.

    The check only reads the machine, so, like a connection check, it is not
    audited; a log line names the administrator and the address.
    """
    return {"check": await commands.check_server(payload, actor=actor)}


@router.delete("/servers/{allocation_id}")
async def remove_server(
    allocation_id: str,
    request: Request,
    payload: RemoveComputeRequest,
    force: bool = Query(
        False,
        description=(
            "For a machine its provider cannot confirm gone: record the "
            "administrator's statement that it is, without asking the provider, "
            "then remove the server's records. Refused while one of its Hosts "
            "reported in the last 10 minutes."
        ),
    ),
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, bool]:
    """Remove safe local inventory without orphaning provider resources or work.

    A forced removal is audited as soon as the server ends, and a removal
    refused after that answers ``server_ended_records_kept``: the server stays
    recorded as gone, and an ordinary removal finishes once the reason clears.
    """
    if force:
        kept_by = await commands.force_remove_server(
            allocation_id,
            expected_revision=payload.expected_revision,
            on_ended=lambda: _audit(
                request, actor, "server.force_remove", allocation_id=allocation_id
            ),
        )
        if kept_by is not None:
            raise ComputeRefusal(
                "server_ended_records_kept",
                "The server is now recorded as gone, but its records were kept. "
                + compute_storage_error_message(kept_by),
            )
    else:
        await commands.remove_server(allocation_id, expected_revision=payload.expected_revision)
    await _audit(request, actor, "server.remove", allocation_id=allocation_id)
    return {"removed": True}


@router.post("/compute-allocations/import", status_code=202)
async def import_resource(
    request: Request,
    payload: ImportComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Record an existing resource for observation without deploying a Host."""
    operation = await commands.import_resource(payload, actor=actor)
    await _audit(request, actor, "allocation.import", operation_id=operation["id"])
    return {"operation": operation}


@router.patch("/compute-allocations/{allocation_id}/policy")
async def policy(
    allocation_id: str,
    request: Request,
    payload: UpdateComputePolicy,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Save a revisioned renewal policy independently of an extension request."""
    allocation = await commands.update_policy(allocation_id, payload)
    await _audit(request, actor, "allocation.policy", allocation_id=allocation_id)
    return {"allocation": allocation}


@router.post("/compute-allocations/{allocation_id}/extend", status_code=202)
async def extend(
    allocation_id: str,
    request: Request,
    payload: ExtendComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Queue an extension to one fixed absolute expiration."""
    operation = await commands.extend(allocation_id, payload, actor=actor)
    await _audit(
        request,
        actor,
        "allocation.extend",
        allocation_id=allocation_id,
        operation_id=operation["id"],
    )
    return {"operation": operation}


@router.post("/compute-allocations/{allocation_id}/rotate", status_code=202)
async def rotate(
    allocation_id: str,
    request: Request,
    payload: RotateComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Queue a move of the server's Host to a replacement node now."""
    operation = await commands.rotate(allocation_id, payload, actor=actor)
    await _audit(
        request,
        actor,
        "allocation.rotate",
        allocation_id=allocation_id,
        operation_id=operation["id"],
    )
    return {"operation": operation}


@router.post("/compute-allocations/{allocation_id}/retire", status_code=202)
async def retire(
    allocation_id: str,
    request: Request,
    payload: RetireComputeRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Queue retirement of a complete allocation with retained-state guards."""
    operation = await commands.retire(allocation_id, payload, actor=actor)
    await _audit(
        request,
        actor,
        "allocation.retire",
        allocation_id=allocation_id,
        operation_id=operation["id"],
    )
    return {"operation": operation}


@router.get("/compute-allocations/{allocation_id}/retirement-impact")
async def retirement_impact(
    allocation_id: str,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read the full resource scope and blockers before requesting retirement."""
    return await commands.retirement_impact(allocation_id)


@router.get("/compute-operations")
async def operations(
    request_id: str | None = Query(default=None, max_length=128),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Recover recent operations or one request whose response was lost."""
    return await commands.operations(request_id=request_id)


async def _operation(commands: ComputeCommands, operation_id: str) -> dict[str, Any]:
    row = await commands.repository.get_operation(operation_id)
    if row is None:
        raise ComputeRefusal("operation_not_found", "The operation does not exist.", status=404)
    return await commands.operation_view(row)


@router.get("/compute-operations/{operation_id}")
async def operation(
    operation_id: str,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read safe durable progress for a resource operation."""
    return {"operation": await _operation(commands, operation_id)}


@router.post("/compute-operations/{operation_id}/retry", status_code=202)
async def retry(
    operation_id: str,
    request: Request,
    payload: ComputeOperationAction,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Resume recoverable work from its persisted checkpoint."""
    view = await _operation(commands, operation_id)
    if "retry" not in view["allowed_actions"]:
        raise ComputeRefusal(
            "operation_not_retryable", "The operation cannot be retried in its current state."
        )
    # The repository repeats this state check under its operation/allocation locks.
    result = await commands.operation_view(await commands.repository.retry_operation(operation_id))
    await _audit(request, actor, "operation.retry", operation_id=operation_id)
    return {"operation": result}


@router.post("/compute-operations/{operation_id}/cancel", status_code=202)
async def cancel(
    operation_id: str,
    request: Request,
    payload: ComputeOperationAction,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Cancel a permitted retirement before the irreversible release boundary."""
    view = await _operation(commands, operation_id)
    if "cancel" not in view["allowed_actions"]:
        raise ComputeRefusal(
            "operation_not_cancellable", "The operation cannot be cancelled in its current state."
        )
    result = await commands.operation_view(await commands.repository.cancel_operation(operation_id))
    await _audit(request, actor, "operation.cancel", operation_id=operation_id)
    return {"operation": result}


@router.post("/compute-operations/{operation_id}/resolve", status_code=202)
async def resolve(
    operation_id: str,
    request: Request,
    payload: ResolveComputeOperation,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Adopt an explicitly identified result of an unknown acquisition."""
    result = await commands.resolve_operation(operation_id, payload.external_id)
    await _audit(request, actor, "operation.resolve", operation_id=operation_id)
    return {"operation": result}


@router.post("/compute-operations/{operation_id}/confirm-absent", status_code=202)
async def confirm_absent(
    operation_id: str,
    request: Request,
    payload: ComputeOperationAction,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Close an acquisition the administrator confirmed created nothing at its provider."""
    view = await _operation(commands, operation_id)
    if "confirm_absent" not in view["allowed_actions"]:
        raise ComputeRefusal(
            "absence_not_confirmable",
            compute_storage_error_message(ConflictCode.ABSENCE_NOT_CONFIRMABLE),
        )
    # The repository repeats this check under the operation and allocation locks.
    result = await commands.operation_view(
        await commands.repository.confirm_acquisition_absent(operation_id=operation_id)
    )
    await _audit(request, actor, "operation.confirm_absent", operation_id=operation_id)
    return {"operation": result}
