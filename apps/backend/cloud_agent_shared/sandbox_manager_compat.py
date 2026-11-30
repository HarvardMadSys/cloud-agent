"""The names Sandbox Manager keeps from before its rename.

New code and configuration use Sandbox Manager. Persisted settings retain their
original keys and encryption domains, and the telemetry producer its wire ID.
"""

from __future__ import annotations

# A stable wire ID: historical measurements use this value.
SANDBOX_MANAGER_PRODUCER = "broker"

STORED_SETTING_KEYS = {
    "sandbox_manager_token": "workspace_broker_token",
    "sandbox_manager_url_allowed_hosts": "broker_url_allowed_hosts",
}
