"""Shared bounds and constrained types for untrusted host reports."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated

from pydantic import AfterValidator, AwareDatetime, BeforeValidator, Field

from cloud_agent_shared.shared_protocol import HOST_VERSION_MENU_MAX_ITEMS
from cloud_agent_shared.storable_text import storable_text

# A host is trusted to run turns, not to size rows. Each cap sits far above what a real
# runner sends, except the version menu, which the host itself keeps under the shared cap.
HOST_REPORT_KEY_MAX_CHARS = 64
HOST_REPORT_VERSION_MAX_CHARS = 128
HOST_CAPABILITY_MAX_CHARS = 256
HOST_LABELS_MAX_ITEMS = 32
HOST_LABEL_VALUE_MAX_CHARS = 255
WORKER_ID_MAX_CHARS = 512


def _storable(value: object) -> object:
    return storable_text(value) if isinstance(value, str) else value


#: Text Postgres cannot store is replaced, not refused, or the whole report would be
#: lost. Before the field's own checks, which cannot measure a surrogate.
ReportedText = Annotated[str, BeforeValidator(_storable)]


def _utc(value: datetime) -> datetime:
    try:
        return value.astimezone(UTC)
    except OverflowError as exc:
        raise ValueError("a time must be one that UTC can state") from exc


#: When something happened, by the host's clock.
ReportedTime = Annotated[AwareDatetime, AfterValidator(_utc)]

#: The pattern is on the text itself, or the OpenAPI document would leave it out.
_PhysicalHost = Annotated[
    str,
    Field(min_length=1, max_length=255, pattern=r"^\S(?:[^\r\n]*\S)?$"),
    BeforeValidator(_storable),
]
_HostReportKey = Annotated[ReportedText, Field(max_length=HOST_REPORT_KEY_MAX_CHARS)]
_HostReportVersion = Annotated[ReportedText, Field(max_length=HOST_REPORT_VERSION_MAX_CHARS)]
_HostVersionMenu = Annotated[
    list[_HostReportVersion], Field(max_length=HOST_VERSION_MENU_MAX_ITEMS)
]
_HostCapability = Annotated[ReportedText, Field(max_length=HOST_CAPABILITY_MAX_CHARS)]
_HostLabelValue = Annotated[ReportedText, Field(max_length=HOST_LABEL_VALUE_MAX_CHARS)]
