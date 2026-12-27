"""Why a turn of an agent over ACP failed, from where the agent says it.

Each function returns a JSON-RPC error the session shows by its message, with ACP's code when the
vendor no longer takes the owner's login. None carries on the rest of the agent's data, which may
hold anything.
"""

from __future__ import annotations

import re
from typing import Any

#: The JSON-RPC error ACP answers a session request with when nobody is signed in.
AUTH_REQUIRED_CODE = -32000

#: How the one piece of text begins that ends a turn of Antigravity's which failed (1.5.25).
_ANTIGRAVITY_FAILED = "\n\N{WARNING SIGN} agent executor error: "
_ANTIGRAVITY_STAGE = "generating and executing: "
#: What follows when the vendor answered the model request with an error.
_ANTIGRAVITY_REFUSED = re.compile(r"Error (\d+), Message: (.*), Status: (\w+), Details:", re.DOTALL)


def grok_error(error: Any) -> Any:
    """Grok's error with the reason from ``data``: its message is "Internal error" (1.0.92).

    ``data`` is the reason, or holds it as ``message`` beside the vendor's ``http_status``.
    """
    if not isinstance(error, dict):
        return error
    data = error.get("data")
    reason, status = data, None
    if isinstance(data, dict):
        reason, status = data.get("message"), data.get("http_status")
    if status == 401:
        return {**error, "code": AUTH_REQUIRED_CODE}
    # Later lines name the request's model and address.
    lines = reason.strip().splitlines() if isinstance(reason, str) else []
    return {**error, "message": lines[0]} if lines else error


def antigravity_failure(text: str) -> dict[str, Any] | None:
    """The failure ``text`` reports, or ``None`` for text of an answer.

    Antigravity answers a failed prompt with ``end_turn`` like any other: only the last text of
    the turn says that it failed.
    """
    if not text.startswith(_ANTIGRAVITY_FAILED):
        return None
    reason = text.removeprefix(_ANTIGRAVITY_FAILED).removeprefix(_ANTIGRAVITY_STAGE).strip()
    refused = _ANTIGRAVITY_REFUSED.match(reason)
    if refused is None:
        return {"message": reason}
    status, message, name = refused.groups()
    if status == "401":
        return {"code": AUTH_REQUIRED_CODE}
    return {"message": f"{message} ({status} {name})"}
