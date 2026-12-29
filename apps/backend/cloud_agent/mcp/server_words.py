"""What an error may repeat of a server's own words, which nobody has checked."""

from __future__ import annotations

import contextlib
import re
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

import httpx

from cloud_agent.mcp.jsonrpc import JsonRpcError, decode

if TYPE_CHECKING:
    from collections.abc import Collection

#: Enough for the reason of a refusal. An agent reads it, and it is stored with a failed check.
_MAX_REASON_CHARS = 300
_MAX_ADDRESS_CHARS = 200
_MAX_READ_CHARS = 4_000
#: A part of an address may be a key from this length on.
_KEY_CHARS = 20
_HOST = re.compile(r"[\w.\-\[\]:]+")


def credentials_of(request: httpx.Request, names: Collection[str], secret: str | None) -> set[str]:
    """What of ``request`` no error may repeat.

    That is ``secret``, the headers called ``names`` and what the address itself may carry.
    """
    held = {secret or ""}
    for name in names:
        value = request.headers.get(name, "")
        held |= {value, value.partition(" ")[2]}
    held |= set(request.url.params.values())
    held |= {part for part in request.url.path.split("/") if len(part) >= _KEY_CHARS}
    held |= {request.url.username, request.url.password}
    return {_bare(value) for value in held if value}


def refusal_reason(payload: bytes, credentials: set[str]) -> str:
    """The message of the JSON-RPC error in ``payload``, on one line, or nothing.

    One that repeats a credential is left out.
    """
    messages = []
    with contextlib.suppress(JsonRpcError):
        messages = [message for message in decode(payload) if message.is_error]
    for message in messages:
        error = message.payload["error"]
        text = error.get("message") if isinstance(error, dict) else None
        if isinstance(text, str):
            return _shown(text, _MAX_REASON_CHARS, credentials).replace('"', "'")
    return ""


def redirect_target(response: httpx.Response, credentials: set[str]) -> str:
    """Where ``response`` redirects to, in words that complete "the server redirects to"."""
    asked = response.request.url
    try:
        target = asked.join(response.headers.get("location", ""))
        parts = urlsplit(str(target))
    except (ValueError, httpx.InvalidURL):
        return "another address"
    if (target.scheme, target.netloc) == (asked.scheme, asked.netloc):
        if target.path == f"{asked.path}/":
            return "the same address with a slash at its end"
        if f"{target.path}/" == asked.path:
            return "the same address without the slash at its end"
    host = parts.netloc.rpartition("@")[2]
    address = f"{parts.scheme}://{host}{parts.path}"
    if parts.scheme not in ("http", "https") or not _HOST.fullmatch(host) or target == asked:
        return "another address"
    if len(address) > _MAX_ADDRESS_CHARS or any(
        len(part) >= _KEY_CHARS for part in parts.path.split("/")
    ):
        address = f"{parts.scheme}://{host}"
    return _shown(address, _MAX_ADDRESS_CHARS, credentials) or "another address"


def _shown(text: str, limit: int, credentials: set[str]) -> str:
    """``text`` on one line and cut to ``limit``, or nothing if it repeats a credential."""
    text = text[:_MAX_READ_CHARS]
    if any(value in form for form in (_bare(text), _bare(unquote(text))) for value in credentials):
        return ""
    line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
    return line if len(line) <= limit else f"{line[:limit].rstrip()}…"


def _bare(text: str) -> str:
    """``text`` without what could hide a credential in it: case, spaces and invisible characters."""
    return "".join(c for c in text if c.isprintable() and not c.isspace()).casefold()
