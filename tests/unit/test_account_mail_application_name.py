"""Account mail and the MCP consent screen name the deployment's application."""

from __future__ import annotations

from typing import Any

import pytest

from cloud_agent import settings
from cloud_agent.accounts import ses_tencent
from cloud_agent.accounts.broadcast import render_broadcast
from cloud_agent.accounts.mail import AccountMail, render
from cloud_agent.mcp import oauth, oauth_authorization

#: Every kind of account mail this service renders itself.
KINDS = (
    "verify_email",
    "reset_password",
    "account_exists",
    "bind_email",
    "approved",
    "rejected",
    "new_application",
    "password_changed",
    "email_changed",
    "account_deleted",
    "account_reclaimed",
)


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch: pytest.MonkeyPatch):
    settings.reset_settings()
    monkeypatch.delenv("AGENT_WEB_APP_NAME", raising=False)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "test-settings-session-key-32-bytes-long")
    yield
    settings.reset_settings()


def _named(name: str) -> None:
    settings.apply_settings(1, {"site.app_name": name})


def _mail(kind: str) -> AccountMail:
    return AccountMail(
        kind=kind,  # type: ignore[arg-type]
        to="reader@example.edu",
        link="https://agent.example.edu/verify-email#token=t",
        code="012345" if kind == "verify_email" else "",
        details={"account": "a@example.edu", "new_email": "b@example.edu"},
    )


@pytest.mark.parametrize("kind", KINDS)
def test_every_account_mail_names_the_configured_application(kind: str) -> None:
    _named("Free Agent")
    subject, text, body = render(_mail(kind))
    assert "Free Agent" in subject
    assert "Cloud Agent" not in subject + text + body


def test_an_unnamed_deployment_mails_as_cloud_agent() -> None:
    _named("   ")
    subject, text, _ = render(_mail("verify_email"))
    assert subject == "Verify your Cloud Agent account"
    assert text.startswith("Welcome to Cloud Agent!")


def test_a_name_is_read_when_each_message_is_rendered() -> None:
    _named("Free Agent")
    assert render(_mail("approved"))[0] == "Your Free Agent account has been approved"
    settings.apply_settings(2, {"site.app_name": "Lab Agent"})
    assert render(_mail("approved"))[0] == "Your Lab Agent account has been approved"


def test_the_name_is_escaped_in_html_mail() -> None:
    _named("A & B <Agent>")
    _, text, body = render(_mail("password_changed"))
    assert "A & B <Agent>" in text
    assert "A &amp; B &lt;Agent&gt;" in body and "<Agent>" not in body


@pytest.mark.parametrize("name", ["Free Agent", "Example Lab Agent"])
def test_no_mail_puts_an_article_before_the_name(name: str) -> None:
    """Whether it is "a" or "an" depends on the name that the deployment has chosen."""
    _named(name)
    announcement = render_broadcast(
        template_key=None, template_vars={}, subject="Update", body_markdown="Hello."
    )
    texts = [announcement.html]
    for kind in KINDS:
        texts.extend(render(_mail(kind)))
    for text in texts:
        assert f" a {name}" not in text and f" an {name}" not in text


@pytest.mark.parametrize("mark", list(".!?\u3002\uff01\uff1f"))
def test_a_name_that_ends_with_a_mark_gets_no_full_stop(mark: str) -> None:
    _named(f"Example{mark}")
    announcement = render_broadcast(
        template_key=None, template_vars={}, subject="Update", body_markdown="Hello."
    )
    texts = [announcement.html]
    for kind in KINDS:
        texts.extend(render(_mail(kind)))
    assert f"an account at Example{mark}</p>" in announcement.html
    assert not [text for text in texts if f"Example{mark}." in text]


def test_administrator_mail_names_the_configured_application() -> None:
    _named("Free Agent")
    custom = render_broadcast(
        template_key=None, template_vars={}, subject="Update", body_markdown="Hello."
    )
    assert "You received this because you have an account at Free Agent." in custom.html
    templated = render_broadcast(
        template_key="announcement",
        template_vars={"feature_name": "Memory", "description": "New in {site_name}."},
        subject="",
        body_markdown="",
    )
    assert "an account at Free Agent" in templated.html
    assert "Cloud Agent" not in templated.html + templated.text + templated.subject


def test_tencent_ses_templates_receive_the_configured_name(monkeypatch) -> None:
    _named("Free Agent")
    monkeypatch.setattr(ses_tencent, "_template_id", lambda _template: 1)
    verify = _mail("verify_email")
    assert ses_tencent._data(verify, ses_tencent._template(verify))["site_name"] == "Free Agent"
    notice = _mail("password_changed")
    data = ses_tencent._data(notice, ses_tencent._template(notice))
    assert data["site_name"] == "Free Agent"
    assert "Free Agent" in data["body"] and "Cloud Agent" not in data["body"]


async def test_mcp_client_registration_names_the_configured_application(monkeypatch) -> None:
    _named("Free Agent")
    sent: list[dict[str, Any]] = []

    async def post_json(_url, body, *, policy):
        sent.append(dict(body))
        return {"client_id": "registered"}

    monkeypatch.setattr(oauth_authorization, "post_json", post_json)
    metadata = oauth.AuthorizationServerMetadata(
        issuer="https://auth.example",
        authorization_endpoint="https://auth.example/authorize",
        token_endpoint="https://auth.example/token",
        registration_endpoint="https://auth.example/register",
    )
    await oauth_authorization._register_client(
        metadata,
        policy=None,
        base_url="https://agent.example.edu",
        connection_id=7,
        scopes=("read",),
        granted=(),
    )
    assert sent[0]["client_name"] == "Free Agent"
