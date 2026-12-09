"""Signing in through an identity provider: what an operator configures.

A deployment may name one identity provider whose signed-in users can create
an account here, or sign in to the one linked to them, without a password of
their own here (``docs/agents/specs/2026-12-06-provider-sign-in.md``). The
browser goes to the provider's authorization page with a PKCE challenge; the
provider sends it back with a one-time code; the control plane exchanges that
code and its verifier for an RS256 identity token and checks it with the keys
the provider publishes (``application.sign_in_provider``). The token proves one
thing, who the person is at the provider, and is not kept: accounts, sessions,
admission and administration stay this service's own (AGENTS.md § 5).

The connection settings are all-or-nothing: with any of them empty or unusable
there is no button, and the routes refuse. Each value is held to the rule the
flow applies to it, so a value that saves is one that works. Whether the
accounts it creates are approved at once is a separate switch, off by default.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from cloud_agent.domain.model_connections import ModelConnectionInvalid, clean_name
from cloud_agent.setting_definition import Setting

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

CATEGORY = "Sign-in provider"
#: The web app's page the provider sends the browser back to, under the web app
#: URL. The provider must allow exactly ``<web app URL>`` + this as a redirect.
CALLBACK_PATH = "/sign-in/provider"

KEY_NAME = "sign_in_provider.name"
KEY_AUTHORIZE_URL = "sign_in_provider.authorize_url"
KEY_TOKEN_URL = "sign_in_provider.token_url"
KEY_JWKS_URL = "sign_in_provider.jwks_url"
KEY_ISSUER = "sign_in_provider.issuer"
KEY_CLIENT_ID = "sign_in_provider.client_id"
KEY_APPROVE = "sign_in_provider.approve_new_accounts"

#: The longest issuer and client id a setting may hold: an issuer is a URL in
#: practice, and both travel in every token and every authorization request.
MAX_ISSUER_CHARS = 512
MAX_CLIENT_ID_CHARS = 128
#: The longest subject a token may name; a longer one is refused, not cut.
MAX_SUBJECT_CHARS = 255
#: The ``agent_oauth_states.provider`` of a link, whose ``user_id`` is the
#: account it links to. A password reset that reclaims an address spends the
#: account's open ones with the claimant's other ways in.
LINK_STATE_PROVIDER = "provider-link"


def _plain_https(value: str) -> bool:
    """Empty, or an https:// URL with a host and neither query nor fragment."""
    if not value.strip():
        return True
    parts = urlsplit(value.strip())
    return (
        parts.scheme == "https" and bool(parts.hostname) and not parts.query and not parts.fragment
    )


def _token(limit: int) -> Callable[[str], bool]:
    """A check for one word of printable ASCII: no space, no control character."""

    def check(value: str) -> bool:
        stripped = value.strip()
        return not stripped or (
            len(stripped) <= limit and all(33 <= ord(char) <= 126 for char in stripped)
        )

    return check


def _name(value: str) -> bool:
    if not value.strip():
        return True
    try:
        clean_name(value)
    except ModelConnectionInvalid:
        return False
    return True


_URL_HINT = "An https:// address without a query or fragment."

