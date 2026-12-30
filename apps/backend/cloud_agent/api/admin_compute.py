"""Administrator resource lifecycle endpoints, independent of Host commands.

Only identifiers and safe public projections cross this boundary; request-validation errors must
never echo provider credentials into a response or log.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, ClassVar

from fastapi import Depends, Query, Request

from cloud_agent.api._admin_router import admin_router
from cloud_agent.api._admitted_bodies import AdmittedBodyRoute
from cloud_agent.api._compute_route_policy import (
    ComputeSensitiveRoute,
    compute_storage_error_message,
)
from cloud_agent.api.admin_token_access import SETUP_QUESTION
from cloud_agent.api.deps import app_storage, get_client_ip, log_admin_action, verify_admin_access
from cloud_agent.application.compute_resources import (
    ComputeCommands,  # noqa: TC001 - FastAPI resolves annotations.
)
from cloud_agent.domain.audit import actor_account_id
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_values import (
    AutomaticDeploymentSetup,  # noqa: TC001 — FastAPI resolves annotations at runtime.
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode
from cloud_agent.schemas.compute import (
    MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES,
    AddComputeConnection,
    AddDeploymentProfile,
    AddServerRequest,
    CancelComputeOperation,
    CheckServerRequest,
    ComputeOperationAction,
    ExtendComputeRequest,
    GenerateSshKey,
    ImportComputeRequest,
    RemoveComputeRequest,
    ResolveComputeOperation,
    RetireComputeRequest,
    RotateComputeRequest,
    SaveChameleonDefaults,
    SaveCloudLabDefaults,
    SignInKey,
    UpdateCloudLabAutoscaling,
    UpdateComputeConnection,
    UpdateComputePolicy,
)
from cloud_agent.schemas.compute_views import (
    ChameleonDefaultsResponse,
    CloudLabDefaultsResponse,
    CloudLabPreferredNodes,
    ComputeAllocationResponse,
    ComputeAutomaticSetupResponse,
    ComputeAutomaticSetupStatus,
    ComputeCatalog,
    ComputeConnectionList,
    ComputeConnectionResponse,
    ComputeDeploymentProfileResponse,
    ComputeOperationList,
    ComputeOperationResponse,
    ComputeRemoved,
    ComputeRetirementImpact,
    ComputeServerCheckResponse,
    ComputeServerSnapshot,
    ComputeSignInKey,
)
from cloud_agent.workers.process_services import MainServices, services_of

if TYPE_CHECKING:
    from pydantic import BaseModel

logger = get_logger(__name__)

router = admin_router("/admin/agent", route_class=ComputeSensitiveRoute)


def _answers(model: type[BaseModel], status: int = 200) -> dict[str, Any]:
    """Publish ``model`` as what a route sends, without passing its answer through the model.

    The answer keeps the bytes its command builds: a response model would re-serialize its times
    and drop or reorder its keys.
    """
    return {
        "status_code": status,
        "response_model": None,
        "responses": {status: {"model": model, "description": "Successful Response"}},
    }


class _DeploymentProfileRoute(ComputeSensitiveRoute, AdmittedBodyRoute):
    """A setup entered by hand carries its release bundle."""

    admit = staticmethod(verify_admin_access)
    body_limit: ClassVar[int] = MAX_DEPLOYMENT_PROFILE_REQUEST_BYTES
    body_name: ClassVar[str] = "A server setup"
    places: ClassVar[str] = "server setups"


def get_compute_commands(request: Request) -> ComputeCommands:
    """The stable control plane owns adapters, encrypted credentials and workers."""
    return services_of(request.app, MainServices).compute_commands


async def _audit(request: Request, actor: str, action: str, **identifiers: str) -> None:
    # Never audit request bodies, provider parameters, secret material or user supplied
    # connection names. The saved forms (defaults, SSH key, autoscaling) are recorded by the
    # repository that saves them, field by field. Only changes are audited: the Servers page polls
    # the reads every 30 seconds.
    await log_admin_action(
        app_storage(request),
        get_client_ip(request),
        f"agent.compute.{action}",
        details=identifiers,
        actor_id=actor,
    )


async def _with_added_by(request: Request, connections: list[dict[str, Any]]) -> None:
    """Name who added each account and SSH key, as ``added_by``.

    Never raises: the connection is already saved, and an error would report a saved key as not
    saved, so a retry would save a second one.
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


