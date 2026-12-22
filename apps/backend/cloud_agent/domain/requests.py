"""Idempotency for a submitted request."""

from __future__ import annotations

import hashlib
import json
from typing import Any

#: Fields whose omitted value is ``False`` rather than null.
_FALSE_WHEN_OMITTED = frozenset({"require_idle"})


def _omitted(key: str, value: Any) -> bool:
    """Whether a top-level field carries the value it has when the request leaves it out."""
    return value is None or (key in _FALSE_WHEN_OMITTED and value is False)


def request_fingerprint(kind: str, payload: dict[str, Any]) -> str:
    """Hash what a submission asked for, so a replayed ``Idempotency-Key`` must ask the same thing.

    ``kind`` keeps a create and a follow-up apart. Fields the request leaves out are not hashed.
    """
    payload = {key: value for key, value in payload.items() if not _omitted(key, value)}
    canonical = json.dumps(
        {"kind": kind, **payload}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def check_client_request(client_request_id: str | None, fingerprint: str | None) -> None:
    """A submission key travels with its fingerprint, or not at all."""
    if (client_request_id is None) != (fingerprint is None):
        raise ValueError("client_request_id and client_request_fingerprint come together")
    if client_request_id is not None and not 1 <= len(client_request_id) <= 256:
        raise ValueError("client_request_id must be 1-256 characters")
