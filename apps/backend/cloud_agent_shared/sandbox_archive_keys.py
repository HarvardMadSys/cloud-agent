"""The grammar of archive object keys, under :data:`SANDBOX_ARCHIVE_PREFIX`.

* ``v1/<namespace>/<sandbox>/g<generation>/<phase>.tar.gz``: a sandbox's
  ``initial`` baseline or ``final`` stop;
* ``v2/<sandbox>/g<generation>/<checkpoint>.oci.tar``: a checkpoint;
* ``env/v1/<owner>/<snapshot>.oci.tar``: an environment snapshot.

Identities appear only as SHA-256 digests. A host builds a key, and the control
plane parses it here to decide whether that host is entitled to the object
before it signs a request.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Final, Literal

from cloud_agent_shared.sandbox_archive_settings import SANDBOX_ARCHIVE_PREFIX

ArchiveKeyKind = Literal["lifecycle", "checkpoint", "snapshot"]
#: The phase an object's metadata names; environment snapshots use
#: ``checkpoint``.
ArchiveObjectPhase = Literal["initial", "final", "checkpoint"]

#: A checkpoint's and an environment snapshot's.
CHECKPOINT_FORMAT: Final = "oci-layer-archive-v1"
LIFECYCLE_FORMAT: Final = "tar-gzip-v1"
#: Written exactly once: a retry may only find byte-identical content.
IMMUTABLE_PHASES: Final = frozenset(("initial", "checkpoint"))
#: The column it comes from is a BIGINT.
MAX_GENERATION: Final = 2**63 - 1
#: The most UTF-8 bytes a sandbox id may have.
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
    """One parsed archive key; only the fields of its own kind are set."""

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

    The control plane records a receipt only for this key, so a restore of one
    sandbox never reads another's. ValueError when a part cannot be named.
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

    S3's ``null`` is the unversioned object, which can be replaced in place.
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
