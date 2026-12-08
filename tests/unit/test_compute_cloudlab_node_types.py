"""CloudLab node type choice: preferences, types not placed, and older servers' reservations."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import ValidationError
from tests.unit.test_compute_providers import (
    CONFIG,
    EXPERIMENT,
    _profile_list,
    _provision,
    intent,
    provider,
    resource,
)

from cloud_agent.domain.cloudlab import DEFAULT_CLOUDLAB_NODE_TYPES, MAX_CLOUDLAB_NODE_TYPES
from cloud_agent.ports.external.compute_provider import AcquireRequest, ProviderError, ResourceRef
from cloud_agent.schemas.compute import CloudLabDefaults, RenewalPolicy


@pytest.mark.parametrize(
    "updates",
    [
        {"node_types": ["r6615", "r6615"]},
        {"node_types": [f"type-{index}" for index in range(MAX_CLOUDLAB_NODE_TYPES + 1)]},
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


def _later(hours: float) -> datetime:
    """A reservation-search start that does not fit now (the portal plans in whole hours)."""
    return (datetime.now(UTC) + timedelta(hours=hours)).replace(minute=0, second=0, microsecond=0)


def _wire(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _portal(requests, *, experiment=None):
    """The profile list, an experiment create, and DELETEs. Nothing searches reservations."""

    def respond(request):
        requests.append(request)
        if request.method == "GET":
            return _profile_list()
        if request.method == "DELETE":
            return httpx.Response(204)
        return experiment or httpx.Response(201, json={"id": EXPERIMENT})

    return respond


def _posts(requests) -> list[tuple[str, dict[str, object]]]:
    return [(r.url.path, json.loads(r.content)) for r in requests if r.method == "POST"]


@pytest.mark.asyncio
async def test_cloudlab_submits_the_most_preferred_type_without_searching_reservations():
    """Whether a type has a node free for the whole lease shows only once CloudLab
    places the experiment: its reservation search gives a project whose
    reservations need approval no slot before the next business morning."""
    requests = []
    config = {**_provision(), "node_types": ["c6525-25g", "c6620", "m510"]}
    submitted = intent()
    receipt = await provider(_portal(requests)).acquire(
        AcquireRequest(mode="provision", config=config), submitted
    )
    ((path, experiment),) = _posts(requests)
    assert path == "/v1/experiments/"
    assert experiment["bindings"]["phystype"] == "c6525-25g"
    assert experiment["name"] == "ca-" + submitted.allocation_id.replace("-", "")[:13]
    assert "start_at" not in experiment
    assert [request.method for request in requests] == ["GET", "POST"]
    assert receipt.resource.config["bindings"]["phystype"] == "c6525-25g"
    assert "reservation_id" not in receipt.resource.config


@pytest.mark.asyncio
async def test_cloudlab_skips_the_types_this_acquisition_could_not_place():
    requests = []
    config = {**_provision(), "node_types": ["c6525-25g", "c6620", "m510"]}
    submitted = intent()
    receipt = await provider(_portal(requests)).acquire(
        AcquireRequest(mode="provision", config=config, skip_node_types=("c6525-25g", "c6620")),
        submitted,
    )
    assert [body["bindings"]["phystype"] for _, body in _posts(requests)] == ["m510"]
    assert receipt.resource.config["bindings"]["phystype"] == "m510"
    # CloudLab may still hold the name of the experiment deleted seconds ago,
    # so a later attempt is named after its type's place in the list.
    name = "ca-" + submitted.allocation_id.replace("-", "")[:10] + "-02"
    assert [body["name"] for _, body in _posts(requests)] == [name]
    assert receipt.resource.config["name"] == name
    # The saved preferences stay whole: a later acquisition starts at the top.
    assert receipt.resource.config["node_types"] == ["c6525-25g", "c6620", "m510"]


@pytest.mark.asyncio
async def test_cloudlab_names_a_later_attempt_within_sixteen_characters():
    requests = []
    config = {**_provision(), "name": "sandbox-pool-abc", "node_types": ["c6620", "m510"]}
    receipt = await provider(_portal(requests)).acquire(
        AcquireRequest(mode="provision", config=config, skip_node_types=("c6620",)), intent()
    )
    assert [body["name"] for _, body in _posts(requests)] == ["sandbox-pool-01"]
    assert receipt.resource.config["name"] == "sandbox-pool-01"


@pytest.mark.asyncio
async def test_cloudlab_refuses_without_a_request_when_no_preferred_type_is_left():
    requests = []
    config = {**_provision(), "node_types": ["c6525-25g", "c6620"]}
    with pytest.raises(ProviderError) as raised:
        await provider(_portal(requests)).acquire(
            AcquireRequest(mode="provision", config=config, skip_node_types=("c6620", "c6525-25g")),
            intent(),
        )
    assert (raised.value.code, raised.value.retryable) == ("capacity_unavailable", True)
    assert raised.value.diagnostics["provider_reason_code"] == "preferred_types_refused"
    assert requests == []


@pytest.mark.asyncio
async def test_cloudlab_explicit_node_type_is_submitted_whatever_was_skipped():
    """An explicit type is never replaced, so nothing skips it either."""
    requests = []
    config = {**_provision(), "node_types": ["c6620"], "bindings": {"phystype": "r6525"}}
    receipt = await provider(_portal(requests)).acquire(
        AcquireRequest(mode="provision", config=config, skip_node_types=("r6525", "c6620")),
        intent(),
    )
    assert [body["bindings"]["phystype"] for _, body in _posts(requests)] == ["r6525"]
    assert receipt.resource.config["bindings"]["phystype"] == "r6525"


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


def test_default_node_types_are_distinct_and_within_the_limit():
    assert len(DEFAULT_CLOUDLAB_NODE_TYPES) == len(set(DEFAULT_CLOUDLAB_NODE_TYPES))
    assert len(DEFAULT_CLOUDLAB_NODE_TYPES) <= MAX_CLOUDLAB_NODE_TYPES
    assert CloudLabDefaults().node_types == list(DEFAULT_CLOUDLAB_NODE_TYPES)


@pytest.mark.parametrize("schema", [CloudLabDefaults, RenewalPolicy])
def test_every_preference_list_holds_up_to_the_limit(schema):
    longest = [f"type-{index}" for index in range(MAX_CLOUDLAB_NODE_TYPES)]
    assert schema(node_types=longest).node_types == longest
    with pytest.raises(ValidationError):
        schema(node_types=[*longest, "one-more"])
