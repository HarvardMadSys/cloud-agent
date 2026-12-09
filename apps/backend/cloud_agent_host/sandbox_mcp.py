"""Admit a member's sandbox MCP servers to the sandbox's MCP gateway.

The gateway (``deploy/sandbox/cloud-agent-mcp``) runs the servers a user chose
to run inside the sandbox. Three identities keep an unreviewed server inside
its own member's slot:

- the admission, which the host writes as root, so no server can change it;
- the gateway, ``agent-mcp``, which serves the fixed address and runs nothing;
- the slot's runner, ``agent-mcp-<slot>``, which runs that slot's servers and
  answers only the gateway.

None is a member's UID, so a member's turn-end reap stops none of them, and a
member cannot switch to them: the host does all three, before each member
launch that names sandbox servers.

The gateway's address is a loopback port in the group's one network
namespace, so a member could listen there before the gateway does. What a
member's CLI sends to that address is therefore a token for the gateway alone
(:func:`gateway_token`), never its relay credential, and the admission
carries that token's digest. The gateway reports a server's tools to the
relay with the relay credential, which the host hands it on stdin and which
only its user can read. And the CLI is told of the gateway only when every
step succeeded for this launch, the gateway's start included, which fails
unless the kernel shows the gateway alone listening on its port.

An admission that fails leaves the member without its sandbox servers, not
without its chat: its CLI starts without the ``sandbox`` server, and the host
logs why.

A launch that names no sandbox servers removes the slot's admission, so a
server the user turned off is not reachable by any CLI in the slot, even with
the credential an earlier launch was admitted with. The host skips that exec
only for a slot it has itself seen without an admission since it started; a
restarted host knows no slot, and revokes once per slot before it trusts that.
The gateway and the runner also ignore an admission written before the
container last started.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.sandbox_incidents import MEMBER_CREDENTIALS
from cloud_agent_shared.sandbox_mcp import SANDBOX_MCP_TOKEN_PREFIX

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer

logger = logging.getLogger(__name__)

GATEWAY = "/usr/local/bin/cloud-agent-mcp"
#: Each step writes a file or, at most, starts a listener.
STEP_TIMEOUT_S = 30
ROOT_UID = 0

#: (container, slot) pairs this host saw left with no admission by its own
#: revoke. Anything else is revoked before trusted.
_known_clean: set[tuple[str, int]] = set()
_known_clean_lock = threading.Lock()

#: What a gateway token is derived for (:func:`gateway_token`).
_GATEWAY_TOKEN_CONTEXT = b"cloud-agent sandbox MCP gateway token v1"


def gateway_token(credential: str) -> str:
    """The token a member's CLI opens the sandbox's MCP gateway with; empty without one.

    An HMAC-SHA256 of the member's relay credential: whoever holds the token
    learns nothing of the credential. Derived, not drawn, so that the turn
    masks it in output as it masks the credential (``SandboxMcpFacet``
    names it among the launch's secrets) without the host handing it back: a
    residency's credential is its own, so its token is too. The relay knows no
    credential with this prefix, and the gateway refuses a token without it.
    """
    if not credential:
        return ""
    digest = hmac.new(credential.encode(), _GATEWAY_TOKEN_CONTEXT, hashlib.sha256).hexdigest()
    return SANDBOX_MCP_TOKEN_PREFIX + digest


def token_digest(token: str) -> str:
    """How an admission names a gateway token: the SHA-256 the gateway compares."""
    return hashlib.sha256(token.encode()).hexdigest()


def admission(token: str, servers: tuple[SandboxMcpServer, ...], report_url: str = "") -> bytes:
    """The gateway's admission document for one member: names, never secret values.

    ``token`` is the member's gateway token (:func:`gateway_token`), of which
    the document holds the digest. ``report_url`` is the relay, where the
    gateway reports the tools a server lists, so settings can show them.
    """
    if servers and not token.startswith(SANDBOX_MCP_TOKEN_PREFIX):
        raise ValueError("an admission names a gateway token, never a relay credential")
    document: dict[str, object] = {
        "token_sha256": token_digest(token),
        "servers": [server.admission() for server in servers],
    }
    if servers and report_url:
        document["report_url"] = report_url
    return json.dumps(document, separators=(",", ":")).encode()


def report_credential(token: str, credential: str) -> bytes:
    """What the gateway reads on ``service start``'s stdin: the relay credential, bound.

    The gateway reports a slot's tools with the member's relay credential,
    and only while the slot's admission names this token's digest. It keeps
    the credential in its own directory, which no other user can read.
    """
    document = {"token_sha256": token_digest(token), "credential": credential}
    return json.dumps(document, separators=(",", ":")).encode()


def runner_secrets(servers: tuple[SandboxMcpServer, ...], environment: Mapping[str, str]) -> bytes:
    """What only the slot's runner gets, by server: its keys and referenced environment."""
    return json.dumps(
        {"secrets": {server.alias: server.runner_secrets(environment) for server in servers}},
        separators=(",", ":"),
    ).encode()


def report_url(mcp_base_url: str) -> str:
    """Where the gateway reports the tools a server lists: the relay's own endpoint.

    The report is a JSON-RPC method there (``cloud_agent.mcp.sandbox_tools``),
    since the relay listener serves the relay and nothing beneath it.
    """
    if not mcp_base_url:
        return ""
    return mcp_base_url.rstrip("/").removesuffix("/v1") + "/v1/agent/mcp"


class _StepFailed(Exception):
    def __init__(self, step: str, status: int | None, detail: str) -> None:
        super().__init__(
            f"{step} failed" + (f" (status {status})" if status else "") + f": {detail}"
        )


def _step(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    step: str,
    argv: list[str],
    uid: int,
    input_bytes: bytes | None = None,
) -> None:
    try:
        result = manager.exec_capture(
            spec,
            [GATEWAY, *argv],
            workdir="/",
            timeout_s=STEP_TIMEOUT_S,
            input_bytes=input_bytes,
            user_uid=uid,
            user_gid=0 if uid == ROOT_UID else manager.backend.gid,
        )
    except SandboxError as exc:
        raise _StepFailed(step, None, str(exc)) from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[-300:].strip()
        raise _StepFailed(step, result.returncode, detail)


def admit_sandbox_mcp(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    slot_id: int,
    credential: str,
    servers: tuple[SandboxMcpServer, ...],
    environment: Mapping[str, str] | None = None,
    mcp_base_url: str = "",
    thread_id: str = "",
) -> str:
    """Replace one member's admission; the CLI's gateway token if its servers are served.

    Empty when the launch names no servers, has no relay credential, or any
    step failed: the CLI is then not told of the gateway at all. Never raises.

    ``credential`` is the member's relay credential: the gateway reports the
    servers' tools with it, and the CLI gets its :func:`gateway_token`.
    ``thread_id`` is the member's chat. The host remembers whose token it
    admitted, so a failure the slot's runner journals under that token's
    digest is that chat's, whoever holds the slot when the host reads it
    (``cloud_agent_host.sandbox_incidents``).
    """
    if servers and not credential:
        logger.warning(
            "sandbox MCP servers for %s slot %s need an MCP credential; none was issued",
            spec.container_name,
            slot_id,
        )
        servers = ()
    key = (spec.container_name, slot_id)
    with _known_clean_lock:
        if not servers and key in _known_clean:
            return ""
        _known_clean.discard(key)
    token = gateway_token(credential) if servers else ""
    document = admission(token, servers, report_url(mcp_base_url))
    if servers and thread_id:
        MEMBER_CREDENTIALS.admitted(
            spec.sandbox_id, token_digest(token), thread_id=thread_id, slot=slot_id
        )
    try:
        _step(manager, spec, "admission", ["admit", str(slot_id)], ROOT_UID, document)
        if not servers:
            with _known_clean_lock:
                _known_clean.add(key)
            return ""
        # The gateway before the runner, so that it is listening on the fixed
        # address before any server could. Its start fails unless the kernel
        # shows it alone on the port, which a member may have listened on
        # first, whatever the gateway's own record says.
        bound = report_credential(token, credential)
        _step(manager, spec, "gateway", ["service", "start", str(slot_id)], MCP_SERVICE_UID, bound)
        uid = MCP_RUNNER_UID_BASE + slot_id
        # The runner's private directory is the only place a server's secret goes.
        secrets = runner_secrets(servers, environment or {})
        _step(manager, spec, "server runner", ["runner", "start", str(slot_id)], uid, secrets)
    except _StepFailed as exc:
        logger.warning(
            "sandbox MCP for %s slot %s: %s; its CLI starts without the sandbox server",
            spec.container_name,
            slot_id,
            exc,
        )
        return ""
    return token