SIGN_IN_PROVIDER_SETTINGS: tuple[Setting, ...] = (
    Setting(
        KEY_NAME,
        "Provider name",
        CATEGORY,
        "",
        check=_name,
        hint="1 to 64 characters.",
        description=(
            "The identity provider people can sign in with. The sign-in and sign-up pages show "
            "Continue with this name, and Account settings offers to link it. Signing in with "
            "the provider is off until every setting in this section above Approve new accounts "
            "is filled in."
        ),
    ),
    Setting(
        KEY_AUTHORIZE_URL,
        "Authorization page URL",
        CATEGORY,
        "",
        url=True,
        https_only=True,
        check=_plain_https,
        hint=_URL_HINT,
        description=(
            "The provider's page that signs the person in there and asks them to continue. The "
            "browser is sent there with client_id, redirect_uri, state, code_challenge and "
            "code_challenge_method=S256 added. The provider must allow exactly <web app URL>"
            f"{CALLBACK_PATH} as the redirect."
        ),
    ),
    Setting(
        KEY_TOKEN_URL,
        "Token URL",
        CATEGORY,
        "",
        url=True,
        https_only=True,
        check=_plain_https,
        hint=_URL_HINT,
        description=(
            "Where the control plane exchanges the provider's one-time code and its PKCE "
            "verifier for an identity token: a JSON POST of code, code_verifier, client_id and "
            "redirect_uri, answered with access_token. Called from the control plane only."
        ),
    ),
    Setting(
        KEY_JWKS_URL,
        "Keys URL",
        CATEGORY,
        "",
        url=True,
        https_only=True,
        check=_plain_https,
        hint=_URL_HINT,
        description=(
            "The provider's published verification keys (a JWKS). Identity tokens are RS256 "
            "and are checked with the key their kid names; keys are kept five minutes and "
            "fetched again for a kid not seen yet."
        ),
    ),
    Setting(
        KEY_ISSUER,
        "Issuer",
        CATEGORY,
        "",
        check=_token(MAX_ISSUER_CHARS),
        hint="The exact iss the provider's tokens carry, without spaces.",
        description=(
            "A token is accepted only with this issuer. Accounts are linked to the issuer and "
            "the provider's account id together, so changing it unlinks every account: their "
            "owners then sign in another way and link again."
        ),
    ),
    Setting(
        KEY_CLIENT_ID,
        "Client ID",
        CATEGORY,
        "cloud-agent",
        check=_token(MAX_CLIENT_ID_CHARS),
        hint="Printable characters without spaces.",
        description=("The client id this service presents, and the audience its tokens must name."),
    ),
    Setting(
        KEY_APPROVE,
        "Approve new accounts",
        CATEGORY,
        False,
        kind="boolean",
        description=(
            "Approves at once each account the provider's sign-in creates, so that anyone the "
            "provider lets sign in may use Agent. Off, a new account waits for approval like "
            "any other. Leave it off unless the provider's own sign-up is gated as this "
            "deployment wants."
        ),
    ),
)


@dataclass(frozen=True)
class IdentityProvider:
    """A provider fully configured for sign-in, its values already checked."""

    name: str
    authorize_url: str
    token_url: str
    jwks_url: str
    issuer: str
    client_id: str

    def identity_key(self, subject: str) -> str:
        """The normalized value of a link to ``subject`` at this issuer."""
        return f"{self.issuer} {subject}"


def configured_provider(values: Mapping[str, str]) -> IdentityProvider | None:
    """The configured provider, or ``None`` while any setting is empty or unusable."""
    raw = {key: str(values.get(key) or "").strip() for key in _KEYS}
    if not all(raw.values()):
        return None
    if not all(_plain_https(raw[key]) for key in (KEY_AUTHORIZE_URL, KEY_TOKEN_URL, KEY_JWKS_URL)):
        return None
    issuer_ok = _token(MAX_ISSUER_CHARS)
    client_ok = _token(MAX_CLIENT_ID_CHARS)
    if not (issuer_ok(raw[KEY_ISSUER]) and client_ok(raw[KEY_CLIENT_ID])):
        return None
    try:
        name = clean_name(raw[KEY_NAME])
    except ModelConnectionInvalid:
        return None
    return IdentityProvider(
        name=name,
        authorize_url=raw[KEY_AUTHORIZE_URL],
        token_url=raw[KEY_TOKEN_URL],
        jwks_url=raw[KEY_JWKS_URL],
        issuer=raw[KEY_ISSUER],
        client_id=raw[KEY_CLIENT_ID],
    )


_KEYS = (KEY_NAME, KEY_AUTHORIZE_URL, KEY_TOKEN_URL, KEY_JWKS_URL, KEY_ISSUER, KEY_CLIENT_ID)

__all__ = [
    "CALLBACK_PATH",
    "CATEGORY",
    "KEY_APPROVE",
    "MAX_SUBJECT_CHARS",
    "SIGN_IN_PROVIDER_SETTINGS",
    "IdentityProvider",
    "configured_provider",
]
