"""Admit a member's sandbox MCP servers to the sandbox's MCP gateway.

The gateway (``deploy/sandbox/cloud-agent-mcp``) runs the servers a user chose to run inside
the sandbox. Three identities keep an unreviewed server inside its own member's slot: the
admission, which the host writes as root; the gateway, ``agent-mcp``, which serves the fixed
address and runs nothing; and the slot's runner, ``agent-mcp-<slot>``, which runs that slot's
servers and answers only the gateway. A member cannot switch to any of them.

A launch whose admission fails is not told of the ``sandbox`` server at all: its CLI would send
its MCP credential to whatever held the gateway's fixed address. When only the gateway or the
runner fails, the admission is removed again: a runner that is already up would start the servers
without this launch's secret values.

A launch that names no sandbox servers removes the slot's admission, so a server the user
turned off is not reachable even with an earlier credential. That exec is skipped only for a
slot this process has itself seen without an admission.
"""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import MCP_RUNNER_UID_BASE, MCP_SERVICE_UID
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.member_setup.mcp_helpers import GATEWAY, install_sandbox_mcp_once
from cloud_agent_host.sandbox_incidents import MEMBER_CREDENTIALS

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox_commands import SandboxCommands
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer

logger = logging.getLogger(__name__)

STEP_TIMEOUT_S = 30
ROOT_UID = 0

#: (container, slot) pairs whose admission this process has itself revoked.
_known_clean: set[tuple[str, int]] = set()
_known_clean_lock = threading.Lock()


def admission(
    credential: str, servers: tuple[SandboxMcpServer, ...], report_url: str = ""
) -> bytes:
    """The gateway's admission document for one member: names, never secret values.

    ``report_url`` is where the gateway reports the tools a server lists, for the settings.
    """
    document: dict[str, object] = {
        "token_sha256": hashlib.sha256(credential.encode()).hexdigest(),
        "servers": [server.admission() for server in servers],
    }
    if servers and report_url:
        document["report_url"] = report_url
    return json.dumps(document, separators=(",", ":")).encode()


def runner_secrets(servers: tuple[SandboxMcpServer, ...], environment: Mapping[str, str]) -> bytes:
    """What only the slot's runner gets, by server: its keys and referenced environment."""
    return json.dumps(
        {"secrets": {server.alias: server.runner_secrets(environment) for server in servers}},
        separators=(",", ":"),
    ).encode()


def report_url(mcp_base_url: str) -> str:
    """Where the gateway reports the tools a server lists: the relay's own endpoint."""
    if not mcp_base_url:
        return ""
    return mcp_base_url.rstrip("/").removesuffix("/v1") + "/v1/agent/mcp"


class _StepFailed(Exception):
    def __init__(self, step: str, status: int | None, detail: str) -> None:
        super().__init__(
            f"{step} failed" + (f" (status {status})" if status else "") + f": {detail}"
        )


def _step(
    commands: SandboxCommands,
    spec: ChatSandboxSpec,
    step: str,
    argv: list[str],
    uid: int,
    input_bytes: bytes | None = None,
) -> None:
    try:
        result = commands.exec_capture(
            spec,
            [GATEWAY, *argv],
            workdir="/",
            timeout_s=STEP_TIMEOUT_S,
            input_bytes=input_bytes,
            user_uid=uid,
            user_gid=0 if uid == ROOT_UID else commands.backend.gid,
        )
    except SandboxError as exc:
        raise _StepFailed(step, None, str(exc)) from exc
    if result.returncode != 0:
        detail = result.stderr.decode("utf-8", "replace")[-300:].strip()
        raise _StepFailed(step, result.returncode, detail)


def _install_program(commands: SandboxCommands, spec: ChatSandboxSpec) -> None:
    """Put this host's gateway and runner into the container, whose image can be an older one."""
    try:
        install_sandbox_mcp_once(commands, spec)
    except SandboxError as exc:
        raise _StepFailed("program", None, str(exc)) from exc


def admit_sandbox_mcp(
    commands: SandboxCommands,
    spec: ChatSandboxSpec,
    *,
    slot_id: int,
    credential: str,
    servers: tuple[SandboxMcpServer, ...],
    environment: Mapping[str, str] | None = None,
    mcp_base_url: str = "",
    thread_id: str = "",
) -> bool:
    """Replace one member's admission; whether its servers are now served. Never raises.

    The host remembers whose credential it admitted, so a failure the runner journals under that
    credential's digest is attributed to ``thread_id`` whoever holds the slot by then.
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
            return False
        _known_clean.discard(key)
    document = admission(credential, servers, report_url(mcp_base_url))
    if servers and thread_id:
        MEMBER_CREDENTIALS.admitted(
            spec.sandbox_id,
            hashlib.sha256(credential.encode()).hexdigest(),
            thread_id=thread_id,
            slot=slot_id,
        )
    admitted = False
    try:
        _step(commands, spec, "admission", ["admit", str(slot_id)], ROOT_UID, document)
        if not servers:
            with _known_clean_lock:
                _known_clean.add(key)
            return False
        admitted = True
        _install_program(commands, spec)
        # The gateway first: no server the runner starts can then take its fixed address.
        _step(commands, spec, "gateway", ["service", "start"], MCP_SERVICE_UID)
        uid = MCP_RUNNER_UID_BASE + slot_id
        # The runner's private directory is the only place a secret value goes.
        secrets = runner_secrets(servers, environment or {})
        _step(commands, spec, "server runner", ["runner", "start", str(slot_id)], uid, secrets)
    except _StepFailed as exc:
        logger.warning("sandbox MCP for %s slot %s: %s", spec.container_name, slot_id, exc)
        if admitted:
            admit_sandbox_mcp(commands, spec, slot_id=slot_id, credential=credential, servers=())
        return False
    return True
