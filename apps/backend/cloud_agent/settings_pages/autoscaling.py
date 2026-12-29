"""Settings → Auto-scaling. Its policy is saved by a form of its own, so it declares nothing here."""

from __future__ import annotations

from cloud_agent.setting_definition import SettingsPage

PAGE = SettingsPage(key="auto-scaling", title="Auto-scaling", section="Infrastructure", groups=())
