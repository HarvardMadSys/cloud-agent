"""Shared deployment over a verified connection, independent of resource vendors."""

from __future__ import annotations

import re
from typing import Any, Protocol

from pydantic import Field, SecretStr, field_validator

from cloud_agent.ports.external.compute_provider import ComputeValue, NodeObservation, SshConnection


def validate_sandbox_storage_path(value: str) -> str:
    """Require a dedicated absolute storage directory without traversal.

    The host verifies the directory is an existing mount before deploying.
    Docker and containerd keep their default paths and store their data in
    this mount's ``docker`` and ``containerd`` child directories.
    """
    if not re.fullmatch(r"/[a-zA-Z0-9/_-]+", value) or "//" in value:
        raise ValueError("Sandbox storage must be an absolute path without traversal")
    value = value.rstrip("/") or "/"
    system_roots = {
        "/",
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/home",
        "/lib",
        "/lib64",
        "/media",
        "/mnt",
        "/opt",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/srv",
        "/sys",
        "/tmp",
        "/usr",
        "/var",
        "/var/lib",
    }
    protected_roots = (
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/lib64",
        "/proc",
        "/run",
        "/sbin",
        "/sys",
        "/usr",
        "/var/lib/docker",
        "/var/lib/containerd",
        "/var/lib/cloud-agent",
        "/var/lib/hybridinference",
    )
    if value in system_roots or any(
        value == root or value.startswith(root + "/") for root in protected_roots
    ):
        raise ValueError("Choose a dedicated sandbox storage directory")
    return value


#: How long a stop whose connection was lost may still hold the node: the grace periods of the
#: runner, the sandbox manager and the other containers.
STOP_ALLOWANCE_SECONDS = 900


class DeploymentProfile(ComputeValue):
    """A deployment profile registered in Admin; selected by the control plane or an explicit ID.

    source_bundle references the stored git-archive tar for deployment_sha. Its
    digest is checked before upload. Environment and files are stored secret
    references; cloud account and management SSH credentials are never copied.
    """

    id: str
    label: str
    source_bundle: str
    source_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    deployment_sha: str = Field(pattern=r"^[a-f0-9]{40}$")
    deploy_root: str = Field(default="/opt/cloud-agent", pattern=r"^/[a-zA-Z0-9/_-]+$")
    environment_ref: str
    files: dict[str, str] = Field(default_factory=dict)
    install_prerequisites: bool = True
    timeout_seconds: int = Field(default=1800, ge=60, le=7200)
    # A provider-mounted local disk (the Cloud Agent CloudLab profile's
    # ``dataMount``) that holds Docker's and containerd's state under their
    # default paths. A Host's whole state is what moves between nodes.
    data_mount: str | None = Field(default=None, pattern=r"^/[a-zA-Z0-9/_-]+$")
    # A per-Host creation value takes precedence over the profile's mount.
    sandbox_storage_path: str | None = Field(default=None, max_length=4096)

    @property
    def deploy_seconds(self) -> int:
        """The longest a deployment takes, with the end of a stop it may have to wait for."""
        return self.timeout_seconds + STOP_ALLOWANCE_SECONDS

    @field_validator("sandbox_storage_path")
    @classmethod
    def validate_storage_path(cls, value: str | None) -> str | None:
        """Validate storage paths both when configured and when loaded from storage."""
        return None if value is None else validate_sandbox_storage_path(value)

    @field_validator("deploy_root")
    @classmethod
    def validate_root(cls, value: str) -> str:
        """Require a dedicated deployment directory, never a system root."""
        if value.rstrip("/") in {"", "/opt", "/srv", "/usr", "/var", "/home", "/root"}:
            raise ValueError("Choose a dedicated deployment directory")
        return value.rstrip("/")

    @field_validator("files")
    @classmethod
    def validate_files(cls, value: dict[str, str]) -> dict[str, str]:
        """Reject absolute paths and traversal in trusted deployment file names."""
        for name in value:
            if (
                not name
                or name.startswith("/")
                or any(p in {"", ".", ".."} for p in name.split("/"))
            ):
                raise ValueError("Deployment file names must be relative paths")
        return value


