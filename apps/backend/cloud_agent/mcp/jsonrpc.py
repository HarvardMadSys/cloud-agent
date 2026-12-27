"""JSON-RPC 2.0 framing for MCP.

A request is tracked by its id, and everything else is routed by what it is: a
server's own request arrives with an id and is not a response.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from cloud_agent_shared.json_values import count_values

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

#: MCP's own code: the per-request protocol version is not one the server implements.
UNSUPPORTED_PROTOCOL_VERSION = -32022

#: The codes reserved for MCP itself: a reply carrying one is a stateless-era server's.
MCP_RESERVED_CODES: frozenset[int] = frozenset(range(-32099, -32019))

#: Checked before a frame is parsed. That many bytes of ordinary tools hold at most 144,000 values.
MAX_MESSAGE_BYTES = 4 * 1024 * 1024
MAX_MESSAGE_VALUES = 250_000


class JsonRpcError(Exception):
    """A JSON-RPC error reply, carrying the code the peer expects."""

    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def as_dict(self, request_id: Any) -> dict[str, Any]:
        """Render the error as a JSON-RPC response body."""
        error: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            error["data"] = self.data
        return {"jsonrpc": "2.0", "id": request_id, "error": error}


class UnsupportedProtocolVersion(JsonRpcError):
    """The server named the versions it does implement, so we can retry."""

    def __init__(self, message: str, supported: list[str]) -> None:
        super().__init__(UNSUPPORTED_PROTOCOL_VERSION, message, {"supported": supported})
        self.supported = supported


class ProtocolViolation(JsonRpcError):
    """A payload that is not JSON-RPC at all, as opposed to a failed call."""

    def __init__(self, message: str) -> None:
        super().__init__(INVALID_REQUEST, message)


class MessageTooLarge(ProtocolViolation):
    """A message past a bound, refused before it is parsed."""


def id_key(value: Any) -> str:
    """Normalize a request id for correlation: a server may answer ``"1"`` to a request sent with ``1``."""
    if value is None:
        return ""
    if isinstance(value, bool):
        raise ProtocolViolation("a request id cannot be a boolean")
    if isinstance(value, (int, str)):
        return str(value)
    if isinstance(value, float):
        return json.dumps(value)
    raise ProtocolViolation("a request id must be a string or a number")


@dataclass(frozen=True)
class Incoming:
    """One decoded JSON-RPC message, classified but not yet routed."""

    payload: Mapping[str, Any]

    @property
    def raw_id(self) -> Any:
        """The id exactly as it arrived."""
        return self.payload.get("id")

    @property
    def key(self) -> str:
        """The correlation key, or ``""`` for a notification."""
        return id_key(self.payload.get("id")) if "id" in self.payload else ""

    @property
    def method(self) -> str | None:
        """The method name when this is a request or a notification."""
        value = self.payload.get("method")
        return value if isinstance(value, str) else None

    @property
    def params(self) -> Mapping[str, Any]:
        """Request parameters, always a mapping."""
        value = self.payload.get("params")
        return value if isinstance(value, Mapping) else {}

    @property
    def is_response(self) -> bool:
        """Whether this is a reply to something we sent."""
        return "id" in self.payload and ("result" in self.payload or "error" in self.payload)

    @property
    def is_request(self) -> bool:
        """Whether this is a request from the peer that expects a reply."""
        return "id" in self.payload and self.method is not None

    @property
    def is_error(self) -> bool:
        """Whether a reply carries an error."""
        return self.is_response and "error" in self.payload

    def result(self) -> Any:
        """The reply's result, raising if it carried an error instead."""
        if self.is_error:
            raise self.error()
        return self.payload.get("result")

    def error(self) -> JsonRpcError:
        """The exception this reply's error describes.

        A malformed ``error`` still says the call failed, so it reads as an internal error.
        """
        error = self.payload.get("error")
        if not isinstance(error, Mapping):
            error = {}
        code = _error_code(error.get("code", INTERNAL_ERROR))
        message = str(error.get("message", "the server reported an error"))
        data = error.get("data")
        if code == UNSUPPORTED_PROTOCOL_VERSION:
            supported = data.get("supported") if isinstance(data, Mapping) else None
            return UnsupportedProtocolVersion(
                message, [str(item) for item in supported] if isinstance(supported, list) else []
            )
        return JsonRpcError(code, message, data)


def _error_code(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return INTERNAL_ERROR


def decode(body: bytes | str, *, limit: int = MAX_MESSAGE_BYTES) -> list[Incoming]:
    """Decode one frame into messages; every refusal, whatever the bytes, is a :class:`JsonRpcError`."""
    try:
        text = body.decode() if isinstance(body, bytes) else body
    except UnicodeDecodeError as exc:
        raise JsonRpcError(PARSE_ERROR, "the payload is not UTF-8 text") from exc
    if not text.strip():
        raise ProtocolViolation("an empty payload is not a JSON-RPC message")
    if len(text.encode()) > limit:
        raise MessageTooLarge("this message is larger than the protocol allows")
    check_values(text)
    try:
        document = json.loads(text)
    except ValueError as exc:
        raise JsonRpcError(PARSE_ERROR, f"invalid JSON: {exc}") from exc
    except RecursionError as exc:
        raise JsonRpcError(
            PARSE_ERROR, "the payload nests deeper than this platform parses"
        ) from exc
    items = document if isinstance(document, list) else [document]
    if not items:
        raise ProtocolViolation("an empty batch is not a JSON-RPC message")
    return [parsed_message(item) for item in items]


def check_values(text: str) -> None:
    """Refuse a frame that holds more values than :data:`MAX_MESSAGE_VALUES`."""
    # No text holds more values than characters, so most messages need no count.
    if len(text) > MAX_MESSAGE_VALUES and count_values(text) > MAX_MESSAGE_VALUES:
        raise MessageTooLarge(f"this message holds more than {MAX_MESSAGE_VALUES:,} JSON values")


def parsed_message(item: object) -> Incoming:
    """One message whose JSON is already parsed, and whose size its reader has bounded."""
    if not isinstance(item, Mapping):
        raise ProtocolViolation("every JSON-RPC message must be an object")
    if item.get("jsonrpc") not in (None, "2.0"):
        raise ProtocolViolation("only JSON-RPC 2.0 is supported")
    return Incoming(payload=item)


def _encode(message: dict[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode()


def encode_request(request_id: Any, method: str, params: Mapping[str, Any] | None = None) -> bytes:
    """Serialize one request."""
    body = {} if params is None else {"params": dict(params)}
    return _encode({"jsonrpc": "2.0", "id": request_id, "method": method, **body})


def encode_notification(method: str, params: Mapping[str, Any] | None = None) -> bytes:
    """Serialize one notification."""
    body = {} if params is None else {"params": dict(params)}
    return _encode({"jsonrpc": "2.0", "method": method, **body})


def encode_result(request_id: Any, result: Any) -> bytes:
    """Serialize a successful reply."""
    return _encode({"jsonrpc": "2.0", "id": request_id, "result": result})


def encode_error(request_id: Any, error: JsonRpcError) -> bytes:
    """Serialize an error reply."""
    return _encode(error.as_dict(request_id))
