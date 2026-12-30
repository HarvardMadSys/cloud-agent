"""Compute errors, request identity, and public projections."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from typing import TYPE_CHECKING, Any, Final, Literal

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from cloud_agent.domain.admin_tokens import administrator
from cloud_agent.domain.chameleon import CHAMELEON_SANDBOX_STORAGE_PATH
from cloud_agent_shared.ssh_access import host_key_fingerprint

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Recorded when the provider refuses the saved credential itself (``credential_invalid``); a new
#: credential, a passing check or an answered read clears it. Until then nothing is acquired,
#: renewed or replaced with it, and its resources are read only as often as ``rejected_recheck_seconds`` says.
CONNECTION_REJECTED = "rejected"
_REJECTED_RECHECK_SECONDS = 3600
_REJECTED_RECHECK_LEAST_SECONDS = 300
CREDENTIAL_REJECTED_REASON = {
    "code": "credential_rejected",
    "message": (
        "The provider rejected this credential. Edit the account to save a working one, "
        "then check it."
    ),
}
#: The token was entered for another address than the provider's setting names now, so nothing is sent
#: with it. This is worked out at each read and never stored: a change of the address, and the way
#: back, count at once, and the stored status keeps what the provider last said.
CONNECTION_NEEDS_TOKEN = "needs_token"
#: Nothing is asked of the provider for the servers of such an account, apart from their few reads.
CONNECTION_UNUSABLE = frozenset({CONNECTION_REJECTED, CONNECTION_NEEDS_TOKEN})
CREDENTIAL_ADDRESS_CHANGED = "credential_address_changed"
#: Why a request to the provider failed because of the account's credential.
CREDENTIAL_FAILURES = frozenset(
    {
        CREDENTIAL_ADDRESS_CHANGED,
        "credential_invalid",
        "credential_unavailable",
        "permission_denied",
        "secret_store_unavailable",
    }
)


def credential_reason(status: Any, entered_for: str | None) -> dict[str, str] | None:
    """Why an account's credential is not used, as its servers and the account itself say it."""
    if status == CONNECTION_REJECTED:
        return dict(CREDENTIAL_REJECTED_REASON)
    return needs_token_reason(entered_for) if status == CONNECTION_NEEDS_TOKEN else None


def needs_token_reason(entered_for: str | None) -> dict[str, str]:
    """Says that the token is needed again; ``entered_for`` is the address it was entered for."""
    why = (
        "The account's token was entered for another CloudLab API address"
        if entered_for
        else "It is not known which CloudLab API address the account's token was entered for"
    )
    message = f"{why}, so it is not sent. Edit the account to enter the token again."
    return {"code": CREDENTIAL_ADDRESS_CHANGED, "message": message}


#: Without the setup it was made with, nobody can prove a server empty, which a release requires.
NOT_SET_UP_HERE_REASON = {
    "code": "inventory_unavailable",
    "message": (
        "Cloud Agent did not set up this server, so it cannot release it. Release it at its "
        "provider."
    ),
}

#: How old a server's last good provider read may be while new sandboxes still start on it.
OBSERVATION_FRESH_SECONDS = 300
#: Read failures that say nothing new about a server, so the last good read stands until it ages
#: out. Any other recorded error stops new sandboxes at once.
TRANSIENT_OBSERVATION_ERRORS = frozenset(
    {"temporarily_unavailable", "rate_limited", "internal_error"}
)


def observation_error_blocks(error: str | None) -> bool:
    """Whether a recorded read failure stops new sandboxes before the last read ages out."""
    return error is not None and error not in TRANSIENT_OBSERVATION_ERRORS


