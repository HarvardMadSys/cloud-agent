"""Chameleon Cloud bare-metal adapter: one reserved node per server.

A server is a Blazar lease that reserves one physical host and one floating
IP, the bare-metal instance Nova boots on that host, and the floating IP
associated with it. Each step needs the previous one ready, so ``acquire``
creates the lease and :meth:`ChameleonProvider.advance` takes the later steps
on the orchestrator's polls. The lease is the server's identity: releasing it
ends the reservation, and Blazar deletes the instance and the floating IP
with it.

Blazar keeps no idempotency key and allows duplicate lease names. The name
is derived from the allocation, so a create whose answer was lost is found by
it; finding none proves nothing while that create may still be in flight, so
recovery then leaves the decision to an administrator.
"""

from __future__ import annotations

import base64
import json
import logging
import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Annotated, Any, Literal
from urllib.parse import quote, urlencode
from uuid import UUID

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from pydantic import Field, TypeAdapter, ValidationError, field_validator, model_validator

from cloud_agent.domain.chameleon import (
    CHAMELEON_NODE_TYPE,
    CHAMELEON_RESOURCE_NAME,
    DEFAULT_CHAMELEON_DURATION,
    DEFAULT_CHAMELEON_FLAVOR,
    DEFAULT_CHAMELEON_IMAGE,
    DEFAULT_CHAMELEON_NETWORK,
    DEFAULT_CHAMELEON_PUBLIC_NETWORK,
    MAX_CHAMELEON_DURATION,
    MAX_CHAMELEON_NODE_TYPES,
)
from cloud_agent.domain.compute import normalize_user_public_key
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    AcquisitionResolution,
    ComputeProvider,
    ComputeValue,
    ExtendRequest,
    NodeObservation,
    OperationIntent,
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
    ResourceObservation,
    ResourceRef,
    SshConnection,
    UnsupportedCapability,
)
from cloud_agent.providers.compute.chameleon_api import ChameleonApi, Session, json_object
from cloud_agent.providers.compute.node_registration import (
    REGISTER_SCRIPT,
    REGISTRATION_TOKEN_PATTERN,
    REGISTRATION_URL_PATTERN,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    import httpx
    from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes

    from cloud_agent.ports.external.compute_provider import NodeRegistration, SecretResolver

logger = logging.getLogger(__name__)

NodeType = Annotated[str, Field(min_length=1, max_length=64, pattern=CHAMELEON_NODE_TYPE)]
_RESOURCE_NAME = CHAMELEON_RESOURCE_NAME
#: A Nova flavor ID, which Nova's own schema allows to be any such string, not
#: only a UUID: CHI@TACC's bare-metal flavor ID is ``baremetal``. It is sent
#: only in a request body, never in a path.
_FLAVOR_ID = r"^[A-Za-z0-9._-](?:[A-Za-z0-9. _-]{0,253}[A-Za-z0-9._-])?$"
#: The floating IP checked against the rules an SSH address keeps, on its own,
#: so only a bad address is reported as Chameleon's.
_SSH_ADDRESS: TypeAdapter[str] = TypeAdapter(Annotated[str, SshConnection.model_fields["address"]])
#: Blazar's lease date format; it keeps whole minutes, in UTC.
_BLAZAR_DATE = "%Y-%m-%d %H:%M"
#: Where the node's metadata records the lease it was booted for.
_LEASE_METADATA = "cloud_agent_lease"
#: How long an unanswered instance create is given to appear before another is sent.
_BOOT_SETTLE = timedelta(minutes=10)


class ChameleonConfig(ComputeValue):
    """A Chameleon server's scope and credential references, never their values."""

    credential_ref: str = Field(min_length=1)
    #: The lease UUID: given to attach, recorded once a provision creates it.
    external_id: str | None = None
    #: The instance UUID of an attached lease. A provision finds its own
    #: instance by the lease's name and metadata.
    server_id: str | None = None
    name: str | None = Field(default=None, max_length=64, pattern=r"^[a-zA-Z][a-zA-Z0-9-]*$")
    node_types: list[NodeType] = Field(default_factory=list, max_length=MAX_CHAMELEON_NODE_TYPES)
    #: An explicit node type, never replaced by the preference list.
    node_type: NodeType | None = None
    duration: int = Field(default=DEFAULT_CHAMELEON_DURATION, ge=1, le=MAX_CHAMELEON_DURATION)
    image: str = Field(default=DEFAULT_CHAMELEON_IMAGE, pattern=_RESOURCE_NAME)
    flavor: str = Field(default=DEFAULT_CHAMELEON_FLAVOR, pattern=_RESOURCE_NAME)
    network: str = Field(default=DEFAULT_CHAMELEON_NETWORK, pattern=_RESOURCE_NAME)
    public_network: str = Field(default=DEFAULT_CHAMELEON_PUBLIC_NETWORK, pattern=_RESOURCE_NAME)
    # Recorded when the lease is created, so later steps need no lookup.
    host_reservation_id: str | None = None
    floatingip_reservation_id: str | None = None
    image_id: str | None = None
    flavor_id: str | None = Field(default=None, pattern=_FLAVOR_ID)
    network_id: str | None = None
    #: The project the lease belongs to. A 404 answered with a token of that
    #: project proves the lease is gone; any other project's answer does not.
    project_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,64}$")
    ssh_username: str | None = Field(
        default=None, max_length=64, pattern=r"^[a-zA-Z_][a-zA-Z0-9_.-]*$"
    )
    #: Installed for the SSH user on new nodes through cloud-init.
    ssh_public_key: str | None = Field(default=None, max_length=8192)
    ssh_credential_ref: str | None = None
    ssh_known_hosts_ref: str | None = None
    host_key_source: Literal["known_hosts", "registration"] = "known_hosts"

    @model_validator(mode="after")
    def validate_node_types(self) -> ChameleonConfig:
        """Reject an ambiguous preference order before any lease is requested."""
        if len(self.node_types) != len(set(self.node_types)):
            raise ValueError("Chameleon preferred node types must be distinct")
        return self

    @field_validator("ssh_public_key")
    @classmethod
    def validate_ssh_public_key(cls, value: str | None) -> str | None:
        """Keep a blank key out of the persisted configuration."""
        if value is None or not value.strip():
            return None
        return normalize_user_public_key(value.strip())

    @field_validator(
        "external_id",
        "server_id",
        "host_reservation_id",
        "floatingip_reservation_id",
        "image_id",
        "network_id",
    )
    @classmethod
    def validate_uuid(cls, value: str | None) -> str | None:
        """Canonicalize an OpenStack UUID before it is placed in a request path."""
        return str(UUID(value)) if value else None


