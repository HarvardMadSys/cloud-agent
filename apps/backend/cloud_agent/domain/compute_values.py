"""The values an administrator saves for servers at a provider, and the rules that check them.

They are stored as the models write them, and the requests of ``schemas/compute.py`` take them as
they are.
"""

from __future__ import annotations

import ipaddress
import json
from typing import TYPE_CHECKING, Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from cloud_agent.domain.chameleon import (
    CHAMELEON_NODE_TYPE,
    CHAMELEON_RESOURCE_NAME,
    DEFAULT_CHAMELEON_DURATION,
    DEFAULT_CHAMELEON_FLAVOR,
    DEFAULT_CHAMELEON_IMAGE,
    DEFAULT_CHAMELEON_NETWORK,
    DEFAULT_CHAMELEON_NODE_TYPES,
    DEFAULT_CHAMELEON_PUBLIC_NETWORK,
    DEFAULT_CHAMELEON_SSH_USER,
    MAX_CHAMELEON_DURATION,
    MAX_CHAMELEON_NODE_TYPES,
)
from cloud_agent.domain.cloudlab import DEFAULT_CLOUDLAB_NODE_TYPES, MAX_CLOUDLAB_NODE_TYPES
from cloud_agent.domain.compute import (
    DEFAULT_MOVE_OUT_BEFORE_SECONDS,
    validate_sandbox_storage_path,
)
from cloud_agent_shared.storable_fields import DbBigint, StorableName
from cloud_agent_shared.storable_text import is_storable_json

if TYPE_CHECKING:
    from collections.abc import Mapping


def is_kept_by_jsonb(value: Any) -> bool:
    """Whether PostgreSQL stores a JSON value as it is, in its texts and its numbers."""
    try:
        json.dumps(value, allow_nan=False)
    except (ValueError, RecursionError):
        return False
    return is_storable_json(value)


class UnfitValues(ValueError):
    """Values that do not go together: a sentence why, for each that needs a change, by its path."""

    def __init__(self, problems: dict[str, str]) -> None:
        super().__init__(" ".join(problems.values()))
        self.problems = problems


