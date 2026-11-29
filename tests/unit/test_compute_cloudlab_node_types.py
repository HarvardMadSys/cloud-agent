"""CloudLab node type choice: preferences, capacity refusals and reservations."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError
from tests.unit.test_compute_providers import (
    CONFIG,
    EXPERIMENT,
    NOW,
    _profile_list,
    _provision,
    intent,
    provider,
    resource,
)

from cloud_agent.domain.cloudlab import DEFAULT_CLOUDLAB_NODE_TYPES
from cloud_agent.ports.external.compute_provider import AcquireRequest, ProviderError, ResourceRef
from cloud_agent.providers.compute.cloudlab_reservations import NODE_TYPE_CLUSTERS


@pytest.mark.parametrize(
    "updates",
    [
        {"node_types": ["r6615", "r6615"]},
        {"node_types": [f"type-{index}" for index in range(21)]},
        {"node_types": [""]},
        {"node_types": ["r6615/c6620"]},
        {"node_types": [" r6615"]},
        {"node_types": ["r" * 33]},
        {"node_type_binding": "hardware.type"},
        {"node_type_binding": ""},
    ],
)
def test_cloudlab_validates_the_preference_order_and_binding_identifier(updates):
    with pytest.raises(ValidationError):
        provider(lambda request: httpx.Response(201)).validate_config(
            "provision", {**_provision(), **updates}
        )


@pytest.mark.asyncio
async def test_cloudlab_tries_preferred_types_in_order_and_persists_the_selected_type():
    requests = []

    def respond(request):
        requests.append(request)
        if request.method == "GET":
            return _profile_list()
        node_type = json.loads(request.content)["bindings"]["phystype"]
        return (
            httpx.Response(201, json={"id": EXPERIMENT})
            if node_type == "r650"
            else httpx.Response(429, json={"error": "Not enough free nodes of type r6615"})
        )

    config = {
        **_provision(),
        "node_types": ["r6615", "c6620", "r650"],
        "bindings": {"cluster": "specified-cluster", "useVMs": False},
    }
    receipt = await provider(respond).acquire(
        AcquireRequest(mode="provision", config=config), intent()
    )
    payloads = [json.loads(request.content) for request in requests if request.method == "POST"]
    assert [payload["bindings"]["phystype"] for payload in payloads] == [
        "r6615",
        "c6620",
        "r650",
    ]
    assert len({payload["name"] for payload in payloads}) == 1
    assert all(payload["bindings"]["cluster"] == "specified-cluster" for payload in payloads)
    assert all(payload["bindings"]["useVMs"] == "False" for payload in payloads)
    assert [request.method for request in requests] == ["GET", "POST", "POST", "POST"]
    assert receipt.outcome == "pending"
    assert receipt.resource.external_id == EXPERIMENT
    assert receipt.resource.config["bindings"] == {
        "cluster": "specified-cluster",
        "useVMs": False,
        "phystype": "r650",
    }
    assert "phystype" not in config["bindings"]


@pytest.mark.asyncio
@pytest.mark.parametrize("binding", ["phystype", "hardware"])
async def test_cloudlab_explicit_node_type_wins_over_preferences_and_is_not_replaced(binding):
    attempted = []

    def respond(request):
        if request.method == "GET":
            return _profile_list()
        attempted.append(json.loads(request.content)["bindings"])
        return httpx.Response(429, json={"error": "Insufficient physical nodes"})

    config = {
        **_provision(),
        "node_types": ["r6615", "c6620"],
        "node_type_binding": binding,
        "bindings": {binding: "r650"},
    }
    with pytest.raises(ProviderError) as caught:
        await provider(respond).acquire(AcquireRequest(mode="provision", config=config), intent())
    assert caught.value.code == "capacity_unavailable"
    assert attempted == [{binding: "r650"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("blank", [None, "", "   "])
async def test_cloudlab_blank_node_type_binding_uses_preferences(blank):
    attempted = []

    def respond(request):
        if request.method == "GET":
            return _profile_list()
        attempted.append(json.loads(request.content)["bindings"])
        return httpx.Response(201, json={"id": EXPERIMENT})

    config = {
        **_provision(),
        "node_types": ["r6615", "c6620"],
        "node_type_binding": "hardware",
        "bindings": {"hardware": blank},
    }
    receipt = await provider(respond).acquire(
        AcquireRequest(mode="provision", config=config), intent()
    )
    assert attempted == [{"hardware": "r6615"}]
    assert receipt.resource.config["bindings"] == {"hardware": "r6615"}


@pytest.mark.asyncio
async def test_cloudlab_exhausted_preferences_remain_retryable_and_restart_at_the_top():
    attempted = []

    def respond(request):
        if request.method == "GET":
            return _profile_list()
        attempted.append(json.loads(request.content)["bindings"]["phystype"])
        return httpx.Response(429, json={"error": "Insufficient physical nodes"})

    adapter = provider(respond)
    request = AcquireRequest(
        mode="provision", config={**_provision(), "node_types": ["r6615", "c6620"]}
    )
    for _ in range(2):
        with pytest.raises(ProviderError) as caught:
            await adapter.acquire(request, intent())
        assert (caught.value.code, caught.value.retryable) == ("capacity_unavailable", True)
    assert attempted == ["r6615", "c6620", "r6615", "c6620"]


@pytest.mark.asyncio
async def test_cloudlab_empty_preferences_preserve_the_profiles_hardware_choice():
    attempted = []

    def respond(request):
        if request.method == "GET":
            return _profile_list()
        attempted.append(json.loads(request.content)["bindings"])
        return httpx.Response(201, json={"id": EXPERIMENT})

    receipt = await provider(respond).acquire(
        AcquireRequest(mode="provision", config={**_provision(), "node_types": []}), intent()
    )
    assert attempted == [{}]
    assert receipt.resource.config["bindings"] == {}


RESERVATION = "5d1c2a5e-0c4b-4f1e-9a63-3a4c1b2d9e70"
UTAH = "urn:publicid:IDN+utah.cloudlab.us+authority+cm"
CLEMSON = "urn:publicid:IDN+clemson.cloudlab.us+authority+cm"


def _later(hours: float) -> datetime:
    """A reservation-search start that does not fit now (the portal plans in whole hours)."""
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)


def _wire(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _scheduling(requests, *, experiment=None, reservation=None):
    """The profile list, a reservation and an experiment create, and DELETEs."""

    def respond(request):
        requests.append(request)
        if request.method == "GET":
            return _profile_list()
        if request.method == "DELETE":
            return httpx.Response(204)
        if request.url.path.endswith("/resgroups/"):
            return reservation or httpx.Response(
                201,
                json={
                    "id": RESERVATION,
                    "nodetypes": {
                        "nodetypes": [{"nodetype": "c6620", "approved_at": NOW.isoformat()}]
                    },
                },
            )
        return experiment or httpx.Response(201, json={"id": EXPERIMENT})

    return respond


def _posts(requests) -> list[tuple[str, dict[str, object]]]:
    return [(r.url.path, json.loads(r.content)) for r in requests if r.method == "POST"]


@pytest.mark.asyncio
async def test_cloudlab_submits_the_first_preferred_type_that_fits_now():
    """A node the hardware page counts as free may be promised to another project's
    reservation: the experiment is accepted, then fails a minute later."""
    requests, searched = [], []
    config = {**_provision(), "node_types": ["c6525-25g", "c6620", "r6525", "m510"]}
    receipt = await provider(
        _scheduling(requests),
        fits={"c6525-25g": _later(50), "c6620": _later(47)},
        searched=searched,
    ).acquire(AcquireRequest(mode="provision", config=config), intent())
    # The first type that fits ends the search.
    assert searched == ["c6525-25g", "c6620", "r6525"]
    ((path, experiment),) = _posts(requests)
    assert path == "/v1/experiments/"
    assert experiment["bindings"]["phystype"] == "r6525"
    assert "start_at" not in experiment
    assert receipt.resource.config["bindings"]["phystype"] == "r6525"
    assert "reservation_id" not in receipt.resource.config


@pytest.mark.asyncio
async def test_cloudlab_submits_types_it_cannot_check_in_their_order():
    """An unmapped type, or a failed search, never blocks a submission."""
    requests, searched = [], []
    config = {**_provision(), "node_types": ["future-type", "c6620"]}
    receipt = await provider(
        _scheduling(requests),
        fits={"c6620": httpx.Response(406, json={"error": "No Prediction Info yet"})},
        searched=searched,
    ).acquire(AcquireRequest(mode="provision", config=config), intent())
    assert searched == ["c6620"]
    assert [body["bindings"]["phystype"] for _, body in _posts(requests)] == ["future-type"]
    assert receipt.resource.config["bindings"]["phystype"] == "future-type"


@pytest.mark.asyncio
async def test_cloudlab_names_the_earliest_slot_when_it_may_not_wait():
    requests = []
    slot = _later(47)
    config = {**_provision(), "node_types": ["c6525-25g", "c6620"]}
    with pytest.raises(ProviderError) as raised:
        await provider(
            _scheduling(requests), fits={"c6525-25g": _later(50), "c6620": slot}
        ).acquire(AcquireRequest(mode="provision", config=config), intent())
    assert raised.value.code == "capacity_unavailable"
    assert raised.value.retryable
    assert f"c6620 from {slot:%Y-%m-%d %H:%M} UTC" in str(raised.value)
    assert raised.value.diagnostics["provider_reason_code"] == "reserved_until"
    assert raised.value.diagnostics["reserved_node_type"] == "c6620"
    assert raised.value.diagnostics["earliest_fit_at"] == _wire(slot)
    # Only the profile was read: nothing was reserved or created.
    assert [request.method for request in requests] == ["GET"]


@pytest.mark.asyncio
async def test_cloudlab_reserves_the_earliest_slot_and_schedules_the_experiment():
    requests = []
    slot = _later(47)
    config = {**_provision(), "node_types": ["c6525-25g", "c6620"], "duration": 3}
    receipt = await provider(
        _scheduling(requests), fits={"c6525-25g": _later(50), "c6620": slot}
    ).acquire(
        AcquireRequest(mode="provision", config=config, schedule_when_unavailable=True), intent()
    )
    (reserve_path, reservation), (create_path, experiment) = _posts(requests)
    assert (reserve_path, create_path) == ("/v1/resgroups/", "/v1/experiments/")
    assert reservation["project"] == "research"
    assert reservation["nodetypes"] == {
        "nodetypes": [{"urn": UTAH, "nodetype": "c6620", "count": 1}]
    }
    assert reservation["start_at"] == _wire(slot)
    assert reservation["expires_at"] == _wire(slot + timedelta(hours=3))
    assert "c6620" in reservation["reason"]
    # CloudLab starts and stops the experiment with the reservation's window.
    assert experiment["start_at"] == _wire(slot)
    assert experiment["stop_at"] == _wire(slot + timedelta(hours=3))
    assert "duration" not in experiment
    assert experiment["bindings"]["phystype"] == "c6620"
    assert receipt.outcome == "pending"
    assert receipt.resource.config["reservation_id"] == RESERVATION
    assert receipt.resource.config["scheduled_start_at"] == _wire(slot)
    assert receipt.diagnostics["reserved_node_type"] == "c6620"
    assert receipt.diagnostics["scheduled_start_at"] == _wire(slot)
    assert receipt.diagnostics["reservation_approved"] is True


@pytest.mark.asyncio
async def test_cloudlab_refuses_a_slot_beyond_a_week_even_when_it_may_wait():
    requests = []
    config = {**_provision(), "node_types": ["c6620"]}
    with pytest.raises(ProviderError) as raised:
        await provider(_scheduling(requests), fits={"c6620": _later(24 * 8)}).acquire(
            AcquireRequest(mode="provision", config=config, schedule_when_unavailable=True),
            intent(),
        )
    assert raised.value.code == "capacity_unavailable"
    assert [request.method for request in requests] == ["GET"]


@pytest.mark.asyncio
async def test_cloudlab_refused_experiment_releases_its_reservation():
    requests = []
    config = {**_provision(), "node_types": ["c6620"]}
    with pytest.raises(ProviderError) as raised:
        await provider(
            _scheduling(requests, experiment=httpx.Response(400, json={"error": "Bad request"})),
            fits={"c6620": _later(47)},
        ).acquire(
            AcquireRequest(mode="provision", config=config, schedule_when_unavailable=True),
            intent(),
        )
    assert raised.value.code == "request_rejected"
    assert (requests[-1].method, requests[-1].url.path) == (
        "DELETE",
        f"/v1/resgroups/{RESERVATION}",
    )


@pytest.mark.asyncio
async def test_cloudlab_lost_reservation_response_creates_no_experiment():
    """No idempotency key: a reservation that may exist is unknown, never posted again."""
    requests = []
    config = {**_provision(), "node_types": ["c6620"]}
    with pytest.raises(ProviderError) as raised:
        await provider(
            _scheduling(requests, reservation=httpx.Response(502, json={"error": "Bad gateway"})),
            fits={"c6620": _later(47)},
        ).acquire(
            AcquireRequest(mode="provision", config=config, schedule_when_unavailable=True),
            intent(),
        )
    assert raised.value.code == "result_unknown"
    assert [path for path, _ in _posts(requests)] == ["/v1/resgroups/"]


@pytest.mark.asyncio
async def test_cloudlab_explicit_node_type_is_reserved_not_replaced():
    requests = []
    config = {**_provision(), "node_types": ["c6620"], "bindings": {"phystype": "r6525"}}
    await provider(_scheduling(requests), fits={"r6525": _later(45)}).acquire(
        AcquireRequest(mode="provision", config=config, schedule_when_unavailable=True), intent()
    )
    (_, reservation), (_, experiment) = _posts(requests)
    assert reservation["nodetypes"]["nodetypes"][0] == {
        "urn": CLEMSON,
        "nodetype": "r6525",
        "count": 1,
    }
    assert experiment["bindings"]["phystype"] == "r6525"


@pytest.mark.asyncio
async def test_cloudlab_release_deletes_the_reservation_after_the_experiment():
    requests = []

    def respond(request):
        requests.append(request)
        return httpx.Response(204)

    ref = ResourceRef(
        external_id=EXPERIMENT,
        config={**CONFIG, "reservation_id": RESERVATION, "scheduled_start_at": _wire(_later(47))},
    )
    receipt = await provider(respond).release(ref, intent())
    assert receipt.outcome == "confirmed"
    assert [(request.method, request.url.path) for request in requests] == [
        ("DELETE", f"/v1/experiments/{EXPERIMENT}"),
        ("DELETE", f"/v1/resgroups/{RESERVATION}"),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "hours", "scheduled"),
    [("scheduled", 47, True), ("scheduled", -2, False), ("ready", 47, False)],
)
async def test_cloudlab_scheduled_experiment_reports_when_it_starts(status, hours, scheduled):
    start = _later(hours)

    def respond(request):
        return httpx.Response(200, json=resource(status=status, start_at=start.isoformat()))

    observation = await provider(respond).inspect(
        ResourceRef(external_id=EXPERIMENT, config=CONFIG)
    )
    assert observation.scheduled_start_at == (start if scheduled else None)


@pytest.mark.asyncio
@pytest.mark.parametrize("portal_start", [None, "2026-01-01T00:00:00Z"])
async def test_cloudlab_the_start_it_asked_for_wins_over_the_portals(portal_start):
    """The node's registration window follows the start this adapter requested."""
    start = _later(47)

    def respond(request):
        return httpx.Response(200, json=resource(status="created", start_at=portal_start))

    observation = await provider(respond).inspect(
        ResourceRef(
            external_id=EXPERIMENT,
            config={**CONFIG, "reservation_id": RESERVATION, "scheduled_start_at": _wire(start)},
        )
    )
    assert observation.state == "pending"
    assert observation.scheduled_start_at == start


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "diagnostic",
    [
        "Insufficient nodes of type r6615",
        "Not enough available physical nodes to instantiate this experiment",
        "Not enough free nodes of type r6615",
        "Insufficient resources at this site",
        "Resource capacity is exhausted",
    ],
)
async def test_cloudlab_server_capacity_error_does_not_blindly_try_another_node_type(diagnostic):
    attempted = []
    requests = []

    def respond(request):
        requests.append((request.method, request.url.path))
        if request.url.path.endswith("/profiles/"):
            return _profile_list()
        attempted.append(json.loads(request.content)["bindings"]["phystype"])
        return httpx.Response(500, json={"error": diagnostic})

    receipt = await provider(respond).acquire(
        AcquireRequest(mode="provision", config={**_provision(), "node_types": ["r6615", "c6620"]}),
        intent(),
    )
    assert receipt.outcome == "unknown"
    assert attempted == ["r6615"]
    assert requests == [("GET", "/v1/profiles/"), ("POST", "/v1/experiments/")]


