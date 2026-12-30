"""A lost SSH connection or an unreadable read is tried again; requests at the provider are not."""

from __future__ import annotations

import asyncio

import httpx
import pytest
from tests.unit import test_compute_chameleon as chameleon
from tests.unit.test_compute_placement import UNPLACED_ID, _chosen, _preferring, _seen
from tests.unit.test_compute_providers import CONFIG, EXPERIMENT, provider
from tests.unit.test_compute_reconcile import (
    NOW,
    REF,
    TARGET,
    _arm_upgrade,
    _host_view,
    harness,
    observed,
)

from cloud_agent.application.compute.compute_passing_errors import passes
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    ExtendRequest,
    OperationIntent,
    ProviderCapabilities,
    ProviderError,
    ProviderReceipt,
    ResourceRef,
)
from cloud_agent.ports.external.host_bootstrap import BootstrapResult, HostInventory
from cloud_agent_shared.shared_protocol import shared_deployment_capability

LOST = "SSH verification or remote deployment step failed"


@pytest.fixture
def alerts(monkeypatch) -> list[tuple[str, str]]:
    sent: list[tuple[str, str]] = []

    async def deliver(event, details):
        sent.append((event, details["reason"]))

    monkeypatch.setattr("cloud_agent.application.compute.compute_steps.deliver_event", deliver)
    return sent


def _lost_connection() -> ProviderError:
    """What the SSH transport raises when the client exits with status 255."""
    return ProviderError("ssh_connection_failed", LOST)


def _unreadable() -> ProviderError:
    """What a provider adapter raises for a read whose answer is no JSON."""
    return ProviderError("invalid_response", "CloudLab returned invalid JSON", retryable=True)


def _waits(h) -> list[float | None]:
    return [
        call.kwargs["retry_after_seconds"] for call in h.repository.finish_operation.await_args_list
    ]


async def _run(h, times: int = 1) -> None:
    for _ in range(times):
        h.operation["state"] = "running"
        await h.reconciler.execute(h.operation)


def _known(step: str, **result) -> dict:
    return {"kind": "acquire", "step": step, "result": {"resource_ref": {"x": 1}, **result}}


@pytest.mark.parametrize(
    ("operation", "code", "expected"),
    [
        (_known("deploying"), "ssh_connection_failed", True),
        (_known("deploying"), "result_unknown", True),
        (_known("resource_ready"), "ssh_connection_failed", True),
        (_known("verifying_host"), "ssh_connection_failed", True),
        (_known("staging"), "ssh_connection_failed", True),
        # The first copy may still run on the old server.
        (_known("copying"), "ssh_connection_failed", False),
        # A request that creates or deletes something at the provider.
        (_known("advancing"), "result_unknown", False),
        (_known("releasing_failed"), "result_unknown", False),
        ({"kind": "acquire", "step": "acquiring", "result": {}}, "result_unknown", False),
        # The first contact with a server an administrator adds.
        ({"kind": "acquire", "step": "pending", "result": {}}, "ssh_connection_failed", False),
        (
            {"kind": "retire", "step": "checking_retention", "result": {"runners_stopping": True}},
            "ssh_connection_failed",
            True,
        ),
        # Its first read of a server attached over SSH.
        ({"kind": "retire", "step": "checking_retention"}, "ssh_connection_failed", True),
        (
            {"kind": "retire", "step": "releasing", "result": {"runners_stopping": True}},
            "result_unknown",
            False,
        ),
        ({"kind": "upgrade", "step": "deploying"}, "ssh_connection_failed", True),
        ({"kind": "upgrade", "step": "restoring"}, "ssh_connection_failed", True),
        # Node moves, renewals and reads of a server have rules of their own.
        ({"kind": "rotate", "step": "copying_final"}, "ssh_connection_failed", False),
        ({"kind": "extend", "step": "pending"}, "invalid_response", False),
        ({"kind": "inspect", "step": "pending"}, "invalid_response", False),
        # The remote step ran and failed.
        (_known("deploying"), "remote_step_failed", False),
    ],
)
def test_the_steps_that_are_run_again(operation, code, expected):
    assert passes(operation, code, retryable=code == "invalid_response") is expected


def test_only_an_unreadable_answer_to_a_read_passes():
    for kind in ("acquire", "retire", "upgrade", "discard"):
        operation = {"kind": kind, "step": "pending", "result": {}}
        assert passes(operation, "invalid_response", retryable=True)
        assert not passes(operation, "invalid_response", retryable=False)


