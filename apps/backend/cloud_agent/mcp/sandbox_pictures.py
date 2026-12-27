"""Pictures that a sandbox MCP server's tool returned, made smaller for the sandbox's gateway.

The gateway has no program for pictures, so it sends a large one here as a JSON-RPC method on the
relay's own endpoint, with the member's MCP credential, before it passes the result to the CLI.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from cloud_agent.mcp.jsonrpc import INVALID_PARAMS
from cloud_agent.mcp.relay_surface import error_reply, result_reply

if TYPE_CHECKING:
    from cloud_agent.mcp.host import McpHost

#: Namespaced, so no MCP method can ever mean it.
METHOD = "cloud_agent/smaller_picture"


async def reply(payload: dict[str, Any], identity: dict[str, Any], host: McpHost) -> dict[str, Any]:
    """The picture in ``payload`` within the limits, or none where it cannot be made smaller."""
    params = payload.get("params")
    data = params.get("data") if isinstance(params, dict) else None
    if not isinstance(data, str):
        return error_reply(payload["id"], "a picture in base64 is needed", INVALID_PARAMS)
    picture = await host.smaller_picture(data, chat=str(identity["thread_id"]))
    made = picture and {
        "data": picture.data,
        "mimeType": picture.mime_type,
        "note": picture.reduced,
    }
    return result_reply(payload["id"], {"picture": made}, stateless=False)
