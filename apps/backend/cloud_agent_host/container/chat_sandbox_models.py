"""Retained container identities, ownership labels, inspected state, and lifecycle errors."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from cloud_agent_shared.environment_snapshots import SNAPSHOT_LABEL
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.host_settings import (
    DEFAULT_RESIDENT_SLOTS,
    DEFAULT_SANDBOX_CPU_LIMIT,
    DEFAULT_SANDBOX_DISK_MIB,
    DEFAULT_SANDBOX_MEMORY_LIMIT,
    DEFAULT_SANDBOX_STOP_TIMEOUT_S,
    MAX_RESIDENT_SLOTS,
    MAX_SANDBOX_DISK_MIB,
    MIN_RESIDENT_SLOTS,
)
from cloud_agent_shared.shared_protocol import chat_container_name

if TYPE_CHECKING:
    from collections.abc import Mapping

CHAT_SANDBOX_LABEL = "org.freeinference.chat-sandbox"
CHAT_NAMESPACE_LABEL = "org.freeinference.sandbox-namespace"
CHAT_THREAD_LABEL = "org.freeinference.chat-thread-id"
CHAT_SANDBOX_ID_LABEL = "org.freeinference.chat-sandbox-id"
CHAT_GENERATION_LABEL = "org.freeinference.chat-generation"
CHAT_RUNTIME_LABEL = "org.freeinference.chat-runtime"
CHAT_RUNTIME_VERSION_LABEL = "org.freeinference.chat-runtime-version"
CHAT_IMAGE_DIGEST_LABEL = "org.freeinference.chat-image-digest"
#: Set only on a container recreated from a checkpoint: the checkpoint's id. Its image is that
#: checkpoint's, which extends the image the digest label still names.
CHAT_CHECKPOINT_LABEL = "org.freeinference.chat-checkpoint"
#: ``<owner hash>:<snapshot id>`` of the installation snapshot a new group was created from, whose
#: image it runs.
CHAT_ENVIRONMENT_SNAPSHOT_LABEL = SNAPSHOT_LABEL
#: Marks an environment run's disposable container, which is never adopted as a chat. A snapshot's
#: image inherits it, so a group created from a snapshot sets it empty.
ENVIRONMENT_TEST_LABEL = "hybridinference.environment-test"
#: Marks a disposable pre-task subscription sign-in container, which is never adopted as a chat.
EPHEMERAL_SIGN_IN_LABEL = "org.cloudagent.subscription-sign-in"
CHAT_MEMORY_LIMIT_LABEL = "org.freeinference.chat-memory-limit"
CHAT_CPU_LIMIT_LABEL = "org.freeinference.chat-cpu-limit"
CHAT_DISK_LIMIT_LABEL = "org.freeinference.chat-disk-limit-mib"
CHAT_STOP_TIMEOUT_LABEL = "org.freeinference.chat-stop-timeout-seconds"
CHAT_SHARED_LABEL = "org.freeinference.chat-shared-live"
CHAT_RESIDENT_CAPACITY_LABEL = "org.freeinference.chat-resident-slot-capacity"
#: The slot of the chat the container is named after; without the label it is 0.
CHAT_ORIGIN_SLOT_LABEL = "org.freeinference.chat-origin-slot"
#: Marks a disposable preflight probe with its creation time (Unix seconds); it is never adopted.
CHAT_PROBE_LABEL = "org.freeinference.chat-probe-created"
CHAT_NETWORK_LABEL = "org.freeinference.chat-sandbox-network"
CHAT_NETWORK_SERVICES_LABEL = "org.freeinference.chat-service-aliases"
CHAT_NETWORK_POOL_LABEL = "org.freeinference.chat-network-pool"
#: The labels a spec's identity is made of, which no extra label may use.
OWNED_LABELS = frozenset(
    {
        CHAT_SANDBOX_LABEL,
        CHAT_NAMESPACE_LABEL,
        CHAT_THREAD_LABEL,
        CHAT_SANDBOX_ID_LABEL,
        CHAT_GENERATION_LABEL,
        CHAT_RUNTIME_LABEL,
        CHAT_RUNTIME_VERSION_LABEL,
        CHAT_IMAGE_DIGEST_LABEL,
        CHAT_MEMORY_LIMIT_LABEL,
        CHAT_CPU_LIMIT_LABEL,
        CHAT_DISK_LIMIT_LABEL,
        CHAT_STOP_TIMEOUT_LABEL,
        CHAT_SHARED_LABEL,
        CHAT_RESIDENT_CAPACITY_LABEL,
        CHAT_ORIGIN_SLOT_LABEL,
    }
)

#: The local repository of the images that checkpoints are taken into and restored from.
CHECKPOINT_IMAGE_REPOSITORY = "freeinference-checkpoint"

MEMBER_UID_BASE = 11001

#: Private tmpfs mounts: the sandbox UID's activation state, and one per member slot.
ACTIVATION_TMPFS = "/run/agent-activation"
MEMBER_TMPFS_ROOT = "/run/agent-members"
#: In the environment of a sign-in's terminal: the login dir, and so the chat, it signs in for.
SIGN_IN_ENV = "CLOUD_AGENT_SIGN_IN"
#: The user the sandbox's shared browser service runs as.
BROWSER_SERVICE_UID = 10002
#: The sandbox MCP gateway's user; slot N's sandbox MCP servers run as MCP_RUNNER_UID_BASE + N.
MCP_SERVICE_UID = 10003
MCP_RUNNER_UID_BASE = 12001
#: The runners' own directories, one per slot: ``agent-mcp-N`` owns it and only it can write there.
#: Unlike the tmpfs mounts above, they are part of the image, so of the container's own layer.
MCP_SLOTS_ROOT = "/run/agent-mcp-slots"

#: A Kata guest's root-only tmpfs, on every Kata container: the guest observer keeps its journal
#: there, and guest root's helpers take the locks there that no sandbox process may hold.
GUEST_OBSERVER_ROOT = "/run/freeinference-observer"

CHAT_WORKDIR = "/workspace"
#: Where uploaded files land, root-owned and read-only to the sandbox. Outside the worktree on
#: purpose: the publish path stages everything under CHAT_WORKDIR.
CHAT_UPLOADS_DIR = "/uploads"
CHAT_STATE_DIR = "/agent-state"
CLAUDE_SHARED_PROJECTS_DIR = f"{CHAT_STATE_DIR}/claude/projects"
#: The notes Claude Code keeps on the workspace. It names a project's directory after its
#: path, with ``-`` for every character that is not an ASCII letter or digit, and every
#: member's ``projects`` links to the group's shared root.
CLAUDE_MEMORY_DIR = f"{CLAUDE_SHARED_PROJECTS_DIR}/{CHAT_WORKDIR.replace('/', '-')}/memory"


def checkpoint_image_reference(sandbox_id: str, checkpoint_id: str) -> str:
    """The one local name a checkpoint image has, on the host that took it or restores it."""
    sandbox_hash = hashlib.sha256(sandbox_id.encode("utf-8")).hexdigest()[:32]
    return f"{CHECKPOINT_IMAGE_REPOSITORY}/{sandbox_hash}:{checkpoint_id}"


def _member_state_dir(slot_id: int, thread_id: str, collection: str) -> str:
    """One chat's directory in ``collection``, under its member slot's private home."""
    if slot_id < 0 or not thread_id:
        raise ValueError("resident slot and member identity are required")
    member_key = hashlib.sha256(thread_id.encode("utf-8")).hexdigest()
    return f"/home/agent-member-{slot_id}/{collection}/{member_key}"


# None of these holds a login: each member keeps its own on tmpfs
# (``cloud_agent_host.subscription_sign_in``).


def claude_member_config_dir(slot_id: int, thread_id: str) -> str:
    """Claude's durable launch state for one chat."""
    return _member_state_dir(slot_id, thread_id, ".claude-members")


