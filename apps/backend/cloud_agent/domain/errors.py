"""The two ways a flow declines: a refusal its caller can act on, or an outage.

``cloud_agent.api.errors`` maps them onto status codes and the error envelope: ``type`` is its
``error.type``, ``message`` its sentence and ``details`` further fields, all safe to show the owner.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from collections.abc import Mapping

RefusalKind = Literal["invalid", "forbidden", "not_found", "conflict", "limited"]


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
        details: Mapping[str, str | list[str]] | None = None,
        retry_after_seconds: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind: RefusalKind = kind
        self.type = type
        self.message = message
        self.details: dict[str, str | list[str]] = dict(details or {})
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
