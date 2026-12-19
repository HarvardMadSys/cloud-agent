"""Assemble provider capabilities and their restricted administrator forms."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization

from cloud_agent.domain.chameleon import (
    CHAMELEON_SITES,
    DEFAULT_CHAMELEON_DURATION,
    DEFAULT_CHAMELEON_FLAVOR,
    DEFAULT_CHAMELEON_IMAGE,
    DEFAULT_CHAMELEON_NETWORK,
    DEFAULT_CHAMELEON_NODE_TYPES,
    DEFAULT_CHAMELEON_PUBLIC_NETWORK,
    DEFAULT_CHAMELEON_SSH_USER,
    MAX_CHAMELEON_DURATION,
)
from cloud_agent.domain.compute import (
    UNLOADABLE_HOST_KEY,
    ComputeRefusal,
    read_known_hosts,
    same_known_hosts,
)
from cloud_agent.providers.compute.chameleon import ChameleonProvider
from cloud_agent.providers.compute.chameleon_api import chameleon_site_url
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.compute_config import current_cloudlab_api_url
from cloud_agent.providers.compute.existing_ssh import ExistingSSHProvider

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    import httpx
    from cryptography.hazmat.primitives.asymmetric.types import PrivateKeyTypes

    from cloud_agent.ports.external.compute_provider import ComputeProvider, SecretResolver
    from cloud_agent.ports.external.host_bootstrap import SshTransport
    from cloud_agent.providers.compute.compute_config import ComputeConfiguration


@dataclass(frozen=True)
class ComputeProviderRegistration:
    """A vendor entry; application commands depend on declared capabilities."""

    id: str
    label: str
    provider: ComputeProvider
    fields: tuple[dict[str, Any], ...]
    ssh_credential_fields: tuple[str, str] | None = None
    connection_fields: tuple[dict[str, Any], ...] = ()
    secret_label: str = "API token"
    credential_kind: Literal["ssh_key", "api_token", "openstack_application_credential"] = (
        "api_token"
    )
    connection_probe: Callable[[str], Awaitable[None]] | None = None
    can_import: bool = False
    available: Callable[[], bool] | None = None

    def configuration(
        self,
        supplied: dict[str, Any],
        connection_id: str,
        ssh_connection_id: str | None,
        *,
        mode: str,
    ) -> dict[str, Any]:
        """Inject credential references from authorized connection selections."""
        allowed = {field["key"] for field in self.fields}
        if set(supplied) - allowed:
            raise ComputeRefusal(
                "invalid_configuration", "Unsupported provider configuration field.", status=422
            )
        result = {**supplied, "credential_ref": connection_id}
        if not ssh_connection_id:
            for field in self.fields:
                if field.get("deployment_only"):
                    result.pop(field["key"], None)
        if self.ssh_credential_fields is not None:
            if ssh_connection_id:
                private, known = self.ssh_credential_fields
                result[private] = ssh_connection_id
                result["host_key_source"] = self._host_key_source(supplied, mode)
                if result["host_key_source"] == "known_hosts":
                    result[known] = f"{ssh_connection_id}:known_hosts"
        elif self.credential_kind == "ssh_key":
            result["known_hosts_ref"] = f"{connection_id}:known_hosts"
        return result

    def _host_key_source(self, supplied: dict[str, Any], mode: str) -> str:
        """How the deployment connection checks the node's SSH host key.

        Setup sends the Host's enrollment token, Sandbox Manager token and
        tunnel keys over this connection, so every choice checks the key:
        against the verified keys saved on the SSH key, or against the key the
        node registers at first boot. The form's default applies in the modes
        the form offers the choice for; any other mode uses the saved keys.
        """
        default = "known_hosts"
        for field in self.fields:
            if field["key"] == "host_key_source" and mode in field.get("modes", (mode,)):
                default = field.get("default", default)
        source = supplied.get("host_key_source", default)
        if source not in {"known_hosts", "registration"}:
            raise ComputeRefusal(
                "host_key_check_required",
                "SSH host-key checking cannot be turned off, because setup sends the Host's "
                "credentials over this connection. Choose Registered by the node at first "
                "boot, or save the node's verified host keys on the SSH key.",
                status=422,
            )
        return str(source)

    def catalog(self, defaults: dict[str, Any] | None = None) -> dict[str, Any]:
        """Describe supported operations without code or credentials in the form."""
        capabilities = self.provider.capabilities()
        effective = defaults or {}
        fields = tuple(
            {
                **field,
                **({"default": effective[field["key"]]} if field["key"] in effective else {}),
            }
            for field in self.fields
        )
        return {
            "id": self.id,
            "label": self.label,
            "modes": capabilities.acquisition_modes,
            "capabilities": {
                "extend": capabilities.can_extend,
                "release": capabilities.can_release,
                "import": self.can_import,
            },
            "fields": fields,
            "connection_fields": self.connection_fields,
            "secret_label": self.secret_label,
            "requires_ssh_connection": self.ssh_credential_fields is not None,
        }

    def validate_secret(
        self,
        configuration: dict[str, Any],
        secret: str,
        *,
        saved_configuration: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate write-only material without logging or returning its contents.

        An SSH key's public half is not secret: it is derived from the private
        key and kept beside it, so an administrator can install it on a machine.
        One sent in is ignored.

        A verified host-key list holding a line OpenSSH skips, or a key Cloud
        Agent can't load, is refused, unless it holds the lines already saved in
        ``saved_configuration``, the credential's saved configuration: a key
        saved before saving refused such lines can still be checked and renamed,
        and it shows the line as one OpenSSH can't read.
        """
        if self.credential_kind == "openstack_application_credential":
            return _openstack_application_credential(configuration, secret)
        if self.credential_kind == "api_token":
            if configuration or not secret.strip() or any(ch in secret for ch in "\r\n"):
                raise ComputeRefusal(
                    "invalid_credential",
                    "API token or connection configuration is invalid.",
                    status=422,
                )
            return {}
        if set(configuration) - {"known_hosts", "public_key"}:
            raise ComputeRefusal(
                "invalid_configuration",
                "Only verified SSH host keys belong in this connection.",
                status=422,
            )
        known = configuration.get("known_hosts", "")
        if not isinstance(known, str) or len(known) > 65536:
            raise ComputeRefusal("invalid_host_keys", "SSH host-key list is invalid.", status=422)
        # OpenSSH skips a line it cannot read, so that line would verify no machine.
        _, skipped = read_known_hosts(known)
        saved = (saved_configuration or {}).get("known_hosts")
        if skipped and not (isinstance(saved, str) and same_known_hosts(known, saved)):
            raise ComputeRefusal("invalid_host_keys", _skipped_host_keys(skipped), status=422)
        try:
            try:
                private_key: PrivateKeyTypes = serialization.load_ssh_private_key(
                    secret.encode(), password=None
                )
            except ValueError:
                private_key = serialization.load_pem_private_key(secret.encode(), password=None)
            public_key = (
                private_key.public_key()
                .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
                .decode()
            )
        except (ValueError, TypeError, UnsupportedAlgorithm):
            raise ComputeRefusal(
                "invalid_ssh_key",
                "Provide a supported private key without a passphrase.",
                status=422,
            ) from None
        return {"known_hosts": known, "public_key": public_key}

    async def validate_connection(self, reference: str, configuration: dict[str, Any]) -> None:
        """Check API access without allocating a machine.

        An SSH key needs no probe: ``validate_secret`` has already loaded it.
        Its host keys are optional here, because each use that connects with
        them refuses a key without them: an existing server, Server setup, and a
        node whose host keys are not registered. A node that registers its own
        host keys at first boot needs none, as every auto-scaled node does.
        """
        if self.connection_probe is not None:
            await self.connection_probe(reference)