#: What a node's check codes mean, and what to change. Operations and the admin view show only these
#: texts, never output from the node.
BOOTSTRAP_REASONS = {
    "supported_os": "Use Ubuntu 22.04, 24.04 or 26.04.",
    "architecture": "The deployment requires x86-64.",
    "privileged_deploy": (
        "The SSH user needs passwordless sudo: add a NOPASSWD rule for it in /etc/sudoers.d."
    ),
    "kvm": (
        "KVM is required for sandbox isolation: use bare metal or a virtual machine "
        "with nested virtualization (/dev/kvm)."
    ),
    "docker": (
        "Install Docker, with its docker and containerd services, or enable prerequisite "
        "installation."
    ),
    "compose": "Docker Compose is unavailable.",
    "data_mount_unavailable": (
        "Sandbox storage must be a writable mount point, such as a mounted data disk. "
        "On a machine with one disk, bind the folder onto itself in /etc/fstab."
    ),
    "daemon_storage_customized": (
        "Docker or containerd does not use its default storage: /etc/docker/daemon.json or "
        "/etc/containerd/config.toml moves it, or the service runs a different program or "
        "options. Server setup needs both to keep their data in /var/lib/docker and "
        "/var/lib/containerd."
    ),
    "daemon_mount_conflict": (
        "/var/lib/docker, /var/lib/containerd or their folders in the sandbox storage are "
        "already set up another way: a link, a file, a mount of another disk, or an entry in "
        "/etc/fstab or a systemd mount unit. Remove that setup so server setup can bind both "
        "stores to the sandbox storage."
    ),
    "daemon_data_present": (
        "Docker or containerd already keeps data in /var/lib/docker or /var/lib/containerd, "
        "or in the docker or containerd folder of the sandbox storage. Server setup never "
        "moves or deletes it: stop Docker and containerd, unmount a store an earlier setup "
        "left mounted, then move that data aside."
    ),
    "data_mount_conflict": (
        "Sandbox storage conflicts with an existing mount or retained daemon data. Retry "
        "setup to see which."
    ),
    "data_mount_failed": "The selected sandbox storage could not be prepared.",
    "machine_identity_changed": "The verified machine identity has changed.",
    "deployment_identity_conflict": (
        "The node already holds a different deployment. Inspect the node; a retry will not replace it."
    ),
    "deployment_identity_unreadable": (
        "The file that says whose deployment the node holds cannot be read. Inspect "
        ".compute-identity.json in the deployment directory; a retry will not repair it."
    ),
    "deployment_superseded": "A newer deployment of this Host started before this one could.",
    "unsafe_deployment_path": (
        "The deployment directory on the node is a link or unsafe path. Repair it before retrying."
    ),
    "host_disk_full": (
        "The disk of the node is full, so the Host could not be installed or updated. Free "
        "some space on it."
    ),
    "invalid_deployment_archive": (
        "The deployment bundle contains an unsafe entry. Fix the deployment profile before retrying."
    ),
    "prerequisites_update_failed": "The node could not refresh its package repositories.",
    "prerequisites_install_failed": "The node could not install the required packages.",
    "docker_start_failed": "Docker could not be started.",
    "kata_install_failed": "The pinned Kata runtime could not be installed.",
    "host_deployment_failed": "The Host deployment recipe failed.",
    "host_readiness_failed": "The deployed Host did not pass its readiness checks.",
}


#: Of those: a write failed for lack of space. An update tries again by itself.
HOST_DISK_FULL: Final = "host_disk_full"


def bootstrap_reasons(codes: Iterable[str]) -> list[dict[str, str]]:
    """Describe the codes of ours, in order; anything else a node said is dropped."""
    return [
        {"code": code, "message": BOOTSTRAP_REASONS[code]}
        for code in codes
        if code in BOOTSTRAP_REASONS
    ]


SSH_KEY_REQUIRED = (
    "Choose the SSH key new servers sign in with, under SSH key in Settings → Servers."
)


class ComputeRefusal(Exception):
    """A typed, intentionally public reason why a command cannot proceed."""

    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.status = status


