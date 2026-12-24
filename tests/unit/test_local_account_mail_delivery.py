"""Account mail transports: Tencent SES templates, their size bound, and audiences."""

from __future__ import annotations

import html
import json

import httpx
import pydantic
import pytest

from cloud_agent.accounts import delivery, ses_tencent
from cloud_agent.accounts.broadcast import broadcast_mail, render_broadcast
from cloud_agent.accounts.mail import AccountMail
from cloud_agent.domain.accounts import MAX_PURPOSE_CHARS, MAX_REASON_CHARS
from cloud_agent.schemas.accounts import BroadcastPreviewRequest


@pytest.fixture
def ses(monkeypatch):
    for name, value in {
        "AGENT_LOCAL_EMAIL_PROVIDER": "tencent_ses",
        "AGENT_TENCENT_CLOUD_SECRET_ID": "synthetic-id",
        "AGENT_TENCENT_CLOUD_SECRET_KEY": "synthetic-key",
        "AGENT_TENCENT_SES_FROM_EMAIL": "noreply@example.edu",
        "AGENT_TENCENT_SES_TEMPLATE_VERIFICATION": "11",
        "AGENT_TENCENT_SES_TEMPLATE_PASSWORD_RESET": "12",
        "AGENT_TENCENT_SES_TEMPLATE_NOTICE": "17",
    }.items():
        monkeypatch.setenv(name, value)


def _broadcast(body: str) -> AccountMail:
    rendered = render_broadcast(
        template_key=None, template_vars={}, subject="Update", body_markdown=body
    )
    return broadcast_mail(rendered, to="reader@example.edu")


def test_a_short_broadcast_fits_the_notice_template(ses):
    assert delivery.delivery_refusal(_broadcast("Back soon.")) is None


def test_a_long_broadcast_is_refused_with_the_size_and_the_remedy(ses):
    refusal = delivery.delivery_refusal(_broadcast("A long update. " * 80))
    assert refusal is not None
    assert "notice template" in refusal and "800 bytes" in refusal
    assert "SMTP" in refusal


def test_the_reclaim_notice_fits_the_notice_template(ses):
    """Naming every way in that a reclaiming reset removed keeps it within the bound."""
    reclaimed = AccountMail(kind="account_reclaimed", to="claimant@example.edu")
    assert delivery.delivery_refusal(reclaimed) is None


def test_without_a_notice_template_ses_refuses_what_it_has_no_template_for(ses, monkeypatch):
    monkeypatch.setenv("AGENT_TENCENT_SES_TEMPLATE_NOTICE", "0")
    refusal = delivery.delivery_refusal(_broadcast("Back soon."))
    assert refusal is not None and "accounts.tencent_ses_template_notice" in refusal
    # A kind with its own template is unaffected.
    verify = AccountMail(kind="verify_email", to="a@example.edu", link="https://x/#token=t")
    assert delivery.delivery_refusal(verify) is None


