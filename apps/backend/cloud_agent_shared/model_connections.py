"""Owner model connections: the vocabulary both images agree on.

Each runtime's adapter fixes its wire protocol, and uses it directly when the
connection offers it; Codex and Claude Code can also use Chat Completions
through the member's private translator (:func:`protocol_plan`).

An OpenAI-style CLI appends its path to the Base URL as written, while Claude
Code's SDK appends ``/v1/messages``, so one trailing ``/v1`` is dropped for it
(:func:`anthropic_base_url`) and one Base URL serves all three protocols.

See "Owner model connections" in ``docs/developer/operations.md``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent_shared.secret_redaction import MASKED
from cloud_agent_shared.subscriptions import (
    SUBSCRIPTION_REVISION,
    SUBSCRIPTION_SOURCE_ID,
    subscription_runtime,
)

#: Advertised by a host whose sandboxes reach the model relay, which a *relayed* connection's
#: member needs: its key never leaves the control plane.
MODEL_RELAY_CAPABILITY = "model-relay-v1"
#: Where they reach it; its presence is what makes the host advertise the capability.
MODEL_RELAY_URL_ENV = "AGENT_SANDBOX_MODEL_RELAY_URL"

#: Advertised by a host that reads ``ModelConnectionAccess.context_length``; one that does not
#: refuses the whole claim over the field, so its turns go without the size.
MODEL_CONTEXT_CAPABILITY = "model-context-length-v1"

CHAT_COMPLETIONS = "chat_completions"
RESPONSES = "responses"
ANTHROPIC_MESSAGES = "anthropic_messages"
PROTOCOLS: tuple[str, ...] = (CHAT_COMPLETIONS, RESPONSES, ANTHROPIC_MESSAGES)
#: The Messages API version every Anthropic request names.
ANTHROPIC_VERSION = "2023-06-01"

#: The protocol each runtime's adapter speaks; one missing here runs on no connection.
RUNTIME_PROTOCOLS: dict[str, str] = {
    "opencode": CHAT_COMPLETIONS,
    "kilo": CHAT_COMPLETIONS,
    "pi": CHAT_COMPLETIONS,
    "codex": RESPONSES,
    "claude-code": ANTHROPIC_MESSAGES,
}

#: The translated plans: a client protocol, and the only upstream one it is run on.
COMPAT_UPSTREAMS: dict[str, str] = {
    RESPONSES: CHAT_COMPLETIONS,
    ANTHROPIC_MESSAGES: CHAT_COMPLETIONS,
}
DIRECT = "direct"
TRANSLATED = "translated"

#: A connection the deployment provides to every admitted owner; always relayed.
OPERATOR_CONNECTION_ID = re.compile(r"oconn_[0-9a-f]{32}")
#: Either kind.
CONNECTION_ID = re.compile(r"[mo]conn_[0-9a-f]{32}")
CONNECTION_ID_PATTERN = r"^[mo]conn_[0-9a-f]{32}$"
#: What a turn may run on: a connection, or its agent's subscription.
MODEL_SOURCE_ID_PATTERN = r"^(?:[mo]conn_[0-9a-f]{32}|sub_[a-z][a-z0-9-]{0,31})$"
#: A translated member's loopback token: an HMAC-SHA256 digest, in hex.
LOCAL_TOKEN = re.compile(r"[0-9a-f]{64}")
#: A model id as the upstream spells it, holding nothing that could leave a config value.
MODEL_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/@+-]{0,199}")
#: Per connection: a new key or Base URL re-verifies every model in one save, within the owner's
#: hourly check budget.
MAX_MODELS = 16
#: Bounds every config file and environment a key is written into.
MAX_API_KEY_CHARS = 4096
MAX_BASE_URL_CHARS = 512


def runtime_protocol(runtime: str) -> str | None:
    """The protocol ``runtime`` speaks to a connection, or ``None`` for none."""
    return RUNTIME_PROTOCOLS.get(runtime)


@dataclass(frozen=True)
class ProtocolPlan:
    """How one runtime reaches one connection; the two protocols differ only when translated."""

    client_protocol: str
    upstream_protocol: str

    @property
    def translated(self) -> bool:
        """Whether the member's compatibility helper sits between the two."""
        return self.client_protocol != self.upstream_protocol

    @property
    def mode(self) -> str:
        """``direct`` or ``translated``."""
        return TRANSLATED if self.translated else DIRECT

    @property
    def identity(self) -> str:
        """What a claim and its residency must agree on: a verification can change it alone."""
        return f"{self.client_protocol}>{self.upstream_protocol}"


