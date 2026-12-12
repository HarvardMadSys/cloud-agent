"""Every text field of every account route refuses NUL and half a surrogate pair, first.

Sign-up, sign-in, recovery, phone codes, the waiting list and the account's own
settings take what a person types with no session behind it, or one that is not
admitted. A NUL there reached the query that stored it and failed with a 500,
or was accepted: a password, which sign-in would then refuse. Each such field is
refused with the 422 every person's body gets, before the route reads
anything: the store, the directory, the mailer and the text provider here fail
the test if anything asks them a question, so no refusal can depend on whether
an account exists. The answer names the field and the rule, never the value.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from tests.support.owners import use_session_secret

from cloud_agent.accounts import config
from cloud_agent.accounts.config import LOCAL_SESSION_COOKIE
from cloud_agent.accounts.tokens import new_browser_token
from cloud_agent.api import _parameters
from cloud_agent.api._local_auth import LocalAuthRoute
from cloud_agent.api._parameters import NO_NUL_PATTERN

if TYPE_CHECKING:
    from collections.abc import Iterator

    from fastapi.routing import APIRoute

_EMAIL = "person@example.edu"
_PASSWORD = "Correct1Horse"
_PHONE = "+8613800138000"
_CODE = "123456"

#: One body per request, each field in it well formed, so a route that let the
#: spoiled field through would go on to act on the others.
_BODIES: list[tuple[str, str, dict[str, Any]]] = [
    (
        "POST",
        "/v1/auth/signup",
        {
            "email": "new.person@example.edu",
            "password": _PASSWORD,
            "user_name": "New Person",
            "use_case": "Trying the agent",
            "accepted_tos": True,
            "turnstile_token": "token-from-the-widget",
        },
    ),
    ("POST", "/v1/auth/login", {"identifier": _EMAIL, "password": _PASSWORD}),
    ("POST", "/v1/auth/verify-email", {"token": "T" * 43, "password": _PASSWORD}),
    (
        "POST",
        "/v1/auth/verify-email/code",
        {"email": _EMAIL, "code": "012345", "password": _PASSWORD},
    ),
    ("POST", "/v1/auth/resend-verification", {"email": _EMAIL}),
    ("POST", "/v1/auth/forgot-password", {"email": _EMAIL}),
    ("POST", "/v1/auth/reset-password", {"token": "T" * 43, "password": _PASSWORD}),
    (
        "POST",
        "/v1/auth/setup/admin",
        {
            "setup_code": "AAAA-BBBB-CCCC",
            "login_name": "root",
            "password": _PASSWORD,
            "display_name": "Root Admin",
        },
    ),
    (
        "POST",
        "/v1/auth/phone/code",
        {"phone": _PHONE, "purpose": "signup", "turnstile_token": "token-from-the-widget"},
    ),
    (
        "POST",
        "/v1/auth/phone/signup",
        {
            "phone": _PHONE,
            "code": _CODE,
            "user_name": "Phone Person",
            "use_case": "Trying the agent",
            "accepted_tos": True,
        },
    ),
    ("POST", "/v1/auth/phone/login", {"phone": _PHONE, "code": _CODE}),
    ("POST", "/v1/waitlist", {"purpose": "Trying the agent"}),
    ("PUT", "/v1/auth/account/locale", {"locale": "zh-CN", "chosen_at": "2026-12-01T00:00:00Z"}),
    (
        "POST",
        "/v1/auth/account/password",
        {"old_password": _PASSWORD, "phone_code": _CODE, "new_password": "Changed1Horse"},
    ),
    (
        "POST",
        "/v1/auth/account/email",
        {"email": "other.person@example.edu", "password": _PASSWORD, "phone_code": _CODE},
    ),
    ("POST", "/v1/auth/account/phone", {"phone": _PHONE, "code": _CODE, "password": _PASSWORD}),
    ("DELETE", "/v1/auth/account/phone", {"password": _PASSWORD, "phone_code": _CODE}),
    ("DELETE", "/v1/auth/account/provider", {"password": _PASSWORD, "phone_code": _CODE}),
    (
        "POST",
        "/v1/auth/account/delete",
        {"confirm": _EMAIL, "password": _PASSWORD, "phone_code": _CODE},
    ),
    ("POST", "/v1/auth/switch", {"account_id": "01JACCOUNTSIGNEDINHERE0000"}),
    # The provider's code and state, which the person's browser brings back to the web app.
    ("POST", "/v1/auth/provider/finish", {"code": "code-from-the-provider", "state": "S" * 43}),
    ("POST", "/v1/auth/provider/link", {"password": _PASSWORD, "phone_code": _CODE}),
    # No text: its one field is the Terms checkbox.
    ("POST", "/v1/auth/provider/start", {"accepted_tos": True}),
]

#: What goes into a field, and the one error the answer then holds.
_SPOILERS: dict[str, tuple[str, dict[str, str]]] = {
    "nul": (
        "\x00",
        {
            "msg": f"String should match pattern '{NO_NUL_PATTERN}'",
            "type": "string_pattern_mismatch",
        },
    ),
    "surrogate": (
        "\ud800",
        {
            "msg": "Input should be a valid string, unable to parse raw data as a unicode string",
            "type": "string_unicode",
        },
    ),
}


class _Untouchable:
    """Whatever a route would ask first: it notes the question and refuses it."""

    def __init__(self, name: str, asked: list[str]) -> None:
        self._name = name
        self._asked = asked

    def __getattr__(self, attribute: str) -> Any:
        self._asked.append(f"{self._name}.{attribute}")
        raise AssertionError(f"the {self._name} was asked for {attribute!r}")


@pytest.fixture(scope="module")
def served() -> Iterator[tuple[Any, list[str]]]:
    """One application for the module: its first request builds every route's handler."""
    with pytest.MonkeyPatch.context() as patch:
        use_session_secret(patch)
        patch.setenv(config.ENV_WEB_BASE_URL, "https://agents.example/agents")
        # Phone sign-in on, so no phone route stops at being switched off first.
        patch.setenv("AGENT_LOCAL_SMS_ENABLED", "true")
        from cloud_agent.app import create_app

        app = create_app()
        asked: list[str] = []
        for name in ("storage", "owners", "account_mailer", "sms_sender"):
            setattr(app.state, name, _Untouchable(name, asked))
        yield app, asked


