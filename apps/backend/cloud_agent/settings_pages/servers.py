"""Settings → Servers: how servers are added, and how they are reached."""

from __future__ import annotations

import ipaddress

from cloud_agent.domain.compute_forms import CHAMELEON, CLOUDLAB, SERVER_SETUP, SSH_KEY
from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage, web_url
from cloud_agent_shared.host_settings import Consequence


def _package_registry_url(value: str) -> bool:
    """Empty, or an HTTPS registry; plain HTTP only to this machine or a private name.

    A package's integrity hash comes from the same registry.
    """
    if not value:
        return True
    parsed = web_url(value)
    if parsed is None or parsed.query:
        return False
    return parsed.scheme == "https" or _private_host(parsed.hostname or "")


def _private_host(host: str) -> bool:
    """Whether plain HTTP to ``host`` stays on this machine or a private network.

    That is loopback, or a single-label name such as a Compose service, which public DNS cannot
    answer.
    """
    host = host.lower().rstrip(".")
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return bool(host) and "." not in host


_NODE_TYPES = "Use names such as c6525-25g, separated by commas."
_CHAMELEON_NAME = "Use the name as Chameleon shows it."
#: What the forms of both clouds called these before.
_FIRST_LEASE = "Initial duration (hours)"
_PREFERRED = "Preferred node types (top to bottom)"
_FIRST_LEASE_ONLY = Consequence(
    "Only the first lease of a new server has this length.", when="changed"
)

