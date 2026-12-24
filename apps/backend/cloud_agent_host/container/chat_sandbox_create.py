"""The ``docker create`` command of a retained chat container."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent_host.archive.sandbox_checkpoints import checkpoint_image_reference
from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    CHAT_CHECKPOINT_LABEL,
    CHAT_DISK_LIMIT_LABEL,
    CHAT_ENVIRONMENT_SNAPSHOT_LABEL,
    CHAT_NAMESPACE_LABEL,
    CHAT_WORKDIR,
    ENVIRONMENT_TEST_LABEL,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    ChatSandboxSpec,
)
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxError
from cloud_agent_host.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.network.chat_sandbox_network import CHAT_BOOTSTRAP_NETWORK, CHAT_OFFLINE_DNS
from cloud_agent_host.observe import guest_observer
from cloud_agent_shared.environment_snapshots import snapshot_image_reference

if TYPE_CHECKING:
    import builtins


# Kata exec cannot acquire capabilities outside the container's bounding set. Only the fixed
# guest-root helpers use these.
KATA_HELPER_CAPABILITIES = (
    "BPF",
    "PERFMON",
    "SETUID",
    "SETGID",
    "CHOWN",
    "DAC_OVERRIDE",
    "KILL",
    "SYS_PTRACE",
)
# ``AGENT_SANDBOX_EXTRA_ARGS`` follow the platform's own flags, so a later spelling would win. These
# would undo the chat's identity, restart behaviour, state in the writable layer, unprivileged user,
# security profile, guarded network or limits.
_REFUSED_EXTRA_ARGS = frozenset(
    {
        "--rm",
        "--name",
        "--label",
        "--label-file",
        "--restart",
        "--entrypoint",
        "--init",
        "--env",
        "--env-file",
        "--mount",
        "--volume",
        "--volumes-from",
        "--tmpfs",
        "--storage-opt",
        "--read-only",
        "--user",
        "--group-add",
        "--privileged",
        "--cap-add",
        "--security-opt",
        "--runtime",
        "--userns",
        "--cgroupns",
        "--cgroup-parent",
        "--sysctl",
        "--device",
        "--device-cgroup-rule",
        "--gpus",
        "--pid",
        "--ipc",
        "--uts",
        "--network",
        "--network-alias",
        "--link",
        "--ip",
        "--ip6",
        "--mac-address",
        "--dns",
        "--add-host",
        "--publish",
        "--publish-all",
        "--memory",
        "--memory-swap",
        "--memory-reservation",
        "--kernel-memory",
        "--oom-kill-disable",
        "--cpus",
        "--cpu-period",
        "--cpu-quota",
        "--cpu-shares",
        "--cpu-rt-period",
        "--cpu-rt-runtime",
        "--pids-limit",
    }
)
# Docker's short flags as long options, and its hidden aliases. A short flag that takes a value ends
# a combined group such as ``-itu0``: the rest of the token is that value.
_EXTRA_ARG_SHORT_FLAGS = {
    "a": "--attach",
    "c": "--cpu-shares",
    "e": "--env",
    "h": "--hostname",
    "i": "--interactive",
    "l": "--label",
    "m": "--memory",
    "p": "--publish",
    "P": "--publish-all",
    "t": "--tty",
    "u": "--user",
    "v": "--volume",
    "w": "--workdir",
}
_EXTRA_ARG_SHORT_SWITCHES = frozenset("iPt")
_EXTRA_ARG_ALIASES = {"--net": "--network", "--net-alias": "--network-alias"}


def _extra_arg_options(token: str) -> list[str]:
    """Name the options one extra-argument token sets, as Docker reads it; none for a bare value."""
    if token.startswith("--"):
        option = token.split("=", 1)[0]
        return [_EXTRA_ARG_ALIASES.get(option, option)]
    if not token.startswith("-") or token == "-":
        return []
    options: list[str] = []
    for letter in token[1:]:
        options.append(_EXTRA_ARG_SHORT_FLAGS.get(letter, f"-{letter}"))
        if letter not in _EXTRA_ARG_SHORT_SWITCHES:
            break
    return options


# PID 1 holds no chat credential or state. ``--init`` forwards signals and reaps; one
# never-respawned child avoids a same-UID process event every hour.

_INIT_COMMAND = (
    'trap \'kill "$child" 2>/dev/null; wait "$child"; exit 0\' TERM INT; '
    'sleep 2147483647 & child=$!; wait "$child"'
)


def _require_create_image(
    spec: ChatSandboxSpec,
    image: str | None,
    *,
    checkpoint_id: str | None,
    environment_snapshot: tuple[str, str] | None,
) -> None:
    """Refuse an image that is not the checkpoint's, the snapshot's or the spec's own."""
    if checkpoint_id is not None and environment_snapshot is not None:
        raise SandboxError("a chat sandbox comes from a checkpoint or a snapshot, not both")
    if checkpoint_id is not None:
        if image != checkpoint_image_reference(spec.sandbox_id, checkpoint_id):
            raise SandboxError("chat sandbox restore image does not match its checkpoint")
    elif environment_snapshot is not None:
        if image != snapshot_image_reference(*environment_snapshot):
            raise SandboxError("chat sandbox image does not match its environment snapshot")
    elif (
        image is not None
        and spec.sandbox_image_digest is not None
        and image != spec.sandbox_image_digest
    ):
        raise SandboxError("chat sandbox image override does not match its immutable digest")