@pytest.mark.parametrize("where", ["deploy", "readiness"])
@pytest.mark.asyncio
async def test_a_deployment_goes_on_after_lost_connections(monkeypatch, alerts, where):
    h = harness(monkeypatch)
    step = getattr(h.bootstrap, where)
    step.side_effect = [_lost_connection(), _lost_connection(), step.return_value]

    await _run(h, 2)
    assert h.operation["state"] == "waiting"
    reasons = h.operation["result"]["blocked_reasons"]
    assert reasons == [{"code": "ssh_connection_failed", "message": LOST}]
    await _run(h)

    assert h.operation["state"] == "succeeded"
    assert _waits(h)[:2] == [30, 60]
    assert h.operation["result"]["blocked_reasons"] == []
    h.provider.acquire.assert_awaited_once()
    assert alerts == []


@pytest.mark.parametrize("where", ["quiesce", "inventory"])
@pytest.mark.asyncio
async def test_a_release_goes_on_after_a_lost_connection(monkeypatch, alerts, where):
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(complete=True)
    step = getattr(h.bootstrap, where)
    step.side_effect = [_lost_connection(), step.return_value]

    await _run(h)
    assert h.operation["state"] == "waiting"
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()
    await _run(h)

    assert h.operation["state"] == "succeeded"
    h.provider.release.assert_awaited_once()
    assert alerts == []


@pytest.mark.parametrize("where", ["deploy", "readiness"])
@pytest.mark.asyncio
async def test_an_update_goes_on_after_a_lost_connection(monkeypatch, alerts, where):
    h = harness(monkeypatch, identified=True)
    release = _arm_upgrade(monkeypatch, h)
    h.host_pool.get_host.return_value = _host_view(capabilities=[])
    ready = getattr(h.bootstrap, where).return_value
    getattr(h.bootstrap, where).side_effect = [_lost_connection(), ready]

    await _run(h)
    assert h.operation["state"] == "waiting"
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "ssh_connection_failed"
    await _run(h)
    assert h.operation["step"] == "waiting_for_heartbeat"
    h.host_pool.get_host.return_value = _host_view(
        capabilities=[shared_deployment_capability(release.sha)]
    )
    await _run(h)

    assert h.operation["state"] == "succeeded"
    assert h.bootstrap.deploy.await_count == (2 if where == "deploy" else 1)
    assert alerts == []


@pytest.mark.parametrize("kind", ["acquire", "retire", "upgrade"])
@pytest.mark.asyncio
async def test_a_connection_that_stays_lost_stops_the_operation_with_one_alert(
    monkeypatch, alerts, kind
):
    h = harness(monkeypatch, kind=kind, identified=kind != "acquire")
    if kind == "upgrade":
        _arm_upgrade(monkeypatch, h)
        h.host_pool.get_host.return_value = _host_view(capabilities=[])
    step = h.bootstrap.quiesce if kind == "retire" else h.bootstrap.deploy
    step.side_effect = _lost_connection()

    await _run(h, 5)
    assert h.operation["state"] == "waiting" and alerts == []
    await _run(h)

    assert h.operation["state"] == "blocked"
    assert _waits(h) == [30, 60, 120, 240, 480, None]
    assert h.operation["result"]["blocked_reasons"][0]["code"] == "ssh_connection_failed"
    failing = ("compute_operation_failing", f"{kind} failed 6 times: ssh_connection_failed")
    assert alerts == [failing]
    h.repository.commit_release.assert_not_awaited()
    h.provider.release.assert_not_awaited()

    # Retried by an administrator, it has all its tries again, and may alert again.
    await _run(h)
    assert h.operation["state"] == "waiting"
    assert _waits(h)[-1] == 30
    await _run(h, 5)
    assert h.operation["state"] == "blocked" and alerts == [failing, failing]


@pytest.mark.asyncio
async def test_a_run_that_ends_otherwise_starts_the_count_again(monkeypatch, alerts):
    """A boot is read for up to two hours, and unreadable answers far apart must not add up."""
    h = harness(monkeypatch)
    booting = observed(state="pending")
    h.provider.acquire.return_value = ProviderReceipt(
        outcome="pending", resource=REF, observation=booting
    )
    await _run(h)
    for _ in range(4):
        h.provider.inspect.side_effect = _unreadable()
        await _run(h, 4)
        h.provider.inspect.side_effect = None
        h.provider.inspect.return_value = booting
        await _run(h)
        assert h.operation["state"] == "waiting"
    h.provider.inspect.return_value = observed()
    await _run(h)
    assert h.operation["state"] == "succeeded" and alerts == []


