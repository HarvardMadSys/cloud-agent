"""The administrator and mail links of the independent-account acceptance tests.

:data:`ADMIN` is the test-only administrator token, and :func:`mail_token`
reads the token from a mailed link's fragment.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlsplit

ADMIN = "test-only-independent-account-admin"


def mail_token(mail):
    parsed = urlsplit(mail.link)
    assert parsed.scheme == "https" and parsed.netloc == "agents.example"
    assert not parsed.query
    return parse_qs(parsed.fragment)["token"][0]