class BootstrapIntent(ComputeValue):
    """Stable binding to be authorized before issuing an enrollment token.

    ``namespace`` is the Compose project that names every retained sandbox,
    group bridge and nftables table. It defaults to ``ca-<node>``; a node that
    takes over a rotated Host keeps the Host's original namespace.
    """

    operation_id: str
    allocation_id: str
    node_id: str
    host: str = Field(pattern=r"^[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}$")
    namespace: str | None = Field(default=None, pattern=r"^ca-[a-z0-9]{1,61}$")

    @property
    def project(self) -> str:
        """The Compose project this deployment runs under."""
        return self.namespace or default_namespace(self.node_id)


def default_namespace(node_id: str) -> str:
    """The sandbox namespace of a Host started on this node."""
    return "ca-" + node_id.replace("-", "").lower()


class LeftArchives(ComputeValue):
    """What the final copy left on the source, because the target's system disk had no room."""

    #: First archives that waited for their upload. They exist nowhere else.
    first: int = 0
    first_bytes: int = 0
    sandbox_ids: tuple[str, ...] = ()
    #: Archives of deletions. The target packs them again.
    packed: int = 0


class TransferResult(ComputeValue):
    """What one node-to-node copy of a Host's container state moved."""

    bytes_transferred: int = 0
    seconds: float = 0.0
    streams: int = 1
    left: LeftArchives = LeftArchives()
    #: Containers the source had lost, which the target has again from an earlier copy.
    put_back: tuple[str, ...] = ()
    #: Containers the source had lost whose files only lie on the target, for an administrator.
    aside: tuple[str, ...] = ()
    #: Containers the source had lost, of which the target has nothing.
    gone: tuple[str, ...] = ()
    #: The target's Docker uses its classic image store, where no container can be kept.
    classic_store: bool = False


class ArchiveRoom(ComputeValue):
    """Whether the archives a move copies last fit on the target's system disk."""

    needed_bytes: int
    #: The part of them that does not leave the old server once an archive is stored.
    lasting_bytes: int = 0
    free_bytes: int


class PreflightResult(ComputeValue):
    """Machine identity and supported-platform checks before installation."""

    ready: bool
    operating_system: str
    architecture: str
    checks: dict[str, bool]
    blocked_reasons: tuple[str, ...] = ()


class BootstrapResult(ComputeValue):
    """Local deployment readiness; pool admission also needs heartbeat evidence.

    ``advertising`` says whether the host still publishes a deployment
    generation after a failed rollout. ``None`` means this result did not
    check. A false value is the only signal that the previous generation was
    already taken down.
    """

    ready: bool
    host: str
    deployment_sha: str
    blocked_reasons: tuple[str, ...] = ()
    advertising: bool | None = None


class HostInventory(ComputeValue):
    """Fresh machine-side evidence for release guards, including stopped state."""

    complete: bool
    retained_containers: int = 0
    #: The ids of those containers.
    container_ids: tuple[str, ...] = ()
    unknown_containers: int = 0
    orphan_state: bool = False
    #: The path whose content could not be read, with ``host_state_unreadable``.
    unreadable: str = ""
    blocked_reasons: tuple[str, ...] = ()


class RecordedHostState(ComputeValue):
    """What the control plane recorded of the receipts a Host keeps on disk.

    A release's machine inventory excuses a receipt only when it matches one
    of these field for field. ``checkpoints`` maps each sandbox id to the
    latest checkpoint this Host captured of it, as the receipt names it
    (``checkpoint_id``, ``generation``, ``container_id``, the object and its
    digest, ...). ``removals`` maps the request id of each removal of a
    container left behind there that the Host confirmed to the exact
    ``thread_id``, ``sandbox_id``, ``generation`` and ``container_id`` it
    removed. ``deletions`` maps the request id of each finished deletion of a
    sandbox there to the same four and its ``archive_key``, and says whether it
    was ``archived``; then ``sha256`` and ``size_bytes`` are the archive's.
    ``aborted`` maps the request id of each deletion request that ended without
    success to those four and its ``archive_key``. Its receipts are excused only
    when the sandbox was deleted or removed since. ``erased`` maps each sandbox
    whose rows were erased with its account to its last generation. ``deleted``
    does the same for each deleted sandbox that was once on this Host. Both
    were deleted for good, on this Host or another.
    Each can grow with the Host's history, so they travel on the inventory's
    standard input, never in its command line.
    """

    checkpoints: dict[str, dict[str, Any]] = Field(default_factory=dict)
    removals: dict[str, dict[str, Any]] = Field(default_factory=dict)
    deletions: dict[str, dict[str, Any]] = Field(default_factory=dict)
    aborted: dict[str, dict[str, Any]] = Field(default_factory=dict)
    erased: dict[str, int] = Field(default_factory=dict)
    deleted: dict[str, int] = Field(default_factory=dict)


