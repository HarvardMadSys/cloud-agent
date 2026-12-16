"""The grammar of archive object keys, shared by the hosts that build them and the control plane.

Every archive object sits under :data:`SANDBOX_ARCHIVE_PREFIX`, in one of
three key spaces, and its key names what it belongs to:

* ``v1/<namespace>/<sandbox>/g<generation>/<phase>.tar.gz``: one lifecycle
  point of a sandbox, its ``initial`` baseline or its ``final`` stop, in the
  namespace of the host that ran it;
* ``v2/<sandbox>/g<generation>/<checkpoint>.oci.tar``: a checkpoint, which any
  host may later restore;
* ``env/v1/<owner>/<snapshot>.oci.tar``: an environment snapshot.

``<namespace>``, ``<sandbox>`` and ``<owner>`` are SHA-256 digests of the
identities, never the identities themselves. A host builds these keys; the
control plane parses them back here before it signs a request for one, and
decides from the parts whether the asking host is entitled to the object.
Both sides therefore read one grammar, and an object's content type and format
tag, which the control plane signs into every write, come from here as well.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Final, Literal

from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_PREFIX

ArchiveKeyKind = Literal["lifecycle", "checkpoint", "snapshot"]
#: The phase an object's metadata names. Checkpoints and environment
#: snapshots are both written once, as ``checkpoint``.
ArchiveObjectPhase = Literal["initial", "final", "checkpoint"]

#: The format tag a checkpoint's (and an environment snapshot's) metadata carries.
CHECKPOINT_FORMAT: Final = "oci-layer-archive-v1"
#: The format tag a lifecycle archive's metadata carries.
LIFECYCLE_FORMAT: Final = "tar-gzip-v1"
#: The phases written exactly once: a retry may only find byte-identical content.
IMMUTABLE_PHASES: Final = frozenset(("initial", "checkpoint"))
#: The largest generation a key may name: the column it comes from is a BIGINT.
MAX_GENERATION: Final = 2**63 - 1
#: The most UTF-8 bytes a sandbox id may have to be named in a key.
MAX_IDENTITY_BYTES: Final = 1024

_PREFIX: Final = re.escape(SANDBOX_ARCHIVE_PREFIX)
_GENERATION: Final = r"g([1-9][0-9]{0,18})"
_LIFECYCLE_KEY_RE: Final = re.compile(
    rf"{_PREFIX}/v1/([0-9a-f]{{64}})/([0-9a-f]{{64}})/{_GENERATION}/(initial|final)\.tar\.gz"
)
_CHECKPOINT_KEY_RE: Final = re.compile(
    rf"{_PREFIX}/v2/([0-9a-f]{{64}})/{_GENERATION}/([0-9a-f]{{32}})\.oci\.tar"
)
_SNAPSHOT_KEY_RE: Final = re.compile(
    rf"{_PREFIX}/env/v1/([0-9a-f]{{64}})/([0-9a-f]{{32}})\.oci\.tar"
)
_CHECKPOINT_ID_RE: Final = re.compile(r"[0-9a-f]{32}")


@dataclass(frozen=True)
class ArchiveKey:
    """One parsed archive key: what kind of object it names, and whose.

    Only the fields of its own kind are set. ``phase`` is what the object's
    metadata must name.
    """

    key: str
    kind: ArchiveKeyKind
    phase: ArchiveObjectPhase
    namespace_sha256: str = ""
    sandbox_sha256: str = ""
    generation: int = 0
    checkpoint_id: str = ""
    owner_sha256: str = ""
    snapshot_id: str = ""

    @property
    def immutable(self) -> bool:
        """Whether the object is written exactly once."""
        return self.phase in IMMUTABLE_PHASES


def parse_archive_key(key: str) -> ArchiveKey | None:
    """The archive object ``key`` names, or ``None`` when it is not an archive key."""
    if not isinstance(key, str):
        return None
    if matched := _LIFECYCLE_KEY_RE.fullmatch(key):
        namespace, sandbox, generation, phase = matched.groups()
        if int(generation) > MAX_GENERATION:
            return None
        return ArchiveKey(
            key=key,
            kind="lifecycle",
            phase="initial" if phase == "initial" else "final",
            namespace_sha256=namespace,
            sandbox_sha256=sandbox,
            generation=int(generation),
        )
    if matched := _CHECKPOINT_KEY_RE.fullmatch(key):
        sandbox, generation, checkpoint_id = matched.groups()
        if int(generation) > MAX_GENERATION:
            return None
        return ArchiveKey(
            key=key,
            kind="checkpoint",
            phase="checkpoint",
            sandbox_sha256=sandbox,
            generation=int(generation),
            checkpoint_id=checkpoint_id,
        )
    if matched := _SNAPSHOT_KEY_RE.fullmatch(key):
        owner, snapshot_id = matched.groups()
        return ArchiveKey(
            key=key,
            kind="snapshot",
            phase="checkpoint",
            owner_sha256=owner,
            snapshot_id=snapshot_id,
        )
    return None


def checkpoint_object_key(*, sandbox_id: str, generation: int, checkpoint_id: str) -> str:
    """Return the one key a sandbox's checkpoint has; any host may later restore it.

    Unlike lifecycle archives, the key omits the host namespace: a checkpoint
    belongs to the sandbox, not to the machine that captured it. The host
    writes a checkpoint here, and the control plane records a receipt only
    for this key, so a restore of one sandbox never reads another's.

    Raises:
        ValueError: The sandbox id, generation or checkpoint id cannot be
            named in a key.
    """
    if not isinstance(sandbox_id, str):
        raise ValueError("sandbox archive sandbox id must be a string")
    encoded = sandbox_id.encode("utf-8")
    if not encoded or len(encoded) > MAX_IDENTITY_BYTES:
        raise ValueError(
            f"sandbox archive sandbox id must contain 1 to {MAX_IDENTITY_BYTES} UTF-8 bytes"
        )
    if (
        isinstance(generation, bool)
        or not isinstance(generation, int)
        or not 0 < generation <= MAX_GENERATION
    ):
        raise ValueError("sandbox archive generation must be a positive integer")
    if not isinstance(checkpoint_id, str) or _CHECKPOINT_ID_RE.fullmatch(checkpoint_id) is None:
        raise ValueError("sandbox checkpoint id must be 32 lowercase hex digits")
    sandbox_hash = hashlib.sha256(encoded).hexdigest()
    return f"{SANDBOX_ARCHIVE_PREFIX}/v2/{sandbox_hash}/g{generation}/{checkpoint_id}.oci.tar"


def recorded_version_id(value: object) -> bool:
    """Whether ``value`` names the one object version a checkpoint or snapshot is read at.

    Archives are written only to a versioned bucket, and a host reports an
    upload only with the version S3 committed. A missing version, or S3's
    ``null`` (the unversioned object, replaced in place), would let a read
    reach whatever the key holds now instead of what was recorded.
    """
    return (
        isinstance(value, str)
        and 0 < len(value) <= 1024
        and value.strip() == value
        and value.lower() != "null"
    )


def object_format(phase: ArchiveObjectPhase) -> tuple[str, str]:
    """Return the content type and format tag a phase's objects carry."""
    if phase == "checkpoint":
        return "application/x-tar", CHECKPOINT_FORMAT
    return "application/gzip", LIFECYCLE_FORMAT


__all__ = [
    "CHECKPOINT_FORMAT",
    "IMMUTABLE_PHASES",
    "LIFECYCLE_FORMAT",
    "MAX_GENERATION",
    "MAX_IDENTITY_BYTES",
    "ArchiveKey",
    "ArchiveKeyKind",
    "ArchiveObjectPhase",
    "checkpoint_object_key",
    "object_format",
    "parse_archive_key",
    "recorded_version_id",
]