@pytest.mark.asyncio
async def test_cloudlab_capacity_error_does_not_adopt_a_matching_name():
    requests = []

    def respond(request):
        requests.append((request.method, request.url.path))
        if request.url.path.endswith("/profiles/"):
            return _profile_list()
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "experiments": [{"id": EXPERIMENT, "name": "probe-exp", "project": "research"}]
                },
            )
        return httpx.Response(500, json={"error": "Insufficient physical nodes"})

    receipt = await provider(respond).acquire(
        AcquireRequest(
            mode="provision", config={**_provision("probe-exp"), "node_types": ["r6615", "c6620"]}
        ),
        intent(),
    )
    assert receipt.outcome == "unknown"
    assert requests == [("GET", "/v1/profiles/"), ("POST", "/v1/experiments/")]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure,code",
    [
        (httpx.Response(401), "credential_invalid"),
        (httpx.Response(403), "permission_denied"),
        (httpx.Response(400), "request_rejected"),
        (httpx.Response(429), "rate_limited"),
        (httpx.Response(429, json={"error": "Request rate limit reached"}), "rate_limited"),
        (httpx.Response(500, json={"error": "Internal server error"}), None),
        (httpx.Response(500, json={"error": "Invalid parameter phystype"}), None),
        (httpx.ConnectTimeout("handshake timed out"), "temporarily_unavailable"),
        (httpx.ReadTimeout("create timed out"), None),
        (httpx.Response(201, json={"error": "missing experiment ID"}), None),
        (httpx.Response(201, text="not JSON"), None),
    ],
)
async def test_cloudlab_never_falls_back_after_a_noncapacity_or_ambiguous_create(failure, code):
    attempted = []

    def respond(request):
        if request.url.path.endswith("/profiles/"):
            return _profile_list()
        if request.method == "GET":
            return httpx.Response(200, json={"experiments": []})
        attempted.append(json.loads(request.content)["bindings"]["phystype"])
        if isinstance(failure, httpx.RequestError):
            raise failure
        return failure

    request = AcquireRequest(
        mode="provision", config={**_provision(), "node_types": ["r6615", "c6620"]}
    )
    if code:
        with pytest.raises(ProviderError) as caught:
            await provider(respond).acquire(request, intent())
        assert caught.value.code == code
        if code == "rate_limited":
            assert caught.value.retryable is True
    else:
        assert (await provider(respond).acquire(request, intent())).outcome == "unknown"
    assert attempted == ["r6615"]


@pytest.mark.asyncio
async def test_cloudlab_capacity_error_with_unknown_creation_status_does_not_fall_back():
    attempted = []

    def respond(request):
        if request.url.path.endswith("/profiles/"):
            return _profile_list()
        if request.method == "GET":
            return httpx.Response(503)
        attempted.append(json.loads(request.content)["bindings"]["phystype"])
        return httpx.Response(500, json={"error": "Insufficient physical nodes"})

    receipt = await provider(respond).acquire(
        AcquireRequest(mode="provision", config={**_provision(), "node_types": ["r6615", "c6620"]}),
        intent(),
    )
    assert attempted == ["r6615"]
    assert receipt.outcome == "unknown"


def test_every_default_node_type_is_checked_against_reservations():
    # A type without a cluster is submitted unchecked, and reservations held by
    # other projects then fail its experiment a minute after CloudLab accepts it.
    assert len(DEFAULT_CLOUDLAB_NODE_TYPES) == len(set(DEFAULT_CLOUDLAB_NODE_TYPES))
    assert len(DEFAULT_CLOUDLAB_NODE_TYPES) <= 20
    assert set(DEFAULT_CLOUDLAB_NODE_TYPES) <= set(NODE_TYPE_CLUSTERS)
