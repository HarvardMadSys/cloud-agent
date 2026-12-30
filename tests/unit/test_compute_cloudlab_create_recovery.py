"""A CloudLab create that was never answered is found by its name or sent again."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    NodeRegistration,
    OperationIntent,
    ProviderError,
)
from cloud_agent.providers.compute.cloudlab import CloudLabProvider
from cloud_agent.providers.compute.ssh import server_public_key

EXPERIMENT = "f47eb2a4-a0ac-4656-80da-8a638d2d263c"
ALLOCATION = "5d0c5bde-7f39-4c47-9f00-6c2b1e0a4d11"
NAME = "ca-5d0c5bde7f394"
TOKEN = "private-account-token-never-in-errors"
SSH_PRIVATE_KEY = (
    Ed25519PrivateKey.generate()
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    .decode()
)
SERVER_KEY = server_public_key(SSH_PRIVATE_KEY)
CONFIG = {
    "credential_ref": "account-1",
    "project": "research",
    "profile_name": "cloud-agent-node",
    "profile_project": "research",
    "node_types": ["c6525-25g", "c6620"],
    "ssh_credential_ref": "ssh-1",
    "ssh_username": "agent",
    "host_key_source": "registration",
}


class Portal:
    """CloudLab's experiment list, and one experiment's status."""

    def __init__(self, *experiments: dict) -> None:
        self.experiments = list(experiments)
        self.requests: list[httpx.Request] = []
        self.create_status = 201

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path.endswith("/profiles/"):
            return httpx.Response(
                200, json={"profiles": [{"name": "cloud-agent-node", "project": "research"}]}
            )
        if request.method == "POST":
            if self.create_status != 201:
                return httpx.Response(self.create_status, json={"error": "Name already in use"})
            raise httpx.ReadTimeout("no answer")
        if path.endswith("/experiments/"):
            assert request.url.params["project"] == "research"
            return httpx.Response(200, json={"experiments": self.experiments})
        return httpx.Response(
            200,
            json={
                "id": EXPERIMENT,
                "project": "research",
                "status": "provisioning",
                "expires_at": (datetime.now(UTC) + timedelta(hours=16)).isoformat(),
            },
        )

    def posts(self) -> int:
        return sum(request.method == "POST" for request in self.requests)


def experiment(**updates: object) -> dict:
    return {
        "id": EXPERIMENT,
        "name": NAME,
        "project": "research",
        "profile_name": "cloud-agent-node",
        "profile_project": "research",
        "created_at": datetime.now(UTC).isoformat(),
        "bindings": {"phystype": "c6620"},
        "sshpubkey": SERVER_KEY + " cloud-agent",
        **updates,
    }


def adapter(portal: Portal) -> CloudLabProvider:
    async def resolve(ref: str, *, address: str | None = None) -> str:
        return SSH_PRIVATE_KEY if ref == "ssh-1" else TOKEN

    resolver = type("Resolver", (), {"resolve": staticmethod(resolve)})()
    return CloudLabProvider(
        api_url=lambda: "https://cloudlab-api.example.org/v1",
        resolver=resolver,
        client=httpx.AsyncClient(transport=httpx.MockTransport(portal)),
    )


def intent(*, sent_ago: timedelta = timedelta(minutes=1), unresolved: int = 1):
    now = datetime.now(UTC)
    return OperationIntent(
        operation_id=str(uuid4()),
        allocation_id=ALLOCATION,
        requested_at=now - sent_ago - timedelta(minutes=1),
        request_fingerprint="f" * 64,
        acquisition=AcquireRequest(
            mode="provision",
            config=CONFIG,
            registration=NodeRegistration(
                url="https://agents.example.org/register", token=SecretStr("one-time-token")
            ),
        ),
        submitted_at=now - sent_ago,
        unresolved_creates=unresolved,
    )


def test_cloudlab_declares_it_recovers_an_unanswered_create():
    assert adapter(Portal()).capabilities().recovers_unanswered_create is True


@pytest.mark.asyncio
async def test_an_unanswered_create_is_never_sent_again_while_it_may_still_land():
    portal = Portal()
    provider = adapter(portal)
    operation = intent()
    assert (await provider.acquire(operation.acquisition, operation)).outcome == "unknown"
    assert (await provider.recover_acquire(operation)).outcome == "unknown"
    assert portal.posts() == 1
    assert TOKEN not in str([request.url for request in portal.requests])


@pytest.mark.asyncio
async def test_a_create_absent_after_the_grace_is_known_never_to_have_happened():
    resolution = await adapter(Portal()).recover_acquire(intent(sent_ago=timedelta(minutes=16)))
    assert resolution.outcome == "not_created"


@pytest.mark.asyncio
async def test_the_one_experiment_with_its_name_profile_and_key_is_adopted():
    portal = Portal(experiment())
    resolution = await adapter(portal).recover_acquire(intent())
    assert resolution.outcome == "pending"
    ref = resolution.receipt.resource
    assert ref.external_id == EXPERIMENT
    assert ref.config["name"] == NAME
    assert ref.config["bindings"] == {"phystype": "c6620"}
    assert portal.requests[-1].url.path.endswith(EXPERIMENT)


@pytest.mark.parametrize(
    "other",
    [
        {"name": "ca-otherserver1"},
        {"profile_name": "small-lan"},
        {"sshpubkey": "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOtherKeyOtherKey someone"},
        {"created_at": (datetime.now(UTC) - timedelta(days=2)).isoformat()},
        {"created_at": None},
    ],
)
@pytest.mark.asyncio
async def test_an_experiment_that_is_not_provably_this_creates_is_never_adopted(other):
    portal = Portal(experiment(**other))
    resolution = await adapter(portal).recover_acquire(intent(sent_ago=timedelta(minutes=16)))
    assert resolution.outcome == "not_created"
    assert not any(request.url.path.endswith(EXPERIMENT) for request in portal.requests)


@pytest.mark.parametrize(
    ("matches", "unresolved"),
    [(({}, {"id": str(uuid4())}), 1), (({},), 2)],
)
@pytest.mark.asyncio
async def test_two_matches_or_a_late_one_after_a_second_create_go_to_an_administrator(
    matches, unresolved
):
    provider = adapter(Portal(*(experiment(**updates) for updates in matches)))
    with pytest.raises(ProviderError) as unknown:
        await provider.recover_acquire(intent(unresolved=unresolved))
    assert unknown.value.code == "result_unknown"


@pytest.mark.asyncio
async def test_a_second_create_refused_for_a_late_first_one_goes_to_an_administrator():
    portal = Portal(experiment())
    portal.create_status = 400
    operation = intent(unresolved=2)
    with pytest.raises(ProviderError) as unknown:
        await adapter(portal).acquire(operation.acquisition, operation)
    assert unknown.value.code == "result_unknown"
    assert "went through after it was sent again" in str(unknown.value)


@pytest.mark.asyncio
async def test_a_refused_first_create_stays_an_ordinary_refusal():
    portal = Portal(experiment())
    portal.create_status = 400
    operation = intent(unresolved=1)
    with pytest.raises(ProviderError) as refused:
        await adapter(portal).acquire(operation.acquisition, operation)
    assert refused.value.code == "request_rejected"
    assert all(
        request.method == "POST" or "profiles" in request.url.path for request in portal.requests
    )


@pytest.mark.asyncio
async def test_a_create_named_after_a_skipped_type_is_found_without_the_skip_list():
    # After a type was skipped a create carries the type's place in its name;
    # the recovering intent is rebuilt without the skip list.
    portal = Portal(experiment(name="ca-5d0c5bde7f-01"))
    resolution = await adapter(portal).recover_acquire(intent())
    assert resolution.outcome == "pending"
    assert resolution.receipt.resource.config["name"] == "ca-5d0c5bde7f-01"


@pytest.mark.asyncio
async def test_a_refused_second_create_whose_lookup_fails_stays_open():
    # A failed lookup must not turn a refusal that may be the late create's
    # name into a definite one, which would let the acquisition be cancelled.
    portal = Portal(experiment())
    portal.create_status = 400
    answer = portal.__call__

    def lookup_fails(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/experiments/"):
            raise httpx.ReadTimeout("no answer")
        return answer(request)

    provider = adapter(portal)
    provider._client = httpx.AsyncClient(transport=httpx.MockTransport(lookup_fails))
    operation = intent(unresolved=2)
    receipt = await provider.acquire(operation.acquisition, operation)
    assert (receipt.outcome, receipt.resource) == ("unknown", None)


@pytest.mark.asyncio
async def test_an_absent_create_whose_name_may_differ_is_never_sent_again():
    # Sent after a type was skipped, a create sent again could carry another
    # name, which CloudLab would accept beside a late first one.
    operation = intent(sent_ago=timedelta(minutes=16)).model_copy(
        update={"unresolved_names_vary": True}
    )
    with pytest.raises(ProviderError) as unknown:
        await adapter(Portal()).recover_acquire(operation)
    assert unknown.value.code == "result_unknown"


@pytest.mark.asyncio
async def test_a_chosen_name_is_never_recovered_by_name():
    # Only an allocation-derived name proves ownership.
    operation = intent()
    named = operation.acquisition.model_copy(update={"config": {**CONFIG, "name": NAME}})
    portal = Portal(experiment())
    with pytest.raises(ProviderError) as unknown:
        await adapter(portal).recover_acquire(operation.model_copy(update={"acquisition": named}))
    assert unknown.value.code == "result_unknown"
    assert not any(request.url.path.endswith("/experiments/") for request in portal.requests)
