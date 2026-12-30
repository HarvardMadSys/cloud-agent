"""The files a user attaches to one task, as the API and the workers read them."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.domain.attachments import MAX_ATTACHMENT_PATH_LENGTH
from cloud_agent.settings import (
    attachment_max_file_bytes,
    attachment_max_files,
    attachment_max_total_bytes,
)


class AttachmentLimits(BaseModel):
    """The server's upload bounds."""

    max_files: int = Field(default_factory=lambda: attachment_max_files())
    max_file_bytes: int = Field(default_factory=lambda: attachment_max_file_bytes())
    max_total_bytes: int = Field(default_factory=lambda: attachment_max_total_bytes())
    max_path_length: int = MAX_ATTACHMENT_PATH_LENGTH


class AttachmentView(BaseModel):
    """One stored upload, without its bytes."""

    model_config = ConfigDict(extra="ignore")

    id: int
    path: str
    size_bytes: int
    content_type: str


class AttachmentRef(BaseModel):
    """What a turn retains about an upload it attached."""

    id: int
    path: str
    size_bytes: int = Field(ge=0)
    content_type: str = ""
