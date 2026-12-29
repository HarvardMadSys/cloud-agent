"""Settings → Models: the models users bring of their own.

The models the deployment provides have a page of their own.
"""

from __future__ import annotations

from cloud_agent.domain.model_sign_in import MODEL_SIGN_IN_GROUP
from cloud_agent.domain.subscriptions import SUBSCRIPTION_GROUP
from cloud_agent.setting_definition import SettingsPage

PAGE = SettingsPage(
    key="models",
    title="Models",
    section="Work",
    groups=(MODEL_SIGN_IN_GROUP, SUBSCRIPTION_GROUP),
)
