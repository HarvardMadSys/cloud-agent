"""Settings → Alerts and logs: what operators are told, and what is written down."""

from __future__ import annotations

from cloud_agent.setting_definition import Setting, SettingGroup, SettingsPage

PAGE = SettingsPage(
    key="alerts",
    title="Alerts and logs",
    section="Administration",
    groups=(
        SettingGroup(
            "Alerts",
            (
                Setting(
                    "alert_webhook_url",
                    "Webhook",
                    former_label="Alert webhook URL",
                    search_words="AGENT_EGRESS_PROTECTED_CIDRS",
                    default="",
                    secret=True,
                    url=True,
                    env="AGENT_ALERT_WEBHOOK_URL",
                    description=(
                        "Where queue and server alerts are posted as JSON. Its host must resolve "
                        "to public addresses only."
                    ),
                    guide="deployment-reliability.md#detection-after-deployment",
                ),
            ),
        ),
        SettingGroup(
            "Logs",
            (
                Setting(
                    "log_level",
                    "Level",
                    former_label="Control-plane log level",
                    default="INFO",
                    choices={
                        "CRITICAL": "Critical",
                        "ERROR": "Error",
                        "WARNING": "Warning",
                        "INFO": "Info",
                        "DEBUG": "Debug",
                        "NOTSET": "Everything",
                    },
                    env="AGENT_LOG_LEVEL",
                    description=(
                        "Applies to logging owned by the control plane after settings synchronize. "
                        "Host process logs remain deployment configuration."
                    ),
                ),
                Setting(
                    "log_format",
                    "Format",
                    former_label="Control-plane log format",
                    default="text",
                    choices={"text": "Text", "json": "JSON"},
                    env="AGENT_LOG_FORMAT",
                    description=(
                        "Text or structured JSON output. Applies to the control plane's own log "
                        "handler without a restart."
                    ),
                ),
            ),
        ),
        SettingGroup(
            "Alert timing",
            (
                Setting(
                    "queue_alert_after_s",
                    "Alert when a turn waits",
                    former_label="Queue alert age (seconds)",
                    default=600.0,
                    minimum=60,
                    maximum=86_400,
                    unit="seconds",
                ),
                Setting(
                    "queue_monitor_interval_s",
                    "Check every",
                    former_label="Queue check interval (seconds)",
                    default=60.0,
                    minimum=5,
                    maximum=3600,
                    unit="seconds",
                ),
                Setting(
                    "queue_alert_cooldown_s",
                    "Remind every",
                    former_label="Alert reminder interval (seconds)",
                    default=1800.0,
                    minimum=60,
                    maximum=86_400,
                    unit="seconds",
                ),
            ),
            advanced=True,
        ),
        SettingGroup(
            "History",
            (
                # The capacity page serves at most 24 hours.
                Setting(
                    "capacity_history_retention_s",
                    "Keep server load for",
                    former_label="Capacity history retention (seconds)",
                    default=86_400.0,
                    minimum=3600,
                    maximum=31_536_000,
                    unit="seconds",
                ),
            ),
            advanced=True,
        ),
    ),
)