def _skipped_host_keys(skipped: list[tuple[int, str]]) -> str:
    """Name the verified host-key lines saving refuses, and why, so they can be fixed.

    Each is a line OpenSSH skips, except a key Cloud Agent can't load, which
    OpenSSH may read: a message naming one does not say OpenSSH skips it.
    """
    count = len(skipped)
    openssh = all(reason != UNLOADABLE_HOST_KEY for _, reason in skipped)
    lines = f"line {skipped[0][0]}" if count == 1 else f"{count} lines"
    head = (
        f"OpenSSH can't read {lines} of the verified SSH host keys, "
        f"so it would skip {'it' if count == 1 else 'them'}"
        if openssh
        else f"{lines[0].upper()}{lines[1:]} of the verified SSH host keys can't be saved"
    )
    if count == 1:
        return f"{head}: {skipped[0][1]}."
    shown = " ".join(f"Line {number}: {reason}." for number, reason in skipped[:3])
    more = count - 3
    verb = "read" if openssh else "saved"
    rest = (
        f" {more} more {'line' if more == 1 else 'lines'} can't be {verb} either."
        if more > 0
        else ""
    )
    return f"{head}. {shown}{rest}"


def _openstack_application_credential(configuration: dict[str, Any], secret: str) -> dict[str, Any]:
    """Keep an OpenStack site and application credential ID beside the write-only secret.

    The site's identity URL decides where the secret is sent, so it must be
    one of the Chameleon sites the provider supports.
    """
    if set(configuration) != {"auth_url", "application_credential_id"}:
        raise ComputeRefusal(
            "invalid_configuration",
            "Choose the site and enter the application credential ID.",
            status=422,
        )
    auth_url = configuration["auth_url"]
    credential_id = configuration["application_credential_id"]
    if not isinstance(auth_url, str) or not chameleon_site_url(auth_url):
        raise ComputeRefusal(
            "invalid_configuration",
            "Choose CHI@TACC or CHI@UC; other sites are not supported.",
            status=422,
        )
    if not isinstance(credential_id, str) or not re.fullmatch(
        r"[A-Za-z0-9_-]{1,64}", credential_id.strip()
    ):
        raise ComputeRefusal(
            "invalid_credential", "The application credential ID is invalid.", status=422
        )
    if not secret.strip() or len(secret) > 4096 or any(ch in secret for ch in "\r\n"):
        raise ComputeRefusal(
            "invalid_credential", "The application credential secret is invalid.", status=422
        )
    return {
        "auth_url": chameleon_site_url(auth_url),
        "application_credential_id": credential_id.strip(),
    }


