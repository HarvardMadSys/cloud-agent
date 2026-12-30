"""Revisioned sandbox archive policies for administrators and host brokers."""

from __future__ import annotations

from datetime import datetime  # noqa: TC003 — Pydantic resolves annotations at runtime.
from typing import TYPE_CHECKING, Any

from pydantic import (
    BaseModel,
    Field,
    model_serializer,
)

from cloud_agent_shared.sandbox_archive_settings import (
    DEFAULT_MAX_ARCHIVE_BYTES,
    DEFAULT_MULTIPART_PART_BYTES,
    DEFAULT_MULTIPART_THRESHOLD_BYTES,
    SANDBOX_ARCHIVE_S3_URI,
)

if TYPE_CHECKING:
    from pydantic import GetJsonSchemaHandler
    from pydantic.json_schema import JsonSchemaValue
    from pydantic_core import CoreSchema


class SandboxArchiveSettingsResponse(BaseModel):
    """The revisioned archive policy stored for every sandbox host; the secret is write-only."""

    enabled: bool = False
    s3_uri: str = Field(
        SANDBOX_ARCHIVE_S3_URI,
        description="Where archives go: s3://<bucket>/cloud-agent/sandbox. Only the bucket is a setting.",
    )
    region: str = ""
    kms_key_arn: str = ""
    expected_bucket_owner: str = ""
    aws_access_key_id: str = ""
    aws_secret_access_key_configured: bool = False
    max_archive_bytes: int = DEFAULT_MAX_ARCHIVE_BYTES
    multipart_threshold_bytes: int = DEFAULT_MULTIPART_THRESHOLD_BYTES
    multipart_part_bytes: int = DEFAULT_MULTIPART_PART_BYTES
    revision: int = Field(0, ge=0)
    updated_at: datetime | None = None
    checkpoints_enabled: bool = Field(
        False,
        description="Whether clean stops also store a restorable checkpoint; needs archives enabled.",
    )


class HostSandboxArchiveSettings(SandboxArchiveSettingsResponse):
    """Heartbeat copy: the policy without its access key, which no host holds.

    ``access_key_auth`` says that it has one, sparing it the KMS key and bucket owner
    a workload identity needs.
    """

    access_key_auth: bool = False

    @model_serializer(mode="wrap")
    def _omit_credentials(self, handler: Any) -> dict[str, Any]:
        data = handler(self)
        data.pop("aws_access_key_id", None)
        data.pop("aws_secret_access_key_configured", None)
        if not data.get("access_key_auth"):
            data.pop("access_key_auth", None)
        return data

    @classmethod
    def __get_pydantic_json_schema__(
        cls, core_schema: CoreSchema, handler: GetJsonSchemaHandler
    ) -> JsonSchemaValue:
        del core_schema, handler
        schema = SandboxArchiveSettingsResponse.model_json_schema()
        properties = dict(schema["properties"])
        properties.pop("aws_access_key_id", None)
        properties.pop("aws_secret_access_key_configured", None)
        properties["access_key_auth"] = {
            "default": False,
            "description": (
                "Whether the control plane signs with a saved access key. Included only when true."
            ),
            "title": "Access Key Auth",
            "type": "boolean",
        }
        return {
            **schema,
            "title": "HostSandboxArchiveSettings",
            "description": (
                "Archive policy delivered to a sandbox manager, without an access key: the "
                "control plane signs every archive request a host makes."
            ),
            "properties": properties,
        }
