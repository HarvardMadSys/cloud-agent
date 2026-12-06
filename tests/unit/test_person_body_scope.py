"""The body check reads who a route serves: a person's body is refused, a host's is not.

A route an owner or an administrator calls refuses a string holding NUL or half
a surrogate pair, in a key as in a value, and so does a route whose class marks
its body as a person's, as every account route's does, signed in or not. A
host's route is left to its own model, which keeps what a host reports. Every
body the application takes is one or the other, and everything it serves is a
FastAPI route or named here, so a route added later cannot take a person's text
unchecked.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from cloud_agent.api import _parameters
from cloud_agent.api._body_limits import HostBodyLimitRoute
from cloud_agent.api._local_auth import LocalAuthRoute
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api._parameters import refuse_unstorable_parameters
from cloud_agent.app import install_admin_no_store


@pytest.fixture
def client() -> TestClient:
    app = FastAPI(dependencies=[Depends(refuse_unstorable_parameters)])
    # The application's own answers, which keep a repeated surrogate encodable.
    install_admin_no_store(app)
    app.dependency_overrides[authenticate_agent_owner] = lambda: {"user_id": "owner"}

    @app.post("/owner")
    async def owner(
        body: dict[str, Any], _user: dict[str, Any] = Depends(authenticate_agent_owner)
    ) -> dict[str, Any]:
        return body

    @app.post("/host")
    async def host(body: dict[str, Any]) -> dict[str, Any]:
        return body

    accounts = APIRouter(route_class=LocalAuthRoute)

    @accounts.post("/account")
    async def account(body: dict[str, Any]) -> dict[str, Any]:
        return body

    app.include_router(accounts)
    return TestClient(app)


def _post(client: TestClient, path: str, body: Any, kind: str = "application/json") -> Any:
    return client.post(path, content=json.dumps(body).encode(), headers={"Content-Type": kind})


@pytest.mark.parametrize(
    ("body", "loc", "kind"),
    [
        ({"prompt": "a\x00b"}, ["body", "prompt"], "string_pattern_mismatch"),
        (
            {"goal": {"objective": ["ok", "c\ud83d"]}},
            ["body", "goal", "objective", 1],
            "string_unicode",
        ),
        ({"tools": {"run\x00": True}}, ["body", "tools", "run\x00"], "string_pattern_mismatch"),
    ],
)
def test_a_persons_body_holding_unstorable_text_is_refused(
    client: TestClient, body: dict[str, Any], loc: list[Any], kind: str
):
    response = _post(client, "/owner", body)

    assert response.status_code == 422
    assert [(error["loc"], error["type"]) for error in response.json()["detail"]] == [(loc, kind)]


def test_a_host_body_and_a_clean_body_pass(client: TestClient):
    assert _post(client, "/host", {"content": "cat\x00/proc/self/cmdline"}).status_code == 200
    assert _post(client, "/owner", {"prompt": "fix it"}).status_code == 200
    assert (
        _post(client, "/owner", {"prompt": "a\x00b"}, "application/merge-patch+json").status_code
        == 422
    )


def test_only_a_persons_body_is_walked(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    """A host's body is not read at all, since nothing in it would be refused."""
    walked: list[Any] = []
    strings = _parameters._strings

    def walk(body: Any) -> Any:
        walked.append(body)
        return strings(body)

    monkeypatch.setattr(_parameters, "_strings", walk)

    assert _post(client, "/host", {"events": [{"delta": "naïve — ✓"}]}).status_code == 200
    assert walked == []
    assert _post(client, "/owner", {"prompt": "naïve — ✓"}).status_code == 200
    assert walked == [{"prompt": "naïve — ✓"}]


@pytest.mark.parametrize(
    ("body", "loc", "kind"),
    [
        ({"use_case": "a\x00b"}, ["body", "use_case"], "string_pattern_mismatch"),
        ({"password": "c\ud83d"}, ["body", "password"], "string_unicode"),
        ({"x\x00": "y"}, ["body", "x\x00"], "string_pattern_mismatch"),
        # A key is where the error is; UTF-8 cannot carry half a pair, so it is replaced.
        ({"x\ud83d": "y"}, ["body", "x\ufffd"], "string_unicode"),
    ],
)
def test_an_account_route_refuses_unstorable_text_with_nobody_signed_in(
    client: TestClient, body: dict[str, Any], loc: list[Any], kind: str
):
    """Its answer names the field and the rule, as every account route's 422 does.

    Never the value: it may be a password.
    """
    response = _post(client, "/account", body)

    assert response.status_code == 422
    (error,) = response.json()["detail"]
    assert (error["loc"], error["type"]) == (loc, kind)
    assert set(error) == {"loc", "msg", "type"}


