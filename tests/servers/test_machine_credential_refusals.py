"""What every route a machine calls refuses, with which answer, and in which order."""

from __future__ import annotations

import hashlib
import hmac
import json
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar
from unittest.mock import AsyncMock

import asyncpg
import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient, Response
from tests.support.services import use_services

from cloud_agent import tokens
from cloud_agent.api import hosts, kept_logins
from cloud_agent.api.deps import bearer_token, get_storage
from cloud_agent.app import create_app
from cloud_agent.domain.attachments import AttachmentLeaseLost
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.relays.mcp import callers as _mcp_relay_callers
from cloud_agent.relays.model import relay as model_relay

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Iterable

    from fastapi import FastAPI

pytestmark = pytest.mark.asyncio

_JOB = "job-current"
_HOST = "runner-a"
_ATTEMPT, _GENERATION = 23, 7
_JOBS = "/v1/agent/worker/jobs/{job_id}/"
_SANDBOX = {"sandbox_generation": 1, "activation_generation": 1}

#: Every route of one job: the method, the path under it, and a body it accepts.
JOB_ROUTES: tuple[tuple[str, str, dict[str, Any] | None], ...] = (
    ("POST", "heartbeat", {}),
    ("GET", "attachments", None),
    ("GET", "attachments/{attachment_id}", None),
    ("POST", "continuity", {}),
    (
        "POST",
        "sandbox/reserve",
        {
            "sandbox_id": "asbx_1",
            "container_name": "container-1",
            "runtime_id": "claude-code",
            "execution_profile": "trusted-v1",
            "host": _HOST,
        },
    ),
    ("POST", "environment-snapshot", {"outcome": "absent"}),
    ("POST", "sandbox/running", {**_SANDBOX, "container_id": "c1", "context_status": "new"}),
    ("POST", "sandbox/residency", {"sandbox_id": "asbx_1"}),
    (
        "POST",
        "sandbox/process",
        {**_SANDBOX, "residency_generation": 1, "process_generation": 1},
    ),
    ("POST", "sandbox/admit", {**_SANDBOX, "residency_generation": 1}),
    (
        "POST",
        "sandbox/settle",
        {**_SANDBOX, "residency_generation": 1, "context_status": "live"},
    ),
    ("POST", "sandbox/abandon", {**_SANDBOX, "lost": False}),
    ("POST", "sandbox/forget", {**_SANDBOX, "sandbox_id": "asbx_1"}),
    ("POST", "resources", {"sampler_version": "shared-member-v1"}),
    (
        "POST",
        "turn-resources",
        {
            "schema_version": 1,
            "measurement_id": "00000000-0000-4000-8000-000000000001",
            "report_seq": 1,
            "state": "final",
            "scope": "member_execution_window",
            "source": "kata-guest-member-window-v1",
            "window": {"duration_ms": 1000, "observed_through_ms": 1000},
            "cpu": {
                "status": "available",
                "method": "live_and_exit_task_counters",
                "usec": 10,
                "capacity_cores": 2.0,
                "reason_codes": [],
            },
            "memory": {
                "status": "available",
                "method": "sampled_member_pss",
                "peak_bytes": 10,
                "sample_interval_ms": 1000,
                "valid_samples": 1,
                "expected_samples": 1,
                "max_gap_ms": 1000,
                "reason_codes": [],
            },
            "storage_io": {
                "status": "unavailable",
                "method": "task_io_accounting",
                "read_bytes": None,
                "write_bytes": None,
                "reason_codes": ["filesystem_attribution_unverified"],
            },
        },
    ),
    ("POST", "terminals/suspend", {"phase": "workspace_preparing"}),
    ("POST", "terminals/resume", None),
    ("POST", "start-failed", {"reason": "launch_failed"}),
    ("POST", "release", {"reason": "launch_failed"}),
    ("POST", "finish", {"state": "succeeded"}),
    ("POST", "questions:changed", None),
    ("POST", "events:batch", {"events": [{"event_type": "lifecycle", "event_seq": 1}]}),
    ("POST", "records", {"number": 1}),
    ("POST", "subscription-login", {"runtime": "codex", "content": "e30="}),
    ("POST", "native-memories", {"runtime": "claude-code", "notes": []}),
)

#: The route of one job that only a host of an earlier release calls. It reads no lease and no body.
_MEASUREMENTS = _JOBS + "measurements"