@pytest.mark.asyncio
async def test_an_unreadable_answer_to_a_create_is_never_followed_by_another(monkeypatch, alerts):
    h = harness(monkeypatch)
    h.allocation["autoscaling_owned"] = True
    h.provider.acquire.side_effect = ProviderError("invalid_response", "No floating IP")

    await _run(h)

    assert h.operation["state"] == "blocked"
    h.provider.acquire.assert_awaited_once()
    assert alerts == [("compute_operation_failing", "acquire stopped: invalid_response")]


@pytest.mark.asyncio
async def test_a_create_that_is_not_settled_is_looked_for_beyond_the_limit(monkeypatch, alerts):
    """Stopped, it would leave a server that may exist and that nothing looks for."""
    h = harness(monkeypatch)
    h.provider.capabilities.return_value = ProviderCapabilities(
        acquisition_modes=("provision",),
        can_extend=True,
        can_release=True,
        recovers_unanswered_create=True,
    )
    h.provider.acquire.return_value = ProviderReceipt(outcome="unknown")
    await _run(h)
    assert h.operation["result"]["unresolved_creates"] == 1
    h.provider.recover_acquire.side_effect = _unreadable()

    await _run(h, 9)

    assert h.operation["state"] == "waiting" and _waits(h)[-1] == 600
    assert alerts == [("compute_operation_failing", "acquire failed 6 times: invalid_response")]
    h.provider.acquire.assert_awaited_once()


@pytest.mark.parametrize("kind", ["retire", "discard"])
@pytest.mark.asyncio
async def test_a_deletion_under_way_is_confirmed_beyond_the_limit(monkeypatch, alerts, kind):
    """The server is paid for until it is gone, so its release goes on, with one DELETE."""
    h = harness(monkeypatch, kind=kind, identified=True)
    h.allocation.update(release_committed_at=NOW, desired_state="absent", observed_state="ready")
    h.provider.release.return_value = ProviderReceipt(outcome="unknown", resource=REF)
    # Only the release of an abandoned replacement reads the server before its first DELETE.
    shown = [observed()] if kind == "discard" else []
    h.provider.inspect.side_effect = [*shown, *[_unreadable()] * 9]

    await _run(h, 9)

    assert h.operation["state"] == "waiting"
    assert alerts == [("compute_operation_failing", f"{kind} failed 6 times: invalid_response")]
    h.provider.release.assert_awaited_once()
    h.provider.inspect.side_effect = None
    h.provider.inspect.return_value = observed(state="terminated")
    await _run(h)
    assert h.operation["state"] == "succeeded"
    h.provider.release.assert_awaited_once()


@pytest.mark.asyncio
async def test_an_unplaced_experiment_is_read_before_it_is_deleted_again(monkeypatch):
    h = _preferring(monkeypatch)
    unplaced = _chosen("c6525-25g", UNPLACED_ID)
    h.provider.acquire.return_value = ProviderReceipt(outcome="pending", resource=unplaced)
    h.provider.release.return_value = ProviderReceipt(outcome="unknown", resource=unplaced)
    h.provider.inspect.side_effect = [_seen(unplaced, "failed"), _unreadable()]
    await _run(h)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "releasing_unplaced")

    h.provider.inspect.side_effect = ProviderError(
        "resource_visibility_unknown", "CloudLab cannot confirm this experiment's existence"
    )
    await _run(h)

    assert (h.operation["state"], h.operation["step"]) == ("waiting", "pending")
    h.provider.release.assert_awaited_once()


