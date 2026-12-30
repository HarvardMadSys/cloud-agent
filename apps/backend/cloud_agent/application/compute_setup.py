"""Prepare encrypted, recoverable Host setups from the deployed release.

Only an explicit administrator action provisions infrastructure access. Pending
profiles checkpoint generated keys before SSH changes and remain unavailable to
allocation until every tunnel is provisioned. Retries reuse those exact inputs.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import os
import re
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from dotenv import dotenv_values

from cloud_agent.domain.compute import SSH_KEY_REQUIRED, ComputeRefusal, fingerprint
from cloud_agent.domain.compute_forms import SERVER_SETUP, default_of, flattened, nested
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import SshConnection
from cloud_agent.providers.compute.sandbox_image import find_published_sandbox_image
from cloud_agent.providers.compute.setup_tunnels import (
    REVERSE_PORTS,
    ControlPlaneEndpoint,
    generate_tunnel_key,
    tunnel_username,
)
from cloud_agent.settings import text_setting
from cloud_agent.tokens import signing_key_configured

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from cloud_agent.domain.compute_values import AutomaticDeploymentSetup, SetupMachine
    from cloud_agent.ports.compute_resources import ComputeResourceRepository
    from cloud_agent.providers.compute.compute_secrets import (
        ComputeSecretResolver,
        ComputeSecretStore,
    )
    from cloud_agent.providers.compute.setup_tunnels import SshTunnelSetup

#: The model-tunnel's alias and port on the group bridges, from the host Compose file.
_SANDBOX_MODEL_RELAY_URL = "http://agent-models:8000"


@dataclass(frozen=True)
class HostRelease:
    """One build-produced archive shared by every route slot of this release."""

    sha: str
    digest: str
    bundle: bytes
    path: Path


class HostReleaseError(Exception):
    """The embedded host bundle is missing or belongs to another commit."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


_RELEASE_UNAVAILABLE = (
    "automatic_release_unavailable",
    "Preparing servers needs the Host bundle included in the control-plane release. Update the deployment, or use Add by hand under Server setup.",
)
_RELEASE_MISMATCH = (
    "automatic_release_mismatch",
    "The Host bundle does not match the running control-plane release. Update the deployment before preparing servers.",
)
_HOST_BUNDLE_FILES = {
    "deploy/host/sandbox_host.sh",
    "deploy/host/setup_kata_runtime.sh",
    "deploy/host/docker-compose.sandbox.yml",
    "pyproject.toml",
}

# Per release directory: reloaded when either file's stats or the expected SHA change.
_HostReleaseKey = tuple[str, int, int, int, int, str]
_HOST_RELEASE_MEMO: dict[str, tuple[_HostReleaseKey, HostRelease]] = {}


def _invalid_bundle(message: str) -> ComputeRefusal:
    return ComputeRefusal("invalid_configuration", message, status=422)


def validate_host_bundle(bundle: bytes) -> None:
    """Refuse an unsafe or incomplete host archive."""
    unsafe = _invalid_bundle("The release bundle is invalid or unsafe.")
    try:
        with tarfile.open(fileobj=io.BytesIO(bundle), mode="r:*") as archive:
            names: set[str] = set()
            for member in archive.getmembers():
                name = member.name.removeprefix("./")
                if (
                    not name
                    or name.startswith("/")
                    or ".." in name.split("/")
                    or not (member.isdir() or member.isfile())
                    or name in {".env", ".compute-identity.json"}
                    or name.startswith((".compute-secrets/", ".git/"))
                ):
                    raise unsafe
                names.add(name)
    except (tarfile.TarError, OSError, ValueError):
        raise unsafe from None
    if not names >= _HOST_BUNDLE_FILES:
        raise _invalid_bundle("The release bundle is missing the Host recipe.")


