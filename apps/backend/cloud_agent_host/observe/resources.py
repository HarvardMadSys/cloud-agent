"""The Docker API client that resource readers share, and a shared turn's top-level usage."""

from __future__ import annotations

import os

import httpx

from cloud_agent_shared.shared_protocol import SHARED_MEMBER_ACCOUNTING_VERSION


def shared_member_resource_rollup() -> dict[str, object]:
    """The top-level usage of one shared-member turn: no aggregate counter at all.

    Several members share a container, so its totals are never one turn's work. Callers may add tool
    windows and the guest observer's UID-scoped records.
    """
    return {"sampler_version": SHARED_MEMBER_ACCOUNTING_VERSION}


def daemon_client(*, timeout_s: float = 5.0) -> httpx.Client:
    """Open a keep-alive client onto the Docker daemon that ``DOCKER_HOST`` names."""
    host = os.environ.get("DOCKER_HOST", "")
    if host.startswith("tcp://"):
        return httpx.Client(base_url=host.replace("tcp://", "http://", 1), timeout=timeout_s)
    socket = host.removeprefix("unix://") if host.startswith("unix://") else "/var/run/docker.sock"
    transport = httpx.HTTPTransport(uds=socket)
    return httpx.Client(transport=transport, base_url="http://docker", timeout=timeout_s)
