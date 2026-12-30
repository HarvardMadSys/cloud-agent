"""A host that only the new control plane can update does not hold up the deployment."""

from __future__ import annotations

import contextlib
import socket
import threading
import time
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pytest
import uvicorn
from tests.support.process_backend import ProcessBackend
from tests.support.storage import partial_storage
from tests.unit.test_deploy_readiness import DEPLOYMENT_SHA, _host, _Store
from tests.unit.test_sandbox_manager_routes import _Supervisor

from cloud_agent.deployment.deploy_readiness import SharedLiveReadiness, shared_live_readiness
from cloud_agent.sandbox_manager.sandbox_manager_routing import (
    PROBE_CREDENTIAL_REFUSED,
    close_sandbox_manager_clients,
)
from cloud_agent.tokens import sandbox_manager_token
from cloud_agent_host.sandbox_manager import create_app
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

STARTED = datetime.now(UTC)
OLD_CREDENTIAL = "one-token-for-every-host-of-the-release-before"


@contextlib.contextmanager
def _sandbox_manager(token: str) -> Iterator[str]:
    """A host's sandbox manager on a real socket; its address."""
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    app = create_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        token=token,
        shared_session_supervisor=_Supervisor(),  # type: ignore[arg-type]
    )
    server = uvicorn.Server(uvicorn.Config(app, log_level="warning", lifespan="off"))
    thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{sock.getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(10)


def _managed(host: str = "managed", **overrides: Any) -> dict[str, Any]:
    """An online host on the previous release that follows the control plane."""
    return _host(
        STARTED + timedelta(seconds=1),
        **{
            "host": host,
            "capabilities": [SHARED_SANDBOX_CAPABILITY],
            "release_follows_control_plane": True,
            **overrides,
        },
    )


async def _check(store: _Store, answers: dict[str, str | None] | None = None):
    async def probe(host: str, url: str, *, force: bool = False) -> str | None:
        return (answers or {}).get(host)

    kwargs = {} if answers is None else {"sandbox_manager_probe": probe}
    return await shared_live_readiness(
        partial_storage(host_pool=store),
        not_before=STARTED,
        expected_deployment_sha=DEPLOYMENT_SHA,
        **kwargs,
    )


@pytest.mark.asyncio
async def test_only_a_managed_host_may_refuse_the_credential(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "a" * 64)

    async def rollout(managed: str, self_managed: str) -> SharedLiveReadiness:
        with (
            _sandbox_manager(managed) as managed_url,
            _sandbox_manager(self_managed) as own_url,
        ):
            try:
                return await _check(
                    _Store(
                        [
                            _host(
                                STARTED + timedelta(seconds=1),
                                host="own",
                                sandbox_manager_url=own_url,
                            ),
                            _managed(sandbox_manager_url=managed_url),
                        ],
                        retained_hosts={"managed"},
                    )
                )
            finally:
                await close_sandbox_manager_clients()

    managed_now = sandbox_manager_token(host="managed")
    own_now = sandbox_manager_token(host="own")

    let_through = await rollout(OLD_CREDENTIAL, own_now)
    assert let_through.ready, let_through.detail
    assert "let through although they refused the control plane's credential" in let_through.detail
    assert let_through.detail.count("managed;") == 1
    assert "also answered" not in let_through.detail

    answered = await rollout(managed_now, own_now)
    assert answered.ready, answered.detail
    assert "retained owners also answered: managed" in answered.detail
    assert "let through" not in answered.detail

    refused = await rollout(managed_now, OLD_CREDENTIAL)
    assert not refused.ready
    assert f"own: control plane cannot use its sandbox manager: {PROBE_CREDENTIAL_REFUSED}" in (
        refused.detail
    )


@pytest.mark.asyncio
async def test_a_self_managed_retained_owner_may_not_refuse_the_credential() -> None:
    verdict = await _check(
        _Store(
            [
                _host(STARTED + timedelta(seconds=1), host="placement"),
                _managed("owner", release_follows_control_plane=False),
            ],
            active_host="placement",
            retained_hosts={"owner"},
        ),
        {"owner": f"{PROBE_CREDENTIAL_REFUSED} (http://owner:8092)"},
    )

    assert not verdict.ready
    assert "owner: control plane cannot use its sandbox manager" in verdict.detail


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [None, f"{PROBE_CREDENTIAL_REFUSED} (http://m:8092)"])
async def test_a_pool_of_only_managed_hosts_passes_once_each_answers(answer: str | None) -> None:
    verdict = await _check(
        _Store(
            [
                _managed("m1"),
                _managed("m2"),
                _managed("old", capabilities=[]),
                _host(STARTED - timedelta(days=9), host="retired", status="offline"),
                # Removed: its credential is gone, so it cannot come back.
                _host(STARTED, host="removed", status="disabled", enrolled=False),
                # A server on its way out, and one that is gone.
                _host(STARTED, host="leaving", status="draining", is_being_released=True),
                _host(STARTED, host="gone", status="offline", is_being_released=True),
            ],
            retained_hosts={"m1"},
        ),
        {"m1": None, "m2": answer},
    )

    assert verdict.ready, verdict.detail
    assert "no host proves the target before activation" in verdict.detail
    assert "rolls its managed hosts forward after activation: m1, m2" in verdict.detail
    assert ("let through" in verdict.detail) is (answer is not None)
    assert verdict.detail.endswith(
        "not checked: old (no shared-sandbox-v1), retired (offline), removed (disabled)"
    )