def protocol_plan(runtime: str, protocols: list[str] | tuple[str, ...]) -> ProtocolPlan | None:
    """The one plan for ``runtime`` on a connection offering ``protocols``, or ``None``.

    Native first. Every path that asks whether a turn can run asks this, so
    they cannot disagree.
    """
    client = runtime_protocol(runtime)
    if client is None:
        return None
    if client in protocols:
        return ProtocolPlan(client, client)
    upstream = COMPAT_UPSTREAMS.get(client)
    if upstream is not None and upstream in protocols:
        return ProtocolPlan(client, upstream)
    return None


def runtime_plans(protocols: list[str] | tuple[str, ...]) -> dict[str, ProtocolPlan]:
    """Every runtime that can run on a connection offering ``protocols``, with its plan."""
    plans = {runtime: protocol_plan(runtime, protocols) for runtime in sorted(RUNTIME_PROTOCOLS)}
    return {runtime: plan for runtime, plan in plans.items() if plan is not None}


def anthropic_base_url(base_url: str) -> str:
    """What ``ANTHROPIC_BASE_URL`` is set to: a cleaned Base URL less one trailing ``/v1``."""
    return base_url.removesuffix("/v1")


def anthropic_url(base_url: str, path: str) -> str:
    """The URL the CLI calls for ``path`` (``/v1/messages``, ``/v1/models``)."""
    return anthropic_base_url(base_url) + path


def is_operator_connection_id(value: object) -> bool:
    """Whether ``value`` names a connection the deployment provides."""
    return isinstance(value, str) and OPERATOR_CONNECTION_ID.fullmatch(value) is not None


def relayed_base_url(base_url: str, relay_url: str) -> str:
    """The connection's own path on the host's model relay, which forwards to the real origin."""
    scheme, _, rest = base_url.partition("://")
    del scheme
    _, slash, path = rest.partition("/")
    return relay_url.rstrip("/") + (slash + path if path else "")


def valid_api_key(value: str) -> bool:
    """Whether ``value`` is a key a header, a config file and an env var all carry intact."""
    return 0 < len(value) <= MAX_API_KEY_CHARS and all(33 <= ord(ch) <= 126 for ch in value)


