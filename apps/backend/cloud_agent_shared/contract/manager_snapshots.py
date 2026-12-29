"""What a host's runner asks its Sandbox Manager to do with installation snapshots."""

from __future__ import annotations

from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent_shared.contract.call import CONFLICT, NOT_FOUND, UNAVAILABLE, Call, NoFields


class EnvironmentSnapshotCaptureRequest(BaseModel):
    """Save one stopped environment run's container as an installation snapshot."""

    model_config = ConfigDict(extra="forbid")
    run_id: str = Field(..., min_length=1, max_length=128)
    lease_generation: int = Field(..., ge=1)
    container_id: str = Field(..., min_length=1, max_length=256)
    sandbox_image_digest: str | None = Field(None, max_length=512)
    owner: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    snapshot_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")


class EnvironmentSnapshotReceipt(BaseModel):
    """What was stored. The runner passes it on, and the control plane checks it."""

    snapshot_id: str
    object_key: str
    version_id: str | None = None
    sha256: str
    size_bytes: int
    new_layer_bytes: int | None = None
    base_image: str
    durations_ms: dict[str, int] = Field(default_factory=dict)


class EnvironmentSnapshotImages(BaseModel):
    """The snapshot ids of the installation snapshot images on this host."""

    snapshot_ids: list[str]


class EnvironmentSnapshotDeletion(BaseModel):
    """One snapshot the control plane retired: its object, if stored, and local image."""

    model_config = ConfigDict(extra="forbid")
    snapshot_id: str = Field(..., pattern=r"^[0-9a-f]{32}$")
    owner: str = Field(..., pattern=r"^[0-9a-f]{64}$")
    object_key: str | None = Field(None, max_length=1024)
    version_id: str | None = Field(None, max_length=1024)


class EnvironmentSnapshotDeleteRequest(BaseModel):
    """Snapshots to delete from the bucket and from this host's images."""

    model_config = ConfigDict(extra="forbid")
    snapshots: list[EnvironmentSnapshotDeletion] = Field(..., max_length=100)


class EnvironmentSnapshotsDeleted(BaseModel):
    """The ids of the snapshots whose stored object was deleted."""

    deleted: list[str]


CAPTURE_SNAPSHOT: Final = Call(
    "POST",
    "/environment-snapshots/capture",
    request=EnvironmentSnapshotCaptureRequest,
    answer=EnvironmentSnapshotReceipt,
    refusals=(NOT_FOUND, CONFLICT),
    # Commit, export and upload of a large installation take a while.
    timeout_s=1800,
    # A second one would commit and upload the container again.
    repeatable=False,
)
SNAPSHOT_IMAGES: Final = Call(
    "POST",
    "/environment-snapshots/images",
    request=NoFields,
    answer=EnvironmentSnapshotImages,
    refusals=(UNAVAILABLE,),
    timeout_s=150,
    repeatable=True,
)
DELETE_SNAPSHOTS: Final = Call(
    "POST",
    "/environment-snapshots/delete",
    request=EnvironmentSnapshotDeleteRequest,
    answer=EnvironmentSnapshotsDeleted,
    timeout_s=300,
    # The control plane names a snapshot until it hears that its object is gone.
    repeatable=True,
)
