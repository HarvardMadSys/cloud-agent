"""The two ways a flow declines: a refusal its caller can act on, or an outage.

``cloud_agent.api.errors`` maps them onto status codes and the error envelope: ``type`` is its
``error.type``, ``message`` its sentence and ``details`` further fields, values that JSON has or
times. All of it is safe to show whoever asked.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

#: ``unprocessable`` is for a request of the right form that says what cannot be used.
RefusalKind = Literal[
    "invalid",
    "forbidden",
    "not_found",
    "timed_out",
    "conflict",
    "too_large",
    "limited",
    "unprocessable",
]


class Refused(Exception):
    """A verdict the caller can understand: a bad argument, no permission, a conflict.

    Retrying unchanged helps only a ``conflict`` that names ``retry_after_seconds`` or a ``limited``
    one once the caller has less of what is counted.
    """

    def __init__(
        self,
        kind: RefusalKind,
        type: str,
        message: str,
        *,
        details: Mapping[str, Any] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind: RefusalKind = kind
        self.type = type
        self.message = message
        self.details: dict[str, Any] = dict(details or {})
        self.retry_after_seconds = retry_after_seconds


class Unavailable(Exception):
    """The flow cannot be done right now; the same request may succeed later.

    A ``type`` of ``None`` has no stable error type: the message is the whole answer.
    """

    def __init__(
        self,
        type: str | None,
        message: str,
        *,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.type = type
        self.message = message
        self.retry_after_seconds = retry_after_seconds