class _ComputeValues(BaseModel):
    """Refuse a misspelled value rather than drop it."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CloudLabDefaults(_ComputeValues):
    """Non-secret defaults applied to new CloudLab server requests."""

    project: str = Field(default="", max_length=128)
    duration: int = Field(default=4, ge=1, le=168)
    profile_project: str = Field(default="", max_length=128)
    profile_name: str = Field(default="", max_length=128)
    ssh_username: str = Field(default="", max_length=64, pattern=r"^(?:[a-zA-Z_][a-zA-Z0-9_.-]*)?$")
    node_types: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]] = Field(
        default_factory=lambda: list(DEFAULT_CLOUDLAB_NODE_TYPES),
        max_length=MAX_CLOUDLAB_NODE_TYPES,
    )
    node_type_binding: str = Field(default="phystype", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

    @field_validator("node_types")
    @classmethod
    def validate_node_types(cls, value: list[str]) -> list[str]:
        """Preserve the reviewed order while rejecting duplicate candidates."""
        if len(set(value)) != len(value):
            raise ValueError("candidate node types must be distinct")
        return value


class ChameleonDefaults(_ComputeValues):
    """Non-secret defaults for new Chameleon servers and auto-scaling policies."""

    duration: int = Field(default=DEFAULT_CHAMELEON_DURATION, ge=1, le=MAX_CHAMELEON_DURATION)
    node_types: list[Annotated[str, Field(pattern=CHAMELEON_NODE_TYPE)]] = Field(
        default_factory=lambda: list(DEFAULT_CHAMELEON_NODE_TYPES),
        max_length=MAX_CHAMELEON_NODE_TYPES,
    )
    image: str = Field(default=DEFAULT_CHAMELEON_IMAGE, pattern=CHAMELEON_RESOURCE_NAME)
    flavor: str = Field(default=DEFAULT_CHAMELEON_FLAVOR, pattern=CHAMELEON_RESOURCE_NAME)
    network: str = Field(default=DEFAULT_CHAMELEON_NETWORK, pattern=CHAMELEON_RESOURCE_NAME)
    public_network: str = Field(
        default=DEFAULT_CHAMELEON_PUBLIC_NETWORK, pattern=CHAMELEON_RESOURCE_NAME
    )
    ssh_username: str = Field(
        default=DEFAULT_CHAMELEON_SSH_USER, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]*$"
    )

    @field_validator("node_types")
    @classmethod
    def validate_node_types(cls, value: list[str]) -> list[str]:
        """Keep the reviewed order while rejecting duplicate candidates."""
        if len(set(value)) != len(value):
            raise ValueError("candidate node types must be distinct")
        return value


#: The saved form of each provider that has one; its own defaults apply until it is saved.
PROVIDER_DEFAULTS: dict[str, type[ChameleonDefaults | CloudLabDefaults]] = {
    "chameleon": ChameleonDefaults,
    "cloudlab": CloudLabDefaults,
}


class RenewalPolicy(_ComputeValues):
    """Independent resource deadlines, in seconds.

    ``renew_before_seconds`` is when an extension is tried; with rotation, a refused
    one moves the Host to a new node. Without rotation, ``move_out_before_seconds``
    is when its groups start moving to another Host; 0 turns that off.
    """

    enabled: bool = False
    renew_before_seconds: int = Field(default=3600, ge=60, le=604800)
    extend_to_horizon_seconds: int = Field(default=14400, ge=120, le=2592000)
    stop_new_groups_before_seconds: int = Field(default=1800, ge=0, le=604800)
    stop_claims_before_seconds: int = Field(default=300, ge=0, le=604800)
    move_out_before_seconds: int = Field(default=DEFAULT_MOVE_OUT_BEFORE_SECONDS, ge=0, le=604800)
    reason: StorableName = Field(default="", max_length=2000)
    rotation_enabled: bool = False
    max_node_age_seconds: int = Field(default=604800, ge=3600, le=2592000)
    # In the order tried.
    node_types: list[Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,32}$")]] = Field(
        default_factory=list, max_length=MAX_CLOUDLAB_NODE_TYPES
    )
    # The profile parameter that selects a node's hardware type.
    node_type_binding: str = Field(default="phystype", pattern=r"^[A-Za-z][A-Za-z0-9_]{0,63}$")

    @model_validator(mode="after")
    def ordered_deadlines(self) -> Self:
        """Renew early enough to react before either admission deadline."""
        unfit = {}
        if not (
            self.extend_to_horizon_seconds
            > self.renew_before_seconds
            > self.stop_new_groups_before_seconds
            >= self.stop_claims_before_seconds
        ):
            unfit["renew_before_seconds"] = (
                "Extend by must be longer than Ask before the end, that longer than Refuse "
                "sandboxes before the end, and that not shorter than Refuse turns before the end."
            )
        if self.enabled and not self.reason:
            unfit["reason"] = "Enter the reason given to the provider."
        if self.rotation_enabled and (not self.enabled or not self.node_types):
            unfit["rotation_enabled"] = (
                "Replacing the node needs Renew automatically and one node type or more."
            )
        if len(set(self.node_types)) != len(self.node_types):
            unfit["node_types"] = "Name each node type once."
        if unfit:
            raise UnfitValues(unfit)
        return self


#: What identifies a server's own resources, which a replacement must never reuse.
_OWN_RESOURCE_KEYS = frozenset(
    {
        "external_id",
        "name",
        "server_id",
        "host_reservation_id",
        "floatingip_reservation_id",
        "public_network_id",
        "floating_ip",
        "floating_ip_marker",
        "image_id",
        "flavor_id",
        "network_id",
        "project_id",
    }
)


def candidate_configuration(
    source: dict[str, Any], policy: RenewalPolicy, node_type: str, provider_id: str = "cloudlab"
) -> dict[str, Any]:
    """Derive a replacement's provider request from the node it replaces."""
    configuration = {key: value for key, value in source.items() if key not in _OWN_RESOURCE_KEYS}
    if provider_id == "chameleon":
        configuration["node_type"] = node_type
        return configuration
    configuration["bindings"] = {
        **(source.get("bindings") or {}),
        policy.node_type_binding: node_type,
    }
    return configuration


class CloudLabAutoscalingPolicy(_ComputeValues):
    """Desired singleton policy; provider secrets remain connection references."""

    enabled: bool = False
    provider_id: Literal["cloudlab", "chameleon"] = "cloudlab"
    min_hosts: int = Field(default=0, ge=0, le=8)
    max_hosts: int = Field(default=0, ge=0, le=8)
    connection_id: StorableName | None = Field(default=None, min_length=1, max_length=128)
    configuration: dict[str, Any] = Field(default_factory=dict)
    deployment_profiles: list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,63}$")]] = Field(
        default_factory=list, max_length=8
    )
    sandbox_storage_path: str | None = Field(default=None, max_length=4096)
    renewal_policy: RenewalPolicy = Field(default_factory=RenewalPolicy)
    scale_up_sustain_seconds: int = Field(default=120, ge=0, le=86400)
    scale_down_idle_seconds: int = Field(default=3600, ge=60, le=604800)
    cooldown_seconds: int = Field(default=600, ge=0, le=86400)
    scale_down_enabled: bool = False

    @field_validator("sandbox_storage_path")
    @classmethod
    def validate_storage_path(cls, value: str | None) -> str | None:
        """Accept only the shared absolute sandbox-storage path grammar."""
        return None if value is None else validate_sandbox_storage_path(value)

    @field_validator("configuration")
    @classmethod
    def validate_configuration(cls, value: dict[str, Any]) -> dict[str, Any]:
        """Refuse the texts and the numbers that ``jsonb`` does not take."""
        if not is_kept_by_jsonb(value):
            raise ValueError("A value has a character or a number that cannot be saved")
        return value

    @model_validator(mode="after")
    def validate_capacity(self) -> Self:
        """Keep capacity, profile reservations and v1 renewal features coherent."""
        if self.renewal_policy.rotation_enabled:
            raise ValueError("automatic node rotation is not supported by autoscaling v1")
        if unfit := unfit_pool(self.model_dump()):
            raise UnfitValues(unfit)
        return self


