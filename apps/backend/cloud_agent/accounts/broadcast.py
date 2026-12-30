"""Administrator mail to accounts: templates and Markdown bodies, with raw HTML disabled."""

from __future__ import annotations

import html
from dataclasses import dataclass

from markdown_it import MarkdownIt

from cloud_agent.accounts.mail import AccountMail
from cloud_agent.settings import application_name

_md = MarkdownIt("commonmark", {"html": False, "breaks": True}).enable(["table", "strikethrough"])

TEMPLATES: dict[str, dict[str, str]] = {
    "maintenance": {
        "subject": "Scheduled maintenance on {date}",
        "heading": "Scheduled Maintenance",
        "body": "We are planning scheduled maintenance on {date} lasting approximately "
        "{duration}.\n\nDuring this time the service will be unavailable. We apologize for "
        "any inconvenience.",
    },
    "announcement": {
        "subject": "Announcing {feature_name}",
        "heading": "New: {feature_name}",
        "body": "{description}",
    },
}


class _Missing(dict[str, str]):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


@dataclass(frozen=True)
class RenderedBroadcast:
    """A message ready to send: its subject, HTML and plain text."""

    subject: str
    html: str
    text: str


def _wrap(fragment: str) -> str:
    # A name such as "Example Inc." brings the full stop of the sentence it ends.
    site = html.escape(application_name().rstrip("."))
    return (
        '<html><body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333;">'
        f'<div style="max-width: 600px; margin: 0 auto; padding: 20px;">{fragment}'
        '<hr style="border: none; border-top: 1px solid #eee; margin: 30px 0;">'
        '<p style="color: #999; font-size: 12px;">You received this because you have an account at '
        f"{site}.</p></div></body></html>"
    )


def render_broadcast(
    *,
    template_key: str | None,
    template_vars: dict[str, str],
    subject: str,
    body_markdown: str,
) -> RenderedBroadcast:
    """Render a template with its variables, or a custom subject and Markdown body."""
    if template_key is not None:
        template = TEMPLATES.get(template_key)
        if template is None:
            raise ValueError(f"Unknown template {template_key!r}.")
        values = _Missing({"site_name": application_name(), **template_vars})
        text_values = _Missing({key: str(value) for key, value in values.items()})
        html_values = _Missing({key: html.escape(str(value)) for key, value in values.items()})
        text = template["heading"].format_map(text_values) + "\n\n"
        text += template["body"].format_map(text_values)
        paragraphs = "".join(
            f"<p>{part}</p>" for part in template["body"].format_map(html_values).split("\n\n")
        )
        heading = f"<h2>{template['heading'].format_map(html_values)}</h2>"
        return RenderedBroadcast(
            subject=template["subject"].format_map(text_values),
            html=_wrap(heading + paragraphs),
            text=text,
        )
    if not subject.strip() or not body_markdown.strip():
        raise ValueError("A custom message needs a subject and a body.")
    return RenderedBroadcast(
        subject=subject.strip(),
        html=_wrap(_md.render(body_markdown)),
        text=body_markdown.strip(),
    )


def broadcast_mail(
    rendered: RenderedBroadcast, *, to: str, subject: str | None = None
) -> AccountMail:
    """The account mail that delivers a rendered broadcast to one address."""
    return AccountMail(
        kind="broadcast",
        to=to,
        details={
            "subject": subject if subject is not None else rendered.subject,
            "html": rendered.html,
            "text": rendered.text,
        },
    )