class ComputeProviderRegistry:
    """Resolve configured children without provider branches in Host operations."""

    def __init__(self, entries: list[ComputeProviderRegistration]) -> None:
        self._entries = {entry.id: entry for entry in entries}

    @property
    def entries(self) -> dict[str, ComputeProviderRegistration]:
        """Current provider availability, including endpoints enabled after startup."""
        return {
            key: entry
            for key, entry in self._entries.items()
            if entry.available is None or entry.available()
        }

    def get(self, provider_id: str) -> ComputeProviderRegistration:
        """Refuse a missing implementation or an unconfigured cloud endpoint."""
        entry = self.entries.get(provider_id)
        if entry is None:
            raise ComputeRefusal(
                "provider_unavailable", "This provider is not configured on the control plane."
            )
        return entry


def build_registry(
    configuration: ComputeConfiguration,
    *,
    resolver: SecretResolver,
    transport: SshTransport,
    client: httpx.AsyncClient | None = None,
) -> ComputeProviderRegistry:
    """Register only working adapters; future vendors add one entry here.

    ``client`` is the control plane's shared pool. Without one, CloudLab opens
    a connection, and a TLS handshake, for every request it sends.
    """
    entries = [
        ComputeProviderRegistration(
            id="existing_ssh",
            label="Existing SSH server",
            provider=ExistingSSHProvider(transport),
            secret_label="SSH private key",
            credential_kind="ssh_key",
            fields=(
                {
                    "key": "address",
                    "label": "SSH address",
                    "type": "text",
                    "required": True,
                    "section": "access",
                },
                {
                    "key": "port",
                    "label": "SSH port",
                    "type": "number",
                    "section": "access",
                    "default": 22,
                    "min": 1,
                    "max": 65535,
                },
                {
                    "key": "username",
                    "label": "SSH user",
                    "type": "text",
                    "required": True,
                    "section": "access",
                },
            ),
            connection_fields=(
                {
                    "key": "known_hosts",
                    "label": "Verified SSH host keys",
                    "type": "textarea",
                    "description": "One known_hosts line per host key, such as 203.0.113.7 ssh-ed25519 AAAA…, for each machine this key signs in to that does not register its own: the control-plane machine for Server setup, and a machine you already have. Confirm each on the machine itself (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub): ssh-keyscan alone does not prove whose key it is. Unknown keys are never accepted automatically.",
                },
            ),
        )
    ]
    if configuration.admin_settings or configuration.cloudlab_api_url:
        endpoint = (
            (lambda: current_cloudlab_api_url(configuration))
            if configuration.admin_settings
            else configuration.cloudlab_api_url
        )
        cloudlab = CloudLabProvider(api_url=endpoint, resolver=resolver, client=client)
        entries.append(
            ComputeProviderRegistration(
                id="cloudlab",
                label="CloudLab",
                provider=cloudlab,
                available=(
                    (lambda: bool(current_cloudlab_api_url(configuration)))
                    if configuration.admin_settings
                    else None
                ),
                connection_probe=cloudlab.validate_connection,
                can_import=True,
                ssh_credential_fields=("ssh_credential_ref", "ssh_known_hosts_ref"),
                # A "setting" field is set once under CloudLab defaults in
                # Settings → Compute: Add server shows it and sends none, and a
                # request that leaves it out takes the saved value.
                fields=(
                    {
                        "key": "project",
                        "setting": True,
                        "label": "CloudLab project",
                        "type": "text",
                        "required": True,
                        "description": "Project that will own this experiment.",
                    },
                    {
                        "key": "external_id",
                        "label": "Experiment UUID",
                        "type": "text",
                        "required": True,
                        "modes": ["attach"],
                    },
                    {
                        "key": "name",
                        "label": "CloudLab experiment name",
                        "description": "Up to 16 characters. Generated automatically if left blank.",
                        "max_length": 16,
                        "type": "text",
                        "advanced": True,
                        "modes": ["provision"],
                    },
                    {
                        "key": "profile_project",
                        "setting": True,
                        "label": "Template project",
                        "section": "template",
                        "description": "Project that publishes the CloudLab profile.",
                        "type": "text",
                        "required": True,
                        "modes": ["provision"],
                    },
                    {
                        "key": "profile_name",
                        "setting": True,
                        "label": "Template name",
                        "section": "template",
                        "description": "Name of the CloudLab profile to use.",
                        "type": "text",
                        "required": True,
                        "modes": ["provision"],
                    },
                    {
                        "key": "duration",
                        "label": "Initial duration (hours)",
                        "type": "number",
                        "default": 4,
                        "min": 1,
                        "max": 168,
                        "modes": ["provision"],
                    },
                    {
                        "key": "bindings",
                        "label": "Profile parameters",
                        "type": "json",
                        "advanced": True,
                        "default": {},
                        "modes": ["provision"],
                    },
                    {
                        "key": "node_types",
                        "setting": True,
                        "label": "Preferred node types",
                        "type": "string_list",
                        "description": "Try these types from top to bottom when capacity is unavailable. An explicit node type in profile parameters takes precedence. Leave empty to use the profile's choice.",
                        "modes": ["provision"],
                    },
                    {
                        "key": "node_type_binding",
                        "setting": True,
                        "label": "Node type parameter",
                        "type": "text",
                        "default": "phystype",
                        "max_length": 64,
                        "advanced": True,
                        "modes": ["provision"],
                    },
                    {"key": "group", "label": "Project group", "type": "text", "advanced": True},
                    {
                        "key": "ssh_username",
                        "setting": True,
                        "label": "CloudLab SSH user",
                        "section": "access",
                        "type": "text",
                        "required": True,
                        "deployment_only": True,
                    },
                    {
                        "key": "ssh_public_key",
                        "setting": True,
                        "label": "SSH public key",
                        "section": "access",
                        "type": "textarea",
                        "description": (
                            "Leave blank to install the server's SSH key for the "
                            "CloudLab SSH user on each new experiment. CloudLab installs "
                            "only one extra key, so a key here replaces it, and the "
                            "server's SSH key must then be on the CloudLab account."
                        ),
                        "deployment_only": True,
                        "modes": ["provision"],
                        "max_length": 8192,
                    },
                    {
                        "key": "host_key_source",
                        "label": "SSH host-key checking",
                        "section": "access",
                        "type": "select",
                        # Experiments this control plane creates register their
                        # keys; an attached one is checked against the saved keys.
                        "default": "registration",
                        "options": [
                            {
                                "value": "registration",
                                "label": "Registered by the node at first boot",
                            },
                            {
                                "value": "known_hosts",
                                "label": "Verified keys saved on the SSH key",
                            },
                        ],
                        "description": "Registration needs the Cloud Agent profile (deploy/cloudlab/cloud-agent-node.py) and a public HTTPS control-plane address, and pins each new node's key. Otherwise add each node's verified host key to the SSH key. Setup sends Host credentials over this connection, so the check cannot be turned off.",
                        "advanced": True,
                        "deployment_only": True,
                        "modes": ["provision"],
                    },
                ),
            )
        )
    entries.append(_chameleon_registration(resolver, client))
    return ComputeProviderRegistry(entries)


