"""Safe compute errors, request identity, and public projections."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import unicodedata
from datetime import datetime
from typing import TYPE_CHECKING, Any

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519, rsa

from cloud_agent.domain.chameleon import CHAMELEON_SANDBOX_STORAGE_PATH
from cloud_agent_shared.ssh_access import host_key_fingerprint

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping

#: Connection status recorded when the provider refuses the saved credential
#: itself (``credential_invalid``). Saving a new credential, a passing check or
#: a read the provider answers clears it. Until then nothing new is acquired,
#: renewed or replaced with it, and its resources are read only every
#: ``REJECTED_RECHECK_SECONDS``, since each read is most likely refused the same
#: way; the slow read clears a refusal that was passing.
CONNECTION_REJECTED = "rejected"
REJECTED_RECHECK_SECONDS = 3600
CREDENTIAL_REJECTED_REASON = {
    "code": "credential_rejected",
    "message": (
        "The provider rejected this credential. Save a working one with Edit account, "
        "then press Check."
    ),
}

#: How old a server's last good provider read may be while new sandboxes still
#: start on it. A failed read leaves that read's time as it was.
OBSERVATION_FRESH_SECONDS = 300
#: Read failures that say nothing new about a server: the provider did not
#: answer in time, failed on its side or asked to slow down. Until the last good
#: read is ``OBSERVATION_FRESH_SECONDS`` old it stands, as if no read had been
#: tried, so one slow answer does not stop new sandboxes. Any other recorded
#: error stops them at once.
TRANSIENT_OBSERVATION_ERRORS = frozenset({"temporarily_unavailable", "rate_limited"})


def observation_error_blocks(error: str | None) -> bool:
    """Whether a recorded read failure stops new sandboxes before the last read ages out."""
    return error is not None and error not in TRANSIENT_OBSERVATION_ERRORS


#: What each code a node's preflight, deployment or readiness check reports
#: means, and what to change before trying again. Operations, the server check
#: and the admin view show these texts only, never output from the node.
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
    "unsafe_deployment_path": (
        "The deployment directory on the node is a link or unsafe path. Repair it before retrying."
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


def bootstrap_reasons(codes: Iterable[str]) -> list[dict[str, str]]:
    """Describe the codes of ours, in order; anything else a node said is dropped."""
    return [
        {"code": code, "message": BOOTSTRAP_REASONS[code]}
        for code in codes
        if code in BOOTSTRAP_REASONS
    ]


#: Why a server or Server setup cannot start: no SSH key is named for every
#: machine to sign in with.
SSH_KEY_REQUIRED = (
    "Choose the SSH key every server signs in with, under SSH key in Settings → Compute."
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


def discard_request_id(allocation_id: str) -> str:
    """The one release request of an abandoned replacement node."""
    return "discard:" + allocation_id


#: After its provider confirms a machine is gone, how long its Host must have
#: been silent before what it still holds is taken as gone with it: the groups
#: are marked lost, and a deletion without an archive finishes without it.
RECLAIMED_QUIET_SECONDS = 600

#: The provider state of a server an administrator forced out of the
#: inventory: their statement that its machine is gone, which no provider
#: confirmed. It ends the server as a provider's own terminal answer would.
ADMINISTRATOR_STATED_GONE = "administrator_stated_gone"

#: How long before its lease ends a Host starts moving its groups out.
DEFAULT_MOVE_OUT_BEFORE_SECONDS = 7200
#: How long before that window opens its lease is renewed. An extension the
#: provider neither applies nor refuses is awaited ten minutes, so the renewal
#: has been granted or given up by the time the window opens.
MOVE_OUT_RENEWAL_LEAD_SECONDS = 900


def refused_for_capacity(operation: dict[str, Any], candidate: dict[str, Any]) -> bool:
    """Whether a waiting acquisition's create was refused for capacity, creating nothing.

    Only a definite rejection of the submission resets the step to ``pending``
    and clears ``external_pending``; a create the provider answered with an
    identity keeps that identity. A rate limit, an unknown outcome, or a
    capacity message about a resource that has an identity does not qualify.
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

    ``policy`` is a whole renewal policy, as ``RenewalPolicy`` dumps it.

    A Host that rotates moves as a whole instead. With renewal, the window and
    the renewal lead before it are kept ten minutes shorter than the horizon an
    extension reaches, so a granted extension always ends the move rather than
    starting it again.
    """
    if policy["rotation_enabled"]:
        return 0
    window = int(policy["move_out_before_seconds"])
    if policy["enabled"]:
        horizon = int(policy["extend_to_horizon_seconds"])
        window = min(window, max(0, horizon - 600 - MOVE_OUT_RENEWAL_LEAD_SECONDS))
    return max(0, window)


class _UnsupportedHostKey(ValueError):
    """A well-formed OpenSSH key of a type or size this control plane refuses."""

    def __init__(self) -> None:
        super().__init__("unsupported")


def _openssh_public_key(algorithm: str, body: str) -> str:
    """Return ``algorithm body`` when the blob matches its label and type."""
    try:
        key = serialization.load_ssh_public_key(f"{algorithm} {body}".encode())
        embedded = base64.b64decode(body, validate=True)
    except (ValueError, UnsupportedAlgorithm, binascii.Error):
        raise ValueError("invalid") from None
    name_length = int.from_bytes(embedded[:4], "big")
    labelled = embedded[4 : 4 + name_length].decode(errors="replace") == algorithm
    supported = isinstance(key, ed25519.Ed25519PublicKey | ec.EllipticCurvePublicKey) or (
        isinstance(key, rsa.RSAPublicKey) and key.key_size >= 2048
    )
    if not labelled or not supported:
        raise _UnsupportedHostKey
    return f"{algorithm} {body}"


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

    A create that failed before CloudLab returned an experiment leaves this
    shape. So does one whose experiment was never observed: only its
    acquisition keeps the identity, and release deletes it by that. No Host
    of ours ran on either, so there is no machine to scan and no observation
    that must become fresh.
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

    Its provider call stopped without a result to trust, or failed or blocked
    after it may have reached the provider, and nothing recorded names a
    resource: no identity, node or Host. Only the provider's own portal can
    settle that, so closing it is the administrator's statement, never an
    observation of ours. A provider diagnostic that names an experiment or
    says a create was accepted is the provider's word that something was
    created, so it refuses the statement as well; one that only records an
    ambiguous failure does not. Autoscaled acquisitions keep their own
    lifecycle.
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
    """Identify an owned lifecycle whose provider-terminal result is authoritative."""
    if autoscaling_retirement_needs_settlement(operation, allocation):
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

    Accepts Ed25519, NIST ECDSA and RSA of at least 2048 bits. Anything else,
    or a line that does not parse as the key type it claims, is refused.
    """
    normalized: set[str] = set()
    for line in keys:
        parts = line.split() if isinstance(line, str) and len(line) <= 8192 else []
        if len(parts) < 2:
            raise ComputeRefusal(
                "invalid_host_keys", "Host keys must be OpenSSH public keys.", status=422
            )
        try:
            canonical = _openssh_public_key(parts[0], parts[1])
        except _UnsupportedHostKey:
            raise ComputeRefusal(
                "invalid_host_keys", "Host key type is not supported.", status=422
            ) from None
        except ValueError:
            raise ComputeRefusal(
                "invalid_host_keys", "Host keys must be OpenSSH public keys.", status=422
            ) from None
        normalized.add(canonical)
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
    if status == CONNECTION_REJECTED:
        result["blocked_reasons"] = [dict(CREDENTIAL_REJECTED_REASON)]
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

    None of it is secret: the fingerprint of the key's public half, and the
    hosts, type and fingerprint of each verified host key saved on it, as
    ``ssh-keygen -l`` prints them. A key saved before its public half was kept
    has no fingerprint until Check derives it. A line OpenSSH cannot read is
    not shown but counted: saving refuses one, but a key saved before it did
    may hold one, and OpenSSH skips it, so it covers no machine. A key Cloud
    Agent can't load is neither, as OpenSSH may read it; saving has always
    refused one.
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


