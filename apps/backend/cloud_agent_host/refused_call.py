"""The answer of a Sandbox Manager route that declines its call.

It has a module of its own because ``manager_api`` and a module that its routes call both raise it.
``session_lifecycle`` is no place for it: a turn's process imports that module and loads no FastAPI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import HTTPException

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_shared.contract.call import Refusal


class Refused(HTTPException):
    """A route's answer that declines its call, with a sentence that says why."""

    def __init__(
        self, refusal: Refusal, detail: str, headers: Mapping[str, str] | None = None
    ) -> None:
        super().__init__(refusal.status, detail, dict(headers) if headers else None)
        self.refusal = refusal
