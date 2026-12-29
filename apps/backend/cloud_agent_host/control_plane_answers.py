"""Whether a refusal is the control plane's own.

A proxy between a host and the control plane may answer a request itself, with a 401, 403 or 404
that says nothing about the host or its turn. Such an answer passes like any other outage, where
the control plane's own ends the turn, or takes the host out of the pool.
"""

from __future__ import annotations

import json

import httpx

#: The refusals that are final when they are the control plane's own.
_FINAL_STATUSES = frozenset({401, 403, 404})


def is_own_refusal(status: int, body: bytes) -> bool:
    """Whether a refusal with ``status`` has the control plane's own form.

    It names what it refuses as ``{"detail": {"error": {...}}}``. Only for a path or a record it
    does not have may the detail be words alone.
    """
    try:
        answer = json.loads(body)
    except (ValueError, RecursionError):
        return False
    if not isinstance(answer, dict) or set(answer) != {"detail"}:
        return False
    detail = answer["detail"]
    if isinstance(detail, dict):
        return isinstance(detail.get("error"), dict)
    return status == 404 and isinstance(detail, str)


class NotTheControlPlane(httpx.TransportError):
    """Something between this host and the control plane refused the request, which never arrived."""


def raise_for_another_refusal(response: httpx.Response) -> None:
    """Raise :class:`NotTheControlPlane` for a final refusal that is not the control plane's."""
    if response.status_code in _FINAL_STATUSES and not is_own_refusal(
        response.status_code, response.read()
    ):
        raise NotTheControlPlane(
            f"HTTP {response.status_code}, but not from the control plane", request=response.request
        )