def test_an_account_routes_clean_text_passes(client: TestClient):
    """An astral character is one code point, whatever escapes the client sent."""
    response = _post(client, "/account", {"use_case": "naïve — ✓ 🚀"})

    assert response.status_code == 200
    assert response.json() == {"use_case": "naïve — ✓ 🚀"}


def test_a_route_class_marks_a_persons_body_only_by_saying_so_itself():
    """A subclass of the account routes' class is checked only if it sets the mark too."""

    class Webhook(LocalAuthRoute):
        pass

    class Account(LocalAuthRoute):
        body_written_by_a_person = True

    async def take(body: dict[str, Any]) -> dict[str, Any]:
        return body

    assert _parameters._written_by_a_person(LocalAuthRoute("/a", take, methods=["POST"]))
    assert _parameters._written_by_a_person(Account("/b", take, methods=["POST"]))
    assert not _parameters._written_by_a_person(Webhook("/c", take, methods=["POST"]))


#: Bodies a machine sends without being a host, each with why. Keyed by method
#: and served path, so nothing inherits an exemption by sharing a prefix.
_MACHINE_BODIES = {
    ("POST", "/v1/compute/node-registrations"): (
        "a new compute node's host keys and its one-time token; it is not a host yet"
    ),
}


#: What the application serves that is not a FastAPI route, keyed by kind and
#: served path, each with why no person's text reaches the database through it
#: unchecked. The check is a FastAPI dependency, which a mount or a websocket
#: route never runs.
_NOT_ROUTES: dict[tuple[str, str], str] = {}


def _served() -> tuple[list[tuple[str, str, APIRoute]], list[tuple[str, str]]]:
    """Each body the application takes, and everything it serves that is not a route.

    A body is ``(method, path, route)``, where ``route`` is what the check
    reads, ``request.scope["route"]``: the route its router holds, not an
    include's view of it. Anything else is ``(kind, path)``.
    """
    from cloud_agent.app import create_app

    bodies: list[tuple[str, str, APIRoute]] = []
    others: list[tuple[str, str]] = []
    for entry in create_app().routes:
        contexts = getattr(entry, "effective_route_contexts", None)
        for context in contexts() if contexts is not None else [entry]:
            route = getattr(context, "original_route", context)
            if not isinstance(route, APIRoute):
                served = getattr(context, "starlette_route", None) or route
                others.append((type(route).__name__, getattr(served, "path", "")))
            elif route.body_field is not None:
                bodies.extend((method, context.path, route) for method in sorted(context.methods))
    return bodies, others


def test_every_body_the_application_takes_is_a_persons_or_a_machines():
    """A person's body is checked, and a machine's report is not.

    A route added later is checked by its class marking its body as a
    person's, as an account route's does, or by calling an owner's or an
    administrator's gate. Any other body must be a machine's: a host's, on the
    route class every host surface uses, or one named above. A public route a
    person calls that is neither fails here until it is one, and so does
    anything served that is not a FastAPI route until it is named above.
    """
    served, others = _served()
    checked = {
        (method, path) for method, path, route in served if _parameters._written_by_a_person(route)
    }
    machines = {
        (method, path)
        for method, path, route in served
        if isinstance(route, HostBodyLimitRoute) or (method, path) in _MACHINE_BODIES
    }
    # The walk is not answering an empty question.
    assert {("POST", "/v1/auth/signup"), ("POST", "/v1/waitlist"), ("POST", "/v1/agent/jobs")} <= (
        checked
    )
    assert {("POST", "/v1/agent/host/heartbeat"), *_MACHINE_BODIES} <= machines
    assert not checked & machines, f"a machine's report would be refused: {checked & machines}"
    neither = sorted({(method, path) for method, path, _route in served} - checked - machines)
    assert not neither, (
        "these take a body that is neither checked as a person's nor a machine's. Check a "
        "route a person calls: behind an owner's or an administrator's gate, or on a route "
        "class that sets body_written_by_a_person itself (api/_parameters.py). Serve a host's "
        "route with HostBodyLimitRoute, or name any other machine's in _MACHINE_BODIES here, "
        f"with who sends it: {neither}"
    )
    unnamed = sorted(set(others) - set(_NOT_ROUTES))
    assert not unnamed, (
        "these are not FastAPI routes, so the body check never runs for them: serve them as "
        "routes, or name them in _NOT_ROUTES here with why no person's text reaches the "
        f"database through them unchecked: {unnamed}"
    )