@pytest.mark.parametrize(
    ("change", "told"),
    [
        ({"autoscaling_owned": True}, True),
        # Somebody asked for it, and its message says why it stopped.
        ({}, False),
    ],
)
@pytest.mark.parametrize("kind", ["acquire", "retire"])
@pytest.mark.asyncio
async def test_a_stopped_operation_of_the_pool_alerts(monkeypatch, alerts, kind, change, told):
    h = harness(monkeypatch, kind=kind, identified=kind == "retire")
    h.allocation.update(change)
    if kind == "acquire":
        h.bootstrap.deploy.return_value = BootstrapResult(
            ready=False,
            host="compute-nodeid",
            deployment_sha="b" * 40,
            blocked_reasons=("host_deployment_failed",),
        )
        code = "host_deployment_failed"
    else:
        h.bootstrap.inventory.return_value = HostInventory(
            complete=True, orphan_state=True, blocked_reasons=("orphan_state_present",)
        )
        code = "inventory_not_empty"

    await _run(h)

    assert h.operation["state"] == "blocked"
    expected = [("compute_operation_failing", f"{kind} stopped: {code}")] if told else []
    assert alerts == expected


@pytest.mark.asyncio
async def test_a_create_of_the_pool_that_stays_unknown_alerts_once(monkeypatch, alerts):
    h = harness(monkeypatch)
    h.allocation["autoscaling_owned"] = True
    h.provider.acquire.side_effect = ProviderError("result_unknown", "Submission response was lost")
    await _run(h)
    assert h.operation["state"] == "unknown"
    assert alerts == [("compute_operation_failing", "acquire stopped as unknown")]


@pytest.mark.asyncio
async def test_a_failed_update_alerts(monkeypatch, alerts):
    h = harness(monkeypatch, identified=True)
    release = _arm_upgrade(monkeypatch, h)
    h.host_pool.get_host.return_value = _host_view(capabilities=[])
    h.bootstrap.deploy.side_effect = [
        BootstrapResult(
            ready=False,
            host="compute-nodeid",
            deployment_sha=release.sha,
            blocked_reasons=("host_deployment_failed",),
            advertising=False,
        ),
        BootstrapResult(ready=True, host="compute-nodeid", deployment_sha="b" * 40),
    ]
    await _run(h)
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "restored")
    assert alerts == [("compute_operation_failing", "upgrade stopped: restored")]


HTML = "<html>Maintenance</html>"


@pytest.mark.asyncio
async def test_cloudlab_offers_only_an_unreadable_read_for_another_try():
    adapter = provider(lambda _request: httpx.Response(200, text=HTML))
    ref = ResourceRef(external_id=EXPERIMENT, config=CONFIG)
    with pytest.raises(ProviderError) as refused:
        await adapter.inspect(ref)
    assert (refused.value.code, refused.value.retryable) == ("invalid_response", True)
    extended = await adapter.extend(ref, ExtendRequest(target_expires_at=TARGET, reason="keep"))
    assert extended.outcome == "unknown"

    sent: list[str] = []

    def answer(request: httpx.Request) -> httpx.Response:
        if "/profiles/" in request.url.path:
            return httpx.Response(200, json={"profiles": [{"name": "one-node", "project": "p"}]})
        sent.append(request.method)
        return httpx.Response(200, text=HTML)

    create = provider(answer)
    config = {
        "credential_ref": "account-1",
        "project": "research",
        "profile_name": "one-node",
        "profile_project": "p",
    }
    acquisition = AcquireRequest(mode="provision", config=config)
    receipt = await create.acquire(
        acquisition,
        OperationIntent(
            operation_id="operation",
            allocation_id=EXPERIMENT,
            requested_at=NOW,
            request_fingerprint="fingerprint",
            acquisition=acquisition,
        ),
    )
    assert (receipt.outcome, sent) == ("unknown", ["POST"])


@pytest.mark.asyncio
async def test_chameleon_offers_only_an_unreadable_read_for_another_try():
    site = chameleon.Site()
    methods: list[str] = []
    page: set[str] = set()

    def answer(request: httpx.Request) -> httpx.Response:
        if (request.method, request.url.path.rsplit("/", 1)[-1]) in page:
            methods.append(request.method)
            return httpx.Response(200, text=HTML)
        return site.handle(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(answer)) as client:
        adapter = chameleon.ChameleonProvider(resolver=chameleon.Resolver(), client=client)
        # A sign-in creates nothing.
        page.add(("POST", "tokens"))
        with pytest.raises(ProviderError) as refused:
            await chameleon.acquired(adapter)
        assert (refused.value.code, refused.value.retryable) == ("invalid_response", True)
        page.clear()
        ref = await chameleon.acquired(adapter)
        page.add(("GET", ref.external_id))
        with pytest.raises(ProviderError) as refused:
            await adapter.inspect(ref)
        assert (refused.value.code, refused.value.retryable) == ("invalid_response", True)
        page.clear()
        # The on-demand address may have been allocated.
        site.refuse_floating_ip = True
        site.leases.clear()
        page.add(("POST", "floatingips"))
        with pytest.raises(ProviderError) as refused:
            await chameleon.acquired(adapter)
        assert (refused.value.code, refused.value.retryable) == ("invalid_response", False)
    assert methods == ["POST", "GET", "POST"]


