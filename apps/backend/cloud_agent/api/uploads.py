"""Owner-facing staging for files a task carries into its sandbox.

Uploads are staged before the job exists and named by id in the create request.
Sending the bytes with the job instead would make ``POST /v1/agent/jobs``
multipart and change the shape its ``Idempotency-Key`` fingerprints; staging
also means the transfer happens while the user is still typing rather than
after they press Run.

**Why JSON and base64 rather than multipart.** Every other surface in this
service speaks JSON, and there is no binary request or response anywhere in
``cloud_agent/api``. Multipart would add both a new request style and a new
runtime dependency (``python-multipart``) for one endpoint. At a 5 MB ceiling
the encoding costs a third more bytes on the wire and nothing in complexity,
which is the cheaper trade for a service that is about to be read by people who
did not write it.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from typing import TYPE_CHECKING, Any, Protocol

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field

from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api.deps import get_storage, require_store
from cloud_agent.api.errors import typed_error
from cloud_agent.attachments.models import (
    MAX_ATTACHMENT_FILE_BYTES,
    MAX_ATTACHMENT_PATH_LENGTH,
    MAX_CONTENT_TYPE_LENGTH,
    AttachmentError,
    AttachmentView,
    attachment_max_file_bytes,
    attachment_size_label,
    safe_attachment_path,
)

if TYPE_CHECKING:
    from cloud_agent.ports.attachments import AttachmentRepository


router = APIRouter(prefix="/v1/agent/uploads", tags=["agent-uploads"])

#: Base64 expands by 4/3, plus padding. Bounded in the schema so an oversized
#: upload is refused before its base64 is decoded. That does not bound what is
#: read: FastAPI reads and parses the whole JSON body before validation or the
#: owner check runs, so the request's own size is limited in front of this
#: service — the shipped nginx configs allow this route 8 MiB.
_MAX_ENCODED = (MAX_ATTACHMENT_FILE_BYTES // 3 + 1) * 4 + 16
#: Base64 characters decoded per call, a whole number of quanta. binascii holds
#: the GIL for a whole call, so one call on a 5 MiB file would stall the event
#: loop for its entire decode even from a worker thread; between slices the
#: loop can take the GIL back.
_DECODE_SLICE = 256 * 1024


class _UploadsStorage(Protocol):
    """Only the owner's staged uploads are needed here."""

    attachments: AttachmentRepository


class CreateUpload(BaseModel):
    """One file, with the path it will take under ``/uploads``."""

    model_config = ConfigDict(extra="forbid")

    path: str = Field(min_length=1, max_length=MAX_ATTACHMENT_PATH_LENGTH)
    content_base64: str = Field(min_length=1, max_length=_MAX_ENCODED)
    content_type: str = Field(
        default="application/octet-stream", min_length=1, max_length=MAX_CONTENT_TYPE_LENGTH
    )


def _decode_upload(content: str) -> bytes:
    """``base64.b64decode(content, validate=True)``, in slices where that is exact.

    Strict base64 allows padding only in its last two characters. A body of
    whole quanta with no earlier padding therefore decodes slice by slice to
    the same bytes, and a slice that is not base64 is refused as the whole
    would be. Every other body, refusals included, takes the one-call path.
    """
    size = len(content)
    if (
        size <= _DECODE_SLICE
        or size % 4
        or not content.isascii()
        or content.find("=", 0, size - 2) != -1
    ):
        return base64.b64decode(content, validate=True)
    return b"".join(
        binascii.a2b_base64(content[start : start + _DECODE_SLICE], strict_mode=True)
        for start in range(0, size, _DECODE_SLICE)
    )


def upload_http_error(exc: AttachmentError) -> HTTPException:
    """Map a domain refusal to a useful owner-facing error."""
    return typed_error(400, "invalid_upload", str(exc))


@router.post("", response_model=AttachmentView, status_code=201)
async def create_upload(
    body: CreateUpload,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _UploadsStorage | None = Depends(get_storage),
) -> AttachmentView:
    """Stage one file for a task the owner has not submitted yet."""
    try:
        path = safe_attachment_path(body.path)
        # Off the event loop: a 5 MiB file takes about 10 ms to decode.
        content = await asyncio.to_thread(_decode_upload, body.content_base64)
    except AttachmentError as exc:
        raise upload_http_error(exc) from exc
    except (binascii.Error, ValueError) as exc:
        raise upload_http_error(AttachmentError("Upload content is not valid base64.")) from exc
    try:
        max_file_bytes = attachment_max_file_bytes()
        if len(content) > max_file_bytes:
            raise AttachmentError(
                f"Each file must be {attachment_size_label(max_file_bytes)} or smaller."
            )
        row = await require_store(store).attachments.create_attachment(
            user_id=user["user_id"],
            path=path,
            content=content,
            content_type=body.content_type,
        )
    except AttachmentError as exc:
        raise upload_http_error(exc) from exc
    return AttachmentView.model_validate(row)


@router.delete("/{attachment_id}", status_code=204)
async def delete_upload(
    attachment_id: int,
    user: dict[str, Any] = Depends(require_agent_owner),
    store: _UploadsStorage | None = Depends(get_storage),
) -> Response:
    """Drop a staged upload the owner removed before running.

    Only a staged one: once a turn has accepted a file, the turn owns it, and
    deleting the conversation is what removes the bytes.
    """
    removed = await require_store(store).attachments.delete_attachment(
        user_id=user["user_id"], attachment_id=attachment_id
    )
    if not removed:
        raise typed_error(
            404, "upload_not_found", "Upload not found, or it already belongs to a task."
        )
    return Response(status_code=204)