@router.get("/compute-providers", **_answers(ComputeCatalog))
async def providers(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List enabled resource providers and public deployment choices."""
    return await commands.catalog()


@router.post(SETUP_QUESTION, status_code=204, include_in_schema=False)
async def may_create_deployment_profile() -> None:
    """Confirm an administrator, for the edge, before it takes the body of the route below.

    A ``POST``, so that a named admin token is judged as for that route.
    """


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


router.add_api_route(
    "/compute-deployment-profiles",
    create_deployment_profile,
    methods=["POST"],
    route_class_override=_DeploymentProfileRoute,
    **_answers(ComputeDeploymentProfileResponse, 201),
)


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


@router.get("/compute-automatic-setup", **_answers(ComputeAutomaticSetupStatus))
async def automatic_setup_status(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Expose deployed-release readiness without exposing generated setup inputs."""
    return await commands.automatic_setup_status()


@router.post(
    "/compute-deployment-profiles/automatic", **_answers(ComputeAutomaticSetupResponse, 201)
)
async def create_automatic_setup(
    request: Request,
    payload: AutomaticDeploymentSetup,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Generate recoverable encrypted setups through explicitly selected SSH access.

    Answers 409 ``configuration_changed``, as a save of the configuration does, where somebody else
    changed one of the saved values since ``reviewed_revision``.
    """
    result = await commands.create_automatic_setup(
        payload, actor_id=actor, admin_ip=get_client_ip(request)
    )
    await _audit(
        request,
        actor,
        "profile.automatic_create",
        profile_id=",".join(profile["id"] for profile in result["profiles"]),
    )
    return result


@router.put("/compute-ssh-key", **_answers(ComputeSignInKey))
async def set_sign_in_key(
    request: Request,
    payload: SignInKey,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Name the saved SSH key every server and Server setup's machine sign in with."""
    return await commands.set_sign_in_key(payload, actor_id=actor, admin_ip=get_client_ip(request))


@router.get("/compute-defaults/cloudlab", **_answers(CloudLabDefaultsResponse))
async def cloudlab_defaults(
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read non-secret defaults for new CloudLab servers."""
    return await commands.saved_provider_defaults("cloudlab")


@router.put("/compute-defaults/cloudlab", **_answers(CloudLabDefaultsResponse))
async def set_cloudlab_defaults(
    request: Request,
    payload: SaveCloudLabDefaults,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Replace non-secret defaults for new CloudLab servers."""
    return await commands.set_provider_defaults(
        "cloudlab",
        payload,
        expected_revision=payload.expected_revision,
        actor_id=actor,
        admin_ip=get_client_ip(request),
    )


@router.get("/compute-defaults/chameleon", **_answers(ChameleonDefaultsResponse))
async def chameleon_defaults(
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read non-secret defaults for new Chameleon servers and auto-scaling policies."""
    return await commands.saved_provider_defaults("chameleon")


@router.put("/compute-defaults/chameleon", **_answers(ChameleonDefaultsResponse))
async def set_chameleon_defaults(
    request: Request,
    payload: SaveChameleonDefaults,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Replace non-secret defaults for new Chameleon servers and auto-scaling policies."""
    return await commands.set_provider_defaults(
        "chameleon",
        payload,
        expected_revision=payload.expected_revision,
        actor_id=actor,
        admin_ip=get_client_ip(request),
    )


@router.get("/compute-autoscaling/cloudlab")
async def cloudlab_autoscaling(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read the safe autoscaling policy, controller status and owned members."""
    return await commands.cloudlab_autoscaling()


@router.get("/compute-availability/cloudlab", **_answers(CloudLabPreferredNodes))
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
    return await commands.set_cloudlab_autoscaling(
        payload, actor_id=actor, admin_ip=get_client_ip(request)
    )


@router.post("/compute-autoscaling/retry")
async def retry_autoscaling(
    request: Request,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Let the pool add servers again after it stopped, or waits, because servers failed.

    409 ``autoscaling_nothing_to_retry`` when none did, and ``autoscaling_disabled`` when the pool is
    off.
    """
    return await commands.retry_autoscaling(actor_id=actor, admin_ip=get_client_ip(request))


@router.get("/compute-connections", **_answers(ComputeConnectionList))
async def connections(
    request: Request,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """List connection metadata without plaintext credentials or ciphertext."""
    listing = await commands.connections()
    await _with_added_by(request, listing["connections"])
    return listing


@router.post("/compute-connections", **_answers(ComputeConnectionResponse, 201))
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


@router.post("/compute-connections/ssh-key", **_answers(ComputeConnectionResponse, 201))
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


@router.patch("/compute-connections/{connection_id}", **_answers(ComputeConnectionResponse))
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


@router.delete("/compute-connections/{connection_id}", **_answers(ComputeRemoved))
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


@router.post("/compute-connections/{connection_id}/validate", **_answers(ComputeConnectionResponse))
async def validate_connection(
    connection_id: str,
    request: Request,
    _actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Validate a configured connection without allocating resources."""
    connection = await commands.validate_connection(connection_id)
    await _with_added_by(request, [connection])
    return {"connection": connection}


@router.get("/servers", **_answers(ComputeServerSnapshot))
async def servers(
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read current allocations, Host bindings, and global placement from storage."""
    return await commands.servers()


@router.post("/servers", **_answers(ComputeOperationResponse, 202))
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


@router.post("/servers/check", **_answers(ComputeServerCheckResponse))
async def check_server(
    payload: CheckServerRequest,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Check a machine against server setup before it is added, recording nothing."""
    return {"check": await commands.check_server(payload, actor=actor)}


@router.delete("/servers/{allocation_id}", **_answers(ComputeRemoved))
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
            "reported in the last 10 minutes. For a server that was never "
            "created: stop freeing what its acquisition set aside, so that a "
            "public IP or a lease may stay allocated at the provider."
        ),
    ),
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, bool]:
    """Remove safe local inventory without orphaning provider resources or work.

    A forced removal is audited as soon as the server ends; a refusal after that answers
    ``server_ended_records_kept``, and an ordinary removal finishes later.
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


@router.post("/compute-allocations/import", **_answers(ComputeOperationResponse, 202))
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


@router.patch("/compute-allocations/{allocation_id}/policy", **_answers(ComputeAllocationResponse))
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


@router.post(
    "/compute-allocations/{allocation_id}/extend", **_answers(ComputeOperationResponse, 202)
)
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


@router.post(
    "/compute-allocations/{allocation_id}/rotate", **_answers(ComputeOperationResponse, 202)
)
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


@router.post(
    "/compute-allocations/{allocation_id}/retire", **_answers(ComputeOperationResponse, 202)
)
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


@router.get(
    "/compute-allocations/{allocation_id}/retirement-impact", **_answers(ComputeRetirementImpact)
)
async def retirement_impact(
    allocation_id: str,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read the full resource scope and blockers before requesting retirement."""
    return await commands.retirement_impact(allocation_id)


@router.get("/compute-operations", **_answers(ComputeOperationList))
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


@router.get("/compute-operations/{operation_id}", **_answers(ComputeOperationResponse))
async def operation(
    operation_id: str,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Read safe durable progress for a resource operation."""
    return {"operation": await _operation(commands, operation_id)}


@router.post("/compute-operations/{operation_id}/retry", **_answers(ComputeOperationResponse, 202))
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


@router.post("/compute-operations/{operation_id}/cancel", **_answers(ComputeOperationResponse, 202))
async def cancel(
    operation_id: str,
    request: Request,
    payload: CancelComputeOperation,
    actor: str = Depends(verify_admin_access),
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, Any]:
    """Cancel a permitted retirement before the irreversible release boundary."""
    view = await _operation(commands, operation_id)
    if "cancel" not in view["allowed_actions"]:
        raise ComputeRefusal(
            "operation_not_cancellable", "The operation cannot be cancelled in its current state."
        )
    # The repository compares the acknowledgement with the move's reason under its locks.
    result = await commands.cancel_operation(
        operation_id, acknowledged_reason=payload.acknowledged_reason
    )
    await _audit(request, actor, "operation.cancel", operation_id=operation_id)
    return {"operation": result}


@router.post(
    "/compute-operations/{operation_id}/resolve", **_answers(ComputeOperationResponse, 202)
)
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


@router.post(
    "/compute-operations/{operation_id}/confirm-absent", **_answers(ComputeOperationResponse, 202)
)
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
