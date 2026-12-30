"""The category of each setting in the answer of ``/admin/agent/settings``.

The tabs of the former Settings page went by it, which a browser may still have open. It follows
from the setting's page and group, so a new setting needs nothing here.
"""

# COMPAT(remove-after=2027-01-31): no page is open any more that was loaded before every subject of
# the settings had a page (#3207). This module and ``category`` in the answer go then.

from __future__ import annotations

from cloud_agent.settings_pages import SETTINGS_PAGES

_OF_PAGE = {
    "general": "Appearance",
    "sign-in": "Accounts",
    "messages": "Accounts",
    "tasks": "Operations",
    "models": "Model sign-in",
    "integrations": "Source control",
    "sandboxes": "Execution",
    "servers": "Compute",
    "auto-scaling": "Compute",
    "security": "Security",
    "alerts": "Operations",
}
#: Groups that differ from their page.
_OF_GROUP = {
    "Addresses": "Sign-in",
    "Single sign-on": "Sign-in provider",
    "Attachments": "Attachments",
    "Skills": "Skills",
    "VS Code": "Appearance",
    "Goals": "Goals",
    "Own subscriptions": "Bring your own subscription",
    "MCP": "MCP",
    "Web search": "Web search",
    "MCP connections": "MCP",
    "MCP registry refresh": "MCP",
    "Agent packages": "Agent versions",
    "Database access": "Database tools",
}
#: Settings that differ from their group.
_OF_SETTING = {
    "session_cookie_secure": "Security",
    "attachments.staged_retention_hours": "Attachments",
    "sandbox_manager_url_allowed_hosts": "Execution",
    "api_docs": "Operations",
}

#: By the key of the setting.
TAB_CATEGORIES = {
    setting.key: _OF_SETTING.get(setting.key) or _OF_GROUP.get(group.title) or _OF_PAGE[page.key]
    for page in SETTINGS_PAGES
    for group in page.groups
    for setting in group.settings
    if setting.document == "application"
}
