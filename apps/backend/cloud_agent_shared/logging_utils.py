"""The log formats both deployment units emit: JSON, and text with its fields.

The control plane and the host each keep their own ``logging_utils`` for what
differs between them. Their ``configure_process_logging`` functions differ:
the control plane keeps its handler so that saved admin settings can change
it later, and the host configures once, from its entrypoint. Each
``get_logger`` also defaults to its own module's name. The rest was the same
code in both places, and it lives here instead: how a record is rendered as
JSON, and how uvicorn's loggers are handed over to the handler a process
installed. A fix to either is made and tested once. Both images already ship
this package, so importing it adds no dependency between the two packages.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

#: Attributes the stdlib puts on every record — the envelope, not a caller's
#: ``extra``. Read off a real record rather than hand-listed so an interpreter
#: that adds one (3.12 added ``taskName``) does not start reporting it as
#: caller data; ``message`` and ``asctime`` are set while formatting rather
#: than in ``__init__``, so they are named here.
_RECORD_ATTRS = frozenset(logging.LogRecord("", logging.NOTSET, "", 0, "", None, None).__dict__) | {
    "message",
    "asctime",
}


class JsonLogFormatter(logging.Formatter):
    """Render a record as one JSON object, with ``extra`` fields at the top level.

    Top level rather than nested under a key, so a field can be selected
    directly — ``jq 'select(.event == "…") | .duration_ms'`` — which is the
    only query a process with no log pipeline has. The envelope wins a name
    collision: reshaping ``level`` or ``logger`` out from under whoever reads
    the stream is worse than dropping one caller field, and no field in use
    collides.
    """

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
        # `default=str` rather than letting a value raise: a formatter that
        # raises loses the record and prints a traceback from inside logging,
        # which is a worse outcome than one field rendered as its repr.
        return json.dumps(payload, default=str, ensure_ascii=False)


#: The text format's line, the same in both deployment units.
TEXT_FORMAT = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"

#: uvicorn's ANSI-coloured copy of its own message, which only restates it.
_TEXT_SKIPPED = frozenset({"color_message"})

#: A value printed as it is; any other is printed as a JSON string.
_BARE_VALUE = re.compile(r"[^\s\"'=]+")


class TextLogFormatter(logging.Formatter):
    """The text format, followed by the record's ``extra`` fields as ``key=value``.

    Call sites pass what an operator needs in ``extra`` (the host, the job, the
    reason) and keep the message a bare event name. The plain text format
    renders ``%(message)s`` alone, so in the default format every one of those
    fields was dropped: a control plane that refused every claim for days
    logged ``agent_host_sandbox_manager_unreachable`` thousands of times and
    never which host or why. The fields follow the message on the same line,
    before any traceback, in the order the call site gave them. A value with
    a space, a quote or an equals sign, and any value that is not a string,
    number, boolean or ``None``, is printed as JSON, so a line still splits
    unambiguously into its fields. ``event`` is left out when it only repeats
    the message, which is how almost every call site sets it, and so is any
    field the message already names as ``key=``: a few call sites write their
    fields into the message themselves, in a rendering of their own.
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
    # `default=str` for the reason JsonLogFormatter gives: a formatter that
    # raises loses the record.
    return json.dumps(value, default=str, ensure_ascii=False, separators=(",", ":"))


#: uvicorn's own loggers. Its default config gives ``uvicorn`` and
#: ``uvicorn.access`` their own text handlers with ``propagate: False``, and
#: declares no ``root`` entry at all — so nothing it writes reaches a handler
#: a process installs on the root logger.
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")


def adopt_uvicorn_loggers() -> None:
    """Let uvicorn's records reach the handler this process installed.

    Without this the stream is half JSON and half text, and ``jq`` fails on
    the first uvicorn line rather than on anything this service wrote — which
    makes "one JSON object per record" false exactly where an operator would
    check it. Ordering works out: uvicorn configures its logging in
    ``Config.__init__`` and imports the application afterwards, so a
    ``--factory`` target runs second and this undoes what it set up.
    """
    for name in UVICORN_LOGGERS:
        adopted = logging.getLogger(name)
        adopted.handlers.clear()
        adopted.propagate = True