#: Every route an enrolled host's credential opens.
HOST_ROUTES: tuple[tuple[str, str], ...] = (
    ("POST", "/v1/agent/worker/claim"),
    ("POST", "/v1/agent/worker/wait"),
    ("GET", "/v1/agent/worker/environment-runs/orphans"),
    ("POST", "/v1/agent/worker/environment-runs/claim"),
    ("POST", "/v1/agent/worker/environment-runs/{run_id}"),
    ("GET", "/v1/agent/worker/environment-snapshots/deletions"),
    ("POST", "/v1/agent/worker/environment-snapshots/retired"),
    ("POST", "/v1/agent/worker/environment-snapshots/{snapshot_id}/deleted"),
    ("POST", "/v1/agent/host/heartbeat"),
    ("POST", "/v1/agent/host/archive-requests"),
    ("POST", "/v1/agent/hosts/profiling-policy"),
)

job_routes = pytest.mark.parametrize(
    ("method", "path", "body"), JOB_ROUTES, ids=[f"{m} {p}" for m, p, _ in JOB_ROUTES]
)
#: One route for what the guard every job route shares answers on its own.
_HEARTBEAT = JOB_ROUTES[0]
host_routes = pytest.mark.parametrize(("method", "path"), HOST_ROUTES)


def _each_route_and_the_heartbeat(everywhere: tuple[str, ...], cases: Iterable[str]) -> Any:
    """The cases ``everywhere`` on every job route, and every other case on the heartbeat alone."""
    pairs = [(route, case) for route in JOB_ROUTES for case in everywhere]
    pairs += [(_HEARTBEAT, case) for case in cases if case not in everywhere]
    return pytest.mark.parametrize(
        ("method", "path", "body", "case"),
        [(*route, case) for route, case in pairs],
        ids=[f"{method} {path}-{case}" for (method, path, _), case in pairs],
    )


def _error(kind: str, message: str) -> dict[str, Any]:
    return {"detail": {"error": {"type": kind, "message": message}}}


_LEASE_LOST = _error(
    "lease_lost", "This attempt no longer holds the job lease; stop all work immediately."
)
_UNVERIFIABLE = _error(
    "credentials_unverifiable",
    "This deployment cannot verify worker credentials at the moment. Try again shortly.",
)
_REGISTRATION = {
    "enroll_token": "one-time",
    "name": _HOST,
    "slots_total": 1,
    "sandbox_manager_url": "http://sandbox-manager.test:8092",
}
_NO_DATABASE = _error("unavailable", "Agent jobs require a configured database.")


class _ClosedStore:
    """A store no refused request may read: touching any capability fails the test."""

    def __getattr__(self, name: str) -> Any:
        raise AssertionError(f"a refused request reached the store's {name}")


class _LostLease:
    """A store in which no attempt holds its lease any more."""

    _ANSWERS: ClassVar[dict[str, Any]] = {
        "heartbeat": {"ok": False},
        "get_job": {"id": _JOB, "thread_id": "athr_1"},
        "job_thread_id": "athr_1",
        "host_for_job": {"host": _HOST},
        "record_attempt_turn_summary": "lease_lost",
    }

    def __init__(self) -> None:
        self.fences: list[tuple[int, int]] = []

    def __getattr__(self, _port: str) -> Any:
        return _LostLeasePort(self)

    def answer(self, name: str, kwargs: dict[str, Any]) -> Any:
        if "attempt_id" in kwargs:
            fence = (kwargs["attempt_id"], kwargs.get("lease_generation", _GENERATION))
            self.fences.append(fence)
        if name.endswith(("_worker_attachment", "_worker_attachments")):
            raise AttachmentLeaseLost
        return self._ANSWERS.get(name)


class _LostLeasePort:
    def __init__(self, store: _LostLease) -> None:
        self._store = store

    def __getattr__(self, name: str) -> Any:
        async def call(*_args: Any, **kwargs: Any) -> Any:
            return self._store.answer(name, kwargs)

        return call


@pytest.fixture(scope="module")
def app() -> FastAPI:
    app = create_app()
    use_services(app)
    return app


