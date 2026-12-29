"""The mail preview says when no transport is configured, before an administrator sends."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from tests.support.services import application

from cloud_agent.api.admin_account_mail import NO_TRANSPORT, preview
from cloud_agent.schemas.accounts import BroadcastPreviewRequest


class _Accounts:
    async def broadcast_audience(self, *, statuses, admissions):
        return 2


def _request(*, configured: bool) -> SimpleNamespace:
    app = application(
        account_mailer=SimpleNamespace(configured=configured),
        storage=SimpleNamespace(local_accounts=_Accounts()),
    )
    return SimpleNamespace(app=app)


_MESSAGE = BroadcastPreviewRequest(
    subject="Upgrade",
    body_markdown="**Hi**",
    target_statuses=["active"],
    target_admissions=["approved"],
)


async def test_a_preview_without_a_mail_transport_says_it_cannot_be_sent():
    # Sending, scheduling and the test each answer 503 then; the preview used
    # to report no problem, so the composer offered Send and asked to confirm.
    shown = await preview(_MESSAGE, _request(configured=False), "admin")
    assert shown.recipient_count == 2
    assert "<strong>Hi</strong>" in shown.html
    assert shown.delivery_problem == NO_TRANSPORT


@pytest.mark.parametrize("provider", ["smtp", "unknown"])
async def test_a_preview_with_a_transport_reports_only_what_it_would_refuse(monkeypatch, provider):
    # Only Tencent SES refuses by shape; any other configured transport takes the message.
    monkeypatch.setattr("cloud_agent.accounts.delivery.text_setting", lambda key: provider)
    shown = await preview(_MESSAGE, _request(configured=True), "admin")
    assert shown.delivery_problem is None