def unfit_pool(policy: Mapping[str, Any]) -> dict[str, str]:
    """What of an auto-scaling policy does not go together, or is missing while it is on."""
    unfit = {}
    most, setups = policy["max_hosts"], policy["deployment_profiles"]
    if policy["min_hosts"] > most:
        unfit["min_hosts"] = "Fewest servers must not be more than Most servers."
    if len(set(setups)) != len(setups):
        unfit["deployment_profiles"] = "Name each server setup once."
    elif most > len(setups) or (policy["enabled"] and not setups):
        unfit["deployment_profiles"] = "Each server of the pool needs a server setup of its own."
    if policy["enabled"] and most < 1:
        unfit["max_hosts"] = "Auto-scaling needs room for one server or more."
    if policy["enabled"] and policy["connection_id"] is None:
        unfit["connection_id"] = "Choose the account that auto-scaling uses."
    return unfit


class SetupMachine(_ComputeValues):
    """A stable infrastructure machine reached through an existing verified key."""

    connection_id: str | None = Field(default=None, min_length=1, max_length=128)
    address: str = Field(min_length=1, max_length=253, pattern=r"^[a-zA-Z0-9][a-zA-Z0-9.:-]*$")
    port: int = Field(default=22, ge=1, le=65535)
    username: str = Field(min_length=1, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]*$")


class AutomaticDeploymentSetup(_ComputeValues):
    """Generate immutable Host setups from the running release and trusted machines."""

    request_id: str = Field(min_length=1, max_length=128)
    #: The revision of the saved values it was made from. Without it the run replaces them whatever
    #: they are. It is no input: the run is the same without it.
    reviewed_revision: DbBigint | None = Field(default=None, ge=0, exclude=True)
    control: SetupMachine
    chat_network_pool: str
    dns_server: str
    protected_cidrs: list[str] = Field(min_length=1, max_length=64)
    slots: int = Field(default=2, ge=1, le=8)

    @field_validator("chat_network_pool")
    @classmethod
    def validate_pool(cls, value: str) -> str:
        """Require an explicit private IPv4 pool large enough for group bridges."""
        pool = ipaddress.IPv4Network(value, strict=True)
        private = [
            ipaddress.IPv4Network(cidr)
            for cidr in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ]
        if (
            pool.version != 4
            or pool.prefixlen > 29
            or not any(pool.subnet_of(net) for net in private)
        ):
            raise ValueError("Use an RFC1918 IPv4 pool with a prefix at most /29")
        return str(pool)

    @field_validator("dns_server")
    @classmethod
    def validate_resolver(cls, value: str) -> str:
        """Require a usable explicit IPv4 resolver address."""
        resolver = ipaddress.ip_address(value)
        if (
            resolver.version != 4
            or resolver.is_unspecified
            or resolver.is_loopback
            or resolver.is_multicast
            or resolver.is_link_local
        ):
            raise ValueError("Use a reachable IPv4 DNS resolver")
        return str(resolver)

    @field_validator("protected_cidrs")
    @classmethod
    def validate_protected(cls, values: list[str]) -> list[str]:
        """Canonicalize protected IPv4 destinations without accepting shell data."""
        result = []
        for value in values:
            network = ipaddress.ip_network(value, strict=False)
            if network.version != 4:
                raise ValueError("Protected destinations must be IPv4 networks")
            result.append(str(network))
        return sorted(set(result))

    @model_validator(mode="after")
    def validate_network_destinations(self) -> Self:
        """Reject configurations the unchanged Host network guard cannot install."""
        pool = ipaddress.IPv4Network(self.chat_network_pool)
        if ipaddress.IPv4Address(self.dns_server) in pool:
            raise UnfitValues(
                {"dns_server": "The DNS server must be outside the sandbox networks."}
            )
        return self