class SshTransport(Protocol):
    """Execute trusted scripts using the connection's explicit host-key policy."""

    async def run(
        self,
        connection: SshConnection,
        script: str,
        *,
        stdin: bytes | None = None,
        timeout: float = 30,
    ) -> str:
        """Run a trusted remote command without exposing credentials or error output."""
        ...


class HostBootstrap(Protocol):
    """Shared host deployment and verification independent of the cloud vendor."""

    async def preflight(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        *,
        deployment: dict[str, Any] | None = None,
    ) -> PreflightResult:
        """Check the node against the profile's requirements without changing it.

        Deployment runs it first. A server is checked with it before it is
        added, with no ``deployment``: only an existing allocation may attest
        ownership of retained storage.
        """
        ...

    async def deploy(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        enrollment_token: SecretStr | None,
        *,
        prerequisites: bool | None = None,
        reenroll: bool = False,
        resume: bool = False,
        bundle: bytes | None = None,
    ) -> BootstrapResult:
        """Install the trusted host recipe while retaining its existing safety gates.

        ``prerequisites=False`` skips package and Kata installation on a node
        staged earlier. ``reenroll`` discards the node's persisted Host
        credential so the supplied token enrolls it again. ``resume`` follows a
        deployment of the same release whose answer was lost: if that one put
        the release into service, nothing is started again. ``bundle`` is
        installed in place of the profile's stored bundle: a host upgrade
        rolls out the control plane's own release before the stored profile
        records it. It must match the profile's digest all the same.
        """
        ...

    async def readiness(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> BootstrapResult:
        """Recheck deployment identity and the full host and sandbox manager readiness gates."""
        ...

    async def inventory(
        self,
        node: NodeObservation,
        profile: DeploymentProfile,
        intent: BootstrapIntent,
        recorded: RecordedHostState | None = None,
    ) -> HostInventory:
        """Observe stopped containers and orphan state for resource release guards.

        Host state on disk counts as orphaned unless ``recorded`` accounts for it.
        """
        ...

    async def quiesce(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> int:
        """Stop a releasing node's runner and remove the self-test sandboxes it left.

        Only for a node being released: the runner stays stopped, so nothing
        creates a container while the inventory reads Docker. The sandbox
        manager and every other container keep running. Returns how many
        self-test sandboxes were removed.
        """
        ...

    async def stage(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> BootstrapResult:
        """Install prerequisites and the recipe without starting or enrolling a Host."""
        ...

    async def stop(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> None:
        """Stop the Host stack, its sandboxes and the container daemons, keeping all state."""
        ...

    async def containers_aside(self, node: NodeObservation) -> dict[str, str]:
        """The sandbox id of each container whose files a move set aside on the node."""
        ...

    async def transfer(
        self,
        source: NodeObservation,
        target: NodeObservation,
        target_profile: DeploymentProfile,
        target_intent: BootstrapIntent,
        *,
        final: bool,
        first: bool = False,
        room: int | None = None,
        keep: tuple[str, ...] = (),
        deleted: tuple[str, ...] = (),
    ) -> TransferResult:
        """Copy Docker's and containerd's state directly from source to target.

        ``first`` empties the staged target's fresh daemons before the copy;
        ``final`` runs on a stopped source, deletes what it no longer has, and
        copies the checkpoints its stopped sandboxes still owe. It also deletes the
        files of the ``deleted`` containers that lie aside on the target.
        """
        ...

    async def archive_room(
        self, source: NodeObservation, target: NodeObservation, *, host: str
    ) -> ArchiveRoom:
        """What the final copy writes to the target's system disk, and what is free there."""
        ...

    async def revoke_transfer(
        self, source: NodeObservation | None, target: NodeObservation | None
    ) -> None:
        """Remove the one-off transfer key from both machines; None for one that was released."""
        ...

    async def wipe(
        self, node: NodeObservation, profile: DeploymentProfile, intent: BootstrapIntent
    ) -> None:
        """Delete a node's container state after its successor took the Host over."""
        ...