class ModelConnectionAccess(BaseModel):
    """One connection, as the claim of a turn running on it hands it to a host.

    ``revision`` is part of the member process's fixed launch, so a turn after
    the key, Base URL or protocols changed starts a new process.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    connection_id: str = Field(..., max_length=64)
    revision: int = Field(..., ge=1)
    base_url: str = Field(..., min_length=8, max_length=MAX_BASE_URL_CHARS)
    #: The upstream protocol of the plan.
    protocol: str
    #: The owner's key; none on a relayed connection, whose CLI holds a placeholder.
    api_key: Annotated[str, MASKED] = Field("", repr=False, exclude_if=lambda value: not value)
    #: The control plane keeps the key, and the member reaches ``base_url``'s path on the model
    #: relay, never the provider.
    relayed: bool = Field(False, exclude_if=lambda value: not value)
    #: What the member's CLI speaks, when the plan translates; empty is direct.
    client_protocol: str = Field("", exclude_if=lambda value: not value)
    #: On a translated plan, what this member's CLI presents to its own loopback translator.
    #: Derived with the control plane's key, so a sibling cannot compute it.
    local_token: Annotated[str, MASKED] = Field("", repr=False, exclude_if=lambda value: not value)
    #: The turn runs on its owner's vendor sign-in: ``connection_id`` is the source id, and there
    #: is no key, relay or translation.
    subscription: bool = Field(False, exclude_if=lambda value: not value)
    #: The model's context size in tokens, for a CLI that has to be told it; ``None`` if unknown.
    #: Only a claim names it, to a host that advertises :data:`MODEL_CONTEXT_CAPABILITY`.
    context_length: int | None = Field(None, ge=1, exclude_if=lambda value: value is None)

    @field_validator("connection_id")
    @classmethod
    def _connection_id(cls, value: str) -> str:
        if not CONNECTION_ID.fullmatch(value) and not SUBSCRIPTION_SOURCE_ID.fullmatch(value):
            raise ValueError("invalid model connection id")
        return value

    @field_validator("base_url")
    @classmethod
    def _base_url(cls, value: str) -> str:
        # The control plane validates it in full; this is what a config file needs.
        if not value.startswith("https://") or any(ord(ch) <= 32 or ord(ch) > 126 for ch in value):
            raise ValueError("a model connection's Base URL must be a plain https URL")
        return value

    @field_validator("protocol")
    @classmethod
    def _protocol(cls, value: str) -> str:
        if value not in PROTOCOLS:
            raise ValueError("unknown model connection protocol")
        return value

    @field_validator("api_key")
    @classmethod
    def _api_key(cls, value: str) -> str:
        if value and not valid_api_key(value):
            raise ValueError("a model connection's API key must be printable ASCII")
        return value

    @model_validator(mode="after")
    def _source_kind(self) -> ModelConnectionAccess:
        # The login stays with the member; a kept one is the claim's ``kept_login``.
        if self.subscription:
            if subscription_runtime(self.connection_id) is None:
                raise ValueError("a subscription names an agent with a vendor sign-in")
            if self.revision != SUBSCRIPTION_REVISION:
                raise ValueError("a subscription has one revision")
            if self.relayed or self.api_key or self.client_protocol or self.local_token:
                raise ValueError("a subscription carries no key, relay or translation")
            return self
        if CONNECTION_ID.fullmatch(self.connection_id) is None:
            raise ValueError("a model connection id names a connection")
        # A provided connection is always relayed; an owner's is, or carries its key.
        if not self.relayed and OPERATOR_CONNECTION_ID.fullmatch(self.connection_id) is not None:
            raise ValueError("a provided connection is always relayed")
        if not self.relayed and not self.api_key:
            raise ValueError("an owner's model connection carries its key unless it is relayed")
        return self

    @model_validator(mode="after")
    def _translated_pair(self) -> ModelConnectionAccess:
        if self.client_protocol and COMPAT_UPSTREAMS.get(self.client_protocol) != self.protocol:
            raise ValueError("unsupported translated model connection plan")
        if bool(self.client_protocol) != bool(self.local_token):
            raise ValueError("a translated plan, and only one, carries its member's token")
        if self.local_token and not LOCAL_TOKEN.fullmatch(self.local_token):
            raise ValueError("a translated plan needs a valid member token")
        return self

    @property
    def plan(self) -> ProtocolPlan:
        """The plan this claim was resolved with."""
        return ProtocolPlan(self.client_protocol or self.protocol, self.protocol)

    @property
    def source(self) -> str:
        """The process-fixed identity: which connection, at which credential revision."""
        return f"{self.connection_id}@{self.revision}"

    def launch_fields(self) -> dict[str, Any]:
        """The process-fixed launch fields a sandbox manager starts a member with, less the key."""
        fields: dict[str, Any] = {
            "inference_base_url": self.base_url,
            "inference_protocol": self.protocol,
            "inference_source": self.source,
        }
        if self.plan.translated:
            fields["inference_client_protocol"] = self.client_protocol
            fields["inference_local_token"] = self.local_token
        if self.relayed:
            fields["inference_relayed"] = "1"
        if self.subscription:
            fields["inference_subscription"] = "1"
        if self.context_length is not None:
            fields["inference_context_length"] = self.context_length
        return fields

    def secrets(self) -> dict[str, str]:
        """The key, and on a translated plan the member's token, for the output redactor."""
        values = {f"model-connection:{self.connection_id}": self.api_key} if self.api_key else {}
        if self.local_token:
            values[f"model-connection-translator:{self.connection_id}"] = self.local_token
        return values
