"""Settings → General: what the service is called, and where it is."""

from __future__ import annotations

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage

PAGE = SettingsPage(
    key="general",
    title="General",
    section="Service",
    groups=(
        SettingGroup(
            "Name",
            (
                Setting(
                    "site.app_name",
                    "Service name",
                    former_label="Application name",
                    default="Cloud Agent",
                    env="AGENT_WEB_APP_NAME",
                ),
                Setting(
                    "site.org_name",
                    "Organization name",
                    default="",
                    env="AGENT_WEB_ORG_NAME",
                ),
                Setting(
                    "site.org_url",
                    "Organization address",
                    former_label="Organization URL",
                    default="",
                    url=True,
                    env="AGENT_WEB_ORG_URL",
                ),
            ),
        ),
        SettingGroup(
            "Addresses",
            (
                Setting(
                    "web_base_url",
                    "Web address",
                    former_label="Web app URL",
                    default="",
                    url=True,
                    env="AGENT_WEB_BASE_URL",
                ),
                Setting(
                    "public_api_url",
                    "API address",
                    former_label="Public API URL",
                    default="",
                    url=True,
                    env="AGENT_PUBLIC_API_URL",
                    description=(
                        "This API's public address, with any proxy prefix, such as "
                        "https://agent.example.com/api."
                    ),
                    guide="configuration.md#public-addresses",
                ),
            ),
        ),
        SettingGroup(
            "Links",
            (
                Setting(
                    "site.docs_url",
                    "Documentation",
                    former_label="Documentation URL",
                    default="",
                    url=True,
                    env="AGENT_WEB_DOCS_URL",
                    description=(
                        "User documentation for this deployment, linked from the account menu's "
                        "Help and My settings. Empty hides the link."
                    ),
                ),
                Setting(
                    "site.status_url",
                    "Status page",
                    former_label="Status page URL",
                    default="",
                    url=True,
                    env="AGENT_WEB_STATUS_URL",
                ),
                Setting(
                    "site.contact_url",
                    "Contact",
                    former_label="Contact URL",
                    default="",
                    url=True,
                    mailto=True,
                    env="AGENT_WEB_CONTACT_URL",
                    description=(
                        "A support page, or mailto: and one address, linked as Contact us under "
                        "Help. Empty hides the link."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Mascot",
            (
                Setting(
                    "weather_enabled",
                    "Local weather",
                    former_label="Local weather for the mascot",
                    default=True,
                    description=(
                        "Sends the rounded place Cloudflare estimates for a user to Open-Meteo, "
                        "whose free service is for non-commercial use."
                    ),
                    guide="operations.md#local-weather",
                ),
            ),
        ),
    ),
)