# The only markers OpenSSH knows before a known_hosts line's hosts.
_KNOWN_HOSTS_MARKERS = frozenset({"@cert-authority", "@revoked"})
_SK_ECDSA = "sk-ecdsa-sha2-nistp256@openssh.com"
_RSA_CERTIFICATE = "ssh-rsa-cert-v01@openssh.com"
# The host-key types OpenSSH 10 reads, each with the type its key's blob names.
# OpenSSH 10 reads no DSA key.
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
# OpenSSH ends a line only at a newline and separates its fields only by spaces
# and tabs; its base64 decoder skips the other ASCII whitespace.
_KNOWN_HOSTS_FIELD_SEPARATOR = re.compile(r"[ \t]+")
_BASE64_SKIPPED = str.maketrans("", "", "\r\v\f")
_DAMAGED_KEY = "its key has a missing, extra or changed character"
# Why saving refuses a key OpenSSH may read: this control plane can't load it.
UNLOADABLE_HOST_KEY = "Cloud Agent can't load this kind of key, though OpenSSH may read it"
# cryptography is stricter than OpenSSH about security keys: it loads no
# security-key certificate, nor a certificate a security key signed, and it
# refuses a security key whose application is not "ssh:". OpenSSH reads all three.
_SECURITY_KEYS = (b"sk-ssh-ed25519", b"sk-ecdsa-sha2-nistp256")


