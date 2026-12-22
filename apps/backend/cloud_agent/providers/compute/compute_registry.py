"""Assemble provider capabilities and their restricted administrator forms."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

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
    provisioned_storage_path,
    read_known_hosts,
    same_known_hosts,
)
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.chameleon import ChameleonProvider
from cloud_agent.providers.compute.chameleon_api import chameleon_site_url
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.compute_config import current_cloudlab_api_url
from cloud_agent.providers.compute.existing_ssh import ExistingSSHProvider
from cloud_agent.providers.compute.ssh import server_public_key

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    import httpx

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
    available: Callable[[], bool] = lambda: True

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

        Setup sends the Host's credentials over this connection, so every choice
        checks the key. The form's default applies in the modes that offer the
        choice; any other mode uses the saved keys.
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
        fields = tuple(
            {**field, "default": defaults[field["key"]]}
            if defaults and field["key"] in defaults
            else field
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
            # Where a server this provider creates keeps sandboxes; Add server
            # shows it and does not ask.
            "provision_storage_path": provisioned_storage_path(self.id),
        }

    def validate_secret(
        self,
        configuration: dict[str, Any],
        secret: str,
        *,
        saved_configuration: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Validate write-only material without logging or returning its contents.

        An SSH key's public half is derived here and kept beside the private
        key; one sent in is ignored. A verified host-key list holding a line
        OpenSSH skips, or a key Cloud Agent can't load, is refused, unless
        ``saved_configuration`` already holds the same lines: that key can still
        be checked and renamed.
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
            public_key = server_public_key(secret)
        except ProviderError:
            raise ComputeRefusal(
                "invalid_ssh_key",
                "Provide a supported private key without a passphrase.",
                status=422,
            ) from None
        return {"known_hosts": known, "public_key": public_key}

    async def validate_connection(self, reference: str, configuration: dict[str, Any]) -> None:
        """Check API access without allocating a machine.

        An SSH key needs no probe: ``validate_secret`` has already loaded it,
        and each use that needs its verified host keys refuses a key without them.
        """
        if self.connection_probe is not None:
            await self.connection_probe(reference)


def _skipped_host_keys(skipped: list[tuple[int, str]]) -> str:
    """Name the verified host-key lines saving refuses, and why.

    Each is a line OpenSSH skips, except a key Cloud Agent can't load, which
    OpenSSH may read.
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
    """Keep an OpenStack site and application credential ID beside the write-only secret."""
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
        return {key: entry for key, entry in self._entries.items() if entry.available()}

    def get(self, provider_id: str) -> ComputeProviderRegistration:
        """Refuse a missing implementation or an unconfigured cloud endpoint."""
        entry = self.entries.get(provider_id)
        if entry is None:
            raise ComputeRefusal(
                "provider_unavailable", "This provider is not configured on the control plane."
            )
        return entry


def _field(key: str, label: str, kind: str = "text", **options: Any) -> dict[str, Any]:
    return {"key": key, "label": label, "type": kind, **options}


def _provisioned(key: str, label: str, kind: str = "text", **options: Any) -> dict[str, Any]:
    return _field(key, label, kind, modes=["provision"], **options)


def _host_key_source(description: str) -> dict[str, Any]:
    """How the deployment connection checks the node's SSH host key.

    Setup sends the Host's credentials over this connection, so every choice
    checks the key. The form's default applies in the modes that offer the
    choice; any other mode uses the saved keys.
    """
    return _provisioned(
        "host_key_source",
        "SSH host-key checking",
        "select",
        section="access",
        default="registration",
        options=[
            {"value": "registration", "label": "Registered by the node at first boot"},
            {"value": "known_hosts", "label": "Verified keys saved on the SSH key"},
        ],
        description=description,
        advanced=True,
        deployment_only=True,
    )


def build_registry(
    configuration: ComputeConfiguration,
    *,
    resolver: SecretResolver,
    transport: SshTransport,
    client: httpx.AsyncClient | None = None,
) -> ComputeProviderRegistry:
    """Register only working adapters; ``client`` is the control plane's shared pool."""
    return ComputeProviderRegistry(
        [
            _existing_ssh_registration(transport),
            _cloudlab_registration(configuration, resolver, client),
            _chameleon_registration(resolver, client),
        ]
    )


def _existing_ssh_registration(transport: SshTransport) -> ComputeProviderRegistration:
    return ComputeProviderRegistration(
        id="existing_ssh",
        label="Existing SSH server",
        provider=ExistingSSHProvider(transport),
        secret_label="SSH private key",
        credential_kind="ssh_key",
        fields=(
            _field("address", "SSH address", required=True, section="access"),
            _field("port", "SSH port", "number", section="access", default=22, min=1, max=65535),
            _field("username", "SSH user", required=True, section="access"),
        ),
        connection_fields=(
            _field(
                "known_hosts",
                "Verified SSH host keys",
                "textarea",
                description="One known_hosts line per host key, such as 203.0.113.7 ssh-ed25519 "
                "AAAA…, for each machine this key signs in to that does not register its own: the "
                "control-plane machine for Server setup, and a machine you already have. Confirm "
                "each on the machine itself (ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub): "
                "ssh-keyscan alone does not prove whose key it is. Unknown keys are never accepted "
                "automatically.",
            ),
        ),
    )


