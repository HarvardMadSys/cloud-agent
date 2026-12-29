"""Docker-owned, restartable sandboxes for agent chats.

A chat's container keeps its name and ownership labels for the chat's lifetime, holds its workspace
and session state only in its writable layer, and is deactivated by ``docker stop``. Every Docker
operation goes through :class:`~cloud_agent_host.container.exact_container.ExactContainer`'s
identity gate.

:class:`ChatSandboxManager` keeps the container lifecycle and terminals here; the rest are mixins,
one concern each, in the ``chat_sandbox_*`` modules beside it.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import secrets
import subprocess
import tempfile
import time
import tty
from typing import TYPE_CHECKING, Any

from cloud_agent_host.archive.sandbox_checkpoints import checkpoint_image_reference
from cloud_agent_host.container.census_channel import CensusChannels
from cloud_agent_host.container.chat_sandbox_create import ContainerCreationMixin
from cloud_agent_host.container.chat_sandbox_exec import network_proof, spawn_target
from cloud_agent_host.container.chat_sandbox_inspect import says_missing
from cloud_agent_host.container.chat_sandbox_listing import SandboxLister, SandboxListing
from cloud_agent_host.container.chat_sandbox_markers import ArchiveMarkersMixin
from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_CHECKPOINT_LABEL,
    CHAT_GENERATION_LABEL,
    CHAT_NAMESPACE_LABEL,
    CHAT_SANDBOX_ID_LABEL,
    CHAT_STATE_DIR,
    CHAT_WORKDIR,
    ENVIRONMENT_TEST_LABEL,
    EPHEMERAL_SIGN_IN_LABEL,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    OWNED_LABELS,
    ArchiveExportTooLarge,
    ChatSandboxInspection,
    ChatSandboxSpec,
    ChatSandboxStatus,
    RetainedChatFailStopped,
    RetainedChatLost,
    SandboxActionFacts,
    SandboxImageReplaced,
)
from cloud_agent_host.container.chat_sandbox_observation import GuestObserverMixin
from cloud_agent_host.container.chat_sandbox_terminal import (
    _RetainedTerminalProcess,
    _set_pty_size,
    _terminal_bashrc,
    _terminal_rcfile,
)
from cloud_agent_host.container.chat_sandbox_workspace import WorkspaceFilesMixin
from cloud_agent_host.container.exact_container import ExactContainer
from cloud_agent_host.container.guest_root_exec import GuestRootExec
from cloud_agent_host.container.process_headroom import SANDBOX_PIDS_LIMIT, ProcessHeadroom
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxError, TerminalProcess
from cloud_agent_host.network.chat_sandbox_network import (
    CHAT_BOOTSTRAP_NETWORK,
    CHAT_NULL_NETWORK,
    ChatSandboxNetwork,
    _GroupNetworkSnapshot,
)
from cloud_agent_host.network.network_guard import GUARD_RECHECK_S
from cloud_agent_host.observe.guest_observer_locks import GuestObserverLocks
from cloud_agent_shared.operation_profiling import StageObserver, substage
from cloud_agent_shared.sandbox_restore import pullable_image

if TYPE_CHECKING:
    import builtins
    from collections.abc import Callable
    from typing import BinaryIO


logger = logging.getLogger("cloud_agent_host.chat_sandbox")

# The largest deletion archive (100 GiB) at 30 MB/s.
_ARCHIVE_EXPORT_TIMEOUT_S = 3600.0
# Docker walks the container's own files for its size.
_ARCHIVE_SIZE_TIMEOUT_S = 300.0


def _pinned_image_gone(spec: ChatSandboxSpec, stderr: str) -> bool:
    """Whether ``docker create`` failed because the group's pinned local image is gone.

    Docker cannot fetch a locally built image that a deploy has since replaced; a pullable digest it
    fetches by itself, so its failure is some other one.
    """
    digest = spec.sandbox_image_digest
    return bool(digest) and not pullable_image(digest) and "no such image" in stderr.lower()


class ChatSandboxManager(
    ArchiveMarkersMixin,
    GuestObserverMixin,
    WorkspaceFilesMixin,
    ContainerCreationMixin,
    MemberExecMixin,
    GuestRootExec,
):
    """Create and operate retained chat containers through Docker only."""

    def __init__(self, backend: ContainerBackend) -> None:
        self.backend = backend
        self.exact = ExactContainer(backend, state_roots=(CHAT_WORKDIR, CHAT_STATE_DIR))
        self._process_headroom = ProcessHeadroom(self.exact)
        self._network_lifecycle = ChatSandboxNetwork(self)
        # One observer critical section per container: fork siblings admit turns concurrently.
        self._guest_observers = GuestObserverLocks()
        # Each container's long-lived census helper, while windows are open there.
        self._census_channels = CensusChannels()
        self._lister = SandboxLister(self.exact)

    @property
    def network(self) -> ChatSandboxNetwork:
        """The group-network lifecycle owner."""
        return self._network_lifecycle

    def require_docker_data_root(self, expected: str) -> str:
        """Verify retained state is owned by the intended Docker data root.

        Catches a host using its ephemeral system disk instead of the durable Docker disk. Whether
        the path is a mounted durable device is the host bootstrap's check: a container with only
        the Docker socket must not be given the host filesystem to prove it.
        """
        if not expected or "\x00" in expected or not os.path.isabs(expected):
            raise ValueError("expected Docker data root must be an absolute host path")
        result = self.exact.run(
            [self.backend.docker_binary, "info", "--format", "{{.DockerRootDir}}"],
            timeout=30,
        )
        if result.returncode != 0:
            raise SandboxError("Docker data-root inspection failed: " + result.stderr.strip()[:300])
        lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
        if len(lines) != 1 or not os.path.isabs(lines[0]):
            raise SandboxError("Docker returned an invalid data-root path")
        actual = os.path.normpath(lines[0])
        configured = os.path.normpath(expected)
        if actual != configured:
            raise SandboxError(
                f"Docker data root is {actual!r}, expected retained storage at {configured!r}"
            )
        return actual

    def create(
        self,
        spec: ChatSandboxSpec,
        *,
        image: str | None = None,
        checkpoint_id: str | None = None,
        environment_snapshot: tuple[str, str] | None = None,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
    ) -> ChatSandboxInspection:
        """Create one chat container idempotently, never replacing an existing one.

        It is created stopped on the dormant bootstrap bridge; :meth:`start` attaches and proves its
        group bridge. The host's rules are checked first, so a host that cannot show them refuses
        before any container exists.
        """
        with substage(observer, "host_rules"):
            self._network_lifecycle.require_host_rules()
        existing = self.inspect(spec.container_name)
        if existing is not None:
            # An adoption, not a creation: the start that follows notes what it had to do.
            self.exact.verify_identity(existing, spec)
            return existing
        self.exact.proven.forget(spec)
        command = self.build_create_command(
            spec,
            image=image,
            checkpoint_id=checkpoint_id,
            environment_snapshot=environment_snapshot,
        )
        with substage(observer, "container_create"):
            created = self.exact.run(command, timeout=120)
        if created.returncode != 0:
            # A racing replica may have won after our inspect.
            raced = self.inspect(spec.container_name)
            if raced is None:
                if image in (None, spec.sandbox_image_digest) and _pinned_image_gone(
                    spec, created.stderr
                ):
                    raise SandboxImageReplaced
                raise SandboxError(
                    "chat sandbox could not be created: " + created.stderr.strip()[:300]
                )
            self.exact.verify_identity(raced, spec)
            return raced
        if facts is not None:
            # The literal the startup-path classifier and ``SandboxActionFacts.note`` read.
            facts.note("create")
        try:
            inspected = self.inspect(spec.container_name)
            if inspected is None:
                raise SandboxError("Docker created the chat sandbox but it cannot be inspected")
            self.exact.verify_identity(inspected, spec)
        except BaseException:
            # Nothing will adopt it: left, it would hold the group's name. Removed by the id Docker
            # printed, so only what this call made can go.
            self._remove_created(spec, created.stdout.strip())
            raise
        return inspected

    def _remove_created(self, spec: ChatSandboxSpec, container_id: str) -> None:
        """Remove a container :meth:`create` made that failed its checks; best effort."""
        removed = None
        if container_id:
            with contextlib.suppress(SandboxError):
                removed = self.exact.run(
                    [self.backend.docker_binary, "rm", "--force", "--volumes", container_id],
                    timeout=120,
                )
        if removed is not None and "no such container" in removed.stderr.lower():
            return
        if removed is None or removed.returncode != 0:
            logger.warning(
                "chat sandbox that failed its checks could not be removed",
                extra={
                    "event": "sandbox_create_cleanup_failed",
                    "sandbox_id": spec.sandbox_id,
                },
            )

    def remove_superseded(
        self, spec: ChatSandboxSpec, *, keep_checkpoint: str | None = None
    ) -> bool:
        """Remove this group's container from an older generation, if one holds its name.

        The control plane fences an older generation out, so it can never run again. A checkpoint
        image goes with its container, unless it is ``keep_checkpoint``'s, about to be loaded.
        Returns whether a container was removed.
        """
        current = self.inspect(spec.container_name)
        if current is None:
            return False
        labels = current.labels
        try:
            generation = int(labels.get(CHAT_GENERATION_LABEL) or "0")
        except ValueError:
            return False
        if (
            labels.get(CHAT_SANDBOX_ID_LABEL) != spec.sandbox_id
            or labels.get(CHAT_NAMESPACE_LABEL) != self.backend.sandbox_namespace
            or not 0 < generation < spec.generation
        ):
            return False
        removed = self.exact.run(
            [self.backend.docker_binary, "rm", "--force", current.container_id], timeout=120
        )
        if removed.returncode != 0 and self.inspect(spec.container_name) is not None:
            raise SandboxError(
                "superseded chat sandbox could not be removed: " + removed.stderr.strip()[:300]
            )
        self.exact.proven.forget(spec)
        checkpoint_id = labels.get(CHAT_CHECKPOINT_LABEL)
        if checkpoint_id and checkpoint_id != keep_checkpoint:
            self.remove_checkpoint_image(spec, checkpoint_id)
        return True

    def require_existing(
        self,
        spec: ChatSandboxSpec,
        *,
        container_id: str,
    ) -> ChatSandboxInspection:
        """Adopt only the exact durable container; never recreate missing chat state.

        The caller gives up the context of a chat whose container is lost. One that Docker cannot
        read is therefore not lost: that raises a plain :class:`SandboxError`. One that was read
        and must not be used is.
        """
        if not container_id:
            raise ValueError("expected retained container id must be non-empty")
        current = self.exact.inspect(spec.container_name, verify_mounts=False)
        try:
            if current is None:
                raise SandboxError("chat sandbox is missing")
            self.exact.verify_mounts(current)
            self.exact.verify_identity(current, spec)
        except SandboxError as exc:
            raise RetainedChatLost("retained chat container is missing or invalid") from exc
        if current.container_id != container_id:
            raise RetainedChatLost(
                "retained chat container id does not match its durable sandbox record"
            )
        return current

    def require_stopped_archive(
        self, spec: ChatSandboxSpec, *, container_id: str
    ) -> ChatSandboxInspection:
        """Fence archival and removal to an exact owned container that is stopped or dead.

        A dead container cannot be resumed, but its writable layer can still be exported.
        """
        current = self.require_existing(spec, container_id=container_id)
        if not self._belongs_to_namespace(current):
            raise SandboxError("sandbox archive requires this deployment's ownership label")
        if current.running or current.status not in {
            ChatSandboxStatus.STOPPED,
            ChatSandboxStatus.DEAD,
        }:
            raise SandboxError("sandbox archive requires a stopped or dead container")
        return current

    @staticmethod
    def _watched(
        argv: list[str], *, output: BinaryIO, timeout: float, check: Callable[[], None]
    ) -> bool | None:
        """Run a Docker command that may take long; return whether it succeeded.

        ``check`` raises to stop it. ``None`` is one stopped after ``timeout``.
        """
        process = subprocess.Popen(argv, stdout=output, stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                check()
                if time.monotonic() >= deadline:
                    return None
                time.sleep(0.1)
            return process.returncode == 0
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)

    def _stopped_archive_bytes(
        self, container_id: str, check: Callable[[], None]
    ) -> tuple[int, int]:
        """The sizes of the container's own files, and of those with its image's.

        An export holds the first at least, and about the second: the image may have files the
        container replaced. Both are 0 when Docker does not say, and the export is then only
        watched while it runs.
        """
        argv = [
            self.backend.docker_binary,
            *("container", "inspect", "--size"),
            *("--format", "{{.SizeRw}} {{.SizeRootFs}}", container_id),
        ]
        with tempfile.TemporaryFile() as output:
            if self._watched(argv, output=output, timeout=_ARCHIVE_SIZE_TIMEOUT_S, check=check):
                output.seek(0)
                with contextlib.suppress(ValueError):
                    own_bytes, whole_bytes = output.read().split()
                    return int(own_bytes), int(whole_bytes)
        return 0, 0

    def export_stopped_archive(
        self,
        spec: ChatSandboxSpec,
        *,
        container_id: str,
        output: BinaryIO,
        max_bytes: int,
        check: Callable[[int], None],
    ) -> dict[str, Any]:
        """Export the stopped container's filesystem to ``output``; return its policy metadata.

        ``check`` gets the bytes yet to be written, as far as Docker can tell, before the export and
        while it runs, and raises to stop it.
        """
        self.require_stopped_archive(spec, container_id=container_id)
        metadata_result = self.exact.run(
            [self.backend.docker_binary, "container", "inspect", container_id], timeout=30
        )
        if metadata_result.returncode != 0:
            raise SandboxError("sandbox archive metadata inspection failed")
        try:
            metadata = json.loads(metadata_result.stdout)[0]
            if not isinstance(metadata, dict) or metadata.get("Id") != container_id:
                raise ValueError("container identity changed")
        except (IndexError, TypeError, ValueError) as exc:
            raise SandboxError("sandbox archive metadata is invalid") from exc

        def watch() -> None:
            written = os.fstat(output.fileno()).st_size
            if written > max_bytes:
                raise ArchiveExportTooLarge("sandbox archive exceeds the size limit")
            check(max(0, whole_bytes - written))

        try:
            own_bytes, whole_bytes = self._stopped_archive_bytes(container_id, lambda: check(0))
            if own_bytes > max_bytes:
                raise ArchiveExportTooLarge("sandbox archive exceeds the size limit")
            watch()
            exported = self._watched(
                [self.backend.docker_binary, "container", "export", container_id],
                output=output,
                timeout=_ARCHIVE_EXPORT_TIMEOUT_S,
                check=watch,
            )
            if exported is None:
                raise ArchiveExportTooLarge("sandbox archive export takes too long")
            if not exported:
                raise SandboxError("sandbox archive filesystem export failed")
            output.flush()
            if os.fstat(output.fileno()).st_size > max_bytes:
                raise ArchiveExportTooLarge("sandbox archive exceeds the size limit")
        except OSError as exc:
            raise SandboxError("sandbox archive filesystem export failed") from exc
        self.require_stopped_archive(spec, container_id=container_id)
        config = metadata.get("Config") or {}
        host_config = metadata.get("HostConfig") or {}
        # Inspect also holds environment values, host paths, mounts and arbitrary labels, which may
        # be secret. Recovery needs only image identity and container policy.
        return {
            **{key: metadata[key] for key in ("Id", "Name", "Image", "Created") if key in metadata},
            "Config": {
                **{
                    key: config[key]
                    for key in ("Image", "User", "WorkingDir", "Entrypoint", "Cmd")
                    if key in config
                },
                "Labels": {
                    key: value
                    for key, value in (config.get("Labels") or {}).items()
                    if key in OWNED_LABELS
                },
            },
            "HostConfig": {
                key: host_config[key]
                for key in (
                    "Runtime",
                    "Memory",
                    "MemorySwap",
                    "NanoCpus",
                    "CpuQuota",
                    "CpuPeriod",
                    "CpuShares",
                    "PidsLimit",
                    "ReadonlyRootfs",
                    "CapDrop",
                    "CapAdd",
                    "SecurityOpt",
                )
                if key in host_config
            },
        }

    def remove_environment_test(self, spec: ChatSandboxSpec, *, container_id: str) -> None:
        """Remove only the exact independently labelled ephemeral test container."""
        inspection = self.exact.require_exact(spec, container_id)
        if inspection.labels.get(ENVIRONMENT_TEST_LABEL) != spec.labels.get(
            ENVIRONMENT_TEST_LABEL
        ) or not spec.labels.get(ENVIRONMENT_TEST_LABEL):
            raise SandboxError("Container is not an environment test")
        if inspection.running:
            self.stop(spec, expected_container_id=container_id)
        result = self.exact.run([self.backend.docker_binary, "rm", container_id], timeout=120)
        if result.returncode:
            raise SandboxError("Environment test cleanup failed")
        self.exact.proven.forget(spec)

    def remove_ephemeral_sign_in(self, spec: ChatSandboxSpec, *, container_id: str) -> None:
        """Remove one disposable pre-task subscription sign-in container and its bridge."""
        inspection = self.exact.require_exact(spec, container_id)
        if inspection.labels.get(EPHEMERAL_SIGN_IN_LABEL) != spec.labels.get(
            EPHEMERAL_SIGN_IN_LABEL
        ) or not spec.labels.get(EPHEMERAL_SIGN_IN_LABEL):
            raise SandboxError("Container is not an ephemeral subscription sign-in")
        network_ids = dict(inspection.network_ids)
        networks = list(inspection.networks)
        if inspection.running:
            self.stop(spec, expected_container_id=container_id)
        result = self.exact.run([self.backend.docker_binary, "rm", container_id], timeout=120)
        if result.returncode:
            raise SandboxError("Ephemeral sign-in container cleanup failed")
        self.exact.proven.forget(spec)
        for network_name in networks:
            if network_name in {CHAT_NULL_NETWORK, CHAT_BOOTSTRAP_NETWORK}:
                continue
            with contextlib.suppress(SandboxError):
                self._network_lifecycle._release_owned_network(
                    network_name,
                    spec,
                    only_if_sandbox_unattached=True,
                    expected_network_id=network_ids.get(network_name),
                )

    def ephemeral_sign_in_containers(self) -> dict[str, str]:
        """This deployment's sign-in containers, in any state: the session id of each, by its id."""
        return self._lister.ephemeral_sign_ins()

    def remove_leftover_sign_in(self, container_id: str) -> None:
        """Force away a sign-in container whose process is gone; it holds nothing to keep.

        Its bridge is left without a container, and orphan-network pruning removes that.
        """
        result = self.exact.run(
            [self.backend.docker_binary, "container", "rm", "--force", container_id], timeout=120
        )
        if result.returncode and not says_missing(result.stderr, "container", container_id):
            raise SandboxError(
                "leftover sign-in container could not be removed: " + result.stderr.strip()[:300]
            )

    def remove_unfinished(self, thread_id: str, sandbox_id: str) -> None:
        """Force away a sandbox that was never handed to its chat, if there is one.

        Its bridge is left without a container, and orphan-network pruning removes that.
        """
        name = ChatSandboxSpec.container_name_for(thread_id, sandbox_id)
        current = self.inspect(name, verify_mounts=False)
        if current is None:
            return
        if (
            current.labels.get(CHAT_SANDBOX_ID_LABEL) != sandbox_id
            or current.labels.get(CHAT_NAMESPACE_LABEL) != self.backend.sandbox_namespace
        ):
            raise SandboxError("Docker name is occupied by a container outside this chat")
        container_id = current.container_id
        result = self.exact.run(
            [self.backend.docker_binary, "container", "rm", "--force", "--volumes", container_id],
            timeout=120,
        )
        if result.returncode and not says_missing(result.stderr, "container", container_id):
            raise SandboxError(
                "unfinished chat sandbox could not be removed: " + result.stderr.strip()[:300]
            )

    def remove_stopped_archived(self, spec: ChatSandboxSpec, *, container_id: str) -> None:
        """Remove only a verified archive's exact stopped container, without force."""
        current = self.require_stopped_archive(spec, container_id=container_id)
        # Read again right before the rm: a start during the first read is refused here.
        self.require_stopped_archive(spec, container_id=container_id)
        result = self.exact.run(
            [self.backend.docker_binary, "container", "rm", container_id], timeout=60
        )
        if result.returncode != 0:
            raise SandboxError("archived sandbox removal failed")
        if self.inspect(container_id) is not None:
            raise SandboxError("archived sandbox still exists after removal")
        self.exact.proven.forget(spec)
        # Networks are released only after the rm, without force: a start after the stopped fence
        # makes Docker refuse the removal, and its network must stay.
        network_ids = dict(current.network_ids)
        for network_name in current.networks:
            if network_name in {CHAT_NULL_NETWORK, CHAT_BOOTSTRAP_NETWORK}:
                continue
            try:
                self._network_lifecycle._release_owned_network(
                    network_name,
                    spec,
                    only_if_sandbox_unattached=True,
                    expected_network_id=network_ids.get(network_name),
                )
            except SandboxError:
                # The container is gone; orphan-network pruning retries this.
                logger.warning("archived sandbox network cleanup needs reconciliation")
        checkpoint_id = current.labels.get(CHAT_CHECKPOINT_LABEL)
        if checkpoint_id:
            self.remove_checkpoint_image(spec, checkpoint_id)

    def remove_checkpoint_image(self, spec: ChatSandboxSpec, checkpoint_id: str) -> None:
        """Drop this group's image of ``checkpoint_id``, unless a container still uses it; best effort."""
        reference = checkpoint_image_reference(spec.sandbox_id, checkpoint_id)
        try:
            removed = self.exact.run(
                [self.backend.docker_binary, "image", "rm", reference], timeout=120
            )
        except SandboxError:
            removed = None
        if removed is not None and "no such image" in removed.stderr.lower():
            return
        if removed is None or removed.returncode != 0:
            logger.warning(
                "restored checkpoint image could not be removed",
                extra={
                    "event": "sandbox_checkpoint_image_remove_failed",
                    "sandbox_id": spec.sandbox_id,
                    "checkpoint_id": checkpoint_id,
                },
            )

    def inspect(
        self, container: str, *, verify_mounts: bool = True
    ) -> ChatSandboxInspection | None:
        """Inspect a container; missing is ``None``, daemon/protocol failures raise."""
        return self.exact.inspect(container, verify_mounts=verify_mounts)

    def _belongs_to_namespace(self, inspection: ChatSandboxInspection) -> bool:
        """Fence daemon-wide discovery to this independently deployed stack by its immutable label."""
        return inspection.labels.get(CHAT_NAMESPACE_LABEL) == self.backend.sandbox_namespace

    def list(self) -> SandboxListing:
        """List the retained containers of this deployment, those Docker cannot read included."""
        return self._lister.read()

    @network_proof
    def start(
        self,
        spec: ChatSandboxSpec,
        *,
        facts: SandboxActionFacts | None = None,
        observer: StageObserver | None = None,
        expected_container_id: str | None = None,
        defer_network_release_on_fail_stop: bool = False,
        before_stopped_start: Callable[[ChatSandboxInspection], None] | None = None,
    ) -> ChatSandboxInspection:
        """Start the exact stopped container and verify it reached RUNNING.

        Nothing from the repository runs in a guest that has not passed the in-guest network check:
        a start that fails after ``docker start`` stops its guest again, and a running guest whose
        proof never finished is proved before it is reused.
        """
        current = self.exact.require(spec)
        exact_container_id = expected_container_id or current.container_id
        if current.container_id != exact_container_id:
            raise RetainedChatLost("chat sandbox container identity changed before start")
        network_snapshot = _GroupNetworkSnapshot()
        with substage(observer, "group_network"):
            current = self._network_lifecycle._require_group_network(
                spec, current, network_snapshot
            )
        if current.container_id != exact_container_id:
            raise RetainedChatLost("chat sandbox container identity changed during start")
        if (current.pids_limit or 0) > SANDBOX_PIDS_LIMIT:
            self._process_headroom.restore(exact_container_id)
        if current.running:
            if facts is not None:
                facts.note("reuse")
            if self.exact.guest_unproven(exact_container_id):
                # An earlier start failed before its in-guest check and could not stop it either.
                return self._prove_started_guest(
                    spec,
                    exact_container_id,
                    observer=observer,
                    defer_network_release=defer_network_release_on_fail_stop,
                    addresses=network_snapshot.addresses,
                )
            with substage(observer, "guest_network_sync"):
                self._network_lifecycle._resync_kata_guest_network(
                    spec, current, network_snapshot.addresses, observer=observer
                )
            return self.exact.record_proof(spec, current)
        if current.status is ChatSandboxStatus.PAUSED:
            raise SandboxError("a paused chat sandbox is not a valid stopped activation")
        if current.status is ChatSandboxStatus.DEAD:
            raise SandboxError("a dead chat sandbox cannot be resumed")
        if before_stopped_start is not None:
            # The durable pre-start fence: only once the exact object is proven stopped.
            before_stopped_start(current)
        # Before the Docker transition: a start Docker completes after its client gave up is
        # unproven too.
        self.exact.note_unproven_start(exact_container_id)
        with substage(observer, "container_start"):
            result = self.exact.run(
                [self.backend.docker_binary, "start", current.container_id], timeout=120
            )
        if facts is not None:
            facts.note("start")
        if result.returncode != 0:
            raise SandboxError("chat sandbox could not be started: " + result.stderr.strip()[:300])
        return self._prove_started_guest(
            spec,
            exact_container_id,
            observer=observer,
            defer_network_release=defer_network_release_on_fail_stop,
        )

    def _prove_started_guest(
        self,
        spec: ChatSandboxSpec,
        container_id: str,
        *,
        observer: StageObserver | None,
        defer_network_release: bool,
        addresses: dict[str, str] | None = None,
    ) -> ChatSandboxInspection:
        """Prove a started guest, or exact-stop it; it stays unproven if the stop fails."""
        try:
            started = self.exact.require(spec)
            if started.container_id != container_id:
                raise RetainedChatLost("chat sandbox container identity changed during start")
            if not started.running or started.status is not ChatSandboxStatus.RUNNING:
                raise SandboxError(
                    f"chat sandbox started into unexpected state {started.status.value!r}"
                )
            with substage(observer, "guest_network_check"):
                self._network_lifecycle._prove_guest_network(
                    spec,
                    started,
                    addresses,
                    expected_container_id=container_id,
                    defer_network_release=defer_network_release,
                )
            with substage(observer, "host_rules_recheck"):
                self._network_lifecycle.verify_host_rules([spec], renew_after_s=GUARD_RECHECK_S)
        except RetainedChatFailStopped:
            raise
        except Exception as exc:
            stopped: ChatSandboxInspection | None = None
            try:
                stopped = self.stop(
                    spec,
                    expected_container_id=container_id,
                    release_networks=not defer_network_release,
                )
            except Exception as stop_exc:
                from cloud_agent_host.network.guarded_workloads import exact_stop_unidentified

                exact_stop_unidentified(self, container_id)
                logger.warning(
                    "chat_unproven_guest_structured_stop_failed",
                    extra={
                        "sandbox_id": spec.sandbox_id,
                        "detail": str(exc)[:300],
                        "stop_detail": str(stop_exc)[:300],
                    },
                )
            if stopped is None:
                raise
            raise RetainedChatFailStopped(
                f"chat sandbox stopped before its network check passed: {exc}",
                stopped,
            ) from exc
        self.exact.clear_unproven_start(container_id)
        verified = self.exact.require(spec)
        if verified.container_id != container_id:
            raise RetainedChatLost("chat sandbox container identity changed during start")
        return self.exact.record_proof(spec, verified)

    def stop(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str | None = None,
        release_networks: bool = True,
    ) -> ChatSandboxInspection:
        """Deactivate, release private networking, and retain the writable layer."""
        current = (
            self.exact.require_exact(spec, expected_container_id)
            if expected_container_id is not None
            else self.exact.require(spec)
        )
        exact_container_id = current.container_id
        if current.status is ChatSandboxStatus.PAUSED:
            raise SandboxError("refusing to treat a paused chat sandbox as cleanly stopped")
        if not current.running:
            if not release_networks:
                return current
            return self.release_stopped_networks(
                spec,
                expected_container_id=exact_container_id,
            )
        result = self.exact.run(
            [
                self.backend.docker_binary,
                "stop",
                "--time",
                str(spec.stop_timeout_s),
                current.container_id,
            ],
            timeout=spec.stop_timeout_s + 30,
        )
        if result.returncode != 0:
            raise SandboxError("chat sandbox could not be stopped: " + result.stderr.strip()[:300])
        try:
            stopped = self.exact.require_exact(spec, exact_container_id)
        except RetainedChatLost as exc:
            raise RetainedChatLost("chat sandbox container identity changed during stop") from exc
        if stopped.running or stopped.status not in {
            ChatSandboxStatus.STOPPED,
            ChatSandboxStatus.CREATED,
            ChatSandboxStatus.DEAD,
        }:
            raise SandboxError(
                f"chat sandbox stopped into unexpected state {stopped.status.value!r}"
            )
        if not release_networks:
            return stopped
        return self.release_stopped_networks(
            spec,
            expected_container_id=exact_container_id,
        )

    def release_stopped_networks(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str,
    ) -> ChatSandboxInspection:
        """Release networking only for one exact, already-stopped container."""
        current = self.exact.require_exact(spec, expected_container_id)
        if current.running:
            raise SandboxError("refusing to release networking from a running chat sandbox")
        released = self._network_lifecycle._release_sandbox_networks(
            spec,
            current,
            expected_container_id=expected_container_id,
        )
        if released.container_id != expected_container_id:
            raise RetainedChatLost("chat sandbox container identity changed during stop")
        return released

    @network_proof
    def require_network(
        self, spec: ChatSandboxSpec, *, observer: StageObserver | None = None
    ) -> None:
        """Prove this container is on exactly its guarded group bridge.

        For work that does not go through :meth:`start`. The guard's last verification is reused for
        a minute; the relays and their host exceptions are reconciled against what Docker reports
        now.
        """
        snapshot = _GroupNetworkSnapshot()
        with substage(observer, "network_ensure"):
            current = self._network_lifecycle._require_group_network(
                spec, self.exact.require(spec), snapshot
            )
        expected = self._network_lifecycle.network_for(spec)
        if set(current.networks) != {expected}:
            raise SandboxError(
                f"retained chat network is {list(current.networks)!r}, not its group "
                f"bridge {expected!r}"
            )
        if self.exact.guest_unproven(current.container_id):
            raise SandboxError(
                "retained chat started without passing its network check; it must be "
                "activated again before anything runs in it"
            )
        with substage(observer, "guest_network_sync"):
            self._network_lifecycle._resync_kata_guest_network(
                spec, current, snapshot.addresses, observer=observer
            )
        self.exact.record_proof(spec, current)

    def ensure_kilo_mcp_runtime(self, spec: ChatSandboxSpec, version: str) -> None:
        """Bring retained Kilo members onto the deployment's isolated runtime."""
        from cloud_agent_host.runtimes.http_bridge.kilo_mcp import ensure_kilo_runtime_once

        ensure_kilo_runtime_once(self, spec, version)

    def warm_first_launch(self, spec: ChatSandboxSpec, container_id: str) -> None:
        """Do a just-proven Kata guest's once-per-container launch work ahead of its launch."""
        from cloud_agent_host.member_setup.first_launch_warmup import warm_first_launch

        warm_first_launch(self, spec, container_id)

    def ensure_downloaded_runtime(self, spec: ChatSandboxSpec, runtime: str, version: str) -> None:
        """Copy a version downloaded after the image was built into this chat."""
        from cloud_agent_host.member_setup.runtime_install import ensure_downloaded_runtime_once

        ensure_downloaded_runtime_once(self, spec, runtime, version)

    def ensure_mcp_helpers(self, spec: ChatSandboxSpec, runtime: str) -> None:
        """Install this host's MCP adapters in a retained container."""
        from cloud_agent_host.member_setup.mcp_helpers import install_mcp_helpers_once

        install_mcp_helpers_once(self, spec, runtime)

    def ensure_sandbox_mcp(self, spec: ChatSandboxSpec) -> None:
        """Install this host's sandbox MCP program in a retained container."""
        from cloud_agent_host.member_setup.mcp_helpers import install_sandbox_mcp_once

        install_sandbox_mcp_once(self, spec)

    def ensure_fork_helper(self, spec: ChatSandboxSpec) -> None:
        """Install this host's Claude fork helper in a retained container."""
        from cloud_agent_host.member_setup.mcp_helpers import install_fork_helper_once

        install_fork_helper_once(self, spec)

    def spawn_terminal(
        self,
        spec: ChatSandboxSpec,
        *,
        env: dict[str, str] | None = None,
        workdir: str = CHAT_WORKDIR,
        rows: int,
        cols: int,
        argv: builtins.list[str] | None = None,
        user_uid: int | None = None,
        member_slot: int | None = None,
    ) -> TerminalProcess:
        """Attach a PTY to one shell without creating or killing a container.

        ``member_slot`` runs ``argv`` as that member instead, with only the environment given: a
        member's sign-in, which writes its login into the member's private home.
        """
        current, env = spawn_target(
            self, spec, env, not_running="chat sandbox must be started before terminal exec"
        )
        token = secrets.token_hex(16)
        member_uid: int | None = None
        if member_slot is not None:
            if user_uid is not None or not argv:
                raise SandboxError("a member terminal runs one command as that member only")
            if not 0 <= member_slot < spec.resident_slot_capacity:
                raise SandboxError("member terminal slot is outside sandbox capacity")
            member_uid = MEMBER_UID_BASE + member_slot
            pidfile = f"{MEMBER_TMPFS_ROOT}/{member_slot}/terminal-{token}.pid"
        elif user_uid is not None:
            from cloud_agent_host.environment_process import (
                prepare_home,
                prepare_tool_home,
                tool_environment,
            )

            directory = prepare_home(self, spec, user_uid)
            pidfile = f"{directory}/terminal-{token}.pid"
            env = {
                **tool_environment(),
                **(env or {}),
                "HOME": prepare_tool_home(self, spec, user_uid),
            }
        else:
            pidfile = f"{ACTIVATION_TMPFS}/terminal-{token}.pid"
        rcfile = _terminal_rcfile(pidfile)
        # Docker's TTY exec starts this wrapper as the foreground process-group leader, and the
        # pidfile names that group, which suspend and kill signal. Every shell command has to stay
        # in it. bash always turns job control on and leads its own group, so it replaces the
        # wrapper instead of running under it, and its rcfile turns job control off before every
        # prompt. Nothing in the group can resume a stopped job, so SIGTSTP is ignored. The ``sh``
        # fallback outlives Ctrl-C and Ctrl-\ to remove its pidfile.
        script = (
            'pidfile="$1"; rcfile="$2"; '
            'printf "%s\\n" "$$" > "$pidfile" || exit 126; '
            "umask 0002; "
            "trap '' TSTP TTIN TTOU; "
            'if [ "$#" -gt 3 ]; then shift 3; exec "$@"; fi; '
            "if command -v bash >/dev/null 2>&1; then "
            'if printf "%s" "$3" > "$rcfile"; then '
            "SHELL=$(command -v bash); export SHELL; "
            'exec bash --rcfile "$rcfile" -i; fi; fi; '
            'rm -f "$rcfile"; '
            'cleanup() { rm -f "$pidfile"; }; '
            "trap 'cleanup' EXIT; "
            "trap : INT QUIT; "
            '/bin/sh +m -i; status=$?; exit "$status"'
        )
        command = self.build_exec_command(
            spec,
            [
                "/bin/sh",
                "-c",
                script,
                "sh",
                pidfile,
                rcfile,
                _terminal_bashrc(pidfile, rcfile),
                *(argv or []),
            ],
            env=env,
            workdir=workdir,
            interactive=True,
            tty=True,
            user_uid=member_uid if member_uid is not None else user_uid,
            user_gid=(self.backend.gid if user_uid is not None or member_uid is not None else None),
            container_id=current.container_id,
        )
        master_fd, slave_fd = os.openpty()
        try:
            _set_pty_size(slave_fd, rows, cols)
            tty.setraw(slave_fd)
            # The Docker CLI reads the window size from its *stdout*: with a pipe there it drops
            # every SIGWINCH and the shell never learns the browser's dimensions.
            process = subprocess.Popen(
                command,
                env=self.exec_client_env(env),
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                bufsize=0,
                start_new_session=True,
            )
        except Exception:
            with contextlib.suppress(OSError):
                os.close(master_fd)
            raise
        finally:
            with contextlib.suppress(OSError):
                os.close(slave_fd)
        return _RetainedTerminalProcess(
            process,
            manager=self,
            spec=spec,
            pidfile=pidfile,
            input_fd=master_fd,
            operation_uid=user_uid,
            member_uid=member_uid,
        )
