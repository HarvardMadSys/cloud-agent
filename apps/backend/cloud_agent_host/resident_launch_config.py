"""The process-fixed launch a sandbox manager is asked to start a member with.

A member runs on a model connection: its owner's own at that connection's exact Base URL, a
relayed one at the same path on this host's model relay, which is where the key is added.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.resident_transport import ResidentLaunch
from cloud_agent_shared.model_connections import MODEL_RELAY_URL_ENV, relayed_base_url

if TYPE_CHECKING:
    from cloud_agent_shared.contract.manager_start import SharedResidentLaunchConfig


def model_relay_url() -> str:
    """This host's model relay as its sandboxes reach it; empty when it has none."""
    return (os.environ.get(MODEL_RELAY_URL_ENV) or "").strip().rstrip("/")


def model_relay_base_url(base_url: str) -> str:
    """Where a member on a provided connection is launched: its path on this host's relay."""
    relay = model_relay_url()
    if not relay.startswith("http://") or "/" in relay.removeprefix("http://"):
        raise SandboxError(
            f"{MODEL_RELAY_URL_ENV} must name this host's model relay as a plain http origin"
        )
    return relayed_base_url(base_url, relay)


def resident_launch(
    thread_id: str,
    body: SharedResidentLaunchConfig,
) -> ResidentLaunch:
    """The member launch a request names, at this host's own MCP and model relays."""
    if not body.inference_source:
        raise SandboxError("a resident launch needs its owner's model connection")
    if not body.inference_relayed and body.inference_source.startswith("oconn_"):
        raise SandboxError("a provided model connection is always relayed")
    if bool(body.inference_subscription) != body.inference_source.startswith("sub_"):
        raise SandboxError("a subscription launch, and only one, names a subscription")
    if body.inference_subscription and (
        body.inference_relayed or body.inference_client_protocol or body.credential
    ):
        raise SandboxError("a subscription launch carries no key, relay or translation")
    if body.kept_login is not None and (
        not body.inference_subscription or body.kept_login.runtime != body.runtime_id
    ):
        raise SandboxError("a kept sign-in comes only with its own agent's subscription")
    return ResidentLaunch(
        thread_id=thread_id,
        runtime_id=body.runtime_id,
        runtime_version=body.runtime_version,
        native_session_id=body.native_session_id,
        model=body.model,
        reasoning_effort=body.reasoning_effort,
        credential=body.credential,
        plugins=tuple(plugin.model_dump(exclude_none=True) for plugin in body.plugins),
        mcp_server_ids=tuple(body.mcp_server_ids),
        mcp_base_url=(
            (os.environ.get("AGENT_SANDBOX_MCP_URL") or body.mcp_base_url).strip()
            if body.mcp_server_ids
            else ""
        ),
        mcp_credential=body.mcp_credential,
        sandbox_mcp_servers=tuple(body.sandbox_mcp_servers) if body.mcp_server_ids else (),
        github_credential=body.github_credential,
        github_repo=body.github_repo,
        github_repositories=tuple((str(m), str(r)) for m, r in body.github_repositories),
        git_author_name=body.git_author_name,
        git_author_email=body.git_author_email,
        git_coauthor=body.git_coauthor,
        environment=body.environment,
        slot_id=body.slot_id,
        residency_generation=body.residency_generation,
        inference_base_url=(
            model_relay_base_url(body.inference_base_url)
            if body.inference_relayed
            else body.inference_base_url
        ),
        inference_relayed=body.inference_relayed,
        inference_protocol=body.inference_protocol,
        inference_source=body.inference_source,
        inference_client_protocol=body.inference_client_protocol,
        inference_local_token=body.inference_local_token,
        inference_subscription=body.inference_subscription,
        inference_context_length=body.inference_context_length,
        kept_login=body.kept_login,
        keeps_sign_in=body.keeps_sign_in,
    )