# In both clouds' forms a "setting" field is set once under the provider's
# defaults in Settings → Compute: Add server shows it and sends none, and a
# request that leaves it out takes the saved value.


def _cloudlab_registration(
    configuration: ComputeConfiguration,
    resolver: SecretResolver,
    client: httpx.AsyncClient | None,
) -> ComputeProviderRegistration:
    cloudlab = CloudLabProvider(
        api_url=lambda: current_cloudlab_api_url(configuration), resolver=resolver, client=client
    )
    return ComputeProviderRegistration(
        id="cloudlab",
        label="CloudLab",
        provider=cloudlab,
        available=lambda: bool(current_cloudlab_api_url(configuration)),
        connection_probe=cloudlab.validate_connection,
        can_import=True,
        ssh_credential_fields=("ssh_credential_ref", "ssh_known_hosts_ref"),
        fields=(
            _field(
                "project",
                "CloudLab project",
                setting=True,
                required=True,
                description="Project that will own this experiment.",
            ),
            _field("external_id", "Experiment UUID", required=True, modes=["attach"]),
            _provisioned(
                "name",
                "CloudLab experiment name",
                description="Up to 16 characters. Generated automatically if left blank.",
                max_length=16,
                advanced=True,
            ),
            _provisioned(
                "profile_project",
                "Template project",
                setting=True,
                section="template",
                description="Project that publishes the CloudLab profile.",
                required=True,
            ),
            _provisioned(
                "profile_name",
                "Template name",
                setting=True,
                section="template",
                description="Name of the CloudLab profile to use.",
                required=True,
            ),
            _provisioned(
                "duration", "Initial duration (hours)", "number", default=4, min=1, max=168
            ),
            _provisioned("bindings", "Profile parameters", "json", advanced=True, default={}),
            _provisioned(
                "node_types",
                "Preferred node types",
                "string_list",
                setting=True,
                description="Try these types from top to bottom when capacity is unavailable. An "
                "explicit node type in profile parameters takes precedence. Leave empty to use the "
                "profile's choice.",
            ),
            _provisioned(
                "node_type_binding",
                "Node type parameter",
                setting=True,
                default="phystype",
                max_length=64,
                advanced=True,
            ),
            _field("group", "Project group", advanced=True),
            _field(
                "ssh_username",
                "CloudLab SSH user",
                setting=True,
                section="access",
                required=True,
                deployment_only=True,
            ),
            _host_key_source(
                "Registration needs the Cloud Agent profile (deploy/cloudlab/cloud-agent-node.py) "
                "and a public HTTPS control-plane address, and pins each new node's key. Otherwise "
                "add each node's verified host key to the SSH key. Setup sends Host credentials "
                "over this connection, so the check cannot be turned off."
            ),
        ),
    )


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
            _field(
                "auth_url",
                "Chameleon site",
                "select",
                required=True,
                default=CHAMELEON_SITES[0][1],
                options=[{"value": url, "label": site} for site, url in CHAMELEON_SITES],
                description="The site where the application credential was created; it "
                "authenticates only there.",
            ),
            _field(
                "application_credential_id",
                "Application credential ID",
                required=True,
                description="Create one under Identity → Application Credentials at the site, with "
                "Unrestricted checked: Blazar needs it to create leases.",
            ),
        ),
        fields=(
            _field("external_id", "Lease UUID", required=True, modes=["attach"]),
            _field("server_id", "Instance UUID", required=True, modes=["attach"]),
            _provisioned(
                "name",
                "Lease name",
                description="Unique within the project. Generated automatically if left blank.",
                max_length=64,
                advanced=True,
            ),
            _provisioned(
                "duration",
                "Initial duration (hours)",
                "number",
                default=DEFAULT_CHAMELEON_DURATION,
                min=1,
                max=MAX_CHAMELEON_DURATION,
            ),
            _provisioned(
                "node_types",
                "Preferred node types",
                "string_list",
                setting=True,
                default=list(DEFAULT_CHAMELEON_NODE_TYPES),
                description="Reserve the first type with a node free for the whole lease. "
                "Leave empty to take any bare-metal node.",
            ),
            _provisioned(
                "image", "Image", setting=True, default=DEFAULT_CHAMELEON_IMAGE, advanced=True
            ),
            _provisioned(
                "flavor", "Flavor", setting=True, default=DEFAULT_CHAMELEON_FLAVOR, advanced=True
            ),
            _provisioned(
                "network",
                "Network",
                setting=True,
                default=DEFAULT_CHAMELEON_NETWORK,
                advanced=True,
            ),
            _provisioned(
                "public_network",
                "Public network",
                setting=True,
                description="The network the lease reserves a floating IP on.",
                default=DEFAULT_CHAMELEON_PUBLIC_NETWORK,
                advanced=True,
            ),
            _field(
                "ssh_username",
                "SSH user",
                setting=True,
                section="access",
                required=True,
                default=DEFAULT_CHAMELEON_SSH_USER,
                deployment_only=True,
            ),
            _host_key_source(
                "Registration needs a public HTTPS control-plane address and pins each new node's "
                "key. Setup sends Host credentials over this connection, so the check cannot be "
                "turned off."
            ),
        ),
    )
