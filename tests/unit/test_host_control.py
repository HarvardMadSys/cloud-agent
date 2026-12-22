"""The host's own control-plane calls keep one connection instead of opening one each.

An idle host claims, waits and claims again, and each call used to open a
connection and build an SSL context of its own. These run against a real local
HTTP/1.1 server, because a connection that is reused is only visible to one.
"""

from __future__ import annotations

import http.server
import threading
from typing import TYPE_CHECKING, Any

import httpx
import pytest

from cloud_agent_host import claimed_job, control_plane_client
from cloud_agent_host.service import host_control, profiling_policy

if TYPE_CHECKING:
    from collections.abc import Iterator


@pytest.fixture
def control_plane() -> Iterator[tuple[str, list[int], list[tuple[str, str]]]]:
    """A local control plane with no work, counting connections and credentials."""
    connections: list[int] = []
    seen: list[tuple[str, str]] = []

    class Handler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self) -> None:
            super().setup()
            connections.append(1)

        def do_POST(self) -> None:
            self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, self.headers["Authorization"]))
            body = b'{"token": "t"}' if self.path.endswith("/wait") else b"null"
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args: Any) -> None:
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}", connections, seen
    finally:
        server.shutdown()
        server.server_close()


def _idle_cycle(url: str, client: Any = None) -> None:
    """One empty claim and the wait after it."""
    claimed = host_control.claim_payload(
        base_url=url, host_credential="aht.host", worker_id="w", lease_ttl=120.0, client=client
    )
    assert claimed is None
    answer = host_control.wait_for_work(
        base_url=url, host_credential="aht.host", since=None, timeout_s=5.0, client=client
    )
    assert answer == host_control.WorkWait("t")


def test_claims_waits_and_a_release_share_one_connection(control_plane) -> None:
    url, connections, seen = control_plane
    with control_plane_client.keepalive_client() as client:
        for _ in range(3):
            _idle_cycle(url, client)
        assert host_control.release_turn(
            base_url=url,
            worker_token="ajt.turn",
            job_id="ajob_1",
            reason="launch_failed",
            client=client,
        )

    assert len(connections) == 1
    # Credentials still travel per request: the release sends its turn's token.
    assert seen[-1] == ("/v1/agent/worker/jobs/ajob_1/release", "Bearer ajt.turn")
    assert {credential for _path, credential in seen[:-1]} == {"Bearer aht.host"}


def test_the_host_lets_an_idle_connection_go_before_the_control_plane_does() -> None:
    """uvicorn closes an idle connection after its keep-alive timeout.

    A request sent on a connection the server is closing is lost with it, so the
    host must let go first. The control plane runs uvicorn at its default.
    """
    import uvicorn

    server_idle_s = uvicorn.Config(app="cloud_agent.app:create_app").timeout_keep_alive
    keepalive = control_plane_client._CONTROL_PLANE_LIMITS.keepalive_expiry
    assert keepalive is not None
    assert keepalive < server_idle_s


def test_a_turns_client_and_the_profiling_poll_let_an_idle_connection_go_first_too(
    monkeypatch,
) -> None:
    """A turn's client and the profiling poll are built with the claim loop's limits.

    Both talk to the same control plane. The turn's client carries its event
    uploads, lease renewals and sandbox reservation, and the reservation is
    not retried: a request lost with a closing connection failed the turn.
    httpx keeps the limits only in its connection pool, so they are read where
    each client is built, and each keeps its own timeout and headers.
    """
    built: list[tuple[httpx.Client, httpx.Limits | None]] = []
    build = httpx.Client

    def recorded(**kwargs: Any) -> httpx.Client:
        client = build(**kwargs)
        built.append((client, kwargs.get("limits")))
        return client

    monkeypatch.setattr(httpx, "Client", recorded)
    control_plane_client.ControlPlane("http://control.test", "ajt.turn", timeout=12.0).close()
    profiling_policy.ProfilingPolicySync(
        base_url="http://control.test", credential="aht.host", host="host-a"
    ).stop()

    (turn, turn_limits), (poll, poll_limits) = built
    assert turn_limits == poll_limits == control_plane_client._CONTROL_PLANE_LIMITS
    assert turn.timeout == httpx.Timeout(12.0)
    assert turn.headers["Authorization"] == "Bearer ajt.turn"
    assert poll.timeout == httpx.Timeout(profiling_policy.REQUEST_TIMEOUT_S)


@pytest.mark.parametrize(
    ("status", "body", "outcome"),
    [
        (200, {"token": "abc:3", "environment": "abc:7"}, host_control.WorkWait("abc:3", "abc:7")),
        # One it cannot read is taken for no announcement.
        (200, {"token": "abc:3", "environment": 7}, host_control.WorkWait("abc:3")),
        (401, {"detail": "unauthorized"}, httpx.HTTPStatusError),
    ],
)
def test_the_wait_request_and_how_its_answers_are_read(monkeypatch, status, body, outcome):
    sent: dict[str, Any] = {}

    def post(url: str, **kwargs: Any) -> httpx.Response:
        sent.update(url=url, **kwargs)
        return httpx.Response(status, json=body, request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)

    def call() -> host_control.WorkWait:
        return host_control.wait_for_work(
            base_url="http://control/", host_credential="aht.cred", since="abc:2", timeout_s=5.0
        )

    if isinstance(outcome, host_control.WorkWait):
        assert call() == outcome
    else:
        with pytest.raises(outcome):
            call()
    assert sent["url"] == "http://control/v1/agent/worker/wait"
    assert sent["json"] == {"since": "abc:2", "timeout_seconds": 5.0}
    assert sent["headers"] == {"Authorization": "Bearer aht.cred"}
    assert sent["timeout"] > 5.0, "the control plane answers before the client gives up"


def test_an_unreachable_control_plane_is_reported_as_one(monkeypatch):
    def post(url: str, **_kwargs: Any) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=httpx.Request("POST", url))

    monkeypatch.setattr(httpx, "post", post)
    with pytest.raises(claimed_job.ClaimUnreachable):
        host_control.wait_for_work(
            base_url="http://control", host_credential="aht.cred", since=None, timeout_s=5.0
        )


#: A claim value; repeated characters, so it reads as no real credential.
_CLAIM_VALUE = "q" * 24


def test_a_turns_client_masks_the_claims_secrets_from_its_first_write() -> None:
    """The secrets arrive with the client, so nothing it uploads precedes them."""
    control = control_plane_client.ControlPlane(
        "http://control.test", "ajt.turn", secrets={"CLAIM_VALUE": _CLAIM_VALUE}
    )
    try:
        assert _CLAIM_VALUE not in control.redactor.text(f"value is {_CLAIM_VALUE}")
    finally:
        control.close()
    plain = control_plane_client.ControlPlane("http://control.test", "ajt.turn")
    try:
        assert plain.redactor.text(f"value is {_CLAIM_VALUE}") == f"value is {_CLAIM_VALUE}"
    finally:
        plain.close()