@pytest.mark.asyncio
async def test_a_managed_host_on_the_target_may_not_refuse_the_credential() -> None:
    """No update follows for it, so nothing would give it another credential."""
    target = shared_deployment_capability(DEPLOYMENT_SHA)
    rows = [_managed("m1"), _managed("m2", capabilities=[SHARED_SANDBOX_CAPABILITY, target])]
    refusal = f"{PROBE_CREDENTIAL_REFUSED} (http://m:8092)"

    verdict = await _check(_Store(rows), {"m1": refusal, "m2": refusal})

    assert not verdict.ready
    assert "m2: control plane cannot use its sandbox manager" in verdict.detail
    assert "m1:" not in verdict.detail


@pytest.mark.asyncio
async def test_a_host_that_appears_during_the_probes_has_to_prove_the_target() -> None:
    store = _Store([_managed()])

    async def probe(host: str, url: str, *, force: bool = False) -> None:
        store.rows.append(_host(datetime.now(UTC), host="own", capabilities=[]))

    verdict = await shared_live_readiness(
        partial_storage(host_pool=store),
        not_before=STARTED,
        expected_deployment_sha=DEPLOYMENT_SHA,
        sandbox_manager_probe=probe,
    )

    assert not verdict.ready
    assert "own: host has not advertised" in verdict.detail


@pytest.mark.asyncio
async def test_a_managed_host_that_comes_online_during_the_probes_is_named_as_such() -> None:
    store = _Store([_managed()])

    async def probe(host: str, url: str, *, force: bool = False) -> None:
        store.rows.append(_managed("late"))

    verdict = await shared_live_readiness(
        partial_storage(host_pool=store),
        not_before=STARTED,
        expected_deployment_sha=DEPLOYMENT_SHA,
        sandbox_manager_probe=probe,
    )

    assert verdict.ready, verdict.detail
    assert verdict.detail.endswith("not checked: late (came online during the check)")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rows", "answers", "reason"),
    [
        ([], {}, "no host is registered"),
        ([_managed(status="offline")], {}, "managed: status is offline"),
        ([_managed(capabilities=[])], {}, "has not advertised"),
        (
            [_managed(last_heartbeat_at=STARTED - timedelta(seconds=1))],
            {},
            "managed host managed: host has not heartbeated since",
        ),
        ([_managed()], {"managed": "unreachable: refused"}, "managed: control plane cannot use"),
        (
            [_managed("m1"), _managed("m2")],
            {"m2": "unreachable: refused"},
            "m2: control plane cannot use its sandbox manager: unreachable",
        ),
        (
            # One that has to prove the target is not excused by those that need not.
            [
                _managed(),
                _host(
                    STARTED + timedelta(seconds=1),
                    host="own",
                    capabilities=[SHARED_SANDBOX_CAPABILITY],
                ),
            ],
            {},
            "own: host has not completed target deployment",
        ),
        (
            # In the middle of its own activation.
            [_managed(), _host(STARTED + timedelta(seconds=1), host="own", capabilities=[])],
            {},
            "own: host has not advertised",
        ),
        (
            [_managed(), _host(STARTED + timedelta(seconds=1), host="own", status="draining")],
            {},
            "own: status is draining",
        ),
        (
            # Its own activation of the target failed.
            [_managed(), _host(STARTED - timedelta(hours=2), host="own", status="offline")],
            {},
            "own: status is offline",
        ),
        (
            [
                _managed(),
                _host(
                    STARTED,
                    host="own",
                    status="enrolling",
                    last_heartbeat_at=None,
                    first_seen_at=STARTED - timedelta(hours=2),
                ),
            ],
            {},
            "own: status is enrolling",
        ),
    ],
)
async def test_managed_hosts_do_not_excuse_an_empty_or_unreachable_pool(
    rows: list[dict[str, Any]], answers: dict[str, str | None], reason: str
) -> None:
    verdict = await _check(_Store(rows), answers)

    assert not verdict.ready
    assert reason in verdict.detail