def grok_member_home(slot_id: int, thread_id: str) -> str:
    """Grok Build's home (``GROK_HOME``): the sessions and settings a later process resumes from."""
    return _member_state_dir(slot_id, thread_id, ".grok-members")


def muse_member_home(slot_id: int, thread_id: str) -> str:
    """Muse Code's data home (``XDG_DATA_HOME``): the sessions a later process resumes from."""
    return _member_state_dir(slot_id, thread_id, ".muse-members")


def antigravity_member_home(slot_id: int, thread_id: str) -> str:
    """Antigravity's cache home (``XDG_CACHE_HOME``); its sessions stay in the login dir on tmpfs."""
    return _member_state_dir(slot_id, thread_id, ".antigravity-members")


class ChatSandboxStatus(StrEnum):
    """Docker states relevant to the restartable lifecycle."""

    CREATED = "created"
    RUNNING = "running"
    STOPPED = "stopped"
    PAUSED = "paused"
    DEAD = "dead"
    UNKNOWN = "unknown"


class RetainedChatLost(SandboxError):
    """The durable chat container is missing or is no longer the same object."""


class SandboxNotRunning(SandboxError):
    """The container is stopped or gone, so no exec into it can succeed until it is started."""


class ArchiveExportTooLarge(SandboxError):
    """An archive would hold more bytes than it may.

    A stopped container does not change, so building the archive again ends the same way.
    """