def fingerprint(kind: str, parameters: dict[str, Any]) -> str:
    """Bind a request ID to the exact command, excluding generated resource IDs."""
    encoded = json.dumps(
        {"kind": kind, "parameters": parameters},
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


#: Why a move's replacement may hold the last copy of the Host's files: the old server has ended, or
#: the Host there no longer answers. Cancelling the move deletes that copy.
LastCopyReason = Literal["source_ended_copy_kept", "source_silent_copy_kept"]

#: What a server's release still waits for, or first reads anew. The admin console has words for
#: each.
ReleaseBlock = Literal[
    "unmanaged_scope",
    "placement_pinned",
    "deployment_drain_active",
    "retained_groups_present",
    "workspace_operations_present",
    "active_attempts_present",
    "forks_present",
    "inventory_unverified",
    "observation_stale",
    "host_observation_stale",
]
SOURCE_ENDED_COPY_KEPT: LastCopyReason = "source_ended_copy_kept"
#: How to end a server that a move left with a copy. Its Docker is stopped and has the copied
#: containers, so a release of it waits, or stops at them.
ENDING_A_COPY = (
    "First check that no Host runs on it: a server where one runs, or ran until it was removed "
    "from the pool, is no copy, and you should keep it (see the upgrade notes). Then save what "
    "you need from it, because it may hold the only files. After that, turn off its "
    "renewal and let its lease end, or delete the machine at its provider and remove the server "
    "under Admin → Servers, confirming that the machine is gone."
)
SOURCE_SILENT_COPY_KEPT: LastCopyReason = "source_silent_copy_kept"


def last_copy_reason(result: dict[str, Any]) -> LastCopyReason | None:
    """Why a move's replacement may hold the last copy: what a cancel has to acknowledge, if anything.

    ``last_copy`` names that replacement and the reason. The reasons for which the move is blocked
    change with each stop. This one stays until the replacement is given up or the old server's Host
    answers again.
    """
    kept = (result.get("last_copy") or {}).get("reason")
    for reason in (SOURCE_ENDED_COPY_KEPT, SOURCE_SILENT_COPY_KEPT):
        if kept == reason:
            return reason
    return None


def rotation_kept_last_copy(result: dict[str, Any]) -> bool:
    """Whether a move stopped to say that its old server ended and what its replacement holds."""
    return last_copy_reason(result) == SOURCE_ENDED_COPY_KEPT


def rotation_switching(result: dict[str, Any]) -> bool:
    """Whether a move began to stop the old node or bound the Host to the new one.

    From then on only its worker can bring the Host back, so the move cannot be cancelled.
    """
    return any(result.get(key) for key in ("source_stopping", "source_stopped", "rebound"))


def rejected_recheck_seconds(lease_end: datetime | None, now: datetime) -> int:
    """How often a server is read whose account the provider refuses: hourly, sooner near its end.

    At most half the time left, so that a refusal that has passed is noticed while the lease can
    still be renewed. It is halved in steps, because each value has a request of its own.
    """
    seconds = _REJECTED_RECHECK_SECONDS
    if lease_end is None or lease_end <= now:
        return seconds
    longest = max(_REJECTED_RECHECK_LEAST_SECONDS, (lease_end - now).total_seconds() / 2)
    while seconds > longest:
        seconds = max(seconds // 2, _REJECTED_RECHECK_LEAST_SECONDS)
    return seconds


def rotation_stuck(move: Mapping[str, Any]) -> bool:
    """Whether a move stopped where it cannot be cancelled and only a retry takes it further.

    An administrator may then release the old server, or both would stay rented when every retry
    fails. The release still waits until that node holds no sandbox. Cancelling the move
    afterwards keeps the replacement (``rotation_outlived_source``).
    """
    return move["state"] == "blocked" and rotation_switching(move.get("result") or {})


def rotation_needs_source(move: Mapping[str, Any], source: Mapping[str, Any]) -> bool:
    """Whether a move is open that still needs its old server, so that none may release it.

    After that release no worker takes the move further, and its replacement stays rented. Once
    the Host is verified on the replacement, the move asks for the release itself. A server that
    has ended is not needed any more, and only its records are left to settle.
    """
    return (
        move["state"] not in {"succeeded", "failed", "cancelled"}
        and not (move.get("result") or {}).get("verified")
        and not source.get("release_committed_at")
        and source.get("observed_state") not in {"terminated", "absent"}
    )


def rotation_outlived_source(operation: dict[str, Any], source: dict[str, Any] | None) -> bool:
    """Whether a move's old server is released and proven gone, so that it may be cancelled.

    After that release no worker takes the move further, unless only its cleanup was left, and a
    retry is refused. While the release is still being carried out, the move waits like every other
    operation of that server.
    """
    return bool(
        source
        and operation.get("kind") == "rotate"
        and operation.get("state") in {"pending", "waiting", "blocked", "unknown"}
        and source.get("release_committed_at")
        and source.get("observed_state") in {"terminated", "absent"}
    )


def discard_request_id(allocation_id: str) -> str:
    """The one release request of an abandoned replacement node."""
    return "discard:" + allocation_id


#: Once a provider confirms a machine is gone, how long its Host must have been silent before its
#: groups are marked lost and a deletion finishes without an archive.
RECLAIMED_QUIET_SECONDS = 600

#: An administrator's statement that a machine is gone, which no provider confirmed.
ADMINISTRATOR_STATED_GONE = "administrator_stated_gone"

#: How long before its lease ends a Host starts moving its groups out.
DEFAULT_MOVE_OUT_BEFORE_SECONDS = 7200
#: How long before that window opens its lease is renewed: longer than the ten minutes an unanswered
#: extension is awaited.
MOVE_OUT_RENEWAL_LEAD_SECONDS = 900


def repeats_safely(operation: dict[str, Any]) -> bool:
    """Whether an operation whose run was cut short may run again on its own.

    A run is cut short by an error no handler expected, or by a request that got no answer.
    The next run starts at the saved step, so this asks whether it could do something twice:

    - ``inspect`` and ``import`` only read.
    - ``extend`` asks for a fixed expiration, and reads the current one first.
    - ``retire`` and ``discard`` delete one exact resource, and read it before a second DELETE.
    - ``upgrade`` installs one fixed release, and skips it once the Host runs it.
    - ``acquire`` creates a resource. While that request is unresolved the resource may exist, so
      the operation stops. Before it is sent, and once its resource is known, it runs again. A
      later create, of the instance on a lease, is recorded before it is sent (``advance``).
    - ``rotate`` records each remote step around it, and a restarted worker resumes it the same way.

    An operation that does not repeat ends as ``unknown``, which holds back every other operation of
    its server, its reads and renewals included, until an administrator settles it.
    """
    kind = operation.get("kind")
    if kind == "acquire":
        result = operation.get("result") or {}
        return operation.get("step") != "acquiring" or bool(
            result.get("resource_ref") or result.get("resolved_external_id")
        )
    return kind in {"inspect", "import", "extend", "retire", "rotate", "discard", "upgrade"}


def chosen_node_type(configuration: dict[str, Any]) -> str | None:
    """The node type a provider configuration's hardware binding names, if any."""
    binding = configuration.get("node_type_binding") or "phystype"
    value = (configuration.get("bindings") or {}).get(binding)
    return value.strip() if isinstance(value, str) and value.strip() else None


def prefers_node_types(configuration: dict[str, Any]) -> bool:
    """Whether a provider configuration lists node types to try in order, and fixes none."""
    return bool(configuration.get("node_types")) and chosen_node_type(configuration) is None


def refused_for_capacity(operation: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """Whether a waiting acquisition's create was refused for capacity, creating nothing.

    Only a definite rejection of the submission resets the step to ``pending`` and clears
    ``external_pending``.
    """
    result = operation.get("result") or {}
    reasons = result.get("blocked_reasons") or []
    return (
        operation.get("state") == "waiting"
        and operation.get("step") == "pending"
        and result.get("external_pending") is False
        and bool(reasons)
        and reasons[0].get("code") == "capacity_unavailable"
        and not result.get("resource_ref")
        and not result.get("external_id")
        and not candidate.get("external_id")
        and not candidate.get("nodes")
    )


def move_out_window_seconds(policy: dict[str, Any]) -> int:
    """How long before expiry this allocation's Host moves its groups out; 0 never.

    A Host that rotates moves as a whole instead. With renewal, the window and the renewal lead stay
    ten minutes shorter than the horizon an extension reaches, so a granted extension always ends
    the move rather than starting it again.
    """
    if policy["rotation_enabled"]:
        return 0
    window = int(policy["move_out_before_seconds"])
    if policy["enabled"]:
        horizon = int(policy["extend_to_horizon_seconds"])
        window = min(window, max(0, horizon - 600 - MOVE_OUT_RENEWAL_LEAD_SECONDS))
    return max(0, window)


def _openssh_public_key(algorithm: str, body: str) -> str:
    """Return ``algorithm body`` when the blob matches its label and type."""
    try:
        key = serialization.load_ssh_public_key(f"{algorithm} {body}".encode())
        embedded = base64.b64decode(body, validate=True)
    except (ValueError, UnsupportedAlgorithm, binascii.Error):
        raise ComputeRefusal(
            "invalid_host_keys", "Host keys must be OpenSSH public keys.", status=422
        ) from None
    supported = isinstance(key, ed25519.Ed25519PublicKey | ec.EllipticCurvePublicKey) or (
        isinstance(key, rsa.RSAPublicKey) and key.key_size >= 2048
    )
    if _blob_type(embedded) != algorithm.encode() or not supported:
        raise ComputeRefusal("invalid_host_keys", "Host key type is not supported.", status=422)
    return f"{algorithm} {body}"


def _blob_type(blob: bytes) -> bytes:
    """The key type an SSH public key's blob names."""
    return blob[4 : 4 + int.from_bytes(blob[:4], "big")]


def autoscaling_acquire_can_cancel(
    operation: dict[str, Any], allocation: dict[str, Any] | None
) -> bool:
    """Identify an autoscaled acquisition proven not to have reached its provider."""
    internal = operation.get("result") or {}
    return bool(
        allocation
        and allocation.get("autoscaling_owned")
        and operation.get("kind") == "acquire"
        and operation.get("state") in {"pending", "waiting", "blocked", "failed"}
        and internal.get("external_pending") is False
        and not internal.get("resource_ref")
        and not internal.get("external_id")
        and not internal.get("resolved_external_id")
        and not allocation.get("external_id")
        and not allocation.get("nodes")
        and not allocation.get("scope_complete")
        and not allocation.get("release_committed_at")
        and not autoscaling_acquire_is_terminal(operation, allocation)
    )


def provider_resource_absent(allocation: dict[str, Any] | None) -> bool:
    """Report whether no provider identity, node, or Host was ever recorded.

    Then there is no machine to scan and no observation that must become fresh.
    """
    if not allocation:
        return False
    return (
        not allocation.get("external_id")
        and not allocation.get("nodes")
        and not allocation.get("hosts")
    )


def acquisition_absence_confirmable(
    operation: dict[str, Any], allocation: dict[str, Any] | None
) -> bool:
    """Identify a manual acquisition an administrator may confirm created nothing.

    Its provider call stopped, failed or blocked without a result to trust, and nothing recorded
    names a resource. Only the provider's own portal can settle that, so closing it is the
    administrator's statement. A diagnostic that names an experiment or an accepted create refuses
    it.
    """
    internal = operation.get("result") or {}
    diagnostic = internal.get("provider_diagnostic")
    if not isinstance(diagnostic, dict):
        diagnostic = {}
    return bool(
        allocation
        and not allocation.get("autoscaling_owned")
        and allocation.get("mode") == "provision"
        and operation.get("kind") == "acquire"
        and operation.get("state") in {"unknown", "failed", "blocked"}
        and not internal.get("resource_ref")
        and not internal.get("external_id")
        and not internal.get("resolved_external_id")
        and not diagnostic.get("external_id")
        and not diagnostic.get("submission_request_id")
        and diagnostic.get("operation_outcome") != "accepted"
        and diagnostic.get("provider_reason_code") != "request_accepted"
        and provider_resource_absent(allocation)
        and not allocation.get("release_committed_at")
        and allocation.get("observed_state") not in {"terminated", "absent"}
    )


def autoscaling_acquire_is_terminal(
    operation: dict[str, Any], allocation: dict[str, Any] | None
) -> bool:
    """Identify an owned acquisition whose slot has already been recycled."""
    return operation.get("kind") == "acquire" and autoscaling_operation_is_terminal(
        operation, allocation
    )


def autoscaling_operation_is_terminal(
    operation: dict[str, Any], allocation: dict[str, Any] | None
) -> bool:
    """Identify an owned lifecycle whose provider-terminal result is authoritative.

    The discard of a server that was never created is not one: the slot is recycled before
    it frees what the acquisition set aside.
    """
    if autoscaling_retirement_needs_settlement(operation, allocation):
        return False
    if operation.get("kind") == "discard" and (allocation or {}).get("observed_state") == "absent":
        return False
    return bool(
        allocation
        and allocation.get("autoscaling_owned")
        and operation.get("kind") in {"acquire", "retire", "discard"}
        and (
            allocation.get("autoscaling_member_state") == "released"
            or allocation.get("observed_state") in {"terminated", "absent"}
        )
    )


def autoscaling_retirement_needs_settlement(
    operation: dict[str, Any], allocation: dict[str, Any] | None
) -> bool:
    """Keep terminal retirement retryable until its local credential fence commits."""
    return bool(
        allocation
        and allocation.get("autoscaling_owned")
        and operation.get("kind") in {"retire", "discard"}
        and allocation.get("observed_state") in {"terminated", "absent"}
        and not allocation.get("release_committed_at")
    )


def normalize_host_keys(keys: list[str]) -> list[str]:
    """Return a node's SSH host public keys as sorted, comment-free, parsed keys.

    Accepts Ed25519, NIST ECDSA and RSA of at least 2048 bits, and refuses anything else.
    """
    normalized: set[str] = set()
    for line in keys:
        parts = line.split() if isinstance(line, str) and len(line) <= 8192 else []
        if len(parts) < 2:
            raise ComputeRefusal(
                "invalid_host_keys", "Host keys must be OpenSSH public keys.", status=422
            )
        normalized.add(_openssh_public_key(parts[0], parts[1]))
    if not normalized:
        raise ComputeRefusal("invalid_host_keys", "No host key was supplied.", status=422)
    return sorted(normalized)


def public_connection(record: dict[str, Any]) -> dict[str, Any]:
    """A whitelist prevents ciphertext or future secret fields reaching browsers."""
    result: dict[str, Any] = {
        key: record.get(key)
        for key in (
            "id",
            "name",
            "provider_id",
            "configuration",
            "status",
            "masked_summary",
            "revision",
            "observed_at",
            "created_at",
            "updated_at",
        )
    }
    if record.get("provider_id") == "existing_ssh":
        configuration = record.get("configuration")
        result.update(ssh_key_facts(configuration if isinstance(configuration, dict) else {}))
    status = record.get("status")
    if reason := credential_reason(status, record.get("entered_for")):
        result["blocked_reasons"] = [reason]
    elif status != "verified":
        result["blocked_reasons"] = [
            {
                "code": "connection_unverified",
                "message": "Validate this connection before deployment.",
            }
        ]
    else:
        result["blocked_reasons"] = []
    return result


def ssh_key_facts(configuration: Mapping[str, Any]) -> dict[str, Any]:
    """What an SSH key's saved configuration says, so an administrator can tell keys apart.

    None of it is secret. Lines OpenSSH cannot read cover no machine: they are counted, not shown.
    """
    public = configuration.get("public_key")
    known = configuration.get("known_hosts")
    host_keys, skipped = read_known_hosts(known) if isinstance(known, str) else ([], [])
    return {
        "public_key_fingerprint": (
            _public_key_fingerprint(*public.split()[:2])
            if isinstance(public, str) and len(public.split()) >= 2
            else None
        ),
        "host_keys": host_keys,
        "unreadable_host_keys": sum(reason != UNLOADABLE_HOST_KEY for _, reason in skipped),
    }


_KNOWN_HOSTS_MARKERS = frozenset({"@cert-authority", "@revoked"})
_SK_ECDSA = "sk-ecdsa-sha2-nistp256@openssh.com"
_RSA_CERTIFICATE = "ssh-rsa-cert-v01@openssh.com"
# The host-key types OpenSSH 10 reads, each with the type its key's blob names.
_KNOWN_HOSTS_KEY_TYPES = {
    **{
        name: name
        for name in (
            "ssh-ed25519",
            "ecdsa-sha2-nistp256",
            "ecdsa-sha2-nistp384",
            "ecdsa-sha2-nistp521",
            "ssh-rsa",
            "sk-ssh-ed25519@openssh.com",
            _SK_ECDSA,
            "ssh-ed25519-cert-v01@openssh.com",
            "ecdsa-sha2-nistp256-cert-v01@openssh.com",
            "ecdsa-sha2-nistp384-cert-v01@openssh.com",
            "ecdsa-sha2-nistp521-cert-v01@openssh.com",
            _RSA_CERTIFICATE,
            "sk-ssh-ed25519-cert-v01@openssh.com",
            "sk-ecdsa-sha2-nistp256-cert-v01@openssh.com",
        )
    },
    "rsa-sha2-256": "ssh-rsa",
    "rsa-sha2-512": "ssh-rsa",
    "webauthn-sk-ecdsa-sha2-nistp256@openssh.com": _SK_ECDSA,
    "rsa-sha2-256-cert-v01@openssh.com": _RSA_CERTIFICATE,
    "rsa-sha2-512-cert-v01@openssh.com": _RSA_CERTIFICATE,
}
_OPENSSH_RSA_BITS = range(1024, 16384 + 1)
# OpenSSH separates fields only by spaces and tabs; its base64 decoder skips the other ASCII
# whitespace.
_KNOWN_HOSTS_FIELD_SEPARATOR = re.compile(r"[ \t]+")
_BASE64_SKIPPED = str.maketrans("", "", "\r\v\f")
_DAMAGED_KEY = "its key has a missing, extra or changed character"
UNLOADABLE_HOST_KEY = "Cloud Agent can't load this kind of key, though OpenSSH may read it"
# OpenSSH reads security keys that cryptography cannot load.
_SECURITY_KEYS = (b"sk-ssh-ed25519", b"sk-ecdsa-sha2-nistp256")


def read_known_hosts(text: str) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """Read known_hosts lines as OpenSSH 10 does.

    Returns each line it reads as ``ssh-keygen -l`` prints it; and, for every other line that is
    neither blank nor a comment, its number, from 1, and why OpenSSH skips it (or, as
    ``UNLOADABLE_HOST_KEY``, why this control plane cannot load it).
    """
    keys: list[dict[str, Any]] = []
    skipped: list[tuple[int, str]] = []
    for number, fields in _known_hosts_lines(text):
        if fields.startswith("#"):
            continue
        key = _known_hosts_key(_KNOWN_HOSTS_FIELD_SEPARATOR.split(fields))
        if isinstance(key, str):
            skipped.append((number, key))
        else:
            keys.append(key)
    return keys, skipped


def same_known_hosts(text: str, other: str) -> bool:
    """Whether two known_hosts lists hold the same lines, whatever whitespace OpenSSH trims."""
    return [fields for _, fields in _known_hosts_lines(text)] == [
        fields for _, fields in _known_hosts_lines(other)
    ]


def _known_hosts_lines(text: str) -> list[tuple[int, str]]:
    """Each line that is not blank, numbered from 1 and trimmed as OpenSSH trims it."""
    return [
        (number, line.rstrip("\r").strip(" \t"))
        for number, line in enumerate(text.split("\n"), start=1)
        if line.strip(" \t\r")
    ]


def _known_hosts_key(parts: list[str]) -> dict[str, Any] | str:
    """The key on one known_hosts line, split into fields, or why OpenSSH skips the line."""
    marker = parts.pop(0) if parts[0].startswith("@") else None
    fields = [*parts[:2], *(part.translate(_BASE64_SKIPPED) for part in parts[2:3])]
    if any(_invisible(field) for field in [marker or "", *fields]):
        return (
            "it holds a non-breaking space or another invisible character, "
            "as text copied from a web page can"
        )
    if len(fields) < 3:
        return "it needs a host, a key type and a key"
    if marker is not None and marker not in _KNOWN_HOSTS_MARKERS:
        return "its marker is neither @cert-authority nor @revoked"
    hosts, key_type, key = fields
    if hosts.startswith("@"):
        return "it has more than one marker"
    if hosts.startswith("|") and not _openssh_hashed_host(hosts):
        return "its hashed host is not in the form ssh-keygen -H writes"
    read = _read_host_key(key_type, key)
    if isinstance(read, str):
        return read
    return {"hosts": hosts.split(","), "type": read[0], "fingerprint": read[1], "marker": marker}


def _read_host_key(key_type: str, key: str) -> tuple[str, str] | str:
    """The type a host key's blob names and its fingerprint, or why OpenSSH skips the key.

    Both as ``ssh-keygen -l`` prints them: a certificate by the key it certifies.
    """
    blob_type = _KNOWN_HOSTS_KEY_TYPES.get(key_type)
    if blob_type is None:
        return (
            "OpenSSH 10 reads no DSA keys"
            if key_type.startswith("ssh-dss")
            else "its key type is not one OpenSSH reads"
        )
    blob = _openssh_base64(key)
    if blob is None:
        return _DAMAGED_KEY
    if _blob_type(blob) != blob_type.encode():
        return f"its key is not of the type {key_type}"
    try:
        loaded = serialization.load_ssh_public_identity(f"{blob_type} {key}".encode())
        if isinstance(loaded, serialization.SSHCertificate):
            loaded.verify_cert_signature()
    except InvalidSignature:
        return "its certificate's signature does not verify"
    # What cryptography raises for a key it can't load; NotImplementedError for an ECDSA point that
    # is not uncompressed, the only form OpenSSH reads.
    except (ValueError, TypeError, UnsupportedAlgorithm, NotImplementedError) as error:
        unloadable = isinstance(error, UnsupportedAlgorithm) or any(
            name in blob for name in _SECURITY_KEYS
        )
        return UNLOADABLE_HOST_KEY if unloadable else _DAMAGED_KEY
    public = loaded.public_key() if isinstance(loaded, serialization.SSHCertificate) else loaded
    if isinstance(public, rsa.RSAPublicKey) and public.key_size not in _OPENSSH_RSA_BITS:
        return f"its RSA key has {public.key_size} bits, and OpenSSH reads 1024 to 16384"
    if public is not loaded:
        openssh = public.public_bytes(
            serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH
        )
        key = openssh.decode().split()[1]
    return blob_type, host_key_fingerprint(key)


def _invisible(text: str) -> bool:
    return any(char.isspace() or unicodedata.category(char) in {"Cc", "Cf"} for char in text)


def _openssh_hashed_host(hosts: str) -> bool:
    """Whether a hashed host is ``|1|``, a 20-byte salt, ``|`` and a 20-byte hash."""
    parts = hosts.split("|")
    return (
        len(parts) == 4
        and parts[:2] == ["", "1"]
        and all(len(_openssh_base64(part) or b"") == 20 for part in parts[2:])
    )


def _openssh_base64(text: str) -> bytes | None:
    """The bytes base64 text encodes, if it is the exact form OpenSSH writes and reads.

    Python's strict decoding accepts set padding bits, which OpenSSH refuses.
    """
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return decoded if base64.b64encode(decoded).decode() == text else None


def _public_key_fingerprint(key_type: str, key: str) -> str | None:
    """The ``SHA256:`` fingerprint of a public key whose blob names its own type."""
    try:
        blob = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        return None
    if _blob_type(blob) != key_type.encode():
        return None
    return host_key_fingerprint(key)


def retirement_cancellable(kind: Any, state: Any, result: dict[str, Any] | None) -> bool:
    """A retirement may be cancelled while it waits, until it stops its runners.

    Nothing starts a stopped runner again. ``runners_stopping`` is recorded before the first stop,
    so a stop whose answer was lost still counts.
    """
    return (
        kind == "retire"
        and state in {"pending", "waiting", "blocked"}
        and not (result or {}).get("runners_stopping")
    )


_INVENTORY_FIELDS = {
    "node_id": str,
    "probes_removed": int,
    "complete": bool,
    "retained_containers": int,
    "unknown_containers": int,
    "orphan_state": bool,
}


def public_inventory(value: Any) -> list[dict[str, Any]]:
    """Each node's release scan, field by field, dropping anything else it may hold."""
    scans = []
    for scan in value if isinstance(value, list) else []:
        if not isinstance(scan, dict):
            continue
        shown = {
            key: scan[key]
            for key, kind in _INVENTORY_FIELDS.items()
            # bool is an int: a count must not be one.
            if type(scan.get(key)) is kind
        }
        reasons = scan.get("blocked_reasons")
        shown["blocked_reasons"] = [
            reason
            for reason in (reasons if isinstance(reasons, list) else [])
            if isinstance(reason, str) and re.fullmatch(r"[a-z_]{1,64}", reason)
        ]
        scans.append(shown)
    return scans


#: Where a release's proof came from; see ``cloud_agent.application.compute.compute_release``.
_RELEASE_EVIDENCE_SOURCES = {
    "delete_acknowledged",
    "provider_terminal",
    "expired_not_found",
    "not_found_after_delete",
    "never_created",
    ADMINISTRATOR_STATED_GONE,
}


def public_release_evidence(value: Any) -> dict[str, Any] | None:
    """A release's proof, field by field: its source, time, HTTP status and identity."""
    if not isinstance(value, dict):
        return None
    source = value.get("source")
    if not isinstance(source, str) or source not in _RELEASE_EVIDENCE_SOURCES:
        return None
    shown: dict[str, Any] = {"source": source}
    for key in ("observed_at", "recorded_at"):
        moment = value.get(key)
        if isinstance(moment, str) and len(moment) <= 64:
            try:
                if datetime.fromisoformat(moment).tzinfo is not None:
                    shown[key] = moment
            except ValueError:
                pass
    status = value.get("http_status")
    if type(status) is int and 100 <= status <= 599:
        shown["http_status"] = status
    external_id = value.get("external_id")
    if isinstance(external_id, str) and re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", external_id
    ):
        shown["external_id"] = external_id
    return shown


def public_operation(record: dict[str, Any], *, release_committed: bool = False) -> dict[str, Any]:
    """Expose progress, never private requests, worker fences, or profile contents."""
    result: dict[str, Any] = {
        key: record.get(key)
        for key in (
            "id",
            "request_id",
            "kind",
            "allocation_id",
            "state",
            "step",
            "message",
            "created_at",
            "updated_at",
        )
    }
    result["message"] = result["message"] or ""
    internal = record.get("result") or {}
    result["result"] = {
        key: internal[key]
        for key in (
            "checks",
            "blocked_reasons",
            "provider_diagnostic",
            "nodes_ready",
            "target_expires_at",
            "actual_expires_at",
            "external_id",
            # Node moves. Never node addresses, keys or remote output.
            "attempts",
            "precopy_bytes",
            "precopy_seconds",
            "final_copy_bytes",
            "final_copy_seconds",
            "verified_at",
        )
        if key in internal
    }
    if "inventory" in internal:
        result["result"]["inventory"] = public_inventory(internal["inventory"])
    evidence = public_release_evidence(internal.get("release_evidence"))
    if evidence is not None:
        result["result"]["release_evidence"] = evidence
    result["blocked_reasons"] = internal.get("blocked_reasons", [])
    target = (record.get("parameters") or {}).get("target_expires_at")
    if record.get("kind") == "extend" and target:
        result["extension"] = {
            "target_expires_at": target,
            "asked_by": administrator(record.get("requested_by")),
        }
    result["allowed_actions"] = []
    # The reason a cancel must name, because it deletes what may be the last copy of a Host.
    result["cancel_acknowledgement"] = None
    if record.get("state") in {"blocked", "failed", "unknown"}:
        result["allowed_actions"].append("retry")
    if (
        retirement_cancellable(record.get("kind"), record.get("state"), internal)
        and not internal.get("external_pending")
        and not release_committed
    ):
        result["allowed_actions"].append("cancel")
    if (
        record.get("kind") == "rotate"
        and record.get("state") in {"pending", "waiting", "blocked"}
        # Once the old node stops, only the worker's rollback restores service. An old
        # node that has ended cannot be rolled back to.
        and (
            rotation_kept_last_copy(internal)
            or not (internal.get("source_stopping") or internal.get("source_stopped"))
        )
        and not internal.get("rebound")
        and not release_committed
    ):
        result["allowed_actions"].append("cancel")
        result["cancel_acknowledgement"] = last_copy_reason(internal)
    return result


def provisioned_storage_path(provider_id: str) -> str | None:
    """The sandbox storage path a provider's new nodes prepare themselves, if any."""
    return CHAMELEON_SANDBOX_STORAGE_PATH if provider_id == "chameleon" else None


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


#: Why the lease settings of a node that is being prepared, or was left, are not changed.
LEASE_IS_ON_THE_OTHER_NODE = (
    "This node belongs to a server that is on its other node. Change the lease there: it goes "
    "along when the server moves."
)


def replacement_refusal(
    allocation: Mapping[str, Any], *, provider_replaces: bool
) -> tuple[str, str] | None:
    """Why a server's node cannot be replaced, as a code and its words.

    A Host moves only between nodes this control plane creates and can trust unseen.
    """
    if (
        allocation.get("mode") != "provision"
        or not provider_replaces
        or not allocation.get("deployment_profile")
    ):
        return (
            "rotation_unsupported",
            "Only a server this control plane provisioned, with a deployment profile, can move.",
        )
    if (allocation.get("configuration") or {}).get("host_key_source") != "registration":
        return (
            "rotation_needs_registration",
            "Replacement nodes must register their own host keys; "
            "set SSH host-key checking to registration for this server.",
        )
    return None


def chosen_configuration(configuration: Mapping[str, Any] | None) -> dict[str, Any]:
    """What an administrator chose of what auto-scaling asks its provider for.

    That each server registers its own host keys is no choice: it is said when a server is added.
    An earlier release stored it with the policy too, where nothing reads it.
    """
    return {key: of for key, of in (configuration or {}).items() if key != "host_key_source"}


def pool_checks(
    current: Mapping[str, Any], policy: Mapping[str, Any]
) -> tuple[bool, frozenset[str]]:
    """What a save of the auto-scaling policy asks for: a usable account, and which setups.

    A pool that is on needs all of them. One that is off adds no server, so only what the save newly
    chooses is checked: what cannot be used any more may be why the pool is turned off.
    """
    if policy["enabled"]:
        return True, frozenset(policy["deployment_profiles"])
    # A field that is empty is the same as none.
    asked, before = (
        {
            key: value
            for key, value in chosen_configuration(one["configuration"]).items()
            if value not in (None, {})
        }
        for one in (policy, current)
    )
    chosen = asked != before or any(
        current[key] != policy[key] for key in ("provider_id", "connection_id")
    )
    return chosen, frozenset(policy["deployment_profiles"]) - frozenset(
        current["deployment_profiles"]
    )