@pytest_asyncio.fixture
async def client(served: tuple[Any, list[str]]):
    app, asked = served
    asked.clear()
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False),
        base_url="https://test",
        # A session cookie of the right shape, which a route would look up.
        cookies={LOCAL_SESSION_COOKIE: new_browser_token()},
    ) as http:
        yield http, asked


def _spoiled_fields() -> list[Any]:
    """Every text field gets a NUL; half a surrogate pair fails the one decoder all share."""
    login = next(body for _, path, body in _BODIES if path == "/v1/auth/login")
    return [
        pytest.param(method, path, body, field, "nul", id=f"{method} {path} {field} nul")
        for method, path, body in _BODIES
        for field, value in body.items()
        if isinstance(value, str)
    ] + [pytest.param("POST", "/v1/auth/login", login, "password", "surrogate", id="surrogate")]


@pytest.mark.parametrize(("method", "path", "body", "field", "spoiler"), _spoiled_fields())
async def test_a_spoiled_field_is_refused_before_anything_is_asked(
    client: tuple[AsyncClient, list[str]],
    method: str,
    path: str,
    body: dict[str, Any],
    field: str,
    spoiler: str,
):
    http, asked = client
    character, error = _SPOILERS[spoiler]
    spoiled = {**body, field: body[field][:2] + character + body[field][2:]}

    response = await http.request(
        method,
        path,
        content=json.dumps(spoiled).encode(),
        headers={"Content-Type": "application/json"},
    )

    assert response.status_code == 422, response.text
    assert response.json() == {"detail": [{"loc": ["body", field], **error}]}
    assert asked == []


def _gated(route: APIRoute) -> bool:
    """Whether an owner's or an administrator's gate guards ``route``."""
    pending = [route.dependant]
    while pending:
        dependant = pending.pop()
        if any(dependant.call is gate for gate in _parameters._people()):
            return True
        pending.extend(dependant.dependencies)
    return False


def test_the_bodies_name_every_account_route_and_every_field_it_takes():
    """A route or a field added later is spoiled here as well, or this fails."""
    from cloud_agent.app import create_app

    taken: dict[tuple[str, str], set[str]] = {}
    for entry in create_app().routes:
        contexts = getattr(entry, "effective_route_contexts", None)
        for served in contexts() if contexts is not None else [entry]:
            route = getattr(served, "original_route", served)
            if not isinstance(route, LocalAuthRoute) or route.body_field is None:
                continue
            if _gated(route):
                continue
            model = route.body_field.field_info.annotation
            fields = {field.alias or name for name, field in model.model_fields.items()}
            taken.update({(method, served.path): fields for method in served.methods})
    sent: dict[tuple[str, str], set[str]] = {}
    for method, path, body in _BODIES:
        sent.setdefault((method, path), set()).update(body)

    assert sent == taken