def test_smtp_takes_any_message(monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_EMAIL_PROVIDER", "smtp")
    assert delivery.delivery_refusal(_broadcast("A long update. " * 80)) is None


def test_ses_sends_a_fitting_broadcast_through_the_notice_template(ses):
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Response": {"MessageId": "m-1", "RequestId": "r"}})

    mailer = ses_tencent.TencentSesMailer(transport=httpx.MockTransport(answer))
    assert mailer.configured
    assert mailer.send(_broadcast("Agent is **back**."))
    payload = json.loads(seen[0].content)
    assert payload["Template"]["TemplateID"] == 17
    data = json.loads(payload["Template"]["TemplateData"])
    assert "Agent is **back**." in data["body"]
    assert payload["Destination"] == ["reader@example.edu"]


def _sent_through(seen: list[httpx.Request]) -> tuple[int, dict[str, str]]:
    payload = json.loads(seen[-1].content)
    return payload["Template"]["TemplateID"], json.loads(payload["Template"]["TemplateData"])


def test_ses_shows_a_verification_code_only_through_a_template_approved_with_it(ses, monkeypatch):
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Response": {"MessageId": "m-1", "RequestId": "r"}})

    mailer = ses_tencent.TencentSesMailer(transport=httpx.MockTransport(answer))
    verify = AccountMail(
        kind="verify_email", to="a@example.edu", link="https://x/#token=t", code="012345"
    )
    # The verification template knows only the link: the code is not sent to it.
    assert not mailer.carries_codes and not delivery.DeliveryMailer().carries_codes
    assert mailer.send(verify)
    assert _sent_through(seen) == (11, {"site_name": "Cloud Agent", "link": "https://x/#token=t"})
    monkeypatch.setenv("AGENT_TENCENT_SES_TEMPLATE_VERIFICATION_CODE", "18")
    assert mailer.carries_codes and delivery.DeliveryMailer().carries_codes
    assert delivery.delivery_refusal(verify) is None
    assert mailer.send(verify)
    template, data = _sent_through(seen)
    assert (template, data["code"], data["link"]) == (18, "012345", "https://x/#token=t")
    # A binding link has no code, and goes through the verification template.
    bind = AccountMail(kind="bind_email", to="a@example.edu", link="https://x/#token=b")
    assert mailer.send(bind)
    assert _sent_through(seen)[0] == 11 and "code" not in _sent_through(seen)[1]


def test_smtp_shows_codes_and_no_transport_shows_them_when_none_is_selected(monkeypatch):
    monkeypatch.setenv("AGENT_LOCAL_EMAIL_PROVIDER", "smtp")
    assert delivery.DeliveryMailer().carries_codes
    monkeypatch.setenv("AGENT_LOCAL_EMAIL_PROVIDER", "carrier-pigeon")
    assert not delivery.DeliveryMailer().carries_codes


def test_ses_never_calls_out_for_a_message_over_the_bound(ses):
    mailer = ses_tencent.TencentSesMailer(
        transport=httpx.MockTransport(lambda request: pytest.fail("sent"))
    )
    assert not mailer.send(_broadcast("A long update. " * 80))


def _application(purpose: str) -> AccountMail:
    return AccountMail(
        kind="new_application",
        to="admin@example.edu",
        link="https://agents.example.edu/admin/users?status=pending",
        details={"account": "person@example.edu", "user_name": "", "purpose": purpose},
    )


def _refusal(reason: str) -> AccountMail:
    return AccountMail(kind="rejected", to="person@example.edu", details={"reason": reason})


@pytest.mark.parametrize("write", [_application, _refusal])
@pytest.mark.parametrize(
    "text",
    [
        "研" * 100,
        "研" * MAX_PURPOSE_CHARS,
        "x" * MAX_PURPOSE_CHARS,
        # Five bytes and six for each once escaped.
        "&" * MAX_PURPOSE_CHARS,
        '"\n' * (MAX_PURPOSE_CHARS // 2),
        "one two " * (MAX_REASON_CHARS // 8),
    ],
    ids=["short", "chinese", "latin", "html-escapes", "json-escapes", "words"],
)
def test_ses_sends_as_much_of_a_long_text_as_fits(ses, monkeypatch, write, text):
    monkeypatch.setenv("AGENT_TENCENT_SES_TEMPLATE_REJECTION", "14")
    monkeypatch.setenv("AGENT_TENCENT_SES_TEMPLATE_ADMIN_SIGNUP", "15")
    seen: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"Response": {"MessageId": "m-1", "RequestId": "r"}})

    mail = write(text)
    assert ses_tencent.TencentSesMailer(transport=httpx.MockTransport(answer)).send(mail) is True
    encoded = json.loads(seen[0].content)["Template"]["TemplateData"]
    size = len(encoded.encode())
    sent = json.loads(encoded)["purpose" if write is _application else "reason"]
    if len(text) == 100:
        assert sent == text
        return
    assert 780 <= size <= ses_tencent.TEMPLATE_DATA_LIMIT_BYTES
    assert sent.endswith("…") and text.startswith(html.unescape(sent[:-1]))


def test_ses_says_that_it_refused_a_message(ses, monkeypatch, caplog):
    mailer = ses_tencent.TencentSesMailer(
        transport=httpx.MockTransport(lambda request: pytest.fail("sent"))
    )
    assert mailer.send(_broadcast("A long update. " * 80)) is False
    assert "agent_ses_message_refused kind=broadcast cause=too_long" in caplog.text
    monkeypatch.setenv("AGENT_TENCENT_SES_FROM_NAME", "Cloud <Agent>")
    assert mailer.send(_broadcast("Back soon.")) is False
    assert "agent_ses_message_refused kind=broadcast cause=sender_name" in caplog.text
    assert "reader@example.edu" not in caplog.text


def test_a_deleted_account_is_no_audience():
    with pytest.raises(pydantic.ValidationError):
        BroadcastPreviewRequest(
            subject="s",
            body_markdown="b",
            target_statuses=["deleted"],
            target_admissions=["approved"],
        )
    accepted = BroadcastPreviewRequest(
        subject="s",
        body_markdown="b",
        target_statuses=["active", "suspended"],
        target_admissions=["approved"],
    )
    assert accepted.target_statuses == ["active", "suspended"]
