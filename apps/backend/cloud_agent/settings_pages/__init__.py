"""Every administrator setting, declared where Admin → Settings shows it.

One module is one page and reads as the page does: its groups from top to bottom, and in a group
its settings. To add one, write a :class:`~cloud_agent.setting_definition.Setting` into its group:
its field, limits, search entry and audit record follow from that. Code reads it by its key, as in
``integer_setting("turns.max_running_per_user")`` (``cloud_agent.settings``).

Two kinds are declared elsewhere and placed here:

- settings of every server, in ``cloud_agent_shared.host_settings``, which the servers' own image
  needs too;
- three groups in ``domain/``, beside the rules that read their values together:
  ``model_sign_in``, ``sign_in_provider`` and ``subscriptions``.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.setting_definition import Setting
from cloud_agent.settings_pages import (
    alerts_and_logs,
    autoscaling,
    email_and_sms,
    general,
    integrations,
    models,
    sandboxes,
    security,
    servers,
    sign_in,
    tasks,
)

if TYPE_CHECKING:
    from cloud_agent.setting_definition import SettingsPage

#: In the order of the menu; pages of one section follow each other.
SETTINGS_PAGES: tuple[SettingsPage, ...] = (
    general.PAGE,
    sign_in.PAGE,
    email_and_sms.PAGE,
    tasks.PAGE,
    models.PAGE,
    integrations.PAGE,
    sandboxes.PAGE,
    servers.PAGE,
    autoscaling.PAGE,
    security.PAGE,
    alerts_and_logs.PAGE,
)


def settings_of(document: str) -> dict[str, Setting]:
    """The settings of a document, by key; those of every server are declared elsewhere."""
    return {
        setting.key: setting
        for page in SETTINGS_PAGES
        for group in page.groups
        for setting in group.settings
        if isinstance(setting, Setting) and setting.document == document
    }