def _chameleon_registration(
    resolver: SecretResolver, client: httpx.AsyncClient | None
) -> ComputeProviderRegistration:
    """Chameleon needs no deployment setting: each account names its own site."""
    chameleon = ChameleonProvider(resolver=resolver, client=client)
    return ComputeProviderRegistration(
        id="chameleon",
        label="Chameleon",
        provider=chameleon,
        connection_probe=chameleon.validate_connection,
        can_import=True,
        secret_label="Application credential secret",
        credential_kind="openstack_application_credential",
        ssh_credential_fields=("ssh_credential_ref", "ssh_known_hosts_ref"),
        connection_fields=(
            {
                "key": "auth_url",
                "label": "Chameleon site",
                "type": "select",
                "required": True,
                "default": CHAMELEON_SITES[0][1],
                "options": [{"value": url, "label": site} for site, url in CHAMELEON_SITES],
                "description": "The site where the application credential was created; it "
                "authenticates only there.",
            },
            {
                "key": "application_credential_id",
                "label": "Application credential ID",
                "type": "text",
                "required": True,
                "description": "Create one under Identity → Application Credentials at the site, with "
                "Unrestricted checked: Blazar needs it to create leases.",
            },
        ),
        # As CloudLab's: a "setting" field is set under Chameleon defaults in
        # Settings → Compute, and Add server shows it and sends none.
        fields=(
            {
                "key": "external_id",
                "label": "Lease UUID",
                "type": "text",
                "required": True,
                "modes": ["attach"],
            },
            {
                "key": "server_id",
                "label": "Instance UUID",
                "type": "text",
                "required": True,
                "modes": ["attach"],
            },
            {
                "key": "name",
                "label": "Lease name",
                "description": "Unique within the project. Generated automatically if left blank.",
                "max_length": 64,
                "type": "text",
                "advanced": True,
                "modes": ["provision"],
            },
            {
                "key": "duration",
                "label": "Initial duration (hours)",
                "type": "number",
                "default": DEFAULT_CHAMELEON_DURATION,
                "min": 1,
                "max": MAX_CHAMELEON_DURATION,
                "modes": ["provision"],
            },
            {
                "key": "node_types",
                "setting": True,
                "label": "Preferred node types",
                "type": "string_list",
                "default": list(DEFAULT_CHAMELEON_NODE_TYPES),
                "description": "Reserve the first type with a node free for the whole lease. "
                "Leave empty to take any bare-metal node.",
                "modes": ["provision"],
            },
            {
                "key": "image",
                "setting": True,
                "label": "Image",
                "type": "text",
                "default": DEFAULT_CHAMELEON_IMAGE,
                "advanced": True,
                "modes": ["provision"],
            },
            {
                "key": "flavor",
                "setting": True,
                "label": "Flavor",
                "type": "text",
                "default": DEFAULT_CHAMELEON_FLAVOR,
                "advanced": True,
                "modes": ["provision"],
            },
            {
                "key": "network",
                "setting": True,
                "label": "Network",
                "type": "text",
                "default": DEFAULT_CHAMELEON_NETWORK,
                "advanced": True,
                "modes": ["provision"],
            },
            {
                "key": "public_network",
                "setting": True,
                "label": "Public network",
                "description": "The network the lease reserves a floating IP on.",
                "type": "text",
                "default": DEFAULT_CHAMELEON_PUBLIC_NETWORK,
                "advanced": True,
                "modes": ["provision"],
            },
            {
                "key": "ssh_username",
                "setting": True,
                "label": "SSH user",
                "section": "access",
                "type": "text",
                "required": True,
                "default": DEFAULT_CHAMELEON_SSH_USER,
                "deployment_only": True,
            },
            {
                "key": "ssh_public_key",
                "setting": True,
                "label": "SSH public key",
                "section": "access",
                "type": "textarea",
                "description": "An extra key for the SSH user on new nodes, for example "
                "your own. The server's SSH key is always installed.",
                "deployment_only": True,
                "modes": ["provision"],
                "max_length": 8192,
            },
            {
                "key": "host_key_source",
                "label": "SSH host-key checking",
                "section": "access",
                "type": "select",
                "default": "registration",
                "options": [
                    {"value": "registration", "label": "Registered by the node at first boot"},
                    {"value": "known_hosts", "label": "Verified keys saved on the SSH key"},
                ],
                "description": "Registration needs a public HTTPS control-plane address and pins "
                "each new node's key. Setup sends Host credentials over this connection, so the "
                "check cannot be turned off.",
                "advanced": True,
                "deployment_only": True,
                "modes": ["provision"],
            },
        ),
    )
