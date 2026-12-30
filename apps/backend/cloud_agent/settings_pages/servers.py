"""Settings → Servers: how servers are added, and how they are reached."""

from __future__ import annotations

import ipaddress

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage, web_url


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


PAGE = SettingsPage(
    key="servers",
    title="Servers",
    section="Infrastructure",
    groups=(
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
                        "CloudLab's Portal API, https://boss.emulab.net:43794, not the portal's "
                        "web address. Empty turns CloudLab off."
                    ),
                    guide="operations-compute.md#the-cloudlab-api-endpoint",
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