@pytest_asyncio.fixture()
async def send(app: FastAPI, monkeypatch) -> AsyncIterator[Callable[..., Any]]:
    """Call one route with an ``Authorization`` header and a store."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "machine-credential-test-secret")

    async def call(
        method: str, path: str, authorization: str | None, *, store: Any, body: Any = None
    ) -> Response:
        app.dependency_overrides[get_storage] = lambda: store
        path = path.format(job_id=_JOB, attachment_id=11, run_id="run-1", snapshot_id="snap-1")
        headers = {} if authorization is None else {"Authorization": authorization}
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            return await client.request(
                method, path, headers=headers, **({} if body is None else {"json": body})
            )

    yield call
    app.dependency_overrides.pop(get_storage, None)


def _worker_token(job_id: str = _JOB) -> str:
    return tokens.mint_worker_token(
        job_id=job_id, attempt_id=_ATTEMPT, lease_generation=_GENERATION
    )


def _signed(prefix: str, payload: Any) -> str:
    """A correctly signed credential with contents no minter writes."""
    raw = json.dumps(payload).encode()
    signature = hmac.new(tokens._signing_key(), raw, hashlib.sha256).digest()
    return f"{prefix}.{tokens._b64encode(raw)}.{tokens._b64encode(signature)}"


def _tampered(token: str) -> str:
    prefix, payload, _ = token.split(".")
    return f"{prefix}.{payload}.{tokens._b64encode(b'not the signature')}"


#: The ``Authorization`` headers that carry no bearer credential, given a good
#: one. The scheme is read as ``Bearer`` exactly, on these surfaces.
NO_BEARER: dict[str, Callable[[str], str | None]] = {
    "no header": lambda _token: None,
    "empty header": lambda _token: "",
    "scheme alone": lambda _token: "Bearer",
    "blank bearer": lambda _token: "Bearer   ",
    "no scheme": lambda token: token,
    "lowercase scheme": lambda token: f"bearer {token}",
    "uppercase scheme": lambda token: f"BEARER {token}",
    "tab for a space": lambda token: f"Bearer\t{token}",
    "another scheme": lambda token: f"Basic {token}",
}

#: What a job route refuses, and why. Every one of them is a bearer credential.
WORKER_REFUSALS: dict[str, tuple[Callable[[], str], int, dict[str, Any]]] = {
    **{
        name: (credential, 401, _error("unauthorized", f"Invalid worker token: {reason}"))
        for name, (credential, reason) in {
            "not a token": (lambda: "nonsense", "malformed token"),
            "two parts": (lambda: "ajt.e30", "malformed token"),
            "undecodable": (lambda: "ajt.a.a", "undecodable token"),
            "bad signature": (lambda: _tampered(_worker_token()), "bad signature"),
            "bad claims": (lambda: _signed("ajt", {"j": _JOB}), "bad claims"),
            "retired scope": (
                lambda: _signed("ajt", {"j": _JOB, "a": _ATTEMPT, "g": _GENERATION, "s": "mcp"}),
                "unknown scope 'mcp'",
            ),
            "host credential": (lambda: tokens.mint_host_token(host=_HOST), "malformed token"),
            "residency credential": (
                lambda: tokens.mint_residency_mcp_token(thread_id="athr_1", residency_generation=1),
                "malformed token",
            ),
        }.items()
    },
    "another job's token": (lambda: _worker_token("job-other"), 409, _LEASE_LOST),
}


async def test_the_tables_name_every_machine_route(app: FastAPI):
    """A route added later is refused here too, or this says it is missing."""
    host_only = ("/v1/agent/worker/", "/v1/agent/host/", "/v1/agent/hosts/")
    served = {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if path.startswith(host_only)
        for method in operations
    }
    # Registration spends a one-time token from the body: it has no credential yet.
    served.discard(("POST", "/v1/agent/host/register"))

    assert served == {
        *((method, _JOBS + path) for method, path, _ in JOB_ROUTES),
        *HOST_ROUTES,
        ("POST", _MEASUREMENTS),
    }


@_each_route_and_the_heartbeat(("no header",), NO_BEARER)
async def test_a_job_route_needs_a_bearer_credential(send, method, path, body, case):
    response = await send(
        method, _JOBS + path, NO_BEARER[case](_worker_token()), store=_ClosedStore(), body=body
    )

    assert response.status_code == 401
    assert response.json() == _error("unauthorized", "Missing worker token.")
    # The routes that mark every answer uncacheable mark a refusal too.
    uncacheable = {"turn-resources", "subscription-login", "native-memories"}
    assert response.headers.get("cache-control") == ("no-store" if path in uncacheable else None)


@_each_route_and_the_heartbeat(("another job's token", "bad signature"), WORKER_REFUSALS)
async def test_a_job_route_refuses_every_other_credential(send, method, path, body, case):
    credential, status, answer = WORKER_REFUSALS[case]
    response = await send(
        method, _JOBS + path, f"Bearer {credential()}", store=_ClosedStore(), body=body
    )

    assert (response.status_code, response.json()) == (status, answer)


@job_routes
async def test_a_job_route_says_there_is_no_database_before_it_reads_the_credential(
    send, method, path, body
):
    response = await send(method, _JOBS + path, None, store=None, body=body)

    assert (response.status_code, response.json()) == (503, _NO_DATABASE)


@pytest.mark.parametrize("body", [None, {"record": {"operation": "attempt.startup"}, "run": {}}])
async def test_the_startup_that_an_earlier_host_measured_is_taken_and_not_kept(send, body):
    """Any other answer makes that host log a warning for each of its turns, or ask again.

    Its turn may be over by then, so the lease is not asked for either.
    """
    response = await send(
        "POST", _MEASUREMENTS, f"Bearer {_worker_token()}", store=_ClosedStore(), body=body
    )

    assert (response.status_code, response.content) == (204, b"")


@pytest.mark.parametrize("case", ["no header", *WORKER_REFUSALS])
async def test_a_measured_startup_needs_its_jobs_credential(send, case):
    if case in WORKER_REFUSALS:
        credential, status, answer = WORKER_REFUSALS[case]
        authorization = f"Bearer {credential()}"
    else:
        authorization, status = None, 401
        answer = _error("unauthorized", "Missing worker token.")
    response = await send("POST", _MEASUREMENTS, authorization, store=_ClosedStore(), body={})

    assert (response.status_code, response.json()) == (status, answer)


async def test_a_job_route_without_the_signing_key_asks_the_runner_to_try_again(
    send, monkeypatch, caplog
):
    """A 503, which a runner retries while its lease holds; a 401 would end its turn."""
    method, path, body = _HEARTBEAT
    minted = _worker_token()
    monkeypatch.delenv("AGENT_CONTROL_TOKEN_SECRET")
    for token in (minted, "ajt.e30.e30"):
        response = await send(
            method, _JOBS + path, f"Bearer {token}", store=_ClosedStore(), body=body
        )

        assert (response.status_code, response.json()) == (503, _UNVERIFIABLE)
        assert response.headers["retry-after"] == "5"
        assert not [record for record in caplog.records if record.exc_info]
        assert token not in caplog.text

    # What is no worker token at all is still told so.
    response = await send(method, _JOBS + path, "Bearer nonsense", store=_ClosedStore(), body=body)
    assert response.status_code == 401


@pytest.mark.parametrize("path", [path for _, path, body in JOB_ROUTES if body is not None])
async def test_a_job_route_refuses_an_invalid_body_before_the_credential(send, path):
    """A runner's 422 is never reported as a 401."""
    response = await send("POST", _JOBS + path, None, store=_ClosedStore(), body=[])

    assert response.status_code == 422