PAGE = SettingsPage(
    key="servers",
    title="Servers",
    section="Infrastructure",
    groups=(
        SettingGroup(
            "New servers",
            (
                Setting(
                    SSH_KEY,
                    "SSH key",
                    document="compute",
                    default="",
                    refers_to="ssh-key",
                    applies_to="New servers",
                    description=(
                        "Every new server and this node sign in with this key. Servers already "
                        "added keep theirs."
                    ),
                ),
                SERVER_SETUP.setting("slots", "Servers prepared for"),
                SERVER_SETUP.setting(
                    "chat_network_pool",
                    "Sandbox networks",
                    description="Must not overlap your host or site networks.",
                    hint="Use a private IPv4 network of /29 or larger, such as 10.200.0.0/16.",
                ),
                SERVER_SETUP.setting(
                    "dns_server", "DNS server", hint="Use a reachable IPv4 address."
                ),
                SERVER_SETUP.setting(
                    "protected_cidrs",
                    "Blocked networks",
                    description="Sandboxes cannot reach these.",
                    hint="Use IPv4 networks such as 10.0.0.0/8.",
                ),
            ),
        ),
        SettingGroup(
            "Control plane server",
            (
                SERVER_SETUP.setting(
                    "control.username",
                    "SSH user",
                    description="Needs sudo without a password.",
                    hint="Use an account name without spaces.",
                ),
                SERVER_SETUP.setting(
                    "control.address", "SSH address", hint="Use a host name or an IP address."
                ),
                SERVER_SETUP.setting("control.port", "SSH port"),
            ),
        ),
        SettingGroup(
            "CloudLab",
            (
                Setting(
                    "compute.cloudlab_api_url",
                    "API address",
                    former_label="CloudLab API URL",
                    default="",
                    url=True,
                    https_only=True,
                    env="AGENT_CLOUDLAB_API_URL",
                    description=(
                        "CloudLab's Portal API, https://boss.emulab.net:43794, not its web address. "
                        "Empty turns CloudLab off. After a change, enter the tokens again."
                    ),
                    guide="operations-compute.md#the-cloudlab-api-endpoint",
                    consequence=Consequence(count="cloudlab_accounts", when="set"),
                ),
                CLOUDLAB.setting("project", "Project"),
                CLOUDLAB.setting(
                    "duration",
                    "Lease length",
                    former_label=_FIRST_LEASE,
                    unit="hours",
                    consequence=_FIRST_LEASE_ONLY,
                    costs=True,
                ),
                CLOUDLAB.setting(
                    "node_types",
                    "Node types, in order",
                    former_label=_PREFERRED,
                    description=(
                        "A new server takes the first type with a free node. Empty leaves the "
                        "type to the template."
                    ),
                    empty="The type of the template",
                    hint=_NODE_TYPES,
                    costs=True,
                ),
                CLOUDLAB.setting(
                    "profile_project",
                    "Template project",
                    description="The project that publishes the CloudLab profile.",
                ),
                CLOUDLAB.setting(
                    "profile_name",
                    "Template name",
                    description="The name of the CloudLab profile that a new server starts from.",
                ),
                CLOUDLAB.setting(
                    "node_type_binding",
                    "Node type parameter",
                    former_label="Node type profile parameter",
                    description=(
                        "The template's parameter that selects the hardware, usually phystype."
                    ),
                    hint="Use letters, digits and underscores.",
                ),
                CLOUDLAB.setting(
                    "ssh_username", "SSH user", hint="Use an account name without spaces."
                ),
            ),
        ),
        SettingGroup(
            "Chameleon",
            (
                CHAMELEON.setting(
                    "duration",
                    "Lease length",
                    former_label=_FIRST_LEASE,
                    unit="hours",
                    description="Chameleon extends a lease only within 48 hours of its end.",
                    consequence=_FIRST_LEASE_ONLY,
                    costs=True,
                ),
                CHAMELEON.setting(
                    "node_types",
                    "Node types, in order",
                    former_label=_PREFERRED,
                    description=(
                        "A lease takes the first type with a node free for its whole length. "
                        "Empty takes any type."
                    ),
                    empty="Any type",
                    hint=_NODE_TYPES,
                    costs=True,
                ),
                CHAMELEON.setting("image", "Image", hint=_CHAMELEON_NAME),
                CHAMELEON.setting("flavor", "Flavor", hint=_CHAMELEON_NAME, costs=True),
                CHAMELEON.setting("network", "Network", hint=_CHAMELEON_NAME),
                CHAMELEON.setting("public_network", "Floating IP network", hint=_CHAMELEON_NAME),
                CHAMELEON.setting(
                    "ssh_username",
                    "SSH user",
                    description="cc on Chameleon's own images.",
                    hint="Use an account name without spaces.",
                ),
            ),
        ),
        SettingGroup(
            "Agent packages",
            (
                Setting(
                    "runtime_registry_url",
                    "Package registry",
                    former_label="Agent package registry",
                    search_words="registry.npmjs.org",
                    default="",
                    check=_package_registry_url,
                    hint=(
                        "Use an https:// address, or http:// to this machine or a private service "
                        "name."
                    ),
                    env="AGENT_RUNTIME_REGISTRY_URL",
                    description=(
                        "The npm registry agent versions come from; empty uses the public one. "
                        "Servers download from it after their next heartbeat."
                    ),
                    guide="configuration.md#behaviour-switches-read-by-the-control-plane",
                ),
            ),
        ),
        SettingGroup(
            "Connection to servers",
            (
                Setting(
                    "compute.registration_url",
                    "Registration address",
                    former_label="Compute node registration URL",
                    default="",
                    url=True,
                    https_only=True,
                    env="AGENT_COMPUTE_REGISTRATION_URL",
                ),
                Setting(
                    "compute.poll_seconds",
                    "Check servers every",
                    former_label="Compute scheduling interval (seconds)",
                    default=30,
                    minimum=5,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "compute.observation_seconds",
                    "Read cloud leases every",
                    former_label="Compute observation interval (seconds)",
                    default=120,
                    minimum=30,
                    maximum=300,
                    unit="seconds",
                ),
                Setting(
                    "sandbox_manager_url_allowed_hosts",
                    "Allowed sandbox manager addresses",
                    former_label="Sandbox manager host allowlist",
                    default="",
                    comma_separated=True,
                    env="AGENT_SANDBOX_MANAGER_URL_ALLOWED_HOSTS",
                    description=(
                        "Hosts, or scheme://host:port origins, that a server may name as its "
                        "sandbox manager's address. Comma-separated; empty allows any host."
                    ),
                    guide="configuration.md#sandbox-manager-runtime-and-reporting",
                ),
            ),
            advanced=True,
        ),
    ),
)
