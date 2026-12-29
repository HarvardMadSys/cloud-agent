"""What the cloud adapters share: node SSH access, receipts and bounded HTTPS requests."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

import httpx
from pydantic import Field, ValidationError

from cloud_agent.outbound.clients import AddressPolicy, outbound_client
from cloud_agent.outbound.http_body import iter_response_bytes
from cloud_agent.ports.external.compute_provider import (
    ComputeValue,
    ProviderError,
    ProviderReceipt,
    SshConnection,
)

if TYPE_CHECKING:
    from cloud_agent.ports.external.compute_provider import (
        ComputeProvider,
        ExtendRequest,
        ResourceObservation,
        ResourceRef,
    )

#: httpx's limit on each step of a request: connecting, and each read or write.
STEP_TIMEOUT_S = 60.0
#: One request from connect to its last body byte: the step limit alone does not
#: bound an endpoint that drips a byte at a time.
REQUEST_DEADLINE_S = 180.0
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
#: An error body is read only to classify it.
_MAX_ERROR_BYTES = 16 * 1024


class CloudNodeConfig(ComputeValue):
    """A cloud resource's scope and its nodes' SSH access, as references, never values."""

    credential_ref: str = Field(min_length=1)
    external_id: str | None = None
    ssh_username: str | None = Field(
        default=None, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]*$"
    )
    ssh_credential_ref: str | None = None
    ssh_known_hosts_ref: str | None = None
    # "known_hosts" requires every node key in the administrator's verified
    # list; "registration" pins the key supplied by the node's first-boot script.
    host_key_source: Literal["known_hosts", "registration"] = "known_hosts"

    def check_ssh_access(self, mode: str) -> None:
        """Refuse a partial SSH configuration, and registration by a node not created here."""
        login = (self.ssh_username, self.ssh_credential_ref)
        registers = self.host_key_source == "registration"
        if (any(login) or self.ssh_known_hosts_ref) and not (
            all(login) and (self.ssh_known_hosts_ref or registers)
        ):
            raise ProviderError(
                "invalid_configuration",
                "SSH username, credential and host-key policy must be supplied together",
            )
        if registers and mode != "provision":
            raise ProviderError(
                "invalid_configuration",
                "Only a node this control plane creates can register its host keys",
            )

    def connection(self, address: str, port: int = 22) -> SshConnection | None:
        """How to reach a node at ``address``, or None without complete SSH access."""
        registers = self.host_key_source == "registration"
        if not (
            self.ssh_username
            and self.ssh_credential_ref
            and (self.ssh_known_hosts_ref or registers)
        ):
            return None
        try:
            return SshConnection(
                address=address,
                port=port,
                username=self.ssh_username,
                credential_ref=self.ssh_credential_ref,
                # A registering node is trusted only through the key it
                # registered, never the list.
                known_hosts_ref=None if registers else self.ssh_known_hosts_ref,
            )
        except ValidationError:
            raise ProviderError(
                "invalid_response", "The provider returned an invalid SSH address"
            ) from None


def observed(observation: ResourceObservation) -> ProviderReceipt:
    """The receipt of an acquisition whose resource was read."""
    settled = observation.state in {"ready", "terminated", "failed"}
    return ProviderReceipt(
        outcome="confirmed" if settled else "pending",
        resource=observation.ref,
        observation=observation,
    )


async def observed_extension(
    provider: ComputeProvider, ref: ResourceRef, request: ExtendRequest
) -> ProviderReceipt:
    """Read back an accepted extension: acceptance alone may be partial."""
    try:
        observation = await provider.inspect(ref)
    except ProviderError as exc:
        return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
    granted = observation.expires_at and request.granted_by(observation.expires_at)
    return ProviderReceipt(
        outcome="confirmed" if granted else "pending", resource=ref, observation=observation
    )


def validated_https_url(value: str) -> str:
    """The URL with no trailing slash, or "" when it may not carry a credential."""
    value = value.strip()
    try:
        url = urlsplit(value)
        _ = url.port
    except ValueError:
        return ""
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.password
        or url.query
        or url.fragment
    ):
        return ""
    return value.rstrip("/")


@dataclass(frozen=True)
class Answer:
    """One response, its body bounded; ``too_large`` when a success body was dropped."""

    status: int
    headers: httpx.Headers
    body: bytes
    too_large: bool


async def exchange(
    client: httpx.AsyncClient | None,
    method: str,
    url: str,
    headers: dict[str, str],
    payload: dict[str, Any] | None,
) -> Answer:
    """Send one request, following no redirect: it would carry the credential on."""
    if client is None:
        async with outbound_client(AddressPolicy.CODE_NAMED) as fresh:
            return await exchange(fresh, method, url, headers, payload)
    async with (
        asyncio.timeout(REQUEST_DEADLINE_S),
        client.stream(
            method,
            url,
            headers=headers,
            json=payload,
            follow_redirects=False,
            timeout=STEP_TIMEOUT_S,
        ) as response,
    ):
        success = response.status_code < 300
        limit = MAX_RESPONSE_BYTES if success else _MAX_ERROR_BYTES
        body = bytearray()
        too_large = False
        try:
            async for chunk in iter_response_bytes(response):
                if len(body) + len(chunk) > limit:
                    body.clear()
                    too_large = success
                    break
                body.extend(chunk)
        except httpx.RequestError:
            if success:
                raise
            body.clear()  # A refusal's status decides alone.
        return Answer(response.status_code, response.headers, bytes(body), too_large)