async def test_a_running_turn_outlives_a_cleared_signing_key_but_not_a_replaced_one(
    send, monkeypatch
):
    """What an administrator's change does to a token a runner already holds."""
    token = f"Bearer {_worker_token()}"

    async def heartbeat() -> int:
        response = await send(
            "POST", _JOBS + "heartbeat", token, store=_LostLease(), body={"lease_ttl_seconds": 90}
        )
        return response.status_code

    assert await heartbeat() == 409  # Verified, and refused by the store's fence.
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "")
    assert await heartbeat() == 503
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "machine-credential-test-secret")
    assert await heartbeat() == 409
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "another-signing-key")
    assert await heartbeat() == 401


async def test_an_invalid_attachment_id_is_refused_before_the_credential(send):
    response = await send(
        "GET", f"{_JOBS}attachments/not-a-number", None, store=_ClosedStore(), body=None
    )

    assert response.status_code == 422


@job_routes
async def test_a_superseded_attempt_is_refused_by_its_own_fence(
    send, monkeypatch, method, path, body
):
    """A worker token carries no expiry: it dies with its lease, in the store."""
    keep = AsyncMock(return_value="lease_lost")
    monkeypatch.setattr(kept_logins, "keep_chat_login", keep)
    store = _LostLease()
    response = await send(method, _JOBS + path, f"Bearer {_worker_token()}", store=store, body=body)

    if path == "subscription-login":
        fence = keep.await_args.kwargs
        store.fences.append((fence["attempt_id"], fence["lease_generation"]))
    assert store.fences == [(_ATTEMPT, _GENERATION)]
    assert response.status_code == 409
    if path == "release":
        assert response.json()["detail"]["error"]["type"] == "turn_not_releasable"
    else:
        assert response.json() == _LEASE_LOST


