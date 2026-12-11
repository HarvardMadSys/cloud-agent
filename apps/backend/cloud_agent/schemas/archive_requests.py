"""The archive requests a host asks the control plane to sign, and the signed answers.

A host holds no S3 credential. For each archive operation it sends the exact
request it wants to make, named by the object's key, and receives a presigned
URL with the headers that must accompany it. The control plane derives the
bucket, the encryption and the expected bucket owner from its own policy, and
signs the conditional, the checksum, the length and the metadata in, so the
host cannot change any of them on the way to S3.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt

from cloud_agent_shared.sandbox_archive_settings import MAX_MULTIPART_PARTS

#: The most operations one request may carry: the parts of a multipart upload
#: are asked for together, a window at a time.
MAX_ARCHIVE_OPERATIONS = 128
#: How long a signed request stays valid, in seconds. A host asks just before it
#: sends, so a few minutes cover any transfer start; S3 checks the expiry when a
#: request begins.
ARCHIVE_REQUEST_EXPIRES_S = 300

#: The methods a signed archive request may use.
ArchiveHttpMethod = Literal["HEAD", "GET", "PUT", "POST", "DELETE"]

# Printable ASCII without spaces: S3's upload ids, version ids and entity tags.
_TOKEN = r"^[!-~]{1,1024}$"
_CHECKSUM = r"^[A-Za-z0-9+/]{43}=$"
_KEY = r"^[!-~]{1,1024}$"


class ArchiveObjectMetadata(BaseModel):
    """The metadata every archive object carries, signed into its write."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    archive_phase: Literal["initial", "final", "checkpoint"] = Field(alias="archive-phase")
    archive_format: Literal["tar-gzip-v1", "oci-layer-archive-v1"] = Field(alias="archive-format")
    archive_size_bytes: str = Field(alias="archive-size-bytes", pattern=r"^(0|[1-9][0-9]{0,18})$")
    archive_sha256: str = Field(alias="archive-sha256", pattern=r"^[0-9a-f]{64}$")


class _ArchiveOperation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(..., pattern=_KEY, description="The object's key, under the archive prefix.")


class HeadArchiveObject(_ArchiveOperation):
    """Read one object's metadata."""

    action: Literal["head_object"]


class GetArchiveObject(_ArchiveOperation):
    """Read one object, or one range of it."""

    action: Literal["get_object"]
    version_id: str | None = Field(None, pattern=_TOKEN)
    range: str | None = Field(None, pattern=r"^bytes=[0-9]{1,19}-[0-9]{1,19}$")
    if_match: str | None = Field(None, pattern=_TOKEN)


class PutArchiveObject(_ArchiveOperation):
    """Write one whole object in a single request."""

    action: Literal["put_object"]
    content_length: StrictInt = Field(..., ge=0)
    content_type: str = Field(..., max_length=64)
    metadata: ArchiveObjectMetadata
    checksum_sha256: str = Field(..., pattern=_CHECKSUM)
    if_none_match: StrictBool = False


class CreateArchiveMultipartUpload(_ArchiveOperation):
    """Begin a multipart upload of one object."""

    action: Literal["create_multipart_upload"]
    content_type: str = Field(..., max_length=64)
    metadata: ArchiveObjectMetadata


class UploadArchivePart(_ArchiveOperation):
    """Send one part of a multipart upload."""

    action: Literal["upload_part"]
    upload_id: str = Field(..., pattern=_TOKEN)
    part_number: StrictInt = Field(..., ge=1, le=MAX_MULTIPART_PARTS)
    content_length: StrictInt = Field(..., ge=1)
    checksum_sha256: str = Field(..., pattern=_CHECKSUM)


class CompleteArchiveMultipartUpload(_ArchiveOperation):
    """Finish a multipart upload. The part list is the request body, which S3 checks itself."""

    action: Literal["complete_multipart_upload"]
    upload_id: str = Field(..., pattern=_TOKEN)
    if_none_match: StrictBool = False


class AbortArchiveMultipartUpload(_ArchiveOperation):
    """Abandon a multipart upload."""

    action: Literal["abort_multipart_upload"]
    upload_id: str = Field(..., pattern=_TOKEN)


class DeleteArchiveObject(_ArchiveOperation):
    """Delete one object version."""

    action: Literal["delete_object"]
    version_id: str | None = Field(None, pattern=_TOKEN)


ArchiveOperation = Annotated[
    HeadArchiveObject
    | GetArchiveObject
    | PutArchiveObject
    | CreateArchiveMultipartUpload
    | UploadArchivePart
    | CompleteArchiveMultipartUpload
    | AbortArchiveMultipartUpload
    | DeleteArchiveObject,
    Field(discriminator="action"),
]


class ArchiveRequestsRequest(BaseModel):
    """The operations one host wants signed, in the bucket its receipts will name."""

    model_config = ConfigDict(extra="forbid")

    bucket: str = Field(
        ...,
        pattern=r"^[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]$",
        description=(
            "The bucket the host's receipts for these objects name. A request for any "
            "other bucket than the policy's is refused, so no object is stored anywhere "
            "its receipt does not say; the bucket itself is the policy's, never the host's."
        ),
    )
    operations: list[ArchiveOperation] = Field(..., min_length=1, max_length=MAX_ARCHIVE_OPERATIONS)


class PresignedArchiveRequest(BaseModel):
    """One signed request: send it as is, with exactly these headers."""

    method: ArchiveHttpMethod
    url: str
    headers: dict[str, str] = Field(
        default_factory=dict, description="Signed headers; each must be sent unchanged."
    )
    expires_in: int = Field(..., description="Seconds the URL stays valid from when it was signed.")


class ArchiveRequestsResponse(BaseModel):
    """One signed request per operation asked for, in the same order."""

    requests: list[PresignedArchiveRequest]


__all__ = [
    "ARCHIVE_REQUEST_EXPIRES_S",
    "MAX_ARCHIVE_OPERATIONS",
    "AbortArchiveMultipartUpload",
    "ArchiveHttpMethod",
    "ArchiveObjectMetadata",
    "ArchiveOperation",
    "ArchiveRequestsRequest",
    "ArchiveRequestsResponse",
    "CompleteArchiveMultipartUpload",
    "CreateArchiveMultipartUpload",
    "DeleteArchiveObject",
    "GetArchiveObject",
    "HeadArchiveObject",
    "PresignedArchiveRequest",
    "PutArchiveObject",
    "UploadArchivePart",
]
