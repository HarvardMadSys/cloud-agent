"""What the control plane and a host agree on to move a stopped group to another host."""

from __future__ import annotations

import re
from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import Annotated, Any, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent_shared.sandbox_archive_keys import checkpoint_object_key, recorded_version_id
from cloud_agent_shared.storable_fields import DbBigint

#: The start fence a workspace request took. It labels only the run that request
#: is admitted to, and a start under a fence sealed by a stop is refused.
START_FENCE_HEADER: Final = "X-Agent-Start-Seq"

CHECKPOINT_FORMAT_VERSION: Final = 1
RestoreFormatVersion = Annotated[int, Field(ge=1)]


def parse_start_fence(value: str | None) -> int | None:
    """The start fence a request header names; without one its run is covered by no checkpoint."""
    if value is None or not value.isascii() or not value.isdigit() or len(value) > 18:
        return None
    return int(value)


#: How long a cold group waits after each failed restore; the last for every later one.
RESTORE_RETRY_DELAYS_S: Final = (30.0, 300.0, 1800.0)

#: How much longer the host whose restore failed last waits, while another one is online. A host
#: that fails at once is free again before any other, and would take every try.
RESTORE_OTHER_HOSTS_FIRST_S: Final = 300.0

#: When reports that a checkpoint is invalid end its group (``checkpoint_given_up``). No other
#: failure does. How long after one host's report another host's has to come: a store that answers
#: "not found" for a short time would otherwise lose every chat messaged in that time.
SECOND_HOST_CONFIRMS_AFTER_S: Final = 1800.0
#: How long after its last report a host's reports still count. Two short faults days apart say
#: nothing together, and while a message waits a host tries again within the hour.
INVALID_REPORTS_COUNT_FOR_S: Final = 24 * 3600.0
#: How many one host has to give while no other host is online to try it.
INVALID_REPORTS_OF_ONE_HOST: Final = len(RESTORE_RETRY_DELAYS_S) + 1
#: How many one host has to give, and over what time, while others are online and take no try.
INVALID_REPORTS_WITHOUT_ANOTHER: Final = 8
INVALID_REPORTS_WITHOUT_ANOTHER_S: Final = 4 * 3600.0

#: The failed restores after which a waiting turn is reported to the operator: an outage long
#: enough for the longest wait to begin.
RESTORE_ALERT_FAILURES: Final = len(RESTORE_RETRY_DELAYS_S)

#: The release reasons that count as a failed restore. The second says that the stored checkpoint
#: is not what its record says.
RESTORE_FAILED_RELEASE_REASON: Final = "sandbox_restore_failed"
CHECKPOINT_INVALID_RELEASE_REASON: Final = "sandbox_checkpoint_invalid"

#: A base image another host can fetch: a registry host with a dot, a repository
#: and a digest. A locally built one has no such name. Also used as a PostgreSQL
#: regular expression.
PULLABLE_IMAGE_PATTERN: Final = (
    r"^[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+(:[0-9]{1,5})?"
    r"/[a-z0-9]+([._/-][a-z0-9]+)*@sha256:[0-9a-f]{64}$"
)
_PULLABLE_IMAGE_RE: Final = re.compile(PULLABLE_IMAGE_PATTERN)


def pullable_image(reference: str | None) -> bool:
    """Whether another host can pull ``reference`` without this host's daemon."""
    return bool(reference) and _PULLABLE_IMAGE_RE.fullmatch(reference or "") is not None


class SandboxCheckpointMember(BaseModel):
    """One chat's native-session position inside a checkpoint."""

    model_config = ConfigDict(frozen=True)

    thread_id: str = Field(..., min_length=1, max_length=128)
    native_session_id: str | None = Field(None, max_length=256)
    last_settled_job_id: str | None = Field(None, max_length=256)
    context_status: str | None = Field(None, max_length=32)


class SandboxCheckpointReceipt(BaseModel):
    """Durable identity of one uploaded checkpoint, reported to the control plane."""

    model_config = ConfigDict(frozen=True)

    checkpoint_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")
    sandbox_id: str = Field(..., min_length=1, max_length=128)
    generation: DbBigint = Field(..., ge=1)
    container_id: str = Field(..., min_length=12, max_length=128)
    base_image: str = Field(..., min_length=1, max_length=256)
    runtime_id: str = Field(..., min_length=1, max_length=128)
    runtime_version: str | None = Field(None, max_length=128)
    object_key: str = Field(
        ...,
        pattern=r"^cloud-agent/sandbox/v2/[0-9a-f]{64}/g[0-9]+/[0-9a-f]{32}\.oci\.tar$",
        max_length=256,
    )
    #: The version S3 committed, which a restore reads exactly.
    version_id: str = Field(..., min_length=1, max_length=1024)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    size_bytes: DbBigint = Field(..., ge=1)
    new_layer_bytes: DbBigint = Field(..., ge=0)
    layer_count: int = Field(..., ge=1, le=1024)
    created_at: datetime
    members: list[SandboxCheckpointMember] = Field(default_factory=list, max_length=128)
    durations_ms: dict[str, Annotated[DbBigint, Field(ge=0)]] = Field(
        default_factory=dict, max_length=16
    )
    format_version: Literal[1] = CHECKPOINT_FORMAT_VERSION
    #: The start fence of the run this checkpoint ends. It covers the group only
    #: while that fence is current; ``None`` never does.
    start_seq: DbBigint | None = Field(None, ge=0)

    @field_validator("version_id")
    @classmethod
    def _committed_version(cls, value: str) -> str:
        if not recorded_version_id(value):
            raise ValueError("checkpoint version must be the version S3 committed")
        return value

    @model_validator(mode="after")
    def _key_is_this_checkpoints(self) -> Self:
        """The key must be the one this sandbox's checkpoint is written to.

        A restore is signed a read of the recorded key, so any other would hand
        another sandbox's checkpoint to whichever host restores this group.
        """
        expected = checkpoint_object_key(
            sandbox_id=self.sandbox_id,
            generation=self.generation,
            checkpoint_id=self.checkpoint_id,
        )
        if self.object_key != expected:
            raise ValueError("checkpoint key does not belong to its sandbox, generation and id")
        return self

    @classmethod
    def from_dict(cls, value: Any) -> Self:
        """Rebuild and validate a stored receipt."""
        if not isinstance(value, dict) or "format_version" not in value:
            raise ValueError("stored checkpoint receipt has no format version")
        return cls.model_validate(value)

    def as_dict(self) -> dict[str, Any]:
        """Return the stable JSON form the store keeps and heartbeat carries."""
        payload = self.model_dump(mode="json")
        # Pydantic's JSON mode shortens +00:00 to Z, which would change the wire
        # bytes.
        payload["created_at"] = self.created_at.isoformat()
        return payload


class CheckpointRestore(BaseModel):
    """The control plane's record of a moved group's checkpoint."""

    model_config = ConfigDict(frozen=True)

    checkpoint_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")
    object_key: str = Field(..., min_length=1, max_length=1024)
    version_id: str | None = Field(None, max_length=1024)
    sha256: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    size_bytes: int = Field(..., gt=0)
    base_image: str = Field(..., min_length=1, max_length=512)
    # The host calls require_supported before it reads an archive.
    format_version: RestoreFormatVersion

    def require_supported(self) -> Self:
        """Return this restore after applying this host release's capabilities."""
        if self.format_version != CHECKPOINT_FORMAT_VERSION:
            raise ValueError("checkpoint format is not supported by this host")
        if not pullable_image(self.base_image):
            raise ValueError("checkpoint base image is not a pullable digest")
        return self