def lease_name(config: ChameleonConfig, allocation_id: str) -> str:
    """The lease name: the administrator's, or one derived from the allocation."""
    return config.name or "cloud-agent-" + allocation_id.replace("-", "")[:16]


def blazar_moment(value: object) -> datetime | None:
    """Read a Blazar date, which carries no zone and is UTC."""
    if not isinstance(value, str) or not value:
        return None
    text = value.strip().replace("Z", "").replace("T", " ")
    for pattern in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", _BLAZAR_DATE):
        try:
            return datetime.strptime(text.split("+")[0], pattern).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def _private_key(data: bytes) -> PrivateKeyTypes:
    """An OpenSSH or PEM private key; a key that is neither raises ``ValueError``."""
    try:
        return serialization.load_ssh_private_key(data, password=None)
    except ValueError:
        return serialization.load_pem_private_key(data, password=None)


def deployment_public_key(private_key: str) -> str:
    """The OpenSSH public half of the deployment SSH key, to install on a new node."""
    try:
        public = (
            _private_key(private_key.encode())
            .public_key()
            .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        )
    except (ValueError, TypeError, UnsupportedAlgorithm, AttributeError):
        raise ProviderError("credential_invalid", "The deployment SSH key cannot be read") from None
    return public.decode()


def user_data(
    config: ChameleonConfig, registration: NodeRegistration | None, keys: tuple[str, ...] = ()
) -> str:
    """The cloud-init document a new node boots with, base64-encoded for Nova.

    It installs the deployment SSH key's public half, and any extra key the
    administrator gave, for the image's login user, and, for a node that registers its
    host keys, a root-only unit that runs the registration script at every
    boot, as the CloudLab profile's boot service does. JSON is valid YAML, so
    the document is built without a YAML writer. The token appears only here,
    readable by root on the node and by the project's members through Nova,
    who administer its nodes already; the control plane keeps only its hash.
    """
    document: dict[str, Any] = {}
    authorized = list(
        dict.fromkeys((*keys, *([config.ssh_public_key] if config.ssh_public_key else [])))
    )
    if authorized:
        document["ssh_authorized_keys"] = authorized
    if registration is not None:
        token = registration.token.get_secret_value()
        if not REGISTRATION_URL_PATTERN.match(registration.url) or not (
            REGISTRATION_TOKEN_PATTERN.match(token)
        ):
            raise ProviderError("registration_unavailable", "Node registration is not configured")
        unit = (
            "[Unit]\n"
            "Description=Register this node's SSH host keys with Cloud Agent\n"
            "Wants=network-online.target\n"
            "After=network-online.target ssh.service\n\n"
            "[Service]\n"
            "Type=oneshot\n"
            f"ExecStart=/usr/local/sbin/cloud-agent-register {registration.url} {token}\n\n"
            "[Install]\n"
            "WantedBy=multi-user.target\n"
        )
        document["write_files"] = [
            {
                "path": "/usr/local/sbin/cloud-agent-register",
                "permissions": "0700",
                "owner": "root:root",
                "encoding": "b64",
                "content": base64.b64encode(REGISTER_SCRIPT.encode()).decode(),
            },
            {
                "path": "/etc/systemd/system/cloud-agent-register.service",
                "permissions": "0600",
                "owner": "root:root",
                "content": unit,
            },
        ]
        document["runcmd"] = [
            ["systemctl", "daemon-reload"],
            ["systemctl", "enable", "--now", "cloud-agent-register.service"],
        ]
    text = "#cloud-config\n" + json.dumps(document, indent=1)
    return base64.b64encode(text.encode()).decode()