def _update(monkeypatch, answers: list) -> tuple:
    """An update whose Host is offline from the first deployment on; each answer is one try's."""
    h = harness(monkeypatch, identified=True)
    release = _arm_upgrade(monkeypatch, h)
    h.allocation["hosts"][0].update(status="online", capabilities=[])

    async def deploy(*_args, **_kwargs):
        h.allocation["hosts"][0]["status"] = "offline"
        answer = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(answer, Exception):
            raise answer
        if answer.ready:
            h.allocation["hosts"][0].update(status="online")
        return answer

    h.bootstrap.deploy.side_effect = deploy
    return h, release


def _answer(ready: bool, advertising: bool | None = None) -> BootstrapResult:
    reasons = () if ready else ("host_deployment_failed",)
    return BootstrapResult(
        ready=ready,
        host="cl-test",
        deployment_sha="c" * 40,
        blocked_reasons=reasons,
        advertising=advertising,
    )


@pytest.mark.asyncio
async def test_an_update_whose_lost_deployment_failed_restores_the_host(monkeypatch, alerts):
    """The Host is offline because of that deployment, so the update does not wait for it."""
    h, release = _update(monkeypatch, [_lost_connection(), _answer(False, False), _answer(True)])
    await _run(h, 2)
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "restored")
    first, again, restore = h.bootstrap.deploy.await_args_list
    assert [call.args[1].deployment_sha for call in (first, again)] == [release.sha] * 2
    assert restore.args[1].deployment_sha == h.allocation["deployment_profile"]["deployment_sha"]
    # Only the second one leaves alone what the first may have finished.
    assert [call.kwargs.get("resume", False) for call in (first, again, restore)] == [
        False,
        True,
        False,
    ]
    assert alerts == [("compute_operation_failing", "upgrade stopped: restored")]


@pytest.mark.parametrize("then", ["the update goes on", "an administrator retries"])
@pytest.mark.asyncio
async def test_a_restore_that_loses_its_connection_is_repeated_and_not_the_new_release(
    monkeypatch, alerts, then
):
    """The first one may have worked, and the new release would take the Host down again."""
    h, release = _update(monkeypatch, [_answer(False, False), _lost_connection(), _answer(True)])
    await _run(h)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "restoring")
    # The Host reports what it last ran, which can be the release that failed.
    h.allocation["hosts"][0]["capabilities"] = [shared_deployment_capability(release.sha)]
    if then == "an administrator retries":
        del h.operation["result"]["restore_attempted"]
    await _run(h)
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "restored")
    old = h.allocation["deployment_profile"]["deployment_sha"]
    calls = h.bootstrap.deploy.await_args_list
    assert [(call.args[1].deployment_sha, call.kwargs.get("resume", False)) for call in calls] == [
        (release.sha, False),
        (old, False),
        (old, True),
    ]
    h.repository.advance_host_release.assert_not_awaited()
    assert alerts == [("compute_operation_failing", "upgrade stopped: restored")]


@pytest.mark.asyncio
async def test_a_restore_that_never_answers_blocks_without_the_new_release(monkeypatch, alerts):
    h, release = _update(monkeypatch, [_answer(False, False), _lost_connection()])
    await _run(h, 6)
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "restoring")
    sent = [call.args[1].deployment_sha for call in h.bootstrap.deploy.await_args_list]
    assert sent.count(release.sha) == 1
    assert len(sent) == 7
    assert len(alerts) == 1


@pytest.mark.asyncio
async def test_a_restore_that_failed_is_not_repeated_by_itself(monkeypatch, alerts):
    h, _ = _update(monkeypatch, [_answer(False, False), _answer(False, False)])
    await _run(h)
    assert (h.operation["state"], h.operation["step"]) == ("blocked", "restoring")
    assert not h.operation["result"].get("restore_unanswered")
    assert h.bootstrap.deploy.await_count == 2