class MemberProcessReceiptMissing(SandboxError):
    """A member process kill found no process receipt: not written yet, or its command has exited."""


#: The group's image is fixed when it is reserved, and Docker cannot fetch a locally built one that
#: a deploy has since replaced.
IMAGE_REPLACED_BEFORE_CREATE = (
    "This chat's sandbox was never started, and the sandbox image it was set up "
    "with has since been replaced on its server. Start a new chat to continue."
)


class SandboxImageReplaced(SandboxError):
    """The group's pinned local image is gone, so its container cannot be created.

    The message is written for the chat's owner.
    """

    def __init__(self) -> None:
        super().__init__(IMAGE_REPLACED_BEFORE_CREATE)


class RuntimeNotDownloaded(SandboxError):
    """This host holds no copy of the chat's agent version; the message is for its owner."""


class SandboxRestoreFailed(SandboxError):
    """A moved group's checkpoint could not become its container on this host.

    Unlike :class:`RetainedChatLost`, the chat is intact: another attempt may restore its
    checkpoint. ``checkpoint_valid`` says whether that is what its record says, and is
    ``None`` when the restore did not get that far.
    """

    def __init__(self, detail: str, *, checkpoint_valid: bool | None = None) -> None:
        super().__init__(detail)
        self.checkpoint_valid = checkpoint_valid


class RetainedChatFailStopped(SandboxError):
    """Activation failed after the exact retained container was cleanly stopped."""

    def __init__(self, detail: str, inspection: ChatSandboxInspection) -> None:
        super().__init__(detail)
        self.inspection = inspection


