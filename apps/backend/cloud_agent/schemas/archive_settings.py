"""The revisioned sandbox archive policy, as host brokers receive it."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.

from pydantic import BaseModel, Field

from cloud_agent_shared.sandbox_archive_settings import (
    DEFAULT_MAX_ARCHIVE_BYTES,
    DEFAULT_MULTIPART_PART_BYTES,
    DEFAULT_MULTIPART_THRESHOLD_BYTES,
    SANDBOX_ARCHIVE_S3_URI,
)


class HostSandboxArchiveSettings(BaseModel):
    """Archive policy delivered to a sandbox manager, without an access key: the control plane signs every archive request a host makes."""

    enabled: bool = False
    s3_uri: str = Field(
        SANDBOX_ARCHIVE_S3_URI,
        description="Where archives go: s3://<bucket>/cloud-agent/sandbox. Only the bucket is a setting.",
    )
    region: str = ""
    kms_key_arn: str = ""
    expected_bucket_owner: str = ""
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES
    multipart_threshold_bytes: int = DEFAULT_MULTIPART_THRESHOLD_BYTES
    multipart_part_bytes: int = DEFAULT_MULTIPART_PART_BYTES
    revision: int = Field(0, ge=0)
    updated_at: datetime | None = None
    checkpoints_enabled: bool = Field(
        False,
        description="Whether clean stops also store a restorable checkpoint; needs archives enabled.",
    )
    # It spares a host the KMS key and bucket owner that a workload identity needs.
    access_key_auth: bool = Field(
        False,
        exclude_if=lambda value: not value,
        description="Whether the control plane signs with a saved access key. Included only when true.",
    )
