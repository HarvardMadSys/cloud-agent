"""Generic MCP access: user connections, protocol hosting and tool authorization.

This package supersedes the provider-whitelisted shape that
``cloud_agent/mcp_catalogue.py`` and ``cloud_agent/mcp_registry.py`` started
with. The design it implements (for operators, "MCP servers" in
``docs/developer/operations.md``): a person adds a
standard MCP server -- remote URL, imported configuration or a stdio launch
spec -- the platform discovers what it offers, and any coding agent on the
platform can use the parts that person authorized for that session.

Modules are layered so that each one can be tested by calling it:

``models``
    The domain records: connections, capability snapshots, thread bindings and
    invocations.
``errors``
    A credential write that matched no row, so the connection insert rolls back.
``net_policy``
    What a connection is allowed to dial, and where a credential may travel.
``config_import``
    Parsing the several ``mcpServers`` dialects into one connection draft.
``launch``
    Checking a stdio draft against the sandbox's pinned, shell-free launch rules.
``oauth``
    Discovery, registration, PKCE authorization and token-response contracts.
``refresh``
    Renewing a stored credential exactly once, under the issuer's rotation
    rules and fenced against a disconnect.
``jsonrpc``
    JSON-RPC framing, id normalization and the errors a peer can act on.
``sse``
    Server-sent event framing, including the CRLF and fragmentation cases a
    naive split gets wrong.
``protocol``
    Version profiles, negotiation, discovery and the tools / resources /
    prompts surface.
``authorization``
    Whether one call is permitted, refused, or held for the owner.
``invocations``
    A held call's timeout contract, and what its owner is told once it ends.
``registry``
    Resolving a thread's bindings into the servers a job may reach.
``transports``
    Streamable HTTP, and the era detection between its handshake and stateless revisions.
``host``
    The protocol host the relay drives: connect, discover, call, bound.

Nothing here talks to the network or the database at import time.
"""

from __future__ import annotations

__all__: list[str] = []