def load_host_release(directory: Path) -> HostRelease:
    """Read the host archive shipped beside this control plane."""
    try:
        manifest_path = directory / "release.json"
        if manifest_path.is_symlink() or manifest_path.stat().st_size > 4096:
            raise ValueError
        manifest = json.loads(manifest_path.read_text())
        sha = manifest["source_commit"]
        digest = manifest["source_sha256"]
        if (
            manifest.get("format_version") != 1
            or manifest.get("bundle") != "source.tar.gz"
            or not isinstance(sha, str)
            or not re.fullmatch(r"[a-f0-9]{40}", sha)
            or not isinstance(digest, str)
            or not re.fullmatch(r"[a-f0-9]{64}", digest)
        ):
            raise ValueError
        bundle_path = directory / "source.tar.gz"
        if bundle_path.is_symlink() or not 0 < bundle_path.stat().st_size <= 64 * 1024 * 1024:
            raise ValueError
        bundle = bundle_path.read_bytes()
        if hashlib.sha256(bundle).hexdigest() != digest:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError):
        raise HostReleaseError(*_RELEASE_UNAVAILABLE) from None
    if sha != os.environ.get("AGENT_DEPLOYMENT_SHA", ""):
        raise HostReleaseError(*_RELEASE_MISMATCH)
    return HostRelease(sha, digest, bundle, bundle_path)


def load_control_plane_host_release(directory: Path | None = None) -> HostRelease | None:
    """Return this process's host bundle, or None when it cannot be deployed.

    Called on every schedule pass, so a successful load is memoized rather than
    re-reading and re-hashing the archive.
    """
    directory = directory or Path("/app/compute-host-release")
    if not directory.is_dir():
        return None
    try:
        manifest_stat = (directory / "release.json").stat()
        bundle_stat = (directory / "source.tar.gz").stat()
    except OSError:
        return None
    key = (
        str(directory),
        manifest_stat.st_mtime_ns,
        manifest_stat.st_size,
        bundle_stat.st_mtime_ns,
        bundle_stat.st_size,
        os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
    )
    memo = _HOST_RELEASE_MEMO.get(str(directory))
    if memo is not None and memo[0] == key:
        return memo[1]
    try:
        release = load_host_release(directory)
        validate_host_bundle(release.bundle)
    except (HostReleaseError, ComputeRefusal):
        return None
    _HOST_RELEASE_MEMO[str(directory)] = (key, release)
    return release


def _shown(values: dict[str, Any]) -> dict[str, Any]:
    """The setup values an administrator sees, by path; one that is not stored is its default.

    The SSH key of the control-plane machine is none of them: each run names its own.
    """
    stored = flattened(values)
    shown = {}
    for path in SERVER_SETUP.fields:
        value = stored.get(path)
        value = default_of(f"{SERVER_SETUP.name}.{path}") if value is None else value
        if value is not None:
            shown[path] = value
    return shown


def _saved_request(request: AutomaticDeploymentSetup, commit: str) -> dict[str, Any]:
    """The run as it is saved: its inputs, and the commit that it installs."""
    return {"request": request.model_dump(mode="json"), "source_commit": commit}