def _list(data: dict[str, Any], key: str) -> list[dict[str, Any]]:
    value = data.get(key)
    if not isinstance(value, list):
        raise ProviderError("invalid_response", f"Chameleon returned no {key} list")
    return [item for item in value if isinstance(item, dict)]


class ChameleonProvider(ComputeProvider):
    """Adapt Chameleon bare-metal leases to the common resource lifecycle contract."""

    def __init__(
        self, *, resolver: SecretResolver, client: httpx.AsyncClient | None = None
    ) -> None:
        self._api = ChameleonApi(resolver=resolver, client=client)
        self._resolver = resolver

    def capabilities(self) -> ProviderCapabilities:
        """Return the actions this adapter implements."""
        return ProviderCapabilities(
            acquisition_modes=("attach", "provision"),
            can_extend=True,
            can_release=True,
            can_advance=True,
        )

    def validate_config(self, mode: str, config: dict[str, Any]) -> dict[str, Any]:
        """Validate a specific acquisition mode and return persistable parameters."""
        if mode not in self.capabilities().acquisition_modes:
            raise UnsupportedCapability(mode)
        try:
            parsed = ChameleonConfig.model_validate(config)
        except ValidationError:
            raise ProviderError(
                "invalid_configuration", "The Chameleon server configuration is invalid"
            ) from None
        if mode == "attach" and (parsed.external_id is None or parsed.server_id is None):
            raise ProviderError(
                "invalid_configuration", "Attach needs the lease UUID and the instance UUID"
            )
        if mode == "provision" and parsed.server_id is not None:
            raise ProviderError(
                "invalid_configuration", "A new server cannot name an existing instance"
            )
        ssh_fields = (parsed.ssh_username, parsed.ssh_credential_ref)
        trusts_list = parsed.host_key_source == "known_hosts"
        if (any(ssh_fields) or parsed.ssh_known_hosts_ref) and not (
            all(ssh_fields) and (parsed.ssh_known_hosts_ref or not trusts_list)
        ):
            raise ProviderError(
                "invalid_configuration",
                "SSH username, credential and host-key policy must be supplied together",
            )
        if not trusts_list and mode != "provision":
            raise ProviderError(
                "invalid_configuration",
                "Only a node this control plane creates can register its host keys",
            )
        return parsed.model_dump(mode="json", exclude_none=True)

    async def validate_connection(self, credential_ref: str) -> None:
        """Authenticate and list the project's leases, changing nothing."""
        session = await self._api.session(credential_ref)
        _list(await self._get(session, "reservation", "/leases"), "leases")

    async def _get(self, session: Session, service: str, path: str) -> dict[str, Any]:
        response = await self._api.call(session, service, "GET", path)
        return json_object(response, service, "GET", path)

    async def _named_id(
        self,
        session: Session,
        service: str,
        path: str,
        key: str,
        name: str,
        *,
        published: tuple[str, object] | None = None,
        canonical_uuid: bool = True,
    ) -> str:
        """The ID of the one active resource with this name, the site's own first.

        Anyone in the project can create an image or network with any name, so
        where the site publishes one (``published``: a field and the value the
        site's own resource carries) only those are considered. More than one
        match is refused rather than picked by date: an administrator renames
        one or chooses another name.

        Where the site publishes none, the project's own is used, and a
        warning names its kind and name.

        Glance and Neutron IDs are UUIDs, returned canonical. A Nova flavor ID
        is a string of Nova's own and is returned as Nova gave it.
        """
        items = [
            item
            for item in _list(await self._get(session, service, path), key)
            if item.get("name") == name
            and str(item.get("status", "active")).lower() in {"active", "available"}
        ]
        kind = key.rstrip("s")
        if published is not None:
            field, value = published
            provider_items = [item for item in items if item.get(field) == value]
            if items and not provider_items:
                # Anyone in the project may have made it: say which one is used.
                logger.warning(
                    "Chameleon site publishes no match; using a project-owned resource",
                    extra={
                        "event": "compute_chameleon_project_resource",
                        "kind": kind,
                        "resource_name": name,
                    },
                )
            items = provider_items or items
        if len(items) > 1:
            raise ProviderError(
                "invalid_configuration",
                f"More than one {kind} named {name} is available on this Chameleon site; "
                "rename one or choose another name.",
            )
        if not items or not isinstance(items[0].get("id"), str):
            raise ProviderError(
                "invalid_configuration", f"This Chameleon site has no {kind} named {name}."
            )
        found: str = items[0]["id"]
        try:
            if canonical_uuid:
                return str(UUID(found))
            if re.fullmatch(_FLAVOR_ID, found):
                return found
        except ValueError:
            pass
        raise ProviderError("invalid_response", f"Chameleon returned an invalid {kind} ID")

    async def _resolve_names(self, session: Session, config: ChameleonConfig) -> dict[str, str]:
        """Find the image, flavor and networks once, before anything is reserved.

        The site's own image is public, its tenant network shared and its
        floating-IP network external; a project's resource of the same name
        is used only where the site has none.
        """
        return {
            "image_id": await self._named_id(
                session,
                "image",
                "/v2/images?" + urlencode({"name": config.image}),
                "images",
                config.image,
                published=("visibility", "public"),
            ),
            "flavor_id": await self._named_id(
                session,
                "compute",
                "/flavors/detail",
                "flavors",
                config.flavor,
                canonical_uuid=False,
            ),
            "network_id": await self._named_id(
                session,
                "network",
                "/v2.0/networks?" + urlencode({"name": config.network}),
                "networks",
                config.network,
                published=("shared", True),
            ),
            "public_network_id": await self._named_id(
                session,
                "network",
                "/v2.0/networks?" + urlencode({"name": config.public_network}),
                "networks",
                config.public_network,
                published=("router:external", True),
            ),
        }

    @staticmethod
    def _lease_body(
        name: str, config: ChameleonConfig, node_type: str | None, public_network_id: str
    ) -> dict[str, Any]:
        end = datetime.now(UTC) + timedelta(hours=config.duration)
        # "=" is the operator every Blazar release and Chameleon's docs accept.
        properties = json.dumps(["=", "$node_type", node_type]) if node_type else ""
        return {
            "name": name,
            "start_date": "now",
            "end_date": end.strftime(_BLAZAR_DATE),
            "reservations": [
                {
                    "resource_type": "physical:host",
                    "min": 1,
                    "max": 1,
                    "resource_properties": properties,
                    "hypervisor_properties": "",
                    # No reminder email: the control plane renews or releases the lease.
                    "before_end": "",
                },
                {
                    "resource_type": "virtual:floatingip",
                    "network_id": public_network_id,
                    "amount": 1,
                },
            ],
            "events": [],
        }

    def _candidates(self, config: ChameleonConfig, skip: tuple[str, ...]) -> list[str | None]:
        """Node types to request, most preferred first; None lets Blazar pick any host."""
        if config.node_type:
            return [config.node_type]
        if not config.node_types:
            return [None]
        candidates: list[str | None] = [t for t in config.node_types if t not in skip]
        if not candidates:
            raise ProviderError(
                "capacity_unavailable",
                "Chameleon has no preferred node type free for the lease.",
                retryable=True,
            )
        return candidates

    async def acquire(self, request: AcquireRequest, intent: OperationIntent) -> ProviderReceipt:
        """Create the lease, or attach to an existing one."""
        validated = self.validate_config(request.mode, request.config)
        config = ChameleonConfig.model_validate(validated)
        session = await self._api.session(config.credential_ref)
        if request.mode == "attach":
            lease = await self._lease(session, config, str(config.external_id))
            if lease is not None and not self._single_host(lease):
                # Release deletes the whole lease, so it may hold nothing else.
                raise ProviderError(
                    "invalid_configuration",
                    "Only a Chameleon lease that reserves exactly one host can be attached",
                )
            observation = await self.inspect(
                ResourceRef(
                    external_id=str(config.external_id),
                    config={**validated, "project_id": session.project_id}
                    if session.project_id
                    else validated,
                )
            )
            if observation.state == "terminated":
                raise ProviderError("not_found", "The lease no longer exists")
            return self._receipt(observation)
        resolved = await self._resolve_names(session, config)
        name = lease_name(config, intent.allocation_id)
        if config.name and await self._leases_named(session, name):
            # Recovery adopts a lease by its name, so the name must be this create's alone.
            raise ProviderError(
                "invalid_configuration",
                f"A Chameleon lease named {name} already exists. Choose another name.",
            )
        candidates = self._candidates(config, request.skip_node_types)
        for index, node_type in enumerate(candidates):
            body = self._lease_body(name, config, node_type, resolved["public_network_id"])
            try:
                response = await self._api.call(session, "reservation", "POST", "/leases", body)
                lease = self._lease_object(json_object(response, "reservation", "POST", "/leases"))
            except ProviderError as exc:
                if exc.code == "capacity_unavailable" and index + 1 < len(candidates):
                    continue
                if exc.code in {"result_unknown", "invalid_response"}:
                    return ProviderReceipt(outcome="unknown", diagnostics=exc.diagnostics)
                raise
            ref = self._lease_ref(validated, lease, name, node_type, resolved, session)
            return ProviderReceipt(outcome="pending", resource=ref)
        raise AssertionError("Chameleon acquisition has no node type candidates")

    @staticmethod
    def _lease_object(data: dict[str, Any]) -> dict[str, Any]:
        lease = data.get("lease", data)
        if not isinstance(lease, dict) or not isinstance(lease.get("id"), str):
            raise ProviderError("invalid_response", "Chameleon returned no lease")
        return lease

    @staticmethod
    def _single_host(lease: dict[str, Any]) -> bool:
        """Whether the lease reserves one bare-metal host, so it holds one instance."""
        hosts = [
            reservation
            for reservation in lease.get("reservations") or []
            if isinstance(reservation, dict) and reservation.get("resource_type") == "physical:host"
        ]
        if len(hosts) != 1:
            return False
        try:
            return int(hosts[0].get("min", 0)) <= 1 and int(hosts[0].get("max", 0)) == 1
        except (TypeError, ValueError):
            return False

    @staticmethod
    def _reservation_ids(lease: dict[str, Any]) -> dict[str, str]:
        found: dict[str, str] = {}
        for reservation in lease.get("reservations") or []:
            if not isinstance(reservation, dict) or not isinstance(reservation.get("id"), str):
                continue
            kind = reservation.get("resource_type")
            if kind == "physical:host":
                found["host_reservation_id"] = reservation["id"]
            elif kind == "virtual:floatingip":
                found["floatingip_reservation_id"] = reservation["id"]
        return found

    def _lease_ref(
        self,
        validated: dict[str, Any],
        lease: dict[str, Any],
        name: str,
        node_type: str | None,
        resolved: dict[str, str],
        session: Session,
    ) -> ResourceRef:
        external_id = str(UUID(lease["id"]))
        config = {
            **validated,
            "external_id": external_id,
            "name": name,
            **self._reservation_ids(lease),
            "image_id": resolved["image_id"],
            "flavor_id": resolved["flavor_id"],
            "network_id": resolved["network_id"],
        }
        if session.project_id:
            config["project_id"] = session.project_id
        if node_type is not None:
            config["node_type"] = node_type
        return ResourceRef(
            external_id=external_id,
            config=ChameleonConfig.model_validate(config).model_dump(
                mode="json", exclude_none=True
            ),
        )

    async def _leases_named(self, session: Session, name: str) -> list[dict[str, Any]]:
        """The project's leases with exactly this name.

        Chameleon's Blazar filters by ``lease_name``; the name is compared here
        as well, for a service that ignores the filter.
        """
        path = "/leases?" + urlencode({"lease_name": name})
        return [
            lease
            for lease in _list(await self._get(session, "reservation", path), "leases")
            if lease.get("name") == name
        ]

    async def _adopt(
        self,
        session: Session,
        config: ChameleonConfig,
        validated: dict[str, Any],
        name: str,
        lease: dict[str, Any],
    ) -> ProviderReceipt:
        lease = self._lease_object(lease)
        resolved = await self._resolve_names(session, config)
        node_type = config.node_type or self._reserved_type(lease)
        ref = self._lease_ref(validated, lease, name, node_type, resolved, session)
        return self._receipt(await self.inspect(ref))

    @staticmethod
    def _reserved_type(lease: dict[str, Any]) -> str | None:
        for reservation in lease.get("reservations") or []:
            if (
                isinstance(reservation, dict)
                and reservation.get("resource_type") == "physical:host"
            ):
                try:
                    properties = json.loads(reservation.get("resource_properties") or "null")
                except (TypeError, ValueError):
                    return None
                if (
                    isinstance(properties, list)
                    and len(properties) == 3
                    and properties[0] in {"=", "=="}
                    and properties[1] == "$node_type"
                    and isinstance(properties[2], str)
                ):
                    return properties[2]
        return None

    async def recover_acquire(self, intent: OperationIntent) -> AcquisitionResolution:
        """Find a lease whose create was not answered, by the name it was given.

        Exactly one lease with the allocation's name is that create's. None
        proves nothing: the create may still be in flight, and Blazar would
        accept another with the same name, so the outcome stays unknown for an
        administrator to confirm. Several are left to the administrator too.
        """
        if intent.acquisition is None:
            return AcquisitionResolution(outcome="unknown")
        validated = self.validate_config(intent.acquisition.mode, intent.acquisition.config)
        external_id = intent.known_external_id or validated.get("external_id")
        if external_id:
            receipt = self._receipt(
                await self.inspect(ResourceRef(external_id=external_id, config=validated))
            )
            return AcquisitionResolution(outcome=receipt.outcome, receipt=receipt)
        config = ChameleonConfig.model_validate(validated)
        session = await self._api.session(config.credential_ref)
        name = lease_name(config, intent.allocation_id)
        leases = await self._leases_named(session, name)
        if len(leases) != 1:
            return AcquisitionResolution(outcome="unknown")
        receipt = await self._adopt(session, config, validated, name, leases[0])
        return AcquisitionResolution(outcome=receipt.outcome, receipt=receipt)

    @staticmethod
    def _receipt(observation: ResourceObservation) -> ProviderReceipt:
        return ProviderReceipt(
            outcome="confirmed"
            if observation.state in {"ready", "terminated", "failed"}
            else "pending",
            resource=observation.ref,
            observation=observation,
        )

    @staticmethod
    def _absence_proven(session: Session, config: ChameleonConfig) -> bool:
        """A 404 proves a lease gone only when asked with a token of its own project."""
        return bool(config.project_id) and session.project_id == config.project_id

    async def _lease(
        self, session: Session, config: ChameleonConfig, external_id: str
    ) -> dict[str, Any] | None:
        """The lease, or None once its own project's token no longer finds it."""
        try:
            data = await self._get(session, "reservation", f"/leases/{external_id}")
        except ProviderError as exc:
            if exc.code != "not_found":
                raise
            if self._absence_proven(session, config):
                return None
            # A lease another project owns answers the same: absence is not proven.
            raise ProviderError(
                "resource_visibility_unknown",
                "Chameleon cannot confirm this lease's existence or visibility",
                diagnostics=exc.diagnostics,
            ) from None
        lease = self._lease_object(data)
        if lease["id"] != external_id or (
            session.project_id and lease.get("project_id") not in {None, session.project_id}
        ):
            raise ProviderError(
                "resource_identity_mismatch",
                "Chameleon lease identity or project differs from the authorized scope",
            )
        return lease

    async def _server(
        self, session: Session, config: ChameleonConfig, external_id: str
    ) -> dict[str, Any] | None:
        """This lease's instance: the attached one, or the one booted under its name."""
        if config.server_id:
            try:
                data = await self._get(session, "compute", f"/servers/{config.server_id}")
            except ProviderError as exc:
                if exc.code == "not_found":
                    return None
                raise
            server = data.get("server")
            return server if isinstance(server, dict) else None
        name = config.name or ""
        query = urlencode({"name": "^" + name + "$"})
        servers = [
            server
            for server in _list(
                await self._get(session, "compute", "/servers/detail?" + query), "servers"
            )
            if server.get("name") == name
            and (server.get("metadata") or {}).get(_LEASE_METADATA) == external_id
        ]
        if len(servers) > 1:
            raise ProviderError(
                "invalid_response", "Chameleon shows more than one instance for this lease"
            )
        return servers[0] if servers else None

    async def _port_id(self, session: Session, server_id: str) -> str | None:
        query = urlencode({"device_id": server_id})
        ports = _list(await self._get(session, "network", "/v2.0/ports?" + query), "ports")
        ids = sorted(str(port["id"]) for port in ports if isinstance(port.get("id"), str))
        return ids[0] if ids else None

    async def _floating_ip(
        self, session: Session, config: ChameleonConfig, port_id: str | None
    ) -> dict[str, Any] | None:
        """The lease's reserved floating IP, or for an attached lease the one on its port."""
        if config.floatingip_reservation_id:
            query = "tags=" + quote(f"reservation:{config.floatingip_reservation_id}", safe="")
        elif port_id:
            query = urlencode({"port_id": port_id})
        else:
            return None
        found = _list(
            await self._get(session, "network", "/v2.0/floatingips?" + query), "floatingips"
        )
        return found[0] if len(found) == 1 else None

    async def inspect(self, ref: ResourceRef) -> ResourceObservation:
        """Observe the lease, its instance and the instance's public address."""
        config = ChameleonConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        session = await self._api.session(config.credential_ref)
        lease = await self._lease(session, config, external_id)
        if lease is None:
            return self._gone(ref, "lease_absent")
        lease_status = str(lease.get("status") or "unknown").upper()
        expires = blazar_moment(lease.get("end_date"))
        server: dict[str, Any] | None = None
        address: str | None = None
        raw = "lease_" + lease_status.lower()
        if lease_status == "ACTIVE":
            server = await self._server(session, config, external_id)
            server_status = str((server or {}).get("status") or "").upper()
            raw = "server_" + server_status.lower() if server else "lease_active_no_server"
            if server is not None and server_status == "ACTIVE":
                port_id = await self._port_id(session, str(server["id"]))
                floating = await self._floating_ip(session, config, port_id)
                if floating and port_id and floating.get("port_id") == port_id:
                    address = str(floating.get("floating_ip_address") or "") or None
                raw = "ready" if address else "server_active_no_address"
        state = self._state(lease_status, server, address)
        nodes = [self._node(config, external_id, server, address)] if server else []
        return ResourceObservation(
            ref=ref,
            state=state,
            raw_state=raw[:128],
            observed_at=datetime.now(UTC),
            expires_at=expires,
            lease_known=expires is not None,
            nodes=tuple(nodes),
            # One host holds one instance, so that instance is the lease's whole scope.
            scope_complete=lease_status == "ACTIVE"
            and server is not None
            and self._single_host(lease),
        )

    @staticmethod
    def _state(
        lease_status: str, server: dict[str, Any] | None, address: str | None
    ) -> Literal["pending", "ready", "failed", "terminated", "unknown"]:
        if lease_status in {"TERMINATED", "DELETED"}:
            return "terminated"
        if lease_status == "ERROR":
            return "failed"
        if lease_status in {
            "CREATING",
            "PENDING",
            "STARTING",
            "UPDATING",
            "TERMINATING",
            "DELETING",
        }:
            return "pending"
        if lease_status != "ACTIVE":
            return "unknown"
        server_status = str((server or {}).get("status") or "").upper()
        if server_status == "ERROR":
            return "failed"
        if (
            server is None
            or server_status == "BUILD"
            or (server_status == "ACTIVE" and not address)
        ):
            return "pending"
        return "ready" if server_status == "ACTIVE" else "unknown"

    @staticmethod
    def _node(
        config: ChameleonConfig, external_id: str, server: dict[str, Any], address: str | None
    ) -> NodeObservation:
        server_id = str(UUID(str(server["id"])))
        connection = None
        if (
            address
            and config.ssh_username
            and config.ssh_credential_ref
            and (config.ssh_known_hosts_ref or config.host_key_source == "registration")
        ):
            try:
                address = _SSH_ADDRESS.validate_python(address)
            except ValidationError:
                raise ProviderError(
                    "invalid_response", "Chameleon returned an invalid floating IP"
                ) from None
            connection = SshConnection(
                address=address,
                username=config.ssh_username,
                credential_ref=config.ssh_credential_ref,
                known_hosts_ref=config.ssh_known_hosts_ref
                if config.host_key_source == "known_hosts"
                else None,
            )
        return NodeObservation(
            provider_node_id=server_id,
            instance_identity=f"{external_id}:{server_id}",
            display_name=str(server.get("name") or server_id)[:128],
            connection=connection,
        )

    async def advance(
        self,
        ref: ResourceRef,
        *,
        registration: Callable[[], Awaitable[NodeRegistration]] | None = None,
        unconfirmed_since: datetime | None = None,
    ) -> bool:
        """Boot the instance once the lease starts, then give it the lease's floating IP.

        An instance create that went unanswered may still commit and appear
        later. Booting again would mint a new token, which voids the first
        node's, and put a second instance on the reservation, so no instance is
        booted until ``_BOOT_SETTLE`` has passed without one appearing.
        """
        config = ChameleonConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        if config.server_id or not config.host_reservation_id:
            return False
        session = await self._api.session(config.credential_ref)
        lease = await self._lease(session, config, external_id)
        if lease is None or str(lease.get("status") or "").upper() != "ACTIVE":
            return False
        server = await self._server(session, config, external_id)
        if server is None:
            if unconfirmed_since and datetime.now(UTC) - unconfirmed_since < _BOOT_SETTLE:
                return False
            await self._boot(session, config, external_id, registration)
            return True
        if str(server.get("status") or "").upper() != "ACTIVE":
            return False
        port_id = await self._port_id(session, str(server["id"]))
        floating = await self._floating_ip(session, config, port_id)
        if port_id is None or floating is None or floating.get("port_id") == port_id:
            return False
        floating_id = str(UUID(str(floating["id"])))
        await self._api.call(
            session,
            "network",
            "PUT",
            f"/v2.0/floatingips/{floating_id}",
            {"floatingip": {"port_id": port_id}},
        )
        return True

    async def _boot(
        self,
        session: Session,
        config: ChameleonConfig,
        external_id: str,
        registration: Callable[[], Awaitable[NodeRegistration]] | None,
    ) -> None:
        if not (config.image_id and config.flavor_id and config.network_id and config.name):
            raise ProviderError("invalid_configuration", "The lease's boot settings are missing")
        if config.host_key_source == "registration" and registration is None:
            raise ProviderError("registration_unavailable", "Node registration is not configured")
        keys: tuple[str, ...] = ()
        if config.ssh_credential_ref:
            private_key = await self._resolver.resolve(config.ssh_credential_ref)
            keys = (deployment_public_key(private_key),)
        # Minted last: a failure above leaves the previous token valid.
        minted = (
            await registration()
            if config.host_key_source == "registration" and registration
            else None
        )
        body = {
            "server": {
                "name": config.name,
                "imageRef": config.image_id,
                "flavorRef": config.flavor_id,
                "networks": [{"uuid": config.network_id}],
                "metadata": {_LEASE_METADATA: external_id},
                "user_data": user_data(config, minted, keys),
            },
            "os:scheduler_hints": {"reservation": config.host_reservation_id},
        }
        await self._api.call(session, "compute", "POST", "/servers", body)

    async def extend(self, ref: ResourceRef, request: ExtendRequest) -> ProviderReceipt:
        """Move the lease's end to the requested minute, then observe what Blazar kept."""
        config = ChameleonConfig.model_validate(ref.config)
        if request.target_expires_at.tzinfo is None:
            raise ProviderError("invalid_configuration", "Extension target must include a timezone")
        external_id = str(UUID(ref.external_id))
        session = await self._api.session(config.credential_ref)
        target = request.target_expires_at.astimezone(UTC).strftime(_BLAZAR_DATE)
        try:
            await self._api.call(
                session, "reservation", "PUT", f"/leases/{external_id}", {"end_date": target}
            )
        except ProviderError as exc:
            if exc.code == "result_unknown":
                return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
            raise
        try:
            observation = await self.inspect(ref)
        except ProviderError as exc:
            return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
        outcome: Literal["confirmed", "pending"] = (
            "confirmed"
            if observation.expires_at and request.granted_by(observation.expires_at)
            else "pending"
        )
        return ProviderReceipt(outcome=outcome, resource=ref, observation=observation)

    async def release(self, ref: ResourceRef, intent: OperationIntent) -> ProviderReceipt:
        """Delete the lease by its UUID; Blazar removes its instance and floating IP.

        Replaying the DELETE can affect only this UUID. A 404 confirms the lease
        gone only when the token is of the lease's own project; from any other,
        it may mean lost visibility and confirms nothing.
        """
        config = ChameleonConfig.model_validate(ref.config)
        external_id = str(UUID(ref.external_id))
        session = await self._api.session(config.credential_ref)
        try:
            response = await self._api.call(
                session, "reservation", "DELETE", f"/leases/{external_id}"
            )
        except ProviderError as exc:
            if exc.code == "not_found" and self._absence_proven(session, config):
                return ProviderReceipt(
                    outcome="confirmed", resource=ref, observation=self._gone(ref, "lease_absent")
                )
            if exc.code in {"result_unknown", "not_found"}:
                return ProviderReceipt(outcome="unknown", resource=ref, diagnostics=exc.diagnostics)
            raise
        # Chameleon's Blazar answers 200 with an empty object; upstream, 204.
        if response.status_code not in {200, 204}:
            return ProviderReceipt(outcome="unknown", resource=ref)
        return ProviderReceipt(
            outcome="confirmed",
            resource=ref,
            observation=self._gone(ref, "delete_acknowledged", response.status_code),
        )

    @staticmethod
    def _gone(ref: ResourceRef, raw_state: str, status: int | None = None) -> ResourceObservation:
        """The lease, its instance and its floating IP no longer exist."""
        return ResourceObservation(
            ref=ref,
            state="terminated",
            raw_state=raw_state,
            observed_at=datetime.now(UTC),
            provider_http_status=status,
            lease_known=True,
            scope_complete=True,
        )