#: What ``authenticate_host`` refuses, and why.
HOST_REFUSALS: dict[str, tuple[Callable[[], str], str]] = {
    "not a token": (lambda: "nonsense", "malformed token"),
    "two parts": (lambda: "aht.e30", "malformed token"),
    "undecodable": (lambda: "aht.a.a", "undecodable token"),
    "bad signature": (lambda: _tampered(tokens.mint_host_token(host=_HOST)), "bad signature"),
    "another scope": (lambda: _signed("aht", {"h": _HOST, "s": "full"}), "not a host credential"),
    "no host": (lambda: _signed("aht", {"h": "", "s": "host"}), "bad claims"),
    "worker token": (_worker_token, "malformed token"),
}
_HOST_REVOKED = _error("unauthorized", "This host credential is no longer valid.")


async def _refused_for_now(send, method: str, path: str, good: str, caplog) -> None:
    """Without the signing key a host credential, good or made up, gets a quiet 503."""
    for token in (good, "aht.e30.e30"):
        response = await send(method, path, f"Bearer {token}", store=_ClosedStore())
        assert (response.status_code, response.json()) == (
            503,
            _error(
                "credentials_unverifiable",
                "This deployment cannot verify host credentials at the moment. Try again shortly.",
            ),
        )
        assert response.headers["retry-after"] == "30"
        assert token not in caplog.text
    assert not [record for record in caplog.records if record.exc_info]


@host_routes
async def test_a_host_route_says_what_is_wrong_with_the_credential(
    send, monkeypatch, caplog, method, path
):
    good = tokens.mint_host_token(host=_HOST)
    for header in NO_BEARER.values():
        response = await send(method, path, header(good), store=_ClosedStore())
        assert (response.status_code, response.json()) == (
            401,
            _error("unauthorized", "Missing host credential."),
        ), header(good)
    for credential, reason in HOST_REFUSALS.values():
        response = await send(method, path, f"Bearer {credential()}", store=_ClosedStore())
        assert (response.status_code, response.json()) == (
            401,
            _error("unauthorized", f"Invalid host credential: {reason}"),
        )

    response = await send(method, path, None, store=None)
    assert response.status_code == 503
    monkeypatch.delenv("AGENT_CONTROL_TOKEN_SECRET")
    for header in (None, "Bearer nonsense", "Bearer ajt.e30.e30"):
        response = await send(method, path, header, store=_ClosedStore())
        assert response.status_code == 401, header
    await _refused_for_now(send, method, path, good, caplog)

    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "another-signing-key")
    response = await send(method, path, f"Bearer {good}", store=_ClosedStore())
    assert (response.status_code, response.json()) == (
        401,
        _error("unauthorized", "Invalid host credential: bad signature"),
    )


async def test_registering_without_the_signing_key_keeps_the_enrollment_token(send, monkeypatch):
    """No credential can be minted, so the one-time token must not be spent on trying."""
    pool = SimpleNamespace(
        consume_enroll_token=AsyncMock(return_value=True),
        register_host=AsyncMock(return_value={"host": _HOST, "status": "enrolling"}),
    )
    store = SimpleNamespace(host_pool=pool)
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "")
    monkeypatch.setattr(hosts, "_probed_sandbox_manager_error", AsyncMock(return_value=None))

    refused = await send("POST", "/v1/agent/host/register", None, store=store, body=_REGISTRATION)

    assert refused.status_code == 503
    assert refused.headers["retry-after"] == "5"
    assert refused.json()["detail"]["error"]["type"] == "credentials_unverifiable"
    pool.consume_enroll_token.assert_not_awaited()
    pool.register_host.assert_not_awaited()

    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "machine-credential-test-secret")
    accepted = await send("POST", "/v1/agent/host/register", None, store=store, body=_REGISTRATION)
    assert accepted.status_code == 200, accepted.text
    pool.consume_enroll_token.assert_awaited_once()


