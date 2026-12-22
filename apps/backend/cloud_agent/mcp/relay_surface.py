"""How the relay's merged MCP surface answers: reply envelopes, the handshake, catalogue entries."""

from __future__ import annotations

from typing import Any

from cloud_agent.mcp import protocol
from cloud_agent.mcp.jsonrpc import METHOD_NOT_FOUND
from cloud_agent.mcp.models import (
    PREFERRED_PROTOCOL_VERSION,
    SUPPORTED_PROTOCOL_VERSIONS,
    CapabilityKind,
)


def error_reply(request_id: Any, message: str, code: int = METHOD_NOT_FOUND) -> dict[str, Any]:
    """Build a JSON-RPC error reply.

    Not an HTTP failure: a 403 would look to the CLI like a broken connection and
    take the whole server down for the rest of the job.
    """
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def result_reply(request_id: Any, result: Any, *, stateless: bool) -> dict[str, Any]:
    """Build a JSON-RPC result reply, with the ``resultType`` the stateless revision requires."""
    if stateless and isinstance(result, dict):
        result = {**result, "resultType": protocol.RESULT_TYPE_COMPLETE}
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def resource_entry(capability: Any, uri: str) -> dict[str, Any]:
    """Render one resource the way a client reads it."""
    schema = capability.input_schema if isinstance(capability.input_schema, dict) else {}
    uri_field = "uriTemplate" if capability.kind is CapabilityKind.RESOURCE_TEMPLATE else "uri"
    entry: dict[str, Any] = {uri_field: uri, "name": capability.name}
    if capability.description:
        entry["description"] = capability.description
    if schema.get("mimeType"):
        entry["mimeType"] = schema["mimeType"]
    return entry


def prompt_entry(presented: str, capability: Any) -> dict[str, Any]:
    """Render one prompt, under the name this session will call it by."""
    schema = capability.input_schema if isinstance(capability.input_schema, dict) else {}
    entry: dict[str, Any] = {"name": presented}
    if capability.description:
        entry["description"] = capability.description
    if isinstance(schema.get("arguments"), list):
        entry["arguments"] = schema["arguments"]
    return entry


def tool_entry(presented: str, alias: str, capability: Any) -> dict[str, Any]:
    """Render one merged catalogue entry the way a client reads it."""
    return {
        "name": presented,
        "description": capability.description or f"{capability.name} on the {alias} MCP server",
        "inputSchema": capability.input_schema
        if isinstance(capability.input_schema, dict)
        else {"type": "object", "properties": {}},
    }


async def initialize_result(payload: dict[str, Any], identity: dict[str, Any]) -> dict[str, Any]:
    """Answer the handshake for the merged surface, advertising every surface it answers."""
    params = payload.get("params")
    requested = str(params.get("protocolVersion") or "") if isinstance(params, dict) else ""
    agreed = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else PREFERRED_PROTOCOL_VERSION
    aliases = sorted(str(row.get("alias") or "") for row in identity.get("mcp_bindings") or [])
    return {
        "protocolVersion": agreed,
        "capabilities": {
            "tools": {"listChanged": False},
            "resources": {"subscribe": False, "listChanged": False},
            "prompts": {"listChanged": False},
        },
        "serverInfo": {"name": "hybridinference-cloud-agent", "version": "1"},
        "instructions": (
            "Use the exact tool names returned by tools/list. This session's connections: "
            + (", ".join(alias for alias in aliases if alias) or "none")
            + ". Calls run without asking the owner; a tool the owner turned off is refused."
        ),
    }