class AutomaticComputeSetup:
    """Generate setup inputs without exposing them through the administrator API."""

    def __init__(
        self,
        *,
        repository: ComputeResourceRepository,
        secrets: ComputeSecretStore,
        resolver: ComputeSecretResolver,
        tunnels: SshTunnelSetup,
        release_directory: Path = Path("/app/compute-host-release"),
        published_sandbox_image: Callable[[str], Awaitable[str | None]] = (
            find_published_sandbox_image
        ),
    ) -> None:
        self.repository = repository
        self.published_sandbox_image = published_sandbox_image
        self.secrets = secrets
        self.resolver = resolver
        self.tunnels = tunnels
        self.release_directory = release_directory

    def _release(self) -> HostRelease:
        try:
            release = load_host_release(self.release_directory)
        except HostReleaseError as exc:
            raise ComputeRefusal(exc.code, str(exc), status=503) from None
        validate_host_bundle(release.bundle)
        return release

    def status(self) -> dict[str, Any]:
        """Return only release readiness and actionable non-secret prerequisites."""
        sha = None
        blocked = []
        try:
            sha = self._release().sha
        except ComputeRefusal as exc:
            blocked.append({"code": exc.code, "message": str(exc)})
        blocked.extend(self._missing_credentials())
        return {"available": not blocked, "deployment_sha": sha, "blocked_reasons": blocked}

    def _missing_credentials(self) -> list[dict[str, str]]:
        """The deployment credentials setup needs and does not have, as blocked reasons."""
        blocked = []
        if not self.secrets.configured:
            blocked.append(
                {
                    "code": "credential_unavailable",
                    "message": "Save the server credential key in Admin Settings.",
                }
            )
        if not signing_key_configured():
            blocked.append(
                {
                    "code": "host_signing_key_missing",
                    "message": "Save the server signing key in Admin Settings.",
                }
            )
        return blocked

    async def read_status(self) -> dict[str, Any]:
        """Restore non-secret infrastructure inputs and interrupted request identity."""
        status = await asyncio.to_thread(self.status)
        saved = await self.repository.provider_defaults("automatic_setup")
        request, values = saved.get("request"), saved.get("values")
        if not isinstance(request, dict):
            first = nested(flattened(values or {}))
            control = first.setdefault("control", {})
            if not control.get("address"):
                named = os.environ.get("AGENT_CONTROL_PLANE_SSH_HOST", "")
                control["address"] = named.strip()
            status["machine_defaults"] = first
            return status
        defaults = {key: value for key, value in request.items() if key != "request_id"}
        request_id = request.get("request_id")
        slots = [
            row["configuration"].get("automatic_setup", {})
            for row in await self.repository.list_deployment_profiles()
        ]
        # The slots of a run become ready together, so one of them tells that it finished.
        finished = {slot["request_id"] for slot in slots if slot.get("ready")}
        pending = None
        # A finished setup stays finished when one of its slots is removed later.
        if saved.get("completed"):
            finished.add(request_id)
        elif saved.get("source_commit") == status["deployment_sha"]:
            own = [slot for slot in slots if slot.get("request_id") == request_id]
            if len(own) != defaults.get("slots") or not all(slot.get("ready") for slot in own):
                pending = request_id
        status["finished_request_ids"] = sorted(finished - {pending})
        given = _shown(request)
        entered = given if values is None else _shown(values)
        changed = entered != given
        status["values_changed"] = changed
        # Without the key of the last run, which the next one need not use. An open page of the
        # release before reads an address as a text.
        status["defaults"] = nested({"control.address": "", **entered}) if changed else defaults
        # An interrupted run had other values, so it cannot be taken up again with these.
        status["pending_request_id"] = None if changed else pending
        return status

    async def _connection(self, machine: SetupMachine) -> SshConnection:
        if machine.connection_id is None:
            raise ComputeRefusal("ssh_connection_required", SSH_KEY_REQUIRED, status=422)
        row = await self.repository.get_connection(machine.connection_id)
        if row is None or row["provider_id"] != "existing_ssh":
            raise ComputeRefusal(
                "ssh_configuration",
                "Choose an existing SSH connection for each stable machine.",
                status=422,
            )
        if row.get("status") != "verified":
            raise ComputeRefusal(
                "ssh_configuration",
                "Validate the selected SSH connections before preparing servers.",
                status=422,
            )
        # Check verifies a key without host keys, but setup needs verified ones.
        if not str((row.get("configuration") or {}).get("known_hosts") or "").strip():
            raise ComputeRefusal(
                "ssh_configuration",
                "This SSH key has no verified host keys. Add the machine's host keys to it "
                "under SSH keys, or choose another key.",
                status=422,
            )
        connection = SshConnection(
            address=machine.address,
            port=machine.port,
            username=machine.username,
            credential_ref=machine.connection_id,
            known_hosts_ref=machine.connection_id + ":known_hosts",
        )
        if not (await self.resolver.resolve(connection.known_hosts_ref or "")).strip():
            raise ComputeRefusal(
                "ssh_configuration", "Verified SSH host keys are required.", status=422
            )
        return connection

    async def _reserved_ports(self, bind: str) -> set[int]:
        """Honor custom routes as well as generated route identities."""
        rows = await self.repository.list_deployment_profiles()
        ports = set()
        for row in rows:
            automatic = row["configuration"].get("automatic_setup", {})
            if automatic.get("endpoint", {}).get("gateway_ip") == bind:
                ports.add(int(automatic["reverse_port"]))
            elif not automatic:
                template = await self.resolver.resolve(f"stored-profile:{row['id']}:environment")
                values = dotenv_values(stream=io.StringIO(template), interpolate=False)
                if values.get("AGENT_SANDBOX_MANAGER_REVERSE_BIND") == bind:
                    ports.add(int(values.get("AGENT_SANDBOX_MANAGER_REVERSE_PORT") or 0))
        return ports

    def _assets(
        self,
        request: AutomaticDeploymentSetup,
        endpoint: ControlPlaneEndpoint,
        profile_id: str,
        reverse_port: int,
        control_hosts: str,
        sandbox_image: str | None,
    ) -> dict[str, Any]:
        environment = {
            # Only a published image lets another Host restore these chats from their
            # checkpoints. Without one the Host builds its own and its chats stay on it.
            "AGENT_SANDBOX_IMAGE": sandbox_image or "cloud-agent-sandbox:" + profile_id,
            **({"AGENT_SANDBOX_IMAGE_PULL": "true"} if sandbox_image else {}),
            "AGENT_SANDBOX_MANAGER_REVERSE_BIND": endpoint.gateway_ip,
            "AGENT_SANDBOX_MANAGER_REVERSE_PORT": str(reverse_port),
            "AGENT_SANDBOX_MANAGER_ADVERTISE_URL": f"http://{endpoint.gateway_ip}:{reverse_port}",
            "AGENT_EGRESS_CHAT_NETWORK_POOL": request.chat_network_pool,
            "AGENT_EGRESS_DNS_SERVER": request.dns_server,
            "AGENT_EGRESS_PROTECTED_CIDRS": ",".join(request.protected_cidrs),
            "AGENT_HOST_SLOTS": "3",
            "AGENT_SHARED_RESIDENT_CAPACITY": "8",
            "AGENT_RETAINED_DOCKER_DATA_ROOT": "/var/lib/docker",
            "AGENT_HOST_STORAGE_PROBE": "overlay_root",
            "AGENT_SANDBOX_MODEL_RELAY_URL": _SANDBOX_MODEL_RELAY_URL,
        }
        files = {}
        public_keys = {}
        for role, prefix, port in (
            ("mcp", "AGENT_MCP_TUNNEL", endpoint.mcp_port),
            ("control", "AGENT_CONTROL_PLANE_TUNNEL", endpoint.main_port),
            ("model", "AGENT_MODEL_TUNNEL", endpoint.model_port),
        ):
            key = generate_tunnel_key()
            files[f".compute-secrets/{role}.key"] = key.private_key.get_secret_value()
            files[f".compute-secrets/{role}.known_hosts"] = control_hosts
            public_keys[role] = key.public_key
            environment.update(
                {
                    prefix
                    + "_SSH_DESTINATION": f"{tunnel_username(profile_id, role)}@{request.control.address}",
                    prefix + "_SSH_PORT": str(request.control.port),
                    prefix + "_SSH_KEY": f"{{deploy_root}}/.compute-secrets/{role}.key",
                    prefix
                    + "_SSH_KNOWN_HOSTS": f"{{deploy_root}}/.compute-secrets/{role}.known_hosts",
                    prefix + "_REMOTE_HOST": "127.0.0.1",
                    prefix + "_REMOTE_PORT": str(port),
                }
            )
        # Match the Host bootstrap's single-line dotenv contract before storing.
        if any(
            any(char in value for char in ("\n", "\r", "'", "\x00"))
            for value in environment.values()
        ):
            raise ComputeRefusal(
                "invalid_configuration",
                "Host configuration values must be single-line dotenv data.",
                status=422,
            )
        return {
            "environment": "".join(f"{name}='{value}'\n" for name, value in environment.items()),
            "files": files,
            "public_keys": public_keys,
        }

    @staticmethod
    def _validate_endpoint(metadata: dict[str, Any], endpoint: ControlPlaneEndpoint) -> None:
        if metadata.get("endpoint") != endpoint.model_dump(mode="json"):
            raise ComputeRefusal(
                "automatic_infrastructure_changed",
                "The stable control-plane route changed. Prepare a new setup rather than changing saved deployment inputs.",
                status=409,
            )

    async def _reserve(
        self,
        request: AutomaticDeploymentSetup,
        release: HostRelease,
        endpoint: ControlPlaneEndpoint,
        request_fingerprint: str,
        slot: int,
        reserved: set[int],
        control_hosts: str,
        sandbox_image: str | None,
    ) -> dict[str, Any]:
        # Only the range the control-plane machine's firewall keeps on its Docker bridge.
        count = len(REVERSE_PORTS)
        first = int(hashlib.sha256(request.request_id.encode()).hexdigest()[:8], 16) % count
        for offset in range(count):
            reverse_port = REVERSE_PORTS[(first + slot + offset) % count]
            route = f"{endpoint.machine_identity}:{endpoint.gateway_ip}:{reverse_port}"
            profile_id = "auto-" + hashlib.sha256(route.encode()).hexdigest()[:24]
            existing = await self.repository.get_deployment_profile(profile_id)
            if existing is not None:
                metadata = existing["configuration"].get("automatic_setup", {})
                if (
                    metadata.get("request_id") == request.request_id
                    and metadata.get("fingerprint") == request_fingerprint
                    and metadata.get("slot") == slot
                ):
                    self._validate_endpoint(metadata, endpoint)
                    return existing
                continue
            if reverse_port in reserved:
                continue
            assets = self._assets(
                request,
                endpoint,
                profile_id,
                reverse_port,
                control_hosts,
                sandbox_image,
            )
            configuration = {
                "deployment_sha": release.sha,
                "deploy_root": "/opt/cloud-agent-" + profile_id,
                "files": list(assets["files"]),
                "install_prerequisites": True,
                "timeout_seconds": 3600,
                "automatic_setup": {
                    "request_id": request.request_id,
                    "fingerprint": request_fingerprint,
                    "slot": slot,
                    "slots": request.slots,
                    "ready": False,
                    "endpoint": endpoint.model_dump(mode="json"),
                    "reverse_port": reverse_port,
                    "sandbox_image": "published" if sandbox_image else "built",
                },
            }
            try:
                row = await self.repository.save_deployment_profile(
                    profile_id=profile_id,
                    label=f"Automatic Cloud Agent server {slot + 1}",
                    configuration=configuration,
                    source_bundle=release.bundle,
                    source_sha256=release.digest,
                    secret_ciphertext=self.secrets.encrypt(
                        "profile:" + profile_id, "deployment_profile", json.dumps(assets)
                    ),
                )
            except StorageConflict as exc:
                if exc.code is not ConflictCode.DEPLOYMENT_PROFILE_EXISTS:
                    raise
                # Another API replica reserved this route: reuse it only for the same request.
                matching = [
                    item
                    for item in await self.repository.list_deployment_profiles()
                    if item["configuration"].get("automatic_setup", {}).get("request_id")
                    == request.request_id
                    and item["configuration"]["automatic_setup"].get("slot") == slot
                ]
                winner = await self.repository.get_deployment_profile(
                    matching[0]["id"] if matching else profile_id
                )
                metadata = (winner or {}).get("configuration", {}).get("automatic_setup", {})
                if (
                    metadata.get("request_id") == request.request_id
                    and metadata.get("fingerprint") != request_fingerprint
                ):
                    raise ComputeRefusal(
                        "idempotency_conflict",
                        "This setup request already has different inputs. Start a new setup request.",
                        status=409,
                    ) from None
                if (
                    winner is not None
                    and metadata.get("request_id") == request.request_id
                    and metadata.get("fingerprint") == request_fingerprint
                    and metadata.get("slot") == slot
                ):
                    self._validate_endpoint(metadata, endpoint)
                    return winner
                continue
            reserved.add(reverse_port)
            return row
        raise ComputeRefusal(
            "automatic_capacity_unavailable",
            "No unreserved sandbox manager route remains for this stable machine.",
            status=409,
        )

    async def _save_request(
        self, request: AutomaticDeploymentSetup, commit: str, *, actor_id: str, admin_ip: str
    ) -> None:
        """Save the request as the next run's defaults, while its SSH key still exists."""
        try:
            await self.repository.save_setup_request(
                _saved_request(request, commit),
                reviewed_revision=request.reviewed_revision,
                actor_id=actor_id,
                admin_ip=admin_ip,
            )
        except StorageConflict as exc:
            if exc.code is not ConflictCode.RECORD_NOT_FOUND:
                raise
            # The key was removed after the run read it.
            raise ComputeRefusal(
                "ssh_configuration",
                "Choose an existing SSH connection for each stable machine.",
                status=422,
            ) from None

    async def _with_one_key(self, request: AutomaticDeploymentSetup) -> AutomaticDeploymentSetup:
        """Name the SSH key every machine signs in with, unless the request names one."""
        if request.control.connection_id is not None:
            return request
        key = await self.repository.sign_in_key()
        if key is None:
            raise ComputeRefusal("ssh_connection_required", SSH_KEY_REQUIRED, status=422)
        return request.model_copy(
            update={"control": request.control.model_copy(update={"connection_id": key})}
        )

    async def create(
        self, request: AutomaticDeploymentSetup, *, actor_id: str, admin_ip: str
    ) -> dict[str, Any]:
        """Checkpoint exact inputs, provision scoped access, and activate all slots."""
        # Up to 64 MiB to hash and decompress: once, and not on the event loop.
        release = await asyncio.to_thread(self._release)
        for blocked in self._missing_credentials():
            raise ComputeRefusal(blocked["code"], blocked["message"], status=503)
        request = await self._with_one_key(request)
        request_fingerprint = fingerprint(
            "automatic_setup",
            {**request.model_dump(mode="json"), "release": release.sha, "bundle": release.digest},
        )
        all_profiles = await self.repository.list_deployment_profiles()
        checkpoints = {}
        for row in all_profiles:
            metadata = row["configuration"].get("automatic_setup", {})
            if metadata.get("request_id") != request.request_id:
                continue
            if metadata.get("fingerprint") != request_fingerprint:
                raise ComputeRefusal(
                    "idempotency_conflict",
                    "This setup request already has different inputs. Start a new setup request.",
                    status=409,
                )
            checkpoints[metadata["slot"]] = row
        if len(checkpoints) == request.slots and all(
            row["configuration"]["automatic_setup"]["ready"] for row in checkpoints.values()
        ):
            return {
                "profiles": [
                    {"id": row["id"], "label": row["label"]}
                    for _, row in sorted(checkpoints.items())
                ]
            }
        if request.reviewed_revision is not None:
            # Before anything is sent to a machine that somebody else may have changed.
            await self.repository.compare_setup_request(
                _saved_request(request, release.sha), reviewed_revision=request.reviewed_revision
            )
        control = await self._connection(request.control)
        endpoint = await self.tunnels.discover_control_plane(control, release.sha)
        allowed = text_setting("sandbox_manager_url_allowed_hosts").strip()
        if allowed and endpoint.gateway_ip not in {host.strip() for host in allowed.split(",")}:
            raise ComputeRefusal(
                "sandbox_manager_route_not_allowed",
                "The detected control-plane bridge address must be one of the allowed sandbox manager addresses.",
                status=422,
            )
        await self._save_request(request, release.sha, actor_id=actor_id, admin_ip=admin_ip)
        control_hosts = await self.resolver.resolve(control.known_hosts_ref or "")
        reserved = await self._reserved_ports(endpoint.gateway_ip)
        reserved.update({endpoint.main_port, endpoint.mcp_port, endpoint.model_port})
        # Named by the commit placeholder, since stored profiles advance with each release.
        # Each deploy pins the tag to the digest proven for its own commit.
        published = (
            None
            if len(checkpoints) == request.slots
            else await self.published_sandbox_image(release.sha)
        )
        sandbox_image = (
            None if published is None else published.split("@", 1)[0] + ":sandbox-{deployment_sha}"
        )
        rows = []
        for slot in range(request.slots):
            saved = checkpoints.get(slot)
            if saved is None:
                saved = await self._reserve(
                    request,
                    release,
                    endpoint,
                    request_fingerprint,
                    slot,
                    reserved,
                    control_hosts,
                    sandbox_image,
                )
            else:
                self._validate_endpoint(saved["configuration"]["automatic_setup"], endpoint)
            rows.append(saved)
        # Every private key is stored encrypted before any SSH authorization changes, so a
        # lost response can be retried with the same ID.
        for row in rows:
            full = await self.repository.get_deployment_profile(row["id"])
            if full is None:
                raise ComputeRefusal(
                    "automatic_setup_unavailable",
                    "The saved server setup is unavailable.",
                    status=503,
                )
            assets = json.loads(
                self.secrets.decrypt(
                    "profile:" + row["id"], "deployment_profile", full["secret_ciphertext"]
                )
            )
            keys = assets["public_keys"]
            await self.tunnels.provision_control(
                control,
                keys["mcp"],
                keys["control"],
                endpoint,
                row["configuration"]["automatic_setup"]["reverse_port"],
                row["id"],
                keys["model"],
            )
        await self.repository.activate_automatic_profiles(
            profile_ids=[row["id"] for row in rows],
            request_id=request.request_id,
            request_fingerprint=request_fingerprint,
        )
        return {"profiles": [{"id": row["id"], "label": row["label"]} for row in rows]}


def newest_upgrade(operations: list[dict[str, Any]]) -> dict[str, Any] | None:
    """A server's newest rollout; its operations come newest first."""
    return next((op for op in operations if op.get("kind") == "upgrade"), None)


def host_release_blocks_rotation(
    operations: list[dict[str, Any]], release: HostRelease | None
) -> bool:
    """Whether an unfinished upgrade for this release must hold rotation."""
    upgrade = newest_upgrade(operations)
    if release is None or upgrade is None:
        return False
    unfinished = upgrade.get("state") not in {"succeeded", "cancelled"}
    return unfinished and (upgrade.get("parameters") or {}).get("deployment_sha") == release.sha