async def test_a_key_cleared_while_the_enrollment_token_is_spent_costs_nothing(send, monkeypatch):
    """The credential is already minted by then, so the host still gets it."""

    async def spend(**_kwargs: Any) -> bool:
        monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "")
        return True

    register = AsyncMock(return_value={"host": _HOST, "status": "enrolling"})
    pool = SimpleNamespace(consume_enroll_token=spend, register_host=register)
    monkeypatch.setattr(hosts, "_probed_sandbox_manager_error", AsyncMock(return_value=None))

    response = await send(
        "POST",
        "/v1/agent/host/register",
        None,
        store=SimpleNamespace(host_pool=pool),
        body=_REGISTRATION,
    )

    assert response.status_code == 200, response.text
    credential = response.json()["credential"]
    assert register.await_args.kwargs["credential_hash"] == hash_secret(credential)


@pytest.mark.parametrize("failure", ["refused", "raises"])
async def test_a_credential_minted_for_an_unusable_enrollment_token_is_dropped(
    send, monkeypatch, caplog, failure
):
    minted: list[str] = []

    def mint(*, host: str) -> str:
        minted.append(tokens.mint_host_token(host=host))
        return minted[-1]

    monkeypatch.setattr(hosts, "mint_host_token", mint)
    outcome = {"return_value": False}
    if failure == "raises":
        outcome = {"side_effect": asyncpg.CannotConnectNowError("starting up")}
    register = AsyncMock()
    pool = SimpleNamespace(consume_enroll_token=AsyncMock(**outcome), register_host=register)
    caplog.set_level("DEBUG")

    response = await send(
        "POST",
        "/v1/agent/host/register",
        None,
        store=SimpleNamespace(host_pool=pool),
        body=_REGISTRATION,
    )

    assert response.status_code == (401 if failure == "refused" else 503)
    (credential,) = minted
    assert credential not in response.text
    assert credential not in caplog.text
    register.assert_not_awaited()


@host_routes
async def test_a_revoked_or_replaced_host_credential_is_refused_by_the_live_row(send, method, path):
    """Its signature stays good, so the row decides, on the credential's own hash."""
    credential = tokens.mint_host_token(host=_HOST)
    pool = SimpleNamespace(authenticate_host=AsyncMock(return_value=None))
    response = await send(
        method, path, f"Bearer {credential}", store=SimpleNamespace(host_pool=pool)
    )

    assert (response.status_code, response.json()) == (401, _HOST_REVOKED)
    pool.authenticate_host.assert_awaited_once_with(
        host=_HOST, credential_hash=hash_secret(credential)
    )


@pytest.mark.parametrize(
    ("header", "exact", "any_case"),
    [
        (None, None, None),
        ("", None, None),
        ("Bearer", None, None),
        ("Bearer ", None, None),
        ("Bearer    ", None, None),
        ("Bearer secret", "secret", "secret"),
        ("Bearer   secret  ", "secret", "secret"),
        ("Bearer two words", "two words", "two words"),
        ("bearer secret", None, "secret"),
        ("BEARER secret", None, "secret"),
        ("Bearer\tsecret", None, None),
        (" Bearer secret", None, None),
        ("Bearersecret", None, None),
        ("Basic secret", None, None),
        ("Token secret", None, None),
        ("secret", None, None),
    ],
)
async def test_which_surfaces_read_the_bearer_scheme_in_any_case(
    monkeypatch, header, exact, any_case
):
    """The two relays do, because a CLI writes the header; everything else is exact."""
    assert bearer_token(header) == exact

    headers = {} if header is None else {"authorization": header}
    assert model_relay._presented(SimpleNamespace(headers=headers)) == any_case
    if any_case is None:
        status, error = (
            401,
            ("invalid_request_error", "This endpoint takes a chat's MCP credential."),
        )
    else:
        # A chat's own credential passes the door, and only then is the store missed.
        monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "machine-credential-test-secret")
        token = tokens.mint_residency_mcp_token(thread_id="athr_1", residency_generation=1)
        header = header.replace(any_case, token)
        status, error = (
            503,
            ("invalid_request_error", "MCP is unavailable without a configured database."),
        )
    with pytest.raises(_mcp_relay_callers.HTTPException) as refused:
        await _mcp_relay_callers.authorize_fence(header, None)
    assert (refused.value.status_code, refused.value.detail) == (status, _error(*error)["detail"])
