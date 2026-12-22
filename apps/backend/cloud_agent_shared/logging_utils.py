"""The log formats both deployment units emit: JSON, and text with its fields."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

#: Attributes the stdlib puts on every record, read off a real one so that a
#: newer interpreter's additions count too.
_RECORD_ATTRS = frozenset(logging.LogRecord("", logging.NOTSET, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
}


class JsonLogFormatter(logging.Formatter):
    """Render a record as one JSON object, with ``extra`` fields at the top level under it."""

    def format(self, record: logging.LogRecord) -> str:
        """Return the record and its ``extra`` fields as a single-line object."""
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, tz=UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _RECORD_ATTRS and key not in payload:
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        if record.stack_info:
            payload["stack"] = self.formatStack(record.stack_info)
        # A formatter that raises loses the record.
        return json.dumps(payload, default=str, ensure_ascii=False)


TEXT_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

#: uvicorn's ANSI-coloured copy of its own message.
_TEXT_SKIPPED = frozenset({"color_message"})

#: A value printed as it is; any other is printed as a JSON string.
_BARE_VALUE = re.compile(r"[^\s\"'=]+")


class TextLogFormatter(logging.Formatter):
    """The text format, followed by the record's ``extra`` fields as ``key=value``.

    A value that would not split unambiguously is printed as JSON. ``event`` is
    left out when it repeats the message, and so is a field the message names.
    """

    def __init__(self) -> None:
        super().__init__(TEXT_FORMAT)

    def formatMessage(self, record: logging.LogRecord) -> str:
        """Return the text line with the record's ``extra`` fields appended."""
        line = super().formatMessage(record)
        fields = [
            f"{key}={_text_value(value)}"
            for key, value in record.__dict__.items()
            if key not in _RECORD_ATTRS
            and key not in _TEXT_SKIPPED
            and not (key == "event" and value == record.message)
            and f"{key}=" not in record.message
        ]
        return f"{line} {' '.join(fields)}" if fields else line


def _text_value(value: Any) -> str:
    """One field's value for the text format: bare when that is unambiguous."""
    if isinstance(value, str):
        return value if _BARE_VALUE.fullmatch(value) else json.dumps(value, ensure_ascii=False)
    if value is None or isinstance(value, bool | int | float):
        return json.dumps(value)
    return json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))


#: uvicorn gives these their own handlers with ``propagate: False``.
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def adopt_uvicorn_loggers() -> None:
    """Let uvicorn's records reach the handler this process installed.

    Works after uvicorn has configured logging, as it does before a
    ``--factory`` application runs.
    """
    for name in UVICORN_LOGGERS:
        adopted = logging.getLogger(name)
        adopted.handlers.clear()
        adopted.propagate = True
