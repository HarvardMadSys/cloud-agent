"""One request to a model provider, as the member's loopback service saw it.

The service that measures a request's prefix (:mod:`cloud_agent_shared.request_prefix`) also
follows the request to its end (``cloud_agent_host.loopback.model_request_log``) and then writes a
record on the CLI's stderr, where the host reads it. A record holds times, sizes, a status and the
provider's own ids, never text.

Every request the service sends is one record: a refused one, one the CLI gave up, and each try of
one it sent again. Records are numbered from 1 in the order they end, per service process, so a gap
in the numbers is a record that was lost on the way.

Standard library only (Python 3.11): the loopback service imports it from the helper zipapp the
host installs.
"""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_shared.request_prefix import MODEL_CHARS, MODES, PROTOCOLS

if TYPE_CHECKING:
    from collections.abc import Callable

#: The event a record becomes, one kind of ``agent_job_events.event_type``.
MODEL_REQUEST = "model_request"

REQUEST_VERSION = 1
#: Starts every record line, as ``request_prefix.RECORD_MARKER`` starts its own.
REQUEST_MARKER = "\x1emodel-request-end "
#: Marker and newline included.
MAX_REQUEST_LINE_BYTES = 4096

#: ``completed``: the provider's whole answer arrived; a stream says so with its last event, however
#: its body ends after that. ``failed``: it gave none, an error (in a stream, an error event too), or
#: one that broke off before it was whole. ``cancelled``: the CLI closed the request before any of
#: that.
#:
#: A stream is recorded at its last event or its error event. ``duration_ms`` and ``response_bytes``
#: stop there: a ``[DONE]`` that follows, and the end of the body, are in neither.
Outcome = Literal["completed", "failed", "cancelled"]
OUTCOMES = ("completed", "failed", "cancelled")

#: A provider's id of a request or of its answer.
PROVIDER_ID = re.compile(r"[A-Za-z0-9._:-]{1,200}")
#: More than any true count or time, and small enough for every reader of JSON.
_MAX_NUMBER = 2**53 - 1


def request_line(record: dict[str, Any]) -> bytes:
    """One request's ``record`` as its stderr line."""
    value = {"v": REQUEST_VERSION, **record}
    return (REQUEST_MARKER + json.dumps(value, separators=(",", ":")) + "\n").encode()


def _number(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= _MAX_NUMBER


def _optional(check: Callable[[Any], bool]) -> Callable[[Any], bool]:
    return lambda value: value is None or check(value)


def _identifier(value: Any) -> bool:
    return isinstance(value, str) and PROVIDER_ID.fullmatch(value) is not None


#: Each field of a record, and what a reader takes for it. A record is the sandbox's word.
_FIELDS: dict[str, Callable[[Any], bool]] = {
    "seq": lambda value: _number(value) and value > 0,
    "mode": lambda value: value in MODES,
    "protocol": lambda value: value in PROTOCOLS,
    "model": _optional(lambda value: isinstance(value, str) and 0 < len(value) <= MODEL_CHARS),
    "outcome": lambda value: value in OUTCOMES,
    "status_code": _optional(lambda value: _number(value) and 100 <= value <= 999),
    "duration_ms": _number,
    "first_byte_ms": _optional(_number),
    "request_bytes": _number,
    "response_bytes": _number,
    "response_id": _optional(_identifier),
    "provider_request_id": _optional(_identifier),
}


def read_model_request(line: str) -> dict[str, Any] | None:
    """A record from one stderr line, checked; None for anything else."""
    if not line.startswith(REQUEST_MARKER) or len(line) > MAX_REQUEST_LINE_BYTES:
        return None
    try:
        value = json.loads(line[len(REQUEST_MARKER) :])
        if value["v"] != REQUEST_VERSION:
            return None
        record = {name: value[name] for name in _FIELDS}
        return record if all(_FIELDS[name](record[name]) for name in _FIELDS) else None
    except (ValueError, RecursionError, LookupError, TypeError):
        return None