@dataclass(frozen=True)
class ChatSandboxSpec:
    """Immutable identity and resource policy of one chat container."""

    thread_id: str
    sandbox_id: str
    generation: int
    runtime_id: str
    runtime_version: str | None = None
    sandbox_image_digest: str | None = None
    memory_limit: str = DEFAULT_SANDBOX_MEMORY_LIMIT
    cpu_limit: str = DEFAULT_SANDBOX_CPU_LIMIT
    disk_limit_mib: int = DEFAULT_SANDBOX_DISK_MIB
    stop_timeout_s: int = DEFAULT_SANDBOX_STOP_TIMEOUT_S
    resident_slot_capacity: int = DEFAULT_RESIDENT_SLOTS
    labels: dict[str, str] = field(default_factory=dict)
    #: The slot of ``thread_id``. Not part of the identity: most requests that name a group do not
    #: say it.
    origin_slot_id: int = field(default=0, compare=False)

    def __post_init__(self) -> None:
        for name, value, limit in (
            ("thread_id", self.thread_id, 256),
            ("sandbox_id", self.sandbox_id, 256),
            ("runtime_id", self.runtime_id, 256),
            ("runtime_version", self.runtime_version, 128),
            ("sandbox_image_digest", self.sandbox_image_digest, 512),
        ):
            if value is None and name in ("runtime_version", "sandbox_image_digest"):
                continue
            if not value or "\x00" in value or len(value) > limit:
                raise ValueError(f"{name} must be a non-empty value of at most {limit} bytes")
        if self.generation < 1:
            raise ValueError("generation must be positive")
        if not 1 <= self.stop_timeout_s <= 300:
            raise ValueError("stop_timeout_s must be between 1 and 300")
        if (
            not isinstance(self.disk_limit_mib, int)
            or isinstance(self.disk_limit_mib, bool)
            or not 0 <= self.disk_limit_mib <= MAX_SANDBOX_DISK_MIB
        ):
            raise ValueError(
                f"disk_limit_mib must be a whole number between 0 and {MAX_SANDBOX_DISK_MIB}"
            )
        if not MIN_RESIDENT_SLOTS <= self.resident_slot_capacity <= MAX_RESIDENT_SLOTS:
            raise ValueError(
                "resident_slot_capacity must be between "
                f"{MIN_RESIDENT_SLOTS} and {MAX_RESIDENT_SLOTS}"
            )
        overlap = OWNED_LABELS.intersection(self.labels)
        if overlap:
            raise ValueError(f"reserved chat sandbox label(s): {', '.join(sorted(overlap))}")

    @property
    def container_name(self) -> str:
        """A stable Docker-safe name without exposing a user-controlled id."""
        return self.container_name_for(self.thread_id, self.sandbox_id)

    @staticmethod
    def container_name_for(thread_id: str, sandbox_id: str) -> str:
        """Derive the stable container name from its two durable identities."""
        return chat_container_name(thread_id, sandbox_id)

    def docker_labels(self) -> dict[str, str]:
        """Return the immutable Docker ownership and runtime labels."""
        labels = {
            CHAT_SANDBOX_LABEL: "true",
            CHAT_THREAD_LABEL: self.thread_id,
            CHAT_SANDBOX_ID_LABEL: self.sandbox_id,
            CHAT_GENERATION_LABEL: str(self.generation),
            CHAT_RUNTIME_LABEL: self.runtime_id,
            CHAT_MEMORY_LIMIT_LABEL: self.memory_limit,
            CHAT_CPU_LIMIT_LABEL: self.cpu_limit,
            CHAT_STOP_TIMEOUT_LABEL: str(self.stop_timeout_s),
        }
        if self.runtime_version:
            labels[CHAT_RUNTIME_VERSION_LABEL] = self.runtime_version
        if self.sandbox_image_digest:
            labels[CHAT_IMAGE_DIGEST_LABEL] = self.sandbox_image_digest
        if self.disk_limit_mib:
            labels[CHAT_DISK_LIMIT_LABEL] = str(self.disk_limit_mib)
        labels[CHAT_SHARED_LABEL] = "true"
        labels[CHAT_RESIDENT_CAPACITY_LABEL] = str(self.resident_slot_capacity)
        if self.origin_slot_id:
            labels[CHAT_ORIGIN_SLOT_LABEL] = str(self.origin_slot_id)
        labels.update(self.labels)
        return labels

    @classmethod
    def from_labels(cls, labels: dict[str, str]) -> ChatSandboxSpec:
        """Rebuild a shared group's identity from the labels :meth:`docker_labels` wrote.

        Of the extra labels only the environment-test run is kept. Raises ``KeyError`` or
        ``ValueError`` for missing or malformed labels, or a container that is not a shared-live
        group.
        """
        if labels.get(CHAT_SHARED_LABEL) != "true":
            raise ValueError("not a shared-live sandbox")
        environment_run = labels.get(ENVIRONMENT_TEST_LABEL) or None
        ephemeral_sign_in = labels.get(EPHEMERAL_SIGN_IN_LABEL) or None
        extra_labels: dict[str, str] = {}
        if environment_run:
            extra_labels[ENVIRONMENT_TEST_LABEL] = environment_run
        if ephemeral_sign_in:
            extra_labels[EPHEMERAL_SIGN_IN_LABEL] = ephemeral_sign_in
        return cls(
            thread_id=labels[CHAT_THREAD_LABEL],
            sandbox_id=labels[CHAT_SANDBOX_ID_LABEL],
            generation=int(labels[CHAT_GENERATION_LABEL]),
            runtime_id=labels[CHAT_RUNTIME_LABEL],
            runtime_version=labels.get(CHAT_RUNTIME_VERSION_LABEL) or None,
            sandbox_image_digest=labels.get(CHAT_IMAGE_DIGEST_LABEL) or None,
            memory_limit=labels[CHAT_MEMORY_LIMIT_LABEL],
            cpu_limit=labels[CHAT_CPU_LIMIT_LABEL],
            disk_limit_mib=int(labels.get(CHAT_DISK_LIMIT_LABEL, "0")),
            stop_timeout_s=int(labels[CHAT_STOP_TIMEOUT_LABEL]),
            resident_slot_capacity=int(labels[CHAT_RESIDENT_CAPACITY_LABEL]),
            origin_slot_id=int(labels.get(CHAT_ORIGIN_SLOT_LABEL, "0")),
            labels=extra_labels,
        )

    def reservation_fields(self) -> dict[str, Any]:
        """The group as a reservation request names it.

        :meth:`from_reservation` reads them back from the control plane's record, with the
        generation the control plane assigns.
        """
        return {
            "sandbox_id": self.sandbox_id,
            "container_name": self.container_name,
            "runtime_id": self.runtime_id,
            "runtime_version": self.runtime_version,
            "sandbox_image_digest": self.sandbox_image_digest,
            "resident_slot_capacity": self.resident_slot_capacity,
            "memory_limit": self.memory_limit,
            "cpu_limit": self.cpu_limit,
            "disk_limit_mib": self.disk_limit_mib,
            "stop_timeout_seconds": self.stop_timeout_s,
        }

    @classmethod
    def from_reservation(
        cls, record: Mapping[str, Any], *, origin_thread_id: str
    ) -> ChatSandboxSpec:
        """The group a control-plane reservation record confirms.

        ``origin_thread_id`` names the group's first chat when the record does not. Raises
        ``KeyError`` for a record missing a field.
        """
        return cls(
            thread_id=str(record.get("origin_thread_id") or origin_thread_id),
            sandbox_id=str(record["sandbox_id"]),
            generation=int(record["generation"]),
            runtime_id=str(record["runtime_id"]),
            runtime_version=record.get("runtime_version"),
            sandbox_image_digest=record.get("sandbox_image_digest"),
            resident_slot_capacity=int(record["resident_slot_capacity"]),
            memory_limit=str(record["memory_limit"]),
            cpu_limit=str(record["cpu_limit"]),
            disk_limit_mib=int(record["disk_limit_mib"]),
            stop_timeout_s=int(record["stop_timeout_seconds"]),
        )