def read_known_hosts(text: str) -> tuple[list[dict[str, Any]], list[tuple[int, str]]]:
    """Read known_hosts lines as OpenSSH 10 does.

    Returns each line OpenSSH reads, as its hosts, key type, fingerprint and
    marker, as ``ssh-keygen -l`` prints them, in order; and, for every other
    line that is neither blank nor a comment, its number, from 1, and why
    OpenSSH skips it, so that it covers no machine. Among those are a pasted
    key with a stray character, a separator other than a space or tab (a
    non-breaking space copied from a web page, say), an unknown marker, a DSA
    key, an RSA key under 1024 bits, a certificate whose signature does not
    verify, and a host OpenSSH can match with no machine: a hashed one not in
    the form OpenSSH writes, or one holding an invisible character, which
    OpenSSH reads into its name. A line whose key cryptography can't load is
    among them too, as ``UNLOADABLE_HOST_KEY``, though OpenSSH may read it: a
    security key, for one.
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
    """Whether two known_hosts lists hold the same lines, however their lines end.

    Blank lines, and the spaces, tabs and carriage return OpenSSH trims from a
    line, do not count, so a list sent back with its lines ending otherwise is
    the same list, and OpenSSH reads it the same.
    """
    return [fields for _, fields in _known_hosts_lines(text)] == [
        fields for _, fields in _known_hosts_lines(other)
    ]


def _known_hosts_lines(text: str) -> list[tuple[int, str]]:
    """Each line that is not blank, numbered from 1 and trimmed as OpenSSH trims it."""
    # A carriage return ends a line copied from Windows; one alone is blank.
    return [
        (number, line.rstrip("\r").strip(" \t"))
        for number, line in enumerate(text.split("\n"), start=1)
        if line.strip(" \t\r")
    ]


def _known_hosts_key(parts: list[str]) -> dict[str, Any] | str:
    """The key on one known_hosts line, split into fields, or why OpenSSH skips the line."""
    marker = parts.pop(0) if parts[0].startswith("@") else None
    fields = [*parts[:2], *(part.translate(_BASE64_SKIPPED) for part in parts[2:3])]
    # OpenSSH reads any other whitespace or invisible character into a field.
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

    Both are what ``ssh-keygen -l`` prints: a certificate, for one, by the key
    it certifies.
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
    if blob[4 : 4 + int.from_bytes(blob[:4], "big")] != blob_type.encode():
        return f"its key is not of the type {key_type}"
    try:
        loaded = serialization.load_ssh_public_identity(f"{blob_type} {key}".encode())
        if isinstance(loaded, serialization.SSHCertificate):
            # OpenSSH checks a certificate's signature as it reads the line.
            loaded.verify_cert_signature()
    except InvalidSignature:
        return "its certificate's signature does not verify"
    # What cryptography raises for a key it can't load, NotImplementedError
    # among them, for an ECDSA point that is not uncompressed, the only form
    # OpenSSH reads. Anything else would be a bug, so it is left to surface.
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
    """Whether text holds whitespace or a character that prints as nothing."""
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

    Python's strict decoding still accepts a set bit in the unused padding
    bits before the ``=``, which OpenSSH refuses.
    """
    try:
        decoded = base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        return None
    return decoded if base64.b64encode(decoded).decode() == text else None


def _public_key_fingerprint(key_type: str, key: str) -> str | None:
    """The ``SHA256:`` fingerprint of a public key whose blob names its own type.

    The blob is decoded strictly, as OpenSSH decodes it.
    """
    try:
        blob = base64.b64decode(key, validate=True)
    except (binascii.Error, ValueError):
        return None
    if blob[4 : 4 + int.from_bytes(blob[:4], "big")] != key_type.encode():
        return None
    return host_key_fingerprint(key)


def retirement_cancellable(kind: Any, state: Any, result: dict[str, Any] | None) -> bool:
    """A retirement may be cancelled while it waits, until it stops its runners.

    Cancelling reopens the Host to new work, and nothing starts a stopped
    runner again. The workflow records ``runners_stopping`` before the first
    stop, so a stop whose answer was lost still counts.
    """
    return (
        kind == "retire"
        and state in {"pending", "waiting", "blocked"}
        and not (result or {}).get("runners_stopping")
    )


#: What each node's release scan may show: counts, flags and reason codes.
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


#: Where a release's proof came from; see ``cloud_agent.application.compute_release``.
_RELEASE_EVIDENCE_SOURCES = {
    "delete_acknowledged",
    "provider_terminal",
    "expired_not_found",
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
    # bool is an int: a status must not be one.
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
            # Node moves: which replacement types failed and how, and how long
            # the copies took. Never node addresses, keys or remote output.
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
    result["allowed_actions"] = []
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
        # Once the old node stops, only the worker's rollback restores service.
        and not internal.get("source_stopping")
        and not internal.get("source_stopped")
        and not internal.get("rebound")
        and not release_committed
    ):
        result["allowed_actions"].append("cancel")
    return result


def provisioned_storage_path(provider_id: str) -> str | None:
    """The sandbox storage path a provider's new nodes prepare themselves, if any.

    A server it creates uses this path unless one is given, and Add server
    does not ask for it. A server it attaches was not booted by Cloud Agent,
    so its path is still asked.
    """
    return CHAMELEON_SANDBOX_STORAGE_PATH if provider_id == "chameleon" else None