@pytest.mark.parametrize("worked", [True, False])
@pytest.mark.asyncio
async def test_a_control_plane_stopped_after_a_restore_does_not_deploy_the_new_release(
    monkeypatch, alerts, worked
):
    """It stops between the restore's answer and the write that ends the update."""
    h, release = _update(
        monkeypatch, [_answer(False, False), _answer(worked, None if worked else False)]
    )
    finish = h.repository.finish_operation.side_effect

    async def stop(**_kwargs):
        raise asyncio.CancelledError

    h.repository.finish_operation.side_effect = stop
    with pytest.raises(asyncio.CancelledError):
        await _run(h)
    h.repository.finish_operation.side_effect = finish
    await _run(h)
    old = h.allocation["deployment_profile"]["deployment_sha"]
    sent = [call.args[1].deployment_sha for call in h.bootstrap.deploy.await_args_list]
    assert sent == [release.sha, old, old]
    assert (h.operation["state"], h.operation["step"]) == (
        "blocked",
        "restored" if worked else "restoring",
    )
    assert h.operation["result"].get("restore_unanswered") is None


@pytest.mark.asyncio
async def test_an_update_whose_lost_deployment_succeeded_restores_nothing(monkeypatch, alerts):
    h, release = _update(monkeypatch, [_lost_connection(), _answer(True)])
    await _run(h)
    h.allocation["hosts"][0].update(
        status="online", capabilities=[shared_deployment_capability(release.sha)]
    )
    await _run(h)
    assert h.operation["state"] == "succeeded"
    h.bootstrap.deploy.assert_awaited_once()
    assert alerts == []


@pytest.mark.asyncio
async def test_an_update_that_never_reaches_its_offline_host_blocks_with_an_alert(
    monkeypatch, alerts
):
    h, _ = _update(monkeypatch, [_lost_connection()])
    await _run(h, 6)
    assert h.operation["state"] == "blocked"
    assert h.bootstrap.deploy.await_count == 6
    assert alerts == [
        ("compute_operation_failing", "upgrade failed 6 times: ssh_connection_failed")
    ]


@pytest.mark.asyncio
async def test_a_lost_readiness_check_is_answered_although_the_host_is_offline(monkeypatch, alerts):
    h, _ = _update(monkeypatch, [_answer(True)])
    failed = _answer(False)

    async def readiness(*_args):
        h.allocation["hosts"][0]["status"] = "offline"
        if h.bootstrap.readiness.await_count == 1:
            raise _lost_connection()
        return failed

    h.bootstrap.readiness.side_effect = readiness
    await _run(h, 2)
    assert h.operation["state"] == "blocked"
    h.bootstrap.deploy.assert_awaited_once()
    assert len(alerts) == 1


@pytest.mark.parametrize("before", ["any deployment", "the old release was replaced"])
@pytest.mark.asyncio
async def test_an_update_waits_for_a_host_that_is_offline_for_another_reason(
    monkeypatch, alerts, before
):
    h, _ = _update(monkeypatch, [_answer(False, True)])
    if before == "any deployment":
        h.allocation["hosts"][0]["status"] = "offline"
    else:
        # The deployment answered that the previous release still runs; then the Host went away.
        await _run(h)
    sent = h.bootstrap.deploy.await_count
    await _run(h, 8)
    assert (h.operation["state"], h.operation["step"]) == ("waiting", "waiting_for_heartbeat")
    assert h.bootstrap.deploy.await_count == sent
    assert alerts == []


@pytest.mark.parametrize("machine", ["same", "another"])
@pytest.mark.asyncio
async def test_a_release_reads_a_server_attached_over_ssh_again(monkeypatch, alerts, machine):
    """And checks that it is the same machine each time."""
    h = harness(monkeypatch, kind="retire", identified=True)
    h.bootstrap.inventory.return_value = HostInventory(complete=True)
    changed = ProviderError("machine_identity_changed", "Machine identity changed")
    h.provider.inspect.side_effect = [
        _lost_connection(),
        observed() if machine == "same" else changed,
        *[observed()] * 3,
    ]
    await _run(h)
    assert h.operation["state"] == "waiting"
    h.repository.commit_release.assert_not_awaited()
    await _run(h)
    if machine == "same":
        h.repository.commit_release.assert_awaited_once()
    else:
        assert h.operation["state"] == "blocked"
        h.repository.commit_release.assert_not_awaited()
        h.bootstrap.quiesce.assert_not_awaited()
        h.provider.release.assert_not_awaited()
