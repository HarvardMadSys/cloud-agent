"""The owner's model connection a member's CLI runs on."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

from cloud_agent_host.launch.facet import SECRET, LaunchFacet
from cloud_agent_host.member_setup.compat_helper import install_compat_helper
from cloud_agent_shared.protocol_compat import ENV_TOKEN

if TYPE_CHECKING:
    from collections.abc import Mapping

    from cloud_agent_host.launch.facet import PrepareContext


@dataclass(frozen=True)
class InferenceFacet(LaunchFacet):
    """The connection's key, exact Base URL, protocol, revision, and translation or meter.

    The key is not process-fixed: a probe carries none. ``source`` names the key's
    revision, so a rotated key never serves a turn from the old process.
    """

    credential: str | None = field(repr=False, metadata=SECRET)
    base_url: str
    protocol: str
    source: str
    # The CLI's own protocol behind its compatibility helper; empty is direct.
    client_protocol: str
    local_token: str = field(repr=False, metadata=SECRET)
    # ``"1"`` when the URL is this host's model relay and the credential its placeholder.
    relayed: str = ""
    # A direct plan whose CLI runs behind the member's request meter; it follows
    # from the runtime and the Base URL, so it is no fingerprint of its own.
    metered: bool = False
    # ``"1"`` on its owner's own vendor sign-in: no key, URL, meter or helper.
    subscription: str = ""
    # The model's context size in tokens. The wrappers of pi, OpenCode and Kilo read it from
    # the environment, and Codex is told it as its thread opens.
    context_length: int | None = None

    @override
    def fingerprint(self) -> Mapping[str, object]:
        return {
            "inference_subscription": self.subscription,
            "inference_source": self.source,
            "inference_base_url": self.base_url,
            "inference_protocol": self.protocol,
            "inference_client_protocol": self.client_protocol,
            "inference_local_token": self.local_token,
            "inference_relayed": self.relayed,
            "inference_context_length": self.context_length,
        }

    @override
    def prepare(self, context: PrepareContext) -> None:
        if self.client_protocol or self.metered:
            install_compat_helper(context.commands, context.spec)

    @override
    def env(self) -> dict[str, str]:
        # Read, and removed, by the launcher alone.
        env = {ENV_TOKEN: self.local_token} if self.local_token else {}
        if self.context_length is not None:
            for prefix in ("PI", "OPENCODE", "KILO"):
                env[f"{prefix}_GATEWAY_CONTEXT_WINDOW"] = str(self.context_length)
        return env

    @override
    def secrets(self) -> dict[str, str]:
        values = {"inference_credential": self.credential or "", "compat_token": self.local_token}
        return {name: value for name, value in values.items() if value}
