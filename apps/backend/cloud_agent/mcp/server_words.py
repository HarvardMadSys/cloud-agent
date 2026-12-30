"""What an error may repeat of a server's own words, which nobody has checked."""

from __future__ import annotations

import base64
import contextlib
import re
from typing import TYPE_CHECKING
from urllib.parse import unquote

import httpx

from cloud_agent.mcp.jsonrpc import JsonRpcError, decode

if TYPE_CHECKING:
    from collections.abc import Collection

#: Enough for the reason of a refusal. An agent reads it, and it is stored with a failed check.
_MAX_REASON_CHARS = 300
#: A longer message is no reason, and is not searched for credentials.
_MAX_READ_CHARS = 20_000
_MAX_ADDRESS_CHARS = 200
#: A part of an address may be a key from this length on.
_KEY_CHARS = 20
#: A value of a query, and a user name, from this one on.
_SECRET_CHARS = 8
#: So much of a credential in a row says too much of it.
_PIECE_CHARS = 12
#: The server chooses the text, so a scheme is looked for only where a word of its characters
#: begins: tried at each character of a long word, the search takes seconds.
_LINK = re.compile(r"(?<![a-z0-9+.\-])[a-z0-9+.\-]+://\S*|www\.\S+", re.IGNORECASE)
_HOST = re.compile(r"[\w.\-\[\]:]+")
_DEFAULT_PORTS = {"http": 80, "https": 443}

REDIRECTED = "the server redirects this request, and a connection does not follow a redirect"
SLASH_MISSING = (
    "the server expects a slash at the end of this address: remove this connection and add it "
    "again with the slash"
)
SLASH_EXTRA = (
    "the server expects no slash at the end of this address: remove this connection and add it "
    "again without the slash"
)


def credentials_of(request: httpx.Request, names: Collection[str], secret: str | None) -> set[str]:
    """What of ``request`` no error may repeat.

    That is ``secret``, the headers called ``names`` and what the address itself may carry. A
    short value there, such as ``format=json``, is a setting, and would hide most reasons.
    """
    held = {secret or ""}
    for name in names:
        value = request.headers.get(name, "")
        scheme, _, rest = value.partition(" ")
        held |= {value, rest}
        if scheme.lower() == "basic":
            with contextlib.suppress(ValueError):
                pair = base64.b64decode(rest).decode(errors="replace")
                held |= {pair, pair.partition(":")[2]}
    named = [value for _, value in request.url.params.multi_items()]
    held |= {value for value in (*named, request.url.username) if len(value) >= _SECRET_CHARS}
    held |= {part for part in request.url.path.split("/") if len(part) >= _KEY_CHARS}
    held.add(request.url.password)
    return {_bare(value) for value in held if value}


def refusal_reason(payload: bytes, credentials: set[str]) -> str:
    """The message of the JSON-RPC error in ``payload``, on one line, or nothing.

    One that repeats a credential, or a piece of one, is left out. A link is not passed on: it
    would read as the platform's own advice.
    """
    messages = []
    with contextlib.suppress(JsonRpcError):
        messages = [message for message in decode(payload) if message.is_error]
    for message in messages:
        error = message.payload["error"]
        text = error.get("message") if isinstance(error, dict) else None
        if isinstance(text, str):
            if len(text) > _MAX_READ_CHARS or _repeats(text, credentials):
                return ""
            line = " ".join("".join(c if c.isprintable() else " " for c in text).split())
            line = _LINK.sub("[link]", line).replace('"', "'")
            if len(line) > _MAX_REASON_CHARS:
                line = f"{line[:_MAX_REASON_CHARS].rstrip()}…"
            return line
    return ""


def redirect_refusal(response: httpx.Response, credentials: set[str]) -> str:
    """Say where ``response`` redirects to, and what its owner can do.

    The server chose the address. It is advised only on the host the owner entered, and never
    where the credential would go out unencrypted or to another port.
    """
    asked = response.request.url
    location = response.headers.get("location", "")
    try:
        target = asked.join(location)
    except (ValueError, httpx.InvalidURL):
        return REDIRECTED
    host = target.netloc.decode("ascii", "replace")
    if not location or target.scheme not in _DEFAULT_PORTS or not _HOST.fullmatch(host):
        return REDIRECTED
    if target.host != asked.host:
        shown = f"another host, {host}"
        if len(host) > _MAX_ADDRESS_CHARS or _repeats(host, credentials):
            shown = "another host"
        return (
            f"the server redirects to {shown}, and a connection does not follow a redirect; that "
            "host would receive this connection's credential, so ask the server's operator about "
            "it before you use it"
        )
    same_port = (target.scheme, _port(target)) == (asked.scheme, _port(asked))
    # A server behind a proxy that ends TLS often builds its redirects with http.
    behind_proxy = (asked.scheme, target.scheme) == ("https", "http") and (
        _port(target) in (_DEFAULT_PORTS["http"], _port(asked))
    )
    if same_port or behind_proxy:
        if target.path == f"{asked.path}/":
            return SLASH_MISSING
        if f"{target.path}/" == asked.path:
            return SLASH_EXTRA
    if same_port and target.path == asked.path:
        return REDIRECTED
    address = f"{target.scheme}://{host}"
    if not same_port and target.scheme != "https":
        return f"the server redirects to {address}, and a connection does not follow a redirect"
    path = target.path
    hidden = any(len(part) >= _KEY_CHARS for part in path.split("/")) or _repeats(path, credentials)
    if hidden or len(address + path) > _MAX_ADDRESS_CHARS or not path.isprintable():
        return f"the server redirects to another address on {address}, and a connection does not follow a redirect"
    return (
        f"the server redirects to {address}{path}, and a connection does not follow a redirect; if "
        "that is its MCP address, remove this connection and add it again with that address"
    )


def _port(url: httpx.URL) -> int | None:
    return url.port or _DEFAULT_PORTS.get(url.scheme)


def _repeats(text: str, credentials: set[str]) -> bool:
    """Whether ``text`` holds one of ``credentials``, or a piece of one that says too much."""
    pieces = {
        value[at : at + _PIECE_CHARS]
        for value in credentials
        for at in range(max(1, len(value) - _PIECE_CHARS + 1))
    }
    short = [piece for piece in pieces if len(piece) < _PIECE_CHARS]
    for form in (_bare(text), _bare(unquote(text))):
        if any(piece in form for piece in short) or any(
            form[at : at + _PIECE_CHARS] in pieces for at in range(len(form) - _PIECE_CHARS + 1)
        ):
            return True
    return False


def _bare(text: str) -> str:
    """``text`` without what could hide a credential in it: case, spaces and invisible characters."""
    return "".join(c for c in text if c.isprintable() and not c.isspace()).casefold()