class ContainerCreationMixin:
    """Compose a chat container's ``docker create`` argv; part of ``ChatSandboxManager``."""

    backend: ContainerBackend

    def build_create_command(
        self,
        spec: ChatSandboxSpec,
        *,
        image: str | None = None,
        checkpoint_id: str | None = None,
        environment_snapshot: tuple[str, str] | None = None,
    ) -> builtins.list[str]:
        """Compose a ``docker create`` command with no secret and no chat volume.

        ``checkpoint_id`` recreates a moved group from that checkpoint's local image;
        ``environment_snapshot`` (owner hash, snapshot id) creates a new group from an installation
        snapshot.
        """
        self._validate_extra_args()
        _require_create_image(
            spec, image, checkpoint_id=checkpoint_id, environment_snapshot=environment_snapshot
        )
        argv = [
            self.backend.docker_binary,
            "create",
            "--name",
            spec.container_name,
            "--init",
        ]
        labels = {
            **spec.docker_labels(),
            CHAT_NAMESPACE_LABEL: self.backend.sandbox_namespace,
        }
        if checkpoint_id is not None:
            labels[CHAT_CHECKPOINT_LABEL] = checkpoint_id
        if environment_snapshot is not None:
            labels[CHAT_ENVIRONMENT_SNAPSHOT_LABEL] = ":".join(environment_snapshot)
            # Docker adds the image's labels, which are those of the run that built it.
            labels[ENVIRONMENT_TEST_LABEL] = ""
            labels.setdefault(CHAT_DISK_LIMIT_LABEL, "0")
        for key, value in sorted(labels.items()):
            argv += ["--label", f"{key}={value}"]
        argv += [
            "--workdir",
            CHAT_WORKDIR,
            "--user",
            f"{self.backend.uid}:{self.backend.gid}",
            # Docker keeps the create-time network as primary metadata even after disconnect. Its
            # stable bridge is a dormant anchor, replaced by the group bridge while the container is
            # still stopped.
            "--network",
            CHAT_BOOTSTRAP_NETWORK,
            # The deployment's one resolver, the only DNS the host's rules let a group reach.
            "--dns",
            (
                str(self.backend.sandbox_network.dns_server)
                if self.backend.sandbox_network is not None
                else CHAT_OFFLINE_DNS
            ),
            "--memory",
            spec.memory_limit,
            "--cpus",
            spec.cpu_limit,
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges",
            "--pids-limit",
            "512",
            "--stop-timeout",
            str(spec.stop_timeout_s),
            "--tmpfs",
            (
                f"{ACTIVATION_TMPFS}:rw,nosuid,nodev,noexec,mode=0700,"
                f"uid={self.backend.uid},gid={self.backend.gid}"
            ),
        ]
        if spec.disk_limit_mib:
            # Never retry without the quota: a driver that cannot enforce it must reject creation.
            argv += ["--storage-opt", f"size={spec.disk_limit_mib}M"]
        for uid in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
            argv += [
                "--tmpfs",
                f"/run/agent-environments/{uid}:rw,nosuid,nodev,noexec,mode=0700,uid={uid},gid={self.backend.gid}",
            ]
        for slot_id in range(spec.resident_slot_capacity):
            uid = MEMBER_UID_BASE + slot_id
            argv += [
                "--tmpfs",
                (
                    f"{MEMBER_TMPFS_ROOT}/{slot_id}:rw,nosuid,nodev,noexec,"
                    f"mode=0700,uid={uid},gid={self.backend.gid}"
                ),
            ]
        if self.backend.runtime == KATA_RUNTIME:
            # The guest-root observer's journal is root-only and ephemeral. Kata limits even a
            # privileged exec to this bounding set; the member exec path sets no-new-privileges
            # itself, which Kata does not inherit from PID 1.
            for capability in KATA_HELPER_CAPABILITIES:
                argv += ["--cap-add", capability]
            argv += [
                "--tmpfs",
                f"{guest_observer.GUEST_OBSERVER_ROOT}:rw,nosuid,nodev,noexec,mode=0700,uid=0,gid=0",
            ]
        if self.backend.runtime:
            argv += ["--runtime", self.backend.runtime]
        argv += self.backend.extra_args
        argv += [
            "--entrypoint",
            "/bin/sh",
            image or spec.sandbox_image_digest or self.backend.image,
            "-c",
            _INIT_COMMAND,
        ]
        return argv

    def _validate_extra_args(self) -> None:
        """Reject options that would defeat ownership, secret or isolation rules.

        The refusal names only the option, never its value, which may be a secret.
        """
        for token in self.backend.extra_args:
            for option in _extra_arg_options(token):
                if option in _REFUSED_EXTRA_ARGS:
                    raise SandboxError(
                        f"AGENT_SANDBOX_EXTRA_ARGS option {option!r} is unsafe for retained chats"
                    )
