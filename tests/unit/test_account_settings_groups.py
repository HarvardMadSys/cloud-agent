"""Every setting has its place on Admin → Settings, and every account setting is under Accounts."""

from __future__ import annotations

import re
from pathlib import Path

from cloud_agent.accounts.settings_registry import ACCOUNT_SETTINGS
from cloud_agent.settings import SETTINGS

REPO_ROOT = Path(__file__).resolve().parents[2]
ORGANIZATION = REPO_ROOT / "apps/frontend/src/app/(agents)/admin/settings/settingsOrganization.ts"


def test_every_setting_is_placed_on_the_settings_page() -> None:
    page = ORGANIZATION.read_text()
    listed = set(re.findall(r"'([a-z0-9_.]+)'", page))
    registered = {setting.key for setting in SETTINGS}
    assert sorted(registered - listed) == []

    # Every account setting is grouped, and the page groups no account key the registry lacks.
    grouped = set(re.findall(r"'(accounts\.[a-z0-9_]+)'", page))
    account_keys = {setting.key for setting in ACCOUNT_SETTINGS}
    assert sorted(account_keys - grouped) == []
    assert sorted(grouped - account_keys) == []
