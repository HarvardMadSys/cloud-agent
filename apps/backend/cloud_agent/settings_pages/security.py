"""Settings → Security: the service's own keys, and what it lets in."""

from __future__ import annotations

from cloud_agent.setting_definition import (
    MINIMUM_CREDENTIAL_BYTES,
    Setting,
    SettingGroup,
    SettingsPage,
)
from cloud_agent_shared.host_settings import Consequence

PAGE = SettingsPage(
    key="security",
    title="Security",
    section="Administration",
    groups=(
        SettingGroup(
            "Keys",
            (
                Setting(
                    "control_signing_secret",
                    "Server signing key",
                    former_label="Host and worker signing key",
                    default="",
                    secret=True,
                    minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
                    consequence=Consequence(
                        "Running turns end, and every server must be set up again.", when="changed"
                    ),
                    env="AGENT_CONTROL_TOKEN_SECRET",
                    description=(
                        "A random key of at least 32 bytes. Replacing it ends running turns, and "
                        "hosts must be set up again. While it is empty, no turn can start."
                    ),
                    guide="configuration.md#own-secrets",
                ),
                Setting(
                    "source_control_encryption_key",
                    "User credential key",
                    former_label="User credential encryption key",
                    default="",
                    secret=True,
                    minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
                    env="AGENT_SOURCE_CONTROL_ENCRYPTION_KEY",
                    description=(
                        "A random key of at least 32 bytes that protects the credentials users "
                        "save. Changing it needs a separate re-encryption."
                    ),
                    guide="configuration.md#own-secrets",
                ),
                Setting(
                    "compute_encryption_key",
                    "Server credential key",
                    former_label="Compute credential encryption key",
                    default="",
                    secret=True,
                    minimum_bytes=MINIMUM_CREDENTIAL_BYTES,
                    env="AGENT_COMPUTE_SECRET_KEY",
                    description=(
                        "A random key of at least 32 bytes that protects the cloud accounts and "
                        "SSH keys under Compute. Changing it needs a separate re-encryption."
                    ),
                    guide="configuration.md#optional-compute-resource-management",
                ),
            ),
        ),
        SettingGroup(
            "Network",
            (
                Setting(
                    "trust_proxy_headers",
                    "Trust client addresses from the proxy",
                    former_label="Trust forwarded client addresses",
                    default=False,
                    consequence=Consequence("Only safe behind a proxy you run.", to=True),
                    env="AGENT_TRUST_PROXY_HEADERS",
                    description=(
                        "Only for a reverse proxy of your own that is the only way to the control "
                        "plane. The shipped edge needs nothing."
                    ),
                    guide="operations.md#the-edge-and-request-logs",
                ),
                Setting(
                    "api_docs",
                    "Public API documentation",
                    former_label="Serve API documentation",
                    default=False,
                    env="AGENT_API_DOCS",
                    description=(
                        "Serves /docs, /redoc and /openapi.json without sign-in. Keep off in "
                        "production; the pages load scripts from a CDN."
                    ),
                    guide="configuration.md#behaviour-switches-read-by-the-control-plane",
                ),
            ),
        ),
        SettingGroup(
            "Database access",
            (
                Setting(
                    "database_backup_download",
                    "Backup download",
                    former_label="Allow database backup download",
                    search_words="pg_dump",
                    default=False,
                    description=(
                        "Lets administrators download a full database backup from Admin → "
                        "Database. Each download is audited."
                    ),
                    guide="operations.md#database-backup-download",
                ),
                Setting(
                    "pgadmin_url",
                    "pgAdmin, private address",
                    former_label="Private pgAdmin URL",
                    search_words="AGENT_PGADMIN_BOOTSTRAP_URL",
                    default="",
                    url=True,
                    env="AGENT_PGADMIN_URL",
                    description=(
                        "Where the control plane reaches pgAdmin, http://pgadmin:5050 for the "
                        "bundled service. Empty turns pgAdmin off."
                    ),
                    guide="operations.md#pgadmin",
                ),
                Setting(
                    "pgadmin_public_url",
                    "pgAdmin, public address",
                    former_label="Public pgAdmin proxy URL",
                    default="",
                    url=True,
                    env="AGENT_PGADMIN_PUBLIC_URL",
                    description=(
                        "Optional public URL ending in /admin/agent/pgadmin. Empty uses the web "
                        "address followed by /api/admin/agent/pgadmin."
                    ),
                    guide="operations.md#pgadmin",
                ),
            ),
        ),
    ),
)
