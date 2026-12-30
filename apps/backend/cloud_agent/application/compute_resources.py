"""Administrator commands over compute resources; external work is queued.

The HTTP router authenticates and audits. This layer validates capabilities,
credential ownership, fixed request identity and management scope.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any
from uuid import uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from cloud_agent.application.cloudlab_inventory import (
    CloudLabInventoryUnavailable,
    CloudLabNodeInventory,
)
from cloud_agent.application.compute_gone import LOOKS_FOR_GONE
from cloud_agent.application.compute_setup import (
    load_control_plane_host_release,
    validate_host_bundle,
)
from cloud_agent.application.compute_source_files import source_holds_files
from cloud_agent.application.server_queries import ServerQueries
from cloud_agent.domain.compute import (
    CONNECTION_NEEDS_TOKEN,
    CONNECTION_REJECTED,
    CONNECTION_UNUSABLE,
    RECLAIMED_QUIET_SECONDS,
    SOURCE_SILENT_COPY_KEPT,
    SSH_KEY_REQUIRED,
    ComputeRefusal,
    acquisition_absence_confirmable,
    autoscaling_acquire_can_cancel,
    autoscaling_operation_is_terminal,
    autoscaling_retirement_needs_settlement,
    bootstrap_reasons,
    fingerprint,
    last_copy_reason,
    needs_token_reason,
    normalize_host_keys,
    pool_checks,
    provisioned_storage_path,
    public_connection,
    public_operation,
    replacement_refusal,
    rotation_outlived_source,
    rotation_switching,
)
from cloud_agent.domain.compute_values import (
    PROVIDER_DEFAULTS,
    ChameleonDefaults,
    CloudLabAutoscalingPolicy,
    CloudLabDefaults,
    RenewalPolicy,
)
from cloud_agent.domain.configuration import LeaseSupport
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.logging_utils import get_logger
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError, ResourceRef
from cloud_agent.ports.external.host_bootstrap import DeploymentProfile
from cloud_agent.providers.compute.compute_config import observation_seconds
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError
from cloud_agent.providers.compute.setup_tunnels import tunnel_leftovers
from cloud_agent.schemas.compute import AddComputeConnection, SignInKey

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from cloud_agent.application.compute_setup import AutomaticComputeSetup
    from cloud_agent.domain.compute_values import AutomaticDeploymentSetup
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.ports.external.host_bootstrap import HostBootstrap
    from cloud_agent.providers.compute.compute_registry import (
        ComputeProviderRegistration,
        ComputeProviderRegistry,
    )
    from cloud_agent.providers.compute.compute_secrets import ComputeSecretStore
    from cloud_agent.schemas.compute import (
        AddDeploymentProfile,
        AddServerRequest,
        CheckServerRequest,
        ExtendComputeRequest,
        ImportComputeRequest,
        RetireComputeRequest,
        RotateComputeRequest,
        UpdateCloudLabAutoscaling,
        UpdateComputeConnection,
        UpdateComputePolicy,
    )

logger = get_logger(__name__)

# Other provider errors carry their own safe message.
_CHECK_FAILURES = {
    "ssh_connection_failed": (
        "Cloud Agent could not sign in over SSH. Check the address, port and user, that the "
        "key's public key is in that user's ~/.ssh/authorized_keys, and that the verified "
        "host keys are this server's."
    ),
    "temporarily_unavailable": "The server did not answer over SSH in time.",
    "result_unknown": "The server did not answer over SSH in time.",
    "remote_step_failed": (
        "The check could not run on the server. It needs Python 3 and a standard Ubuntu "
        "installation."
    ),
    "machine_identity_unavailable": (
        "Cloud Agent could not read the server's machine ID from /etc/machine-id. Check "
        "that the file exists and that the SSH user's shell startup files print nothing "
        "when a command runs over SSH."
    ),
    "invalid_response": (
        "Cloud Agent could not read the server's answer to the check. Check that the SSH "
        "user's shell startup files print nothing when a command runs over SSH."
    ),
}


def _replaces(entry: ComputeProviderRegistration) -> bool:
    """Whether the provider can put a new node in the place of one."""
    caps = entry.provider.capabilities()
    return "provision" in caps.acquisition_modes and caps.can_extend and caps.can_release


def control_plane_leftovers(row: dict[str, Any]) -> dict[str, list[str]] | None:
    """The tunnel accounts automatic setup made for this setup; ``None`` for a manual one."""
    if row["configuration"].get("automatic_setup") is None:
        return None
    return tunnel_leftovers(row["id"])


#: Deploys that read a server's stored setup even once its machine was observed gone,
#: as ``ProfilesMixin.remove_deployment_profile`` counts them.
_DEPLOY_KINDS = {"acquire", "upgrade", "rotate"}
_UNFINISHED = {"pending", "running", "waiting", "unknown"}


def setup_view(
    row: dict[str, Any],
    *,
    servers: list[dict[str, Any]],
    autoscaling: bool,
    pending_request: str | None,
) -> dict[str, Any]:
    """One saved setup, and whether a server, autoscaling or its own setup run keeps it."""
    automatic = row["configuration"].get("automatic_setup")
    ready = (automatic or {}).get("ready", True)
    pending = bool(
        automatic
        and not ready
        and pending_request is not None
        and automatic.get("request_id") == pending_request
    )
    return {
        "id": row["id"],
        "label": row["label"],
        "revision": row["revision"],
        "automatic": automatic is not None,
        "ready": ready,
        "pending": pending,
        "created_at": row.get("created_at"),
        "deployment_sha": row["configuration"].get("deployment_sha"),
        "servers": servers,
        "autoscaling": autoscaling,
        "removable": not servers and not autoscaling and not pending,
        "control_plane": control_plane_leftovers(row),
    }


def pool_configuration(
    entry: ComputeProviderRegistration, supplied: Mapping[str, Any], validated: Mapping[str, Any]
) -> dict[str, Any]:
    """What auto-scaling asks the provider for with each server, without the credentials."""
    if validated.get("host_key_source") != "registration":
        raise ComputeRefusal(
            "autoscaling_registration_required",
            f"Autoscaled {entry.label} nodes must register and pin their host keys.",
            status=422,
        )
    if {"name", "external_id", "server_id"} & supplied.keys():
        raise ComputeRefusal(
            "invalid_configuration",
            "Autoscaling generates a unique identity for every node.",
            status=422,
        )
    allowed = {field["key"] for field in entry.fields}
    return {key: value for key, value in validated.items() if key in allowed}


class ComputeCommands:
    """One application surface for UI commands and automatic renewal intents."""

    def __init__(
        self,
        *,
        repository: ComputeResourceRepository,
        registry: ComputeProviderRegistry,
        secrets: ComputeSecretStore,
        automatic_setup: AutomaticComputeSetup | None = None,
        cloudlab_inventory: CloudLabNodeInventory | None = None,
        bootstrap: HostBootstrap | None = None,
    ) -> None:
        self.repository = repository
        self.registry = registry
        self.secrets = secrets
        self.automatic_setup = automatic_setup
        self.cloudlab_inventory = cloudlab_inventory
        self.bootstrap = bootstrap
        self.queries = ServerQueries(
            repository,
            registry,
            secrets,
            observation_seconds=observation_seconds,
        )

    async def catalog(self) -> dict[str, Any]:
        """Return enabled implementations and public profile names only."""
        profiles = await self.deployment_profiles()
        return {
            "revision": await self.repository.compute_defaults_revision(),
            "providers": [
                entry.catalog(await self.provider_defaults(entry.id))
                for entry in self.registry.entries.values()
            ],
            "deployment_profiles": [{"id": p.id, "label": p.label} for p in profiles.values()],
            "secret_store_configured": self.secrets.configured,
            "ssh_connection_id": await self.repository.sign_in_key(),
        }

    async def deployment_profiles(self) -> dict[str, DeploymentProfile]:
        """The profiles registered through Admin whose setup is ready."""
        profiles: dict[str, DeploymentProfile] = {}
        for row in await self.repository.list_deployment_profiles():
            if not row["configuration"].get("automatic_setup", {}).get("ready", True):
                continue
            profile = self._stored_profile(row)
            profiles[profile.id] = profile
        return profiles

    async def automatic_setup_status(self) -> dict[str, Any]:
        """Describe automatic setup without returning deployment credentials."""
        revision = await self.repository.compute_defaults_revision()
        if self.automatic_setup is None:
            return {
                "revision": revision,
                "available": False,
                "deployment_sha": None,
                "blocked_reasons": [
                    {
                        "code": "automatic_setup_unavailable",
                        "message": "Servers cannot be prepared in this deployment. Update the control plane, or use Add by hand under Server setup.",
                    }
                ],
            }
        return {"revision": revision, **await self.automatic_setup.read_status()}

    async def create_automatic_setup(
        self, request: AutomaticDeploymentSetup, *, actor_id: str, admin_ip: str
    ) -> dict[str, Any]:
        """Prepare reviewed release inputs and narrowly scoped infrastructure access."""
        if self.automatic_setup is None:
            raise ComputeRefusal(
                "automatic_setup_unavailable",
                "Servers cannot be prepared in this deployment.",
                status=503,
            )
        return await self.automatic_setup.create(request, actor_id=actor_id, admin_ip=admin_ip)

    async def create_deployment_profile(self, request: AddDeploymentProfile) -> dict[str, Any]:
        """Validate, encrypt and persist one write-only Host setup."""
        try:
            bundle = request.bundle()
        except ValueError:
            raise ComputeRefusal(
                "invalid_configuration", "The release bundle is invalid.", status=422
            ) from None
        validate_host_bundle(bundle)
        files = {name: value.get_secret_value() for name, value in request.files.items()}
        if any(
            not name.startswith(".compute-secrets/")
            or name.endswith("/")
            or ".." in name.split("/")
            for name in files
        ):
            raise ComputeRefusal(
                "invalid_configuration",
                "Deployment credential files must be inside .compute-secrets/.",
                status=422,
            )
        digest = hashlib.sha256(bundle).hexdigest()
        configuration = {
            "deployment_sha": request.deployment_sha,
            "deploy_root": request.deploy_root,
            "files": list(files),
            "install_prerequisites": request.install_prerequisites,
            "timeout_seconds": request.timeout_seconds,
            "data_mount": request.data_mount,
        }
        self._stored_profile(
            {
                "id": request.id,
                "label": request.label,
                "source_sha256": digest,
                "configuration": configuration,
            }
        )
        plaintext = json.dumps(
            {"environment": request.environment.get_secret_value(), "files": files},
            separators=(",", ":"),
        )
        row = await self.repository.save_deployment_profile(
            profile_id=request.id,
            label=request.label,
            configuration=configuration,
            source_bundle=bundle,
            source_sha256=digest,
            secret_ciphertext=self.secrets.encrypt(
                "profile:" + request.id, "deployment_profile", plaintext
            ),
        )
        return {"id": row["id"], "label": row["label"]}

    @staticmethod
    def _stored_profile(row: dict[str, Any]) -> DeploymentProfile:
        config = row["configuration"]
        profile_id = row["id"]
        return DeploymentProfile(
            id=profile_id,
            label=row["label"],
            source_bundle=f"stored-profile:{profile_id}:bundle",
            source_sha256=row["source_sha256"],
            deployment_sha=config["deployment_sha"],
            deploy_root=config["deploy_root"],
            environment_ref=f"stored-profile:{profile_id}:environment",
            files={
                name: f"stored-profile:{profile_id}:file:{name}" for name in config.get("files", [])
            },
            install_prerequisites=config.get("install_prerequisites", True),
            timeout_seconds=config.get("timeout_seconds", 3600),
            data_mount=config.get("data_mount"),
        )

    async def setups(self) -> dict[str, Any]:
        """Every saved setup's metadata, ready or not, with whatever still keeps it."""
        rows = await self.repository.list_deployment_profiles()
        autoscaling = set(await self.repository.list_reserved_deployment_profiles())
        policy = (await self.repository.get_cloudlab_autoscaling())["policy"]
        autoscaling.update(policy.get("deployment_profiles") or [])
        request = (await self.repository.provider_defaults("automatic_setup")).get("request")
        deploying = {
            operation["allocation_id"]
            for operation in await self.repository.list_operations()
            if operation["kind"] in _DEPLOY_KINDS and operation["state"] in _UNFINISHED
        }
        servers: dict[str, list[dict[str, Any]]] = {}
        for allocation in await self.repository.list_allocations():
            profile_id = (allocation.get("deployment_profile") or {}).get("id")
            ended = allocation.get("observed_state") in {"terminated", "absent"}
            if profile_id and (not ended or allocation["id"] in deploying):
                servers.setdefault(profile_id, []).append(
                    {"id": allocation["id"], "name": allocation["name"]}
                )
        return {
            "setups": [
                setup_view(
                    row,
                    servers=servers.get(row["id"], []),
                    autoscaling=row["id"] in autoscaling,
                    pending_request=(
                        request.get("request_id") if isinstance(request, dict) else None
                    ),
                )
                for row in rows
            ]
        }

    async def remove_setup(self, profile_id: str, *, expected_revision: int) -> dict[str, Any]:
        """Forget an unused setup; name what it left on the control-plane machine."""
        row = await self.repository.remove_deployment_profile(
            profile_id=profile_id, expected_revision=expected_revision
        )
        return {"removed": True, "control_plane": control_plane_leftovers(row)}

    async def provider_defaults(self, provider_id: str) -> dict[str, Any]:
        """The saved defaults a provider's forms start from; none for one without."""
        model = PROVIDER_DEFAULTS.get(provider_id)
        if model is None:
            return {}
        self.registry.get(provider_id)
        stored = await self.repository.provider_defaults(provider_id)
        return model.model_validate(stored).model_dump(mode="json")

    async def saved_provider_defaults(self, provider_id: str) -> dict[str, Any]:
        """A provider's saved defaults and the revision of the compute defaults."""
        return {
            "revision": await self.repository.compute_defaults_revision(),
            "defaults": await self.provider_defaults(provider_id),
        }

    async def set_provider_defaults(
        self,
        provider_id: str,
        defaults: ChameleonDefaults | CloudLabDefaults,
        *,
        actor_id: str,
        admin_ip: str,
    ) -> dict[str, Any]:
        """Replace the non-secret defaults new servers of this provider start from."""
        self.registry.get(provider_id)
        values = defaults.model_dump(mode="json")
        revision = await self.repository.set_provider_defaults(
            provider_id, values, actor_id=actor_id, admin_ip=admin_ip
        )
        return {"revision": revision, "defaults": values}

    async def set_sign_in_key(
        self, request: SignInKey, *, actor_id: str, admin_ip: str
    ) -> dict[str, Any]:
        """Name the saved SSH key every server and Server setup's machine sign in with."""
        try:
            revision = await self.repository.set_sign_in_key(
                request.ssh_connection_id, actor_id=actor_id, admin_ip=admin_ip
            )
        except StorageConflict as exc:
            if exc.code is ConflictCode.AUTOSCALING_CONNECTION_UNVERIFIED:
                raise ComputeRefusal(
                    "ssh_connection_unverified",
                    "Auto-scaling is on, so every server must sign in with a verified key: "
                    "press Check on this key under SSH keys first.",
                    status=409,
                ) from None
            if exc.code is not ConflictCode.RECORD_NOT_FOUND:
                raise
            raise ComputeRefusal(
                "ssh_connection_unavailable", "Choose a saved SSH key.", status=404
            ) from None
        return {"revision": revision, "ssh_connection_id": request.ssh_connection_id}

    async def _one_key(self) -> str:
        """The SSH key every server signs in with, or a refusal naming where to choose it."""
        key = await self.repository.sign_in_key()
        if key is None:
            raise ComputeRefusal("ssh_connection_required", SSH_KEY_REQUIRED, status=422)
        return key

    @staticmethod
    def _cloudlab_autoscaling_view(snapshot: dict[str, Any]) -> dict[str, Any]:
        raw_policy = dict(snapshot["policy"])
        revision = int(raw_policy.pop("revision", 0))
        fields = CloudLabAutoscalingPolicy.model_fields
        policy = CloudLabAutoscalingPolicy.model_validate(
            {key: value for key, value in raw_policy.items() if key in fields}
        ).model_dump(mode="json")
        policy["revision"] = revision
        return {**snapshot, "policy": policy}

    async def cloudlab_autoscaling(self) -> dict[str, Any]:
        """Return the safe singleton policy and its durable controller status."""
        return self._cloudlab_autoscaling_view(await self.repository.get_cloudlab_autoscaling())

    async def cloudlab_preferred_nodes(self) -> dict[str, Any]:
        """Return fresh public availability for the conservative node shortlist."""
        try:
            if self.cloudlab_inventory is not None:
                return await self.cloudlab_inventory.preferred_nodes()
        except CloudLabInventoryUnavailable:
            pass
        raise ComputeRefusal(
            "cloudlab_availability_unavailable",
            "CloudLab node availability is temporarily unavailable.",
            status=503,
        )

    async def set_cloudlab_autoscaling(
        self, request: UpdateCloudLabAutoscaling, *, actor_id: str, admin_ip: str
    ) -> dict[str, Any]:
        """Replace the whole policy; every save starts a new revision.

        Whether the account and the SSH key may be used is checked with the save.
        """
        policy = request.policy
        wanted = policy.model_dump(mode="json")
        current = self._cloudlab_autoscaling_view(await self.repository.get_cloudlab_autoscaling())[
            "policy"
        ]
        checks_account, needed_setups = pool_checks(current, wanted)
        configured = bool(
            policy.connection_id
            or policy.configuration
            or policy.deployment_profiles
            or policy.max_hosts
        )
        if configured and checks_account:
            if policy.connection_id is None:
                raise ComputeRefusal(
                    "autoscaling_connections_required",
                    f"Select a verified {self.registry.get(policy.provider_id).label} account.",
                    status=422,
                )
            entry, validated = await self._configuration(
                policy.provider_id,
                "provision",
                policy.connection_id,
                policy.configuration,
                deploy=True,
            )
            wanted["configuration"] = pool_configuration(entry, policy.configuration, validated)
        profiles = await self.deployment_profiles() if needed_setups else {}
        if not needed_setups <= profiles.keys():
            raise ComputeRefusal(
                "autoscaling_profile_unavailable",
                "Every autoscaling deployment profile must be configured and ready.",
                status=422,
            )
        saved = await self.repository.update_cloudlab_autoscaling(
            expected_revision=request.expected_revision,
            policy=wanted,
            profile_snapshots={
                profile_id: profiles[profile_id].model_dump(mode="json")
                for profile_id in needed_setups
            },
            actor_id=actor_id,
            admin_ip=admin_ip,
        )
        return self._cloudlab_autoscaling_view(saved)

    async def retry_autoscaling(self, *, actor_id: str, admin_ip: str) -> dict[str, Any]:
        """Let the pool try again what it gave up on, without a change of its settings."""
        saved = await self.repository.retry_autoscaling(actor_id=actor_id, admin_ip=admin_ip)
        return self._cloudlab_autoscaling_view(saved)

    async def connections(self) -> dict[str, Any]:
        """List accounts and SSH keys without their credentials."""
        return {
            "connections": [public_connection(r) for r in await self.repository.list_connections()]
        }

    async def create_connection(self, request: AddComputeConnection) -> dict[str, Any]:
        """Persist an encrypted credential under a newly allocated reference."""
        entry = self.registry.get(request.provider_id)
        secret = request.secret.get_secret_value()
        configuration = entry.validate_secret(request.configuration, secret)
        connection_id = str(uuid4())
        row = await self.repository.save_connection(
            connection_id=connection_id,
            name=request.name,
            provider_id=entry.id,
            configuration=configuration,
            secret_ciphertext=self.secrets.encrypt(connection_id, entry.id, secret),
            masked_summary=f"{entry.secret_label} configured",
            status="unverified",
            entered=True,
        )
        return public_connection(row)

    async def generate_ssh_key(self, name: str) -> dict[str, Any]:
        """Save a new Ed25519 SSH key made here; its private half is never returned."""
        private_key = (
            Ed25519PrivateKey.generate()
            .private_bytes(
                serialization.Encoding.PEM,
                serialization.PrivateFormat.OpenSSH,
                serialization.NoEncryption(),
            )
            .decode()
        )
        return await self.create_connection(
            AddComputeConnection(
                name=name, provider_id="existing_ssh", secret=SecretStr(private_key)
            )
        )

    async def update_connection(
        self, connection_id: str, request: UpdateComputeConnection
    ) -> dict[str, Any]:
        """Rotate in place without returning credentials or trusting stale editors."""
        old = await self._connection(connection_id)
        entry = self.registry.get(old["provider_id"])
        ciphertext: str | None = old["secret_ciphertext"]
        if request.secret is None:
            secret = self.secrets.decrypt(connection_id, entry.id, old["secret_ciphertext"])
        else:
            secret = request.secret.get_secret_value()
            if not self._same_secret(old, secret):
                ciphertext = None
        configuration = entry.validate_secret(
            old["configuration"] if request.configuration is None else request.configuration,
            secret,
            saved_configuration=old["configuration"],
        )
        row = await self.repository.save_connection(
            connection_id=connection_id,
            name=request.name or old["name"],
            provider_id=entry.id,
            configuration=configuration,
            # Encrypting it again would make the same secret look like a new one.
            secret_ciphertext=ciphertext or self.secrets.encrypt(connection_id, entry.id, secret),
            masked_summary=f"{entry.secret_label} configured",
            # Renaming the account must not make a refused credential usable again.
            status=(
                None
                if request.secret is None and old.get("status") in CONNECTION_UNUSABLE
                else "unverified"
            ),
            entered=request.secret is not None,
            expected_revision=request.expected_revision,
        )
        # A saved credential does not inherit the health of the previous one.
        for allocation in await self.repository.list_allocations():
            if (
                connection_id
                in (allocation.get("connection_id"), allocation.get("ssh_connection_id"))
                and allocation.get("external_id")
                and not allocation.get("release_committed_at")
            ):
                try:
                    await self.queue_inspection(
                        allocation,
                        request_key=f"connection:{connection_id}:{row['revision']}:{allocation['id']}",
                    )
                except StorageConflict as exc:
                    if exc.code not in {
                        ConflictCode.RELEASE_COMMITTED,
                        ConflictCode.ALLOCATION_NOT_FOUND,
                    }:
                        raise
        return public_connection(row)

    def _same_secret(self, connection: dict[str, Any], secret: str) -> bool:
        """Whether this secret is the stored one; one that cannot be read any more is another."""
        try:
            stored = self.secrets.decrypt(
                connection["id"], connection["provider_id"], connection["secret_ciphertext"]
            )
        except ComputeSecretError:
            return False
        return hmac.compare_digest(stored.encode(), secret.encode())

    async def validate_connection(self, connection_id: str) -> dict[str, Any]:
        """Check credential material; cloud adapters may additionally verify access."""
        row = await self._connection(connection_id)
        entry = self.registry.get(row["provider_id"])
        secret = self.secrets.decrypt(connection_id, entry.id, row["secret_ciphertext"])
        configuration = entry.validate_secret(
            row["configuration"], secret, saved_configuration=row["configuration"]
        )
        try:
            await entry.validate_connection(connection_id, configuration)
        except ProviderError as exc:
            if exc.code == "credential_invalid":
                await self._keep_refusal(connection_id, row["revision"])
            raise
        saved = await self.repository.save_connection(
            connection_id=connection_id,
            name=row["name"],
            provider_id=entry.id,
            configuration=configuration,
            secret_ciphertext=row["secret_ciphertext"],
            masked_summary=row["masked_summary"],
            status="verified",
            expected_revision=row["revision"],
        )
        return public_connection(saved)

    async def _keep_refusal(self, connection_id: str, revision: int) -> None:
        """Record a refusal on the account; a failure must not replace the provider's answer."""
        try:
            await self.repository.reject_connection(connection_id=connection_id, revision=revision)
        except Exception as exc:
            logger.warning(
                "compute_account_refusal_not_recorded",
                extra={"connection_id": connection_id, "error_type": type(exc).__name__},
            )

    async def remove_connection(self, connection_id: str, *, expected_revision: int) -> None:
        """Forget an unused account or SSH key together with its encrypted credential."""
        await self.repository.remove_connection(
            connection_id=connection_id, expected_revision=expected_revision
        )

    async def add_server(self, request: AddServerRequest, *, actor: str) -> dict[str, Any]:
        """Record one attachment or acquisition before any external side effect."""
        kind = "acquire"
        parameters = request.model_dump(mode="json")
        existing = await self._existing(request.request_id, kind, parameters)
        if existing is not None:
            return existing
        entry, config = await self._configuration(
            request.provider_id,
            request.mode,
            request.connection_id,
            request.configuration,
            deploy=True,
        )
        try:
            profile = await self._deployment_profile(request.deployment_profile)
        except ComputeRefusal:
            # A duplicate request may have claimed the last free profile meanwhile.
            existing = await self._existing(request.request_id, kind, parameters)
            if existing is not None:
                return existing
            raise
        # A node the provider prepares keeps sandboxes at the path it prepared.
        storage_path = request.sandbox_storage_path or (
            provisioned_storage_path(entry.id) if request.mode == "provision" else None
        )
        if storage_path is not None:
            profile = profile.model_copy(update={"sandbox_storage_path": storage_path})
        if request.policy.enabled and (
            not entry.provider.capabilities().can_extend or request.mode != "provision"
        ):
            raise ComputeRefusal(
                "renewal_not_managed",
                "Enable renewal after explicitly adopting the allocation's management scope.",
            )
        operation = await self.repository.create_allocation_operation(
            request_id=request.request_id,
            fingerprint=fingerprint(kind, parameters),
            kind=kind,
            allocation={
                "name": request.name,
                "provider_id": entry.id,
                "mode": request.mode,
                "connection_id": config["credential_ref"],
                "ssh_connection_id": _sign_in_key(entry, config),
                "management_mode": "manage" if request.mode == "provision" else "observe",
                "lease_managed": entry.provider.capabilities().can_extend,
                "release_supported": entry.provider.capabilities().can_release,
                "configuration": config,
                "external_id": config.get("external_id"),
                "deployment_profile": profile.model_dump(mode="json"),
                "policy": request.policy.model_dump(mode="json"),
            },
            parameters=parameters,
            requested_by=actor,
        )
        return await self.operation_view(operation)

    async def check_server(self, request: CheckServerRequest, *, actor: str) -> dict[str, Any]:
        """Run server setup's read-only preflight on a machine before it is added."""
        if self.bootstrap is None:
            raise ComputeRefusal(
                "check_unavailable", "Server checks are not available here.", status=503
            )
        entry, config = await self._configuration(
            request.provider_id,
            "attach",
            None,
            request.configuration,
            deploy=True,
        )
        profile = await self._deployment_profile(request.deployment_profile)
        if request.sandbox_storage_path is not None:
            profile = profile.model_copy(
                update={"sandbox_storage_path": request.sandbox_storage_path}
            )
        try:
            observation = await entry.provider.inspect(
                ResourceRef(external_id="server-check", config=config)
            )
            (node,) = observation.nodes
            result = await self.bootstrap.preflight(node, profile)
        except ProviderError as exc:
            message = _CHECK_FAILURES.get(exc.code, str(exc))
            check: dict[str, Any] = {
                "ready": False,
                "reachable": False,
                "operating_system": None,
                "architecture": None,
                "blocked_reasons": [{"code": exc.code, "message": message}],
            }
        else:
            blocked = bootstrap_reasons(result.blocked_reasons)
            if not result.ready and not blocked:
                blocked = [
                    {
                        "code": "bootstrap_not_ready",
                        "message": "The server did not pass the checks.",
                    }
                ]
            check = {
                "ready": result.ready,
                "reachable": True,
                "operating_system": result.operating_system or None,
                "architecture": result.architecture or None,
                "blocked_reasons": blocked,
            }
        logger.info(
            "compute_server_checked",
            extra={
                "actor": actor,
                "connection_id": config["credential_ref"],
                "address": config.get("address"),
                "port": config.get("port"),
                "ready": check["ready"],
                "reachable": check["reachable"],
                "blocked": [reason["code"] for reason in check["blocked_reasons"]],
            },
        )
        return check

    async def import_resource(self, request: ImportComputeRequest, *, actor: str) -> dict[str, Any]:
        """Import observation only, with no SSH deployment or management authority."""
        parameters = request.model_dump(mode="json")
        existing = await self._existing(request.request_id, "import", parameters)
        if existing is not None:
            return existing
        entry, config = await self._configuration(
            request.provider_id,
            "attach",
            request.connection_id,
            request.configuration,
            deploy=False,
        )
        operation = await self.repository.create_allocation_operation(
            request_id=request.request_id,
            fingerprint=fingerprint("import", parameters),
            kind="import",
            allocation={
                "name": request.name,
                "provider_id": entry.id,
                "mode": "attach",
                "connection_id": request.connection_id,
                "configuration": config,
                "external_id": config.get("external_id"),
                "lease_managed": entry.provider.capabilities().can_extend,
                "release_supported": entry.provider.capabilities().can_release,
                "policy": RenewalPolicy().model_dump(mode="json"),
            },
            parameters=parameters,
            requested_by=actor,
        )
        return await self.operation_view(operation)

    async def update_policy(
        self, allocation_id: str, request: UpdateComputePolicy, *, actor_id: str, admin_ip: str
    ) -> dict[str, Any]:
        """Save policy independently from the result of a future renewal."""
        row = await self._allocation(allocation_id)
        self._require_manual_policy_control(row)
        entry = self.registry.get(row["provider_id"])
        mode = request.management_mode or row["management_mode"]
        if request.management_mode == "manage" and not row.get("scope_complete"):
            raise ComputeRefusal(
                "unmanaged_scope", "The complete allocation scope has not been verified."
            )
        if request.policy.enabled:
            if not self.secrets.configured or not entry.provider.capabilities().can_extend:
                raise ComputeRefusal(
                    "renewal_unavailable", "This allocation cannot be automatically renewed."
                )
            if mode != "manage" or not row.get("scope_complete"):
                raise ComputeRefusal(
                    "unmanaged_scope",
                    "Review and adopt the complete allocation before enabling renewal.",
                )
        if request.policy.rotation_enabled:
            self._require_movable(row, entry)
        updated = await self.repository.update_policy(
            allocation_id=allocation_id,
            expected_revision=request.expected_revision,
            policy=request.policy.model_dump(mode="json"),
            management_mode=request.management_mode,
            actor_id=actor_id,
            admin_ip=admin_ip,
        )
        return self.allocation_view({**row, **updated})

    async def extend(
        self, allocation_id: str, request: ExtendComputeRequest, *, actor: str
    ) -> dict[str, Any]:
        """Submit one absolute target; retries do not extend relative to retry time."""
        parameters = {"allocation_id": allocation_id, **request.model_dump(mode="json")}
        existing = await self._existing(request.request_id, "extend", parameters)
        if existing is not None:
            return existing
        row = await self._allocation(allocation_id)
        self._require_managed(row, "extend")
        self._require_accepted_account(row)
        if request.target_expires_at <= datetime.now(UTC):
            raise ComputeRefusal(
                "invalid_expiration", "The requested expiration must be in the future.", status=422
            )
        return await self._queue("extend", request.request_id, parameters, actor)

    async def rotate(
        self, allocation_id: str, request: RotateComputeRequest, *, actor: str
    ) -> dict[str, Any]:
        """Queue a move of the server's Host to a replacement node now."""
        row = await self._allocation(allocation_id)
        self._require_manual_policy_control(row)
        parameters = {
            "allocation_id": allocation_id,
            **request.model_dump(mode="json"),
            "trigger": "manual",
        }
        existing = await self._existing(request.request_id, "rotate", parameters)
        if existing is not None:
            return existing
        self._require_managed(row, "release")
        self._require_accepted_account(row)
        self._require_movable(row, self.registry.get(row["provider_id"]))
        if len(row.get("hosts") or []) != 1 or len(row.get("nodes") or []) != 1:
            raise ComputeRefusal(
                "rotation_unsupported", "Only a server running exactly one Host can move."
            )
        if not RenewalPolicy.model_validate(row.get("policy") or {}).node_types:
            raise ComputeRefusal(
                "rotation_node_types_missing",
                "List the node types a replacement may use in the renewal policy first.",
                status=422,
            )
        if row["revision"] != request.expected_revision:
            raise ComputeRefusal(
                "revision_conflict", "The allocation changed; refresh it before moving its Host."
            )
        try:
            return await self._queue("rotate", request.request_id, parameters, actor)
        except StorageConflict as exc:
            if exc.code is ConflictCode.ROTATION_IN_PROGRESS:
                raise ComputeRefusal(
                    "rotation_in_progress", "This server is already moving to a replacement node."
                ) from None
            raise

    @staticmethod
    def _require_movable(row: dict[str, Any], entry: ComputeProviderRegistration) -> None:
        """A Host moves only between nodes this control plane creates and can trust unseen."""
        refused = replacement_refusal(row, provider_replaces=_replaces(entry))
        if refused is not None:
            raise ComputeRefusal(*refused)

    def lease_support(self) -> LeaseSupport:
        """What the configured providers can do with a lease."""
        entries = self.registry.entries
        return LeaseSupport(
            renews=frozenset(
                name
                for name, entry in entries.items()
                if self.secrets.configured and entry.provider.capabilities().can_extend
            ),
            replaces=frozenset(name for name, entry in entries.items() if _replaces(entry)),
        )

    async def retire(
        self, allocation_id: str, request: RetireComputeRequest, *, actor: str
    ) -> dict[str, Any]:
        """Persist retirement intent; the worker rechecks all dependencies."""
        parameters = {"allocation_id": allocation_id, **request.model_dump(mode="json")}
        existing = await self._existing(request.request_id, "retire", parameters)
        if existing is not None:
            return existing
        row = await self._allocation(allocation_id)
        self._require_managed(row, "release")
        if row["revision"] != request.expected_revision:
            raise ComputeRefusal(
                "revision_conflict", "The allocation changed; refresh its impact before retrying."
            )
        return await self._queue("retire", request.request_id, parameters, actor)

    async def register_node(self, token: str, host_keys: list[str]) -> None:
        """Record a new node's SSH host keys against its one-time token.

        Every refusal for an unusable token looks the same. The same keys again succeed;
        a different set never replaces the registered one.
        """
        not_found = ComputeRefusal(
            "registration_not_found", "No open registration matches this token.", status=404
        )
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", token):
            raise not_found
        keys = normalize_host_keys(host_keys)
        outcome = await self.repository.complete_node_registration(
            token_hash=hash_secret(token), host_keys=keys
        )
        if outcome == "conflict":
            raise ComputeRefusal(
                "registration_conflict",
                "Different host keys are already registered for this node.",
                status=409,
            )
        if outcome not in {"registered", "replayed"}:
            raise not_found

    async def servers(self) -> dict[str, Any]:
        """Read inventory through the independent query surface."""
        return await self.queries.servers()

    async def remove_server(self, allocation_id: str, *, expected_revision: int) -> None:
        """Remove local server records after the store verifies lifecycle safety."""
        await self.repository.remove_allocation(
            allocation_id=allocation_id, expected_revision=expected_revision
        )

    async def force_remove_server(
        self,
        allocation_id: str,
        *,
        expected_revision: int,
        on_ended: Callable[[], Awaitable[None]],
    ) -> ConflictCode | None:
        """Remove a server whose machine an administrator states is gone.

        The provider is not asked. ``on_ended`` runs as soon as the statement is saved.
        A refusal before that raises; a removal refused after it keeps the ended
        server's records and is returned.
        """
        revision = await self.repository.record_allocation_gone(
            allocation_id=allocation_id,
            expected_revision=expected_revision,
            quiet_seconds=RECLAIMED_QUIET_SECONDS,
        )
        if revision is not None:
            await on_ended()
        await self.repository.lose_reclaimed_groups(
            allocation_id=allocation_id, quiet_seconds=RECLAIMED_QUIET_SECONDS
        )
        try:
            await self.repository.remove_allocation(
                allocation_id=allocation_id,
                expected_revision=expected_revision if revision is None else revision,
            )
        except StorageConflict as exc:
            if revision is None:
                raise
            return exc.code
        return None

    def allocation_view(self, row: dict[str, Any]) -> dict[str, Any]:
        """Use the same public projection for command responses and queries."""
        return self.queries.allocation_view(row)

    async def operations(self, *, request_id: str | None = None) -> dict[str, Any]:
        """Recover submitted work even after the browser lost its response."""
        rows = await self.repository.list_operations(request_id=request_id)
        # Scheduled inspections fill the list with a few servers' operations, and
        # reading each one's allocation by itself is several queries a row.
        allocations = {row["id"]: row for row in await self.repository.list_allocations()}
        return {
            "operations": [
                self._operation_view(row, allocations.get(row.get("allocation_id") or ""))
                for row in rows
            ]
        }

    async def retirement_impact(self, allocation_id: str) -> dict[str, Any]:
        """Read the full release scope from one database snapshot."""
        return await self.queries.retirement_impact(allocation_id)

    async def operation_view(self, row: dict[str, Any]) -> dict[str, Any]:
        """One operation, with its allocation as it is now."""
        allocation = (
            await self.repository.get_allocation(row["allocation_id"])
            if row.get("allocation_id")
            else None
        )
        return self._operation_view(row, allocation)

    @staticmethod
    def _operation_view(row: dict[str, Any], allocation: dict[str, Any] | None) -> dict[str, Any]:
        """Check the irreversible boundary before advertising cancellation."""
        result = public_operation(
            row, release_committed=bool(allocation and allocation.get("release_committed_at"))
        )
        if (
            row["kind"] == "acquire"
            and row["state"] == "unknown"
            and allocation
            and not allocation.get("external_id")
            and not row.get("result", {}).get("resource_ref")
        ):
            result["allowed_actions"].append("resolve")
        if acquisition_absence_confirmable(row, allocation):
            result["allowed_actions"].append("confirm_absent")
        if autoscaling_operation_is_terminal(row, allocation):
            result["allowed_actions"] = [
                action for action in result["allowed_actions"] if action not in {"retry", "cancel"}
            ]
        elif autoscaling_retirement_needs_settlement(row, allocation):
            result["allowed_actions"] = [
                action for action in result["allowed_actions"] if action != "cancel"
            ]
        if autoscaling_acquire_can_cancel(row, allocation):
            result["allowed_actions"].append("cancel")
        if (
            allocation
            and allocation.get("release_committed_at")
            and row["kind"] not in {"retire", "inspect", "discard"}
        ):
            # The dispatcher claims no ordinary mutation after release.
            result["allowed_actions"] = (
                ["cancel"] if rotation_outlived_source(row, allocation) else []
            )
        return result

    async def cancel_operation(
        self, operation_id: str, *, acknowledged_reason: str | None = None
    ) -> dict[str, Any]:
        """Cancel an operation; a move's copy goes only with proof, or once that is confirmed.

        The old server is asked now. What it answered when the move last ran, or stopped, says
        nothing about its files today.
        """
        shown = False
        operation = await self.repository.get_operation(operation_id)
        if operation is not None and acknowledged_reason is None:
            copied = await self._copy_at_stake(operation)
            if copied is not None:
                shown = await self._source_shows_files(operation)
                if not shown and not await self.repository.record_last_copy(
                    operation_id, candidate_id=copied, reason=SOURCE_SILENT_COPY_KEPT
                ):
                    # A worker took the move up meanwhile.
                    raise StorageConflict(ConflictCode.OPERATION_IN_FLIGHT)
        return await self.operation_view(
            await self.repository.cancel_operation(
                operation_id, acknowledged_reason=acknowledged_reason, source_shows_files=shown
            )
        )

    async def _copy_at_stake(self, operation: dict[str, Any]) -> str | None:
        """The replacement whose copy a cancel of this move deletes, if nothing says so yet."""
        result = operation.get("result") or {}
        if (
            operation["kind"] != "rotate"
            or operation["state"] not in {"pending", "waiting", "blocked"}
            or last_copy_reason(result) is not None
            or rotation_switching(result)
        ):
            return None
        source = await self.repository.get_allocation(operation["allocation_id"])
        if source is None or source.get("observed_state") in {"terminated", "absent"}:
            # The store refuses that cancel, or keeps the replacement.
            return None
        return await self.repository.copied_replacement(operation["id"])

    async def _source_shows_files(self, operation: dict[str, Any]) -> bool:
        allocation = await self.repository.get_allocation(operation["allocation_id"])
        if allocation is None or self.bootstrap is None:
            return False
        return await source_holds_files(self.repository, self.bootstrap, operation, allocation)

    async def resolve_operation(self, operation_id: str, external_id: str) -> dict[str, Any]:
        """Record a deliberate adoption; the worker verifies its provider scope before deployment."""
        operation = await self.repository.get_operation(operation_id)
        if operation is None:
            raise ComputeRefusal("operation_not_found", "The operation does not exist.", status=404)
        if operation["kind"] != "acquire" or operation["state"] != "unknown":
            raise ComputeRefusal(
                "resolution_not_allowed", "Only an unknown acquisition can be resolved this way."
            )
        if operation.get("result", {}).get("resource_ref"):
            raise ComputeRefusal(
                "resolution_not_allowed",
                "This operation already identified its resource; retry observation.",
            )
        allocation = await self._allocation(operation["allocation_id"])
        if allocation.get("release_committed_at"):
            raise ComputeRefusal(
                "resolution_not_allowed", "This allocation has already been released."
            )
        entry = self.registry.get(allocation["provider_id"])
        config = entry.provider.validate_config(
            "attach", {**allocation["configuration"], "external_id": external_id}
        )
        resolved = await self.repository.resolve_acquisition(
            operation_id=operation_id, external_id=config["external_id"]
        )
        return await self.operation_view(resolved)

    async def queue_inspection(
        self, row: dict[str, Any], *, request_key: str, looks_for_gone: bool = False
    ) -> None:
        """Queue a read of the server, or a look for one taken as gone (``ComputeGone``)."""
        parameters: dict[str, Any] = {"allocation_id": row["id"]}
        if looks_for_gone:
            parameters[LOOKS_FOR_GONE] = True
        await self.repository.create_operation(
            request_id=request_key,
            fingerprint=fingerprint("inspect", parameters),
            kind="inspect",
            allocation_id=row["id"],
            parameters=parameters,
            requested_by=None,
        )

    async def _queue(
        self, kind: str, request_id: str, parameters: dict[str, Any], actor: str
    ) -> dict[str, Any]:
        operation = await self.repository.create_operation(
            request_id=request_id,
            fingerprint=fingerprint(kind, parameters),
            kind=kind,
            allocation_id=parameters["allocation_id"],
            parameters=parameters,
            requested_by=actor,
        )
        return await self.operation_view(operation)

    async def _existing(
        self, request_id: str, kind: str, parameters: dict[str, Any]
    ) -> dict[str, Any] | None:
        rows = await self.repository.list_operations(request_id=request_id)
        if not rows:
            return None
        row = rows[0]
        if row["fingerprint"] != fingerprint(kind, parameters):
            raise ComputeRefusal(
                "idempotency_conflict", "This request ID belongs to different parameters."
            )
        return await self.operation_view(row)

    async def _connection(
        self, connection_id: str, provider_id: str | None = None
    ) -> dict[str, Any]:
        row = await self.repository.get_connection(connection_id)
        if row is None:
            raise ComputeRefusal(
                "connection_not_found", "The selected connection no longer exists.", status=404
            )
        if provider_id is not None and row["provider_id"] != provider_id:
            raise ComputeRefusal(
                "connection_provider_mismatch",
                "The connection belongs to a different provider.",
                status=422,
            )
        return row

    async def _allocation(self, allocation_id: str) -> dict[str, Any]:
        row = await self.repository.get_allocation(allocation_id)
        if row is None:
            raise ComputeRefusal(
                "allocation_not_found", "The allocation does not exist.", status=404
            )
        return row

    async def _running_release(self) -> str | None:
        """The commit this control plane deploys, or None when its Host bundle is unreadable."""
        if self.automatic_setup is None:
            return None
        try:
            release = await asyncio.to_thread(
                load_control_plane_host_release, self.automatic_setup.release_directory
            )
        except Exception as exc:
            logger.warning(
                "compute_running_release_unreadable", extra={"error_type": type(exc).__name__}
            )
            return None
        return None if release is None else release.sha

    async def _deployment_profile(self, requested: str | None) -> DeploymentProfile:
        """Choose configured setup capacity without sharing a live sandbox manager endpoint."""
        profiles = await self.deployment_profiles()
        reserved = set(await self.repository.list_reserved_deployment_profiles())
        if requested is not None:
            if requested not in profiles:
                raise ComputeRefusal(
                    "profile_unavailable",
                    "The requested server setup is not configured.",
                    status=422,
                )
            if requested in reserved:
                raise ComputeRefusal(
                    "deployment_profile_reserved",
                    "The requested server setup is reserved for autoscaling.",
                )
            return profiles[requested]
        if not profiles:
            raise ComputeRefusal(
                "profile_unavailable",
                "Server setup is not configured on the control plane.",
                status=422,
            )
        allocations = await self.repository.list_allocations()
        occupied = {
            (row.get("deployment_profile") or {}).get("id")
            for row in allocations
            if row.get("observed_state") not in {"terminated", "absent"}
        }
        free = [
            profile
            for profile in profiles.values()
            if profile.id not in occupied and profile.id not in reserved
        ]
        if not free:
            raise ComputeRefusal(
                "profile_unavailable",
                "All server setups are in use. Prepare another under Server setup before adding a server.",
                status=409,
            )
        # An idle setup keeps the release it was made from, whose sandbox image may no
        # longer be provable: prefer one on the running release, then the oldest. The
        # repository rechecks occupancy under its allocation lock.
        running = await self._running_release()
        chosen = next((profile for profile in free if profile.deployment_sha == running), free[0])
        if running is not None and chosen.deployment_sha != running:
            logger.warning(
                "compute_setup_not_on_running_release",
                extra={
                    "deployment_profile": chosen.id,
                    "deployment_sha": chosen.deployment_sha,
                    "running_sha": running,
                },
            )
        return chosen

    async def _configuration(
        self,
        provider_id: str,
        mode: str,
        connection_id: str | None,
        supplied: dict[str, Any],
        *,
        deploy: bool,
    ) -> tuple[ComputeProviderRegistration, dict[str, Any]]:
        """Validate a server's configuration with its account and the one SSH key."""
        entry = self.registry.get(provider_id)
        if entry.credential_kind == "ssh_key":
            connection_id = await self._one_key()
        if connection_id is None:
            raise ComputeRefusal(
                "connection_required", f"Choose a {entry.label} account.", status=422
            )
        account = await self._connection(connection_id, provider_id)
        if account.get("status") == CONNECTION_REJECTED:
            raise ComputeRefusal(
                "connection_rejected",
                f"The provider rejected the credential of {account['name']}. Save a working "
                "one under Cloud accounts, then try again.",
                status=422,
            )
        self._require_present_address(account.get("status"), account.get("entered_for"))
        if not self.secrets.configured:
            raise ComputeRefusal(
                "secret_store_unavailable", "Compute secret storage is not configured.", status=503
            )
        ssh_connection_id = None
        if entry.ssh_credential_fields is not None and deploy:
            ssh_connection_id = await self._one_key()
            await self._connection(ssh_connection_id, "existing_ssh")
        effective = dict(supplied)
        if provider_id in PROVIDER_DEFAULTS:
            defaults = await self.provider_defaults(provider_id)
            if provider_id == "chameleon":
                # Its saved defaults do not cover the whole form, such as host-key checking.
                defaults = {
                    **{
                        field["key"]: field["default"]
                        for field in entry.fields
                        if "default" in field
                    },
                    **defaults,
                }
            for field in entry.fields:
                key = field["key"]
                if field.get("modes") and mode not in field["modes"]:
                    continue
                if field.get("deployment_only") and not deploy:
                    continue
                value = defaults.get(key)
                if key not in effective and value is not None and value != "":
                    effective[key] = value
        config = entry.configuration(effective, connection_id, ssh_connection_id, mode=mode)
        return entry, entry.provider.validate_config(mode, config)

    @staticmethod
    def _require_accepted_account(row: dict[str, Any]) -> None:
        """Refuse a provider call that the server's account is known to be refused."""
        if row.get("connection_status") == CONNECTION_REJECTED:
            raise ComputeRefusal(
                "connection_rejected",
                "The provider rejected the credential of this server's account. Save a "
                "working one under Cloud accounts, then try again.",
                status=422,
            )
        ComputeCommands._require_present_address(
            row.get("connection_status"), row.get("connection_entered_for")
        )

    @staticmethod
    def _require_present_address(status: str | None, entered_for: str | None) -> None:
        """Refuse a provider call with a token that was entered for another address."""
        if status == CONNECTION_NEEDS_TOKEN:
            reason = needs_token_reason(entered_for)
            raise ComputeRefusal(reason["code"], reason["message"], status=422)

    def _require_managed(self, row: dict[str, Any], capability: str) -> None:
        caps = self.registry.get(row["provider_id"]).provider.capabilities()
        supported = caps.can_extend if capability == "extend" else caps.can_release
        if not supported:
            raise ComputeRefusal(
                "unsupported_capability", "The provider does not support this resource operation."
            )
        if row.get("management_mode") != "manage":
            raise ComputeRefusal(
                "unmanaged_scope",
                "Explicitly adopt resource management before changing its lifecycle.",
            )
        if row.get("release_committed_at") or row.get("observed_state") == "terminated":
            raise ComputeRefusal(
                "release_committed", "The resource is already releasing or terminated."
            )
        if capability == "release" and not row.get("deployment_profile"):
            raise ComputeRefusal(
                "inventory_unavailable",
                "Attach a deployment profile and configured SSH connection before releasing this resource.",
            )

    @staticmethod
    def _require_manual_policy_control(row: dict[str, Any]) -> None:
        """Keep per-node renewal and replacement inside the owning pool policy."""
        if row.get("autoscaling_owned"):
            raise ComputeRefusal(
                "autoscaling_managed",
                "This server's renewal policy and node replacement are managed by autoscaling.",
            )


def _sign_in_key(entry: ComputeProviderRegistration, config: dict[str, Any]) -> str | None:
    """The SSH key a server's configuration signs in with, as ``_configuration`` chose it."""
    if entry.ssh_credential_fields is None:
        return None
    named = config.get(entry.ssh_credential_fields[0])
    return named if isinstance(named, str) and named else None