def validate_member_identity(spec: ChatSandboxSpec, *, slot_id: int, user_uid: int) -> None:
    """Refuse a member slot that ``spec`` does not have, or a UID that is not that member's."""
    if not 0 <= slot_id < spec.resident_slot_capacity:
        raise ValueError("resident slot is outside this shared sandbox")
    if user_uid != MEMBER_UID_BASE + slot_id:
        raise ValueError("resident slot does not match its member uid")


@dataclass(frozen=True)
class ChatSandboxInspection:
    """Trusted view of one inspected chat container."""

    container_id: str
    name: str
    status: ChatSandboxStatus
    running: bool
    image: str
    labels: dict[str, str]
    mounts: tuple[dict[str, Any], ...]
    networks: tuple[str, ...]
    network_ids: tuple[tuple[str, str], ...] = ()
    sandbox_runtime: str = ""
    #: ``--tmpfs`` destinations, which Docker lists apart from the other mounts.
    tmpfs: tuple[str, ...] = ()
    started_at: str = ""
    pids_limit: int | None = None


@dataclass(frozen=True)
class UnreadableSandbox:
    """A container that exists and that could not be read or must not be used, and why.

    Its identity is what ``docker container ls`` reported, so it holds whatever the reason.
    """

    container_id: str
    name: str
    sandbox_id: str
    generation: str
    reason: str

    @property
    def identity(self) -> tuple[str, str]:
        """The group and generation its labels name, as its bridge's labels do."""
        return self.sandbox_id, self.generation


@dataclass(frozen=True)
class SandboxListing:
    """Every retained container of the host: ``readable`` with its state, or ``unreadable``."""

    readable: tuple[ChatSandboxInspection, ...] = ()
    unreadable: tuple[UnreadableSandbox, ...] = ()

    @property
    def container_ids(self) -> frozenset[str]:
        """The ids of all of them: only a container missing here is gone."""
        return frozenset(
            item.container_id for items in (self.readable, self.unreadable) for item in items
        )


@dataclass
class SandboxActionFacts:
    """What one activation actually did to the container, for startup classification."""

    container_action: str = "unknown"

    def note(self, action: str) -> None:
        """Record an action; ``create`` outranks the start that necessarily follows it."""
        if self.container_action == "create":
            return
        self.container_action = action
