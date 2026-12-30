"""The Chameleon adapter speaks OpenStack's wire contracts to a fake site."""

from __future__ import annotations

import base64
import json
import logging
import subprocess
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from pydantic import SecretStr

from cloud_agent.application.compute.compute_diagnostic_values import provider_diagnostic_result
from cloud_agent.application.compute.compute_rotation import candidate_configuration
from cloud_agent.domain.chameleon import CHAMELEON_SANDBOX_STORAGE_PATH
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_values import RenewalPolicy
from cloud_agent.ports.external.compute_provider import (
    AcquireRequest,
    ExtendRequest,
    NodeRegistration,
    OperationIntent,
    ProviderError,
    ResourceRef,
)
from cloud_agent.providers.compute.chameleon import (
    ChameleonConfig,
    ChameleonProvider,
    blazar_moment,
    user_data,
)
from cloud_agent.providers.compute.chameleon_api import operation_name, same_site
from cloud_agent.providers.compute.compute_registry import build_registry

AUTH = "https://chi.tacc.chameleoncloud.org:5000/v3"
SITE = "https://chi.tacc.chameleoncloud.org"
SECRET = "application-credential-secret-never-in-errors"
CREDENTIAL_ID = "0123456789abcdef0123456789abcdef"
TOKEN = "gAAAA-keystone-token-value"
PROJECT = "a1b2c3d4e5f60718293a4b5c6d7e8f90"
IMAGE, FLAVOR, NETWORK, PUBLIC = (str(uuid4()) for _ in range(4))
ALLOCATION = "5d0c5bde-7f39-4c47-9d6c-3a0f2c1e9b84"
REQUEST = "0f3c8f4e-2b1a-4c5d-9e6f-7a8b9c0d1e2f"
REGISTRATION_TOKEN = "t" * 43
PRIVATE_KEY = (
    Ed25519PrivateKey.generate()
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.OpenSSH,
        serialization.NoEncryption(),
    )
    .decode()
)


class Resolver:
    """The account's site, credential ID and secret, and the deployment SSH key."""

    def __init__(self) -> None:
        self.values = {
            "account": SECRET,
            "account:auth_url": AUTH,
            "account:application_credential_id": CREDENTIAL_ID,
            "ssh": PRIVATE_KEY,
        }

    async def resolve(self, ref: str) -> str:
        return self.values[ref]

    async def bundle(self, ref: str) -> bytes:  # pragma: no cover - unused
        raise AssertionError(ref)


class Site:
    """Keystone, Blazar, Nova, Neutron and Glance, with just enough state."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.leases: dict[str, dict[str, Any]] = {}
        self.servers: dict[str, dict[str, Any]] = {}
        self.floating = {"id": str(uuid4()), "port_id": None, "floating_ip_address": "129.114.1.5"}
        self.port = str(uuid4())
        self.refuse_types: set[str] = set()
        #: Blazar has no reservable floating IP; a lease of the host alone has one.
        self.refuse_floating_ip = False
        self.refuse_host_only = False
        #: Neutron's 409 text for an on-demand floating IP, when it refuses one.
        self.refuse_on_demand: str | None = None
        self.lose_ip_delete_reply = False
        #: Blazar fails inside a lease update: the lease is in ``ERROR``, its instance runs on.
        self.fail_update = False
        #: The project's floating IPs outside any reservation: its own unrelated
        #: ones, then those allocated on demand.
        self.pool: list[dict[str, Any]] = [
            self.floating_ip("129.114.9.1", "alloc-site"),
            self.floating_ip("129.114.9.2", ""),
        ]
        self.image_id, self.flavor_id = IMAGE, FLAVOR
        #: Further images, flavors and networks beside the site's own, as listed.
        self.extra: dict[str, list[dict[str, Any]]] = {"images": [], "flavors": [], "networks": []}
        self.catalog_host = SITE
        self.tokens_issued = 0
        self.delete_status = 200
        self.lose_server_reply = False
        self.revoked: set[str] = set()
        self.reject_every_token = False
        #: A usage-enforcement refusal of lease creates and updates: status, text.
        self.enforcement: tuple[int, str] | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        url = urlsplit(str(request.url))
        path, query = url.path, parse_qs(url.query)
        body = json.loads(request.content) if request.content else None
        if path == "/v3/auth/tokens":
            identity = body["auth"]["identity"]
            assert identity["methods"] == ["application_credential"]
            if identity["application_credential"] != {"id": CREDENTIAL_ID, "secret": SECRET}:
                return httpx.Response(401, json={"error": {"message": f"bad {SECRET}"}})
            self.tokens_issued += 1
            return httpx.Response(
                201,
                headers={"X-Subject-Token": self.token()},
                json={"token": self.token_body()},
            )
        if self.reject_every_token or request.headers["x-auth-token"] in self.revoked:
            return httpx.Response(401, json={"error": {"message": "token revoked"}})
        assert request.headers["x-auth-token"] == self.token()
        if path == "/v2/images":
            name = query["name"][0]
            image = self.named(self.image_id, name, visibility="public")
            own = image if name == "CC-Ubuntu24.04" else None
            return httpx.Response(200, json={"images": self.listed("images", own, name)})
        if path == "/v2.1/flavors/detail":
            flavor = {"id": self.flavor_id, "name": "baremetal"}
            return httpx.Response(200, json={"flavors": [flavor, *self.extra["flavors"]]})
        if path == "/v2.0/networks":
            name = query["name"][0]
            own = {
                "sharednet1": self.named(NETWORK, name, shared=True, **{"router:external": False}),
                "public": self.named(PUBLIC, name, shared=False, **{"router:external": True}),
            }
            return httpx.Response(
                200, json={"networks": self.listed("networks", own.get(name), name)}
            )
        if path.startswith("/v1/leases") and request.method in {"POST", "PUT"} and self.enforcement:
            status, message = self.enforcement
            return httpx.Response(
                status,
                headers={"x-openstack-request-id": f"req-{REQUEST}"},
                json={"error_code": status, "error_message": message, "error_name": status},
            )
        if path == "/v1/leases" and request.method == "POST":
            return self.create_lease(body)
        if path == "/v1/leases":
            named = [
                lease
                for lease in self.leases.values()
                if lease["name"] in query.get("lease_name", [lease["name"]])
            ]
            return httpx.Response(200, json={"leases": named})
        if path.startswith("/v1/leases/"):
            lease_id = path.rsplit("/", 1)[1]
            if lease_id not in self.leases:
                return httpx.Response(404, json={"error_message": "not found"})
            if request.method == "PUT" and self.fail_update:
                self.leases[lease_id]["status"] = "ERROR"
                return httpx.Response(500, json={"error_message": "Internal Server Error"})
            if request.method == "PUT":
                end = datetime.strptime(body["end_date"], "%Y-%m-%d %H:%M")
                self.leases[lease_id]["end_date"] = end.strftime("%Y-%m-%dT%H:%M:%S.%f")
            if request.method == "DELETE":
                del self.leases[lease_id]
                return httpx.Response(
                    self.delete_status, json={} if self.delete_status == 200 else None
                )
            return httpx.Response(200, json={"lease": self.leases[lease_id]})
        if path == "/v2.1/servers/detail":
            pattern = query["name"][0]
            matching = [s for s in self.servers.values() if f"^{s['name']}$" == pattern]
            return httpx.Response(200, json={"servers": matching})
        if path.startswith("/v2.1/servers/") and path.rsplit("/", 1)[1] in self.servers:
            return httpx.Response(200, json={"server": self.servers[path.rsplit("/", 1)[1]]})
        if path == "/v2.1/servers" and request.method == "POST":
            server = {
                "id": str(uuid4()),
                "name": body["server"]["name"],
                "status": "BUILD",
                "metadata": body["server"]["metadata"],
                "request": body,
            }
            self.servers[server["id"]] = server
            if self.lose_server_reply:
                raise httpx.ReadError("connection reset after the instance was recorded")
            return httpx.Response(202, json={"server": {"id": server["id"]}})
        if path == "/v2.0/ports":
            device = query["device_id"][0]
            return httpx.Response(200, json={"ports": [{"id": self.port, "device_id": device}]})
        if path.startswith("/v2.0/floatingips"):
            return self.floating_ips(request.method, path, query, body)
        raise AssertionError(f"unexpected {request.method} {request.url}")

    @staticmethod
    def floating_ip(address: str, description: str) -> dict[str, Any]:
        return {
            "id": str(uuid4()),
            "port_id": None,
            "floating_ip_address": address,
            "description": description,
            "floating_network_id": PUBLIC,
            "project_id": PROJECT,
        }

    def floating_ips(
        self, method: str, path: str, query: dict[str, list[str]], body: Any
    ) -> httpx.Response:
        if method == "POST":
            if self.refuse_on_demand:
                return httpx.Response(
                    409, json={"NeutronError": {"message": self.refuse_on_demand}}
                )
            assert body["floatingip"]["floating_network_id"] == PUBLIC
            created = self.floating_ip(f"129.114.9.{len(self.pool) + 10}", "")
            created["description"] = body["floatingip"]["description"]
            self.pool.append(created)
            return httpx.Response(201, json={"floatingip": created})
        if path == "/v2.0/floatingips" and "floating_network_id" in query:
            # The network's listing holds the lease's reserved IP as well.
            return httpx.Response(200, json={"floatingips": [self.floating, *self.pool]})
        if path == "/v2.0/floatingips":
            return httpx.Response(200, json={"floatingips": [self.floating]})
        found = [f for f in [self.floating, *self.pool] if f["id"] == path.rsplit("/", 1)[1]]
        if not found:
            return httpx.Response(404, json={"NeutronError": {"message": "not found"}})
        if method == "DELETE":
            assert found[0] is not self.floating, "a reserved IP is the lease's to free"
            if self.lose_ip_delete_reply:
                raise httpx.ReadError("connection reset before the delete was answered")
            self.pool.remove(found[0])
            return httpx.Response(204)
        found[0]["port_id"] = body["floatingip"]["port_id"]
        return httpx.Response(200, json={"floatingip": found[0]})

    def marked(self) -> list[dict[str, Any]]:
        return [f for f in self.pool if f["description"] == f"cloud-agent allocation {ALLOCATION}"]

    def token(self) -> str:
        """The newest token; each one issued after a revocation is new."""
        return f"{TOKEN}-{self.tokens_issued}"

    def token_body(self) -> dict[str, Any]:
        expires = (datetime.now(UTC) + timedelta(hours=8)).isoformat().replace("+00:00", "Z")

        def entry(kind: str, port: int, suffix: str = "") -> dict[str, Any]:
            url = f"{self.catalog_host}:{port}{suffix}"
            return {"type": kind, "endpoints": [{"interface": "public", "url": url}]}

        return {
            "expires_at": expires,
            "project": {"id": PROJECT},
            "catalog": [
                entry("reservation", 1234),
                entry("compute", 8774, "/v2.1"),
                entry("network", 9696),
                entry("image", 9292),
                entry("identity", 5000, "/v3"),
            ],
        }

    @staticmethod
    def named(resource_id: str, name: str, **fields: Any) -> dict[str, Any]:
        return {"id": resource_id, "name": name, "status": "active", **fields}

    def listed(self, key: str, own: dict[str, Any] | None, name: str) -> list[dict[str, Any]]:
        """The site's own resource, then the others the name filter matches."""
        others = [item for item in self.extra[key] if item["name"] == name]
        return ([own] if own else []) + others

    def create_lease(self, body: dict[str, Any]) -> httpx.Response:
        host = body["reservations"][0]
        node_type = (
            json.loads(host["resource_properties"])[2] if host["resource_properties"] else None
        )
        if node_type in self.refuse_types:
            return httpx.Response(
                500, json={"error_code": 500, "error_message": "Not enough hosts available"}
            )
        reserves_ip = len(body["reservations"]) > 1
        if reserves_ip and self.refuse_floating_ip:
            return httpx.Response(
                500, json={"error_code": 500, "error_message": "Not enough floating IPs available"}
            )
        if not reserves_ip and self.refuse_host_only:
            return httpx.Response(
                500, json={"error_code": 500, "error_message": "Not enough hosts available"}
            )
        lease = {
            "id": str(uuid4()),
            "name": body["name"],
            "project_id": PROJECT,
            "status": "PENDING",
            "end_date": datetime.strptime(body["end_date"], "%Y-%m-%d %H:%M").strftime(
                "%Y-%m-%dT%H:%M:%S.%f"
            ),
            "reservations": [{**r, "id": str(uuid4())} for r in body["reservations"]],
            "body": body,
        }
        self.leases[lease["id"]] = lease
        return httpx.Response(201, json={"lease": lease})


@pytest.fixture
def site() -> Site:
    return Site()


@pytest.fixture
async def provider(site: Site):
    async with httpx.AsyncClient(transport=site.transport()) as client:
        yield ChameleonProvider(resolver=Resolver(), client=client)


def intent(acquisition: AcquireRequest | None = None) -> OperationIntent:
    return OperationIntent(
        operation_id=str(uuid4()),
        allocation_id=ALLOCATION,
        requested_at=datetime.now(UTC),
        request_fingerprint="fingerprint",
        acquisition=acquisition,
    )


PROVISION = {
    "credential_ref": "account",
    "node_types": ["compute_zen3", "compute_cascadelake_r"],
    "ssh_username": "cc",
    "ssh_credential_ref": "ssh",
    "host_key_source": "registration",
}


def registration() -> NodeRegistration:
    return NodeRegistration(
        url="https://agent.example.org/v1/compute/node-registrations",
        token=SecretStr(REGISTRATION_TOKEN),
    )


async def acquired(provider: ChameleonProvider) -> ResourceRef:
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    receipt = await provider.acquire(request, intent(request))
    assert receipt.outcome == "pending" and receipt.resource is not None
    return receipt.resource


def test_modes_need_their_identities():
    provider = ChameleonProvider(resolver=Resolver())
    with pytest.raises(ProviderError, match="lease UUID and the instance UUID"):
        provider.validate_config(
            "attach", {"credential_ref": "account", "external_id": str(uuid4())}
        )
    with pytest.raises(ProviderError, match="existing instance"):
        provider.validate_config(
            "provision", {"credential_ref": "account", "server_id": str(uuid4())}
        )
    with pytest.raises(ProviderError, match="register"):
        provider.validate_config(
            "attach",
            {
                "credential_ref": "account",
                "external_id": str(uuid4()),
                "server_id": str(uuid4()),
                "ssh_username": "cc",
                "ssh_credential_ref": "ssh",
                "host_key_source": "registration",
            },
        )
    with pytest.raises(ProviderError, match="invalid"):
        provider.validate_config("provision", {"credential_ref": "account", "image": "x; rm -rf /"})


def test_registry_keeps_the_site_and_credential_id_beside_the_secret():
    registry = build_registry(resolver=Resolver(), transport=AsyncMock())
    entry = registry.get("chameleon")
    assert entry.catalog()["capabilities"] == {"extend": True, "release": True, "import": True}
    configuration = {"auth_url": AUTH + "/", "application_credential_id": CREDENTIAL_ID}
    assert entry.validate_secret(configuration, SECRET) == {
        "auth_url": AUTH,
        "application_credential_id": CREDENTIAL_ID,
    }
    for bad in (
        {
            "auth_url": "http://chi.tacc.chameleoncloud.org:5000/v3",
            "application_credential_id": "x",
        },
        {"auth_url": "https://user:pw@chi.example.org/v3", "application_credential_id": "x"},
        # Any HTTPS identity URL other than the supported sites would receive the secret.
        {"auth_url": "https://keystone.example.org:5000/v3", "application_credential_id": "x"},
        {
            "auth_url": "https://kvm.tacc.chameleoncloud.org:5000/v3",
            "application_credential_id": "x",
        },
        {"auth_url": AUTH, "application_credential_id": "not an id"},
        {"auth_url": AUTH},
    ):
        with pytest.raises(ComputeRefusal):
            entry.validate_secret(bad, SECRET)
    with pytest.raises(ComputeRefusal):
        entry.validate_secret(configuration, "two\nlines")


def test_tokens_go_only_to_https_endpoints_of_the_same_site():
    assert same_site("https://chi.tacc.chameleoncloud.org:8774/v2.1", AUTH)
    assert same_site("https://dashboard.tacc.chameleoncloud.org", AUTH)
    assert not same_site("http://chi.tacc.chameleoncloud.org:8774", AUTH)
    assert not same_site("https://chi.uc.chameleoncloud.org:8774", AUTH)
    assert not same_site("https://tacc.chameleoncloud.org.evil.example:8774", AUTH)


async def test_an_off_site_catalog_is_refused_and_no_token_is_sent_there(site, provider):
    site.catalog_host = "https://elsewhere.example.org"
    with pytest.raises(ProviderError) as refused:
        await provider.validate_connection("account")
    assert refused.value.code == "provider_unavailable"
    assert all(r.url.host == "chi.tacc.chameleoncloud.org" for r in site.requests)


async def test_a_rejected_credential_never_echoes_the_secret(site, provider):
    provider._api._resolver.values["account"] = "wrong-secret"
    with pytest.raises(ProviderError) as refused:
        await provider.validate_connection("account")
    assert refused.value.code == "credential_invalid"
    assert SECRET not in str(refused.value) + json.dumps(refused.value.diagnostics)
    assert "wrong-secret" not in str(refused.value) + json.dumps(refused.value.diagnostics)


async def test_validation_lists_leases_and_reuses_the_token(site, provider):
    await provider.validate_connection("account")
    await provider.validate_connection("account")
    assert site.tokens_issued == 1
    assert [r.url.path for r in site.requests].count("/v1/leases") == 2


async def test_provision_reserves_the_first_free_type_and_a_floating_ip(site, provider):
    site.refuse_types = {"compute_zen3"}
    ref = await acquired(provider)
    lease = site.leases[ref.external_id]
    body = lease["body"]
    assert body["name"] == "cloud-agent-5d0c5bde7f394c47"
    assert body["start_date"] == "now"
    datetime.strptime(body["end_date"], "%Y-%m-%d %H:%M")
    host, floating = body["reservations"]
    assert json.loads(host["resource_properties"]) == ["=", "$node_type", "compute_cascadelake_r"]
    assert (host["min"], host["max"], host["before_end"]) == (1, 1, "")
    assert floating == {"resource_type": "virtual:floatingip", "network_id": PUBLIC, "amount": 1}
    assert ref.config["node_type"] == "compute_cascadelake_r"
    assert ref.config["host_reservation_id"] == lease["reservations"][0]["id"]
    assert ref.config["floatingip_reservation_id"] == lease["reservations"][1]["id"]
    assert (ref.config["image_id"], ref.config["flavor_id"], ref.config["network_id"]) == (
        IMAGE,
        FLAVOR,
        NETWORK,
    )
    # The token never left the request that hands it to the node.
    assert REGISTRATION_TOKEN not in json.dumps(ref.config)


async def test_every_type_refused_is_a_retryable_capacity_refusal(site, provider):
    site.refuse_types = {"compute_zen3", "compute_cascadelake_r"}
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert (refused.value.code, refused.value.retryable) == ("capacity_unavailable", True)
    assert site.leases == {}


MARKER = f"cloud-agent allocation {ALLOCATION}"


async def ready_on_demand(site: Site, provider: ChameleonProvider) -> ResourceRef:
    """A server whose lease reserves only its host, booted and given its IP."""
    site.refuse_floating_ip = True
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint) is True
    next(iter(site.servers.values()))["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint) is True
    return ref


async def test_no_reservable_ip_leases_the_host_alone_and_takes_one_on_demand(site, provider):
    unrelated = [dict(f) for f in site.pool]
    ref = await ready_on_demand(site, provider)
    posts = [r for r in site.requests if r.method == "POST" and r.url.path == "/v1/leases"]
    # The reserved attempt stopped at the first type; the host-only lease took it.
    assert len(posts) == 2
    lease = site.leases[ref.external_id]
    assert [r["resource_type"] for r in lease["body"]["reservations"]] == ["physical:host"]
    assert ref.config["floating_ip"] == "on_demand"
    assert ref.config["floating_ip_marker"] == MARKER
    assert "floatingip_reservation_id" not in ref.config
    [held] = site.marked()
    assert held["port_id"] == site.port
    observed = await provider.inspect(ref)
    assert observed.state == "ready"
    assert observed.nodes[0].connection.address == held["floating_ip_address"]
    # The project's other IPs, and the reserved one, were never touched.
    assert site.pool[:2] == unrelated
    assert site.floating["port_id"] is None


async def test_release_frees_the_on_demand_ip_and_nothing_else(site, provider):
    ref = await ready_on_demand(site, provider)
    receipt = await provider.release(ref, intent())
    assert receipt.outcome == "confirmed"
    assert site.leases == {}
    assert site.marked() == []
    assert len(site.pool) == 2


async def test_a_lease_that_ends_on_its_own_frees_its_ip_when_read(site, provider):
    ref = await ready_on_demand(site, provider)
    site.leases[ref.external_id]["status"] = "TERMINATED"
    assert (await provider.inspect(ref)).state == "terminated"
    assert site.marked() == []
    del site.leases[ref.external_id]
    assert (await provider.inspect(ref)).state == "terminated"


async def test_recovery_adopts_the_host_only_lease_and_reuses_its_ip(site, provider):
    site.refuse_floating_ip = True
    ref = await acquired(provider)
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    resolution = await provider.recover_acquire(intent(request))
    assert resolution.receipt.resource.config["floating_ip"] == "on_demand"
    assert resolution.receipt.resource.config["floating_ip_marker"] == MARKER
    # A create retried after a lost answer allocates no second IP.
    del site.leases[ref.external_id]
    await acquired(provider)
    assert len(site.marked()) == 1
    assert [r.method for r in site.requests if r.url.path == "/v2.0/floatingips"].count("POST") == 1


async def test_an_ip_whose_lease_was_refused_is_freed(site, provider):
    site.refuse_floating_ip = site.refuse_host_only = True
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert refused.value.code == "capacity_unavailable"
    assert site.leases == {} and site.marked() == []


async def test_a_kept_ip_is_used_even_once_a_reservable_one_is_free(site, provider):
    # An allocation whose answer was lost left an IP: the retry leases around it.
    site.pool.append(site.floating_ip("129.114.9.50", MARKER))
    ref = await acquired(provider)
    lease = site.leases[ref.external_id]
    assert [r["resource_type"] for r in lease["body"]["reservations"]] == ["physical:host"]
    assert ref.config["floating_ip"] == "on_demand"
    assert len(site.marked()) == 1
    assert not [r for r in site.requests if r.method == "POST" and "floatingips" in r.url.path]


async def test_retiring_a_server_with_no_lease_frees_its_kept_ip(site, provider):
    site.pool.append(site.floating_ip("129.114.9.50", MARKER))
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    await provider.release_unacquired(intent(request))
    assert site.marked() == [] and len(site.pool) == 2
    attach = AcquireRequest(
        mode="attach",
        config={
            "credential_ref": "account",
            "external_id": str(uuid4()),
            "server_id": str(uuid4()),
        },
    )
    requests = len(site.requests)
    await provider.release_unacquired(intent(attach))
    assert len(site.requests) == requests
    # A delete whose answer was lost is tried again, not taken as done.
    site.pool.append(site.floating_ip("129.114.9.51", MARKER))
    site.lose_ip_delete_reply = True
    with pytest.raises(ProviderError) as unanswered:
        await provider.release_unacquired(intent(request))
    assert (unanswered.value.code, unanswered.value.retryable) == ("temporarily_unavailable", True)


async def test_an_unanswered_ip_delete_keeps_the_lease_refusal(site, provider):
    site.refuse_floating_ip = site.refuse_host_only = site.lose_ip_delete_reply = True
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert (refused.value.code, refused.value.retryable) == ("capacity_unavailable", True)
    assert len(site.marked()) == 1


@pytest.mark.parametrize(
    "message",
    [
        "No more IP addresses available on network 0b6e1d3a-4c2f-4e8b-9a71-5d3c2b1a0f9e.",
        "Quota exceeded for resources: ['floatingip'].",
    ],
    ids=["pool_empty", "quota_used_up"],
)
async def test_neither_pool_with_an_ip_is_a_named_capacity_refusal(site, provider, message):
    site.refuse_floating_ip = True
    site.refuse_on_demand = message
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert (refused.value.code, refused.value.retryable) == ("capacity_unavailable", True)
    assert "public (floating) IP" in str(refused.value)
    assert refused.value.diagnostics["provider_reason_code"] == "floating_ip_unavailable"
    public = provider_diagnostic_result(refused.value, {"step": "acquiring"}, outcome="waiting")
    assert public["provider_diagnostic"]["provider_reason_code"] == "floating_ip_unavailable"
    assert public["provider_diagnostic"]["provider_operation"] == "network.floatingips.post"
    # No host was reserved for a server that could not get an IP.
    posts = [r for r in site.requests if r.method == "POST" and r.url.path == "/v1/leases"]
    assert len(posts) == 1
    assert site.leases == {}


async def test_a_flavor_id_is_novas_own_string(site, provider):
    # CHI@TACC's bare-metal flavor ID is "baremetal" (CHI@UC's is a UUID).
    site.flavor_id = "baremetal"
    ref = await acquired(provider)
    assert ref.config["flavor_id"] == "baremetal"
    site.leases[ref.external_id]["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint) is True
    server = next(iter(site.servers.values()))
    assert server["request"]["server"]["flavorRef"] == "baremetal"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("image_id", "baremetal"),
        ("flavor_id", "a/b"),
        ("flavor_id", " baremetal"),
        ("flavor_id", "baremetal "),
        ("flavor_id", "b" * 256),
    ],
)
async def test_a_malformed_resource_id_reserves_nothing(site, provider, field, value):
    setattr(site, field, value)
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert refused.value.code == "invalid_response"
    assert site.leases == {}


#: Newer than the site's own resources, so a pick by date would take it.
_NEWER = {"created_at": "2099-01-01T00:00:00Z"}


def _booted_with(site: Site, ref: ResourceRef) -> dict[str, str]:
    floating = site.leases[ref.external_id]["body"]["reservations"][1]
    return {
        "image": ref.config["image_id"],
        "network": ref.config["network_id"],
        "public": floating["network_id"],
    }


@pytest.mark.parametrize(
    ("which", "key", "imposter"),
    [
        # A project member's snapshot named like the site's image.
        ("image", "images", {"name": "CC-Ubuntu24.04", "visibility": "shared"}),
        # A project network named like the site's shared tenant network.
        ("network", "networks", {"name": "sharednet1", "shared": False}),
        # A project network named like the site's floating-IP network.
        ("public", "networks", {"name": "public", "shared": False, "router:external": False}),
    ],
)
async def test_the_sites_own_image_and_networks_win_over_a_projects_namesake(
    site, provider, which, key, imposter
):
    site.extra[key].append({"id": str(uuid4()), "status": "active", **_NEWER, **imposter})
    ref = await acquired(provider)
    assert _booted_with(site, ref) == {"image": IMAGE, "network": NETWORK, "public": PUBLIC}


async def test_a_projects_own_image_is_used_where_the_site_has_none(site, provider, caplog):
    custom = str(uuid4())
    site.extra["images"].append(Site.named(custom, "my-snapshot", visibility="private", **_NEWER))
    config = {**PROVISION, "image": "my-snapshot"}
    request = AcquireRequest(mode="provision", config=config, registration=registration())
    caplog.set_level(logging.WARNING, logger="cloud_agent.providers.compute.chameleon")
    receipt = await provider.acquire(request, intent(request))
    assert receipt.resource is not None and receipt.resource.config["image_id"] == custom
    # The fallback is logged by kind and name; the site's own resources are not.
    fallbacks = [
        (r.kind, r.resource_name)  # type: ignore[attr-defined]
        for r in caplog.records
        if getattr(r, "event", "") == "compute_chameleon_project_resource"
    ]
    assert fallbacks == [("image", "my-snapshot")]


@pytest.mark.parametrize(
    ("key", "twin"),
    [
        ("images", {"name": "CC-Ubuntu24.04", "visibility": "public"}),
        ("networks", {"name": "sharednet1", "shared": True}),
        ("networks", {"name": "public", "router:external": True}),
        ("flavors", {"name": "baremetal"}),
    ],
)
async def test_an_ambiguous_name_is_refused_and_reserves_nothing(site, provider, key, twin):
    site.extra[key].append({"id": str(uuid4()), "status": "active", **_NEWER, **twin})
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    assert refused.value.code == "invalid_configuration"
    assert f"More than one {key.rstrip('s')} named {twin['name']}" in str(refused.value)
    assert site.leases == {}
    assert not [r for r in site.requests if r.url.path == "/v1/leases" and r.method == "POST"]


async def test_the_node_boots_on_the_reservation_then_gets_its_floating_ip(site, provider):
    ref = await acquired(provider)
    minted: list[NodeRegistration] = []

    async def mint() -> NodeRegistration:
        minted.append(registration())
        return minted[-1]

    assert (await provider.inspect(ref)).state == "pending"
    assert await provider.advance(ref, registration=mint) is False  # lease not started
    site.leases[ref.external_id]["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=mint) is True
    assert await provider.advance(ref, registration=mint) is False  # still building
    assert len(minted) == 1 and len(site.servers) == 1
    server = next(iter(site.servers.values()))
    request = server["request"]
    assert request["os:scheduler_hints"] == {"reservation": ref.config["host_reservation_id"]}
    assert request["server"]["imageRef"] == IMAGE
    assert request["server"]["networks"] == [{"uuid": NETWORK}]
    document = base64.b64decode(request["server"]["user_data"]).decode()
    assert document.startswith("#cloud-config\n")
    cloud_config = json.loads(document.split("\n", 1)[1])
    public = (
        serialization.load_ssh_private_key(PRIVATE_KEY.encode(), None)
        .public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode()
    )
    assert cloud_config["ssh_authorized_keys"] == [public]
    unit = cloud_config["write_files"][1]
    assert unit["permissions"] == "0600"
    assert REGISTRATION_TOKEN in unit["content"]

    observed = await provider.inspect(ref)
    assert (observed.state, observed.raw_state, observed.scope_complete) == (
        "pending",
        "server_build",
        True,
    )
    assert observed.nodes[0].connection is None
    server["status"] = "ACTIVE"
    assert (await provider.inspect(ref)).raw_state == "server_active_no_address"
    assert await provider.advance(ref, registration=mint) is True
    assert site.floating["port_id"] == site.port
    assert await provider.advance(ref, registration=mint) is False
    ready = await provider.inspect(ref)
    assert ready.state == "ready" and ready.lease_known
    node = ready.nodes[0]
    assert node.instance_identity == f"{ref.external_id}:{server['id']}"
    assert node.connection is not None
    assert (node.connection.address, node.connection.username) == ("129.114.1.5", "cc")
    assert node.connection.known_hosts_ref is None
    assert len(minted) == 1


def test_the_ssh_user_is_held_to_an_ssh_connections_limit():
    ChameleonConfig.model_validate({"credential_ref": "account", "ssh_username": "u" * 64})
    with pytest.raises(ValueError, match="at most 64 characters"):
        ChameleonConfig.model_validate({"credential_ref": "account", "ssh_username": "u" * 65})


async def test_only_a_bad_floating_ip_is_reported_as_one(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint) is True
    next(iter(site.servers.values()))["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint) is True
    site.floating["floating_ip_address"] = "129.114.1.5; reboot"
    with pytest.raises(ProviderError, match="invalid SSH address") as refused:
        await provider.inspect(ref)
    assert refused.value.code == "invalid_response"


async def test_a_failed_instance_fails_the_resource(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    await provider.advance(ref, registration=_mint)
    next(iter(site.servers.values()))["status"] = "ERROR"
    assert (await provider.inspect(ref)).state == "failed"


async def _mint() -> NodeRegistration:
    return registration()


async def running(site, provider):
    """A lease whose instance runs and has its address."""
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    await provider.advance(ref, registration=_mint)
    next(iter(site.servers.values()))["status"] = "ACTIVE"
    await provider.advance(ref, registration=_mint)
    return ref


async def test_a_lease_whose_update_failed_keeps_its_running_instance(site, provider):
    ref = await running(site, provider)
    before = await provider.inspect(ref)
    site.fail_update = True
    target = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(hours=30)
    receipt = await provider.extend(ref, ExtendRequest(target_expires_at=target, reason="renew"))
    assert receipt.outcome == "unknown"

    after = await provider.inspect(ref)

    # Not ``ready``: no new chat goes to a lease in this state.
    assert (after.state, after.raw_state) == ("unknown", "lease_error")
    assert after.nodes == before.nodes
    assert after.nodes[0].connection is not None
    assert (after.expires_at, after.lease_known) == (before.expires_at, True)
    # The instance is the whole lease still, so it can be released.
    assert after.scope_complete is True


@pytest.mark.parametrize("instance", [None, "BUILD", "ERROR"])
async def test_a_lease_in_error_without_a_running_instance_has_failed(site, provider, instance):
    ref = await running(site, provider)
    if instance is None:
        site.servers.clear()
    else:
        next(iter(site.servers.values()))["status"] = instance
    site.leases[ref.external_id]["status"] = "ERROR"

    seen = await provider.inspect(ref)

    assert (seen.state, seen.raw_state) == ("failed", "lease_error")
    assert seen.scope_complete is (instance is not None)


async def test_recovery_adopts_only_one_lease_with_the_allocations_name(site, provider):
    request = AcquireRequest(mode="provision", config=PROVISION)
    assert (await provider.recover_acquire(intent(request))).outcome == "unknown"
    ref = await acquired(provider)
    resolution = await provider.recover_acquire(intent(request))
    assert resolution.outcome == "pending"
    assert resolution.receipt is not None and resolution.receipt.resource is not None
    assert resolution.receipt.resource.external_id == ref.external_id
    assert (
        resolution.receipt.resource.config["host_reservation_id"]
        == ref.config["host_reservation_id"]
    )
    await acquired(provider)  # a second lease with the same name
    assert (await provider.recover_acquire(intent(request))).outcome == "unknown"


async def test_recovery_keeps_a_flavor_id_that_is_a_name(site, provider):
    # Adoption resolves the flavor as a create does, so recovery works at CHI@TACC too.
    site.flavor_id = "baremetal"
    request = AcquireRequest(mode="provision", config=PROVISION)
    ref = await acquired(provider)
    resolution = await provider.recover_acquire(intent(request))
    assert resolution.outcome == "pending"
    assert resolution.receipt is not None and resolution.receipt.resource is not None
    assert resolution.receipt.resource.external_id == ref.external_id
    assert resolution.receipt.resource.config["flavor_id"] == "baremetal"


async def test_extension_moves_the_lease_end_to_the_requested_minute(site, provider):
    ref = await acquired(provider)
    target = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(hours=30)
    receipt = await provider.extend(ref, ExtendRequest(target_expires_at=target, reason="renew"))
    assert receipt.outcome == "confirmed"
    put = next(r for r in site.requests if r.method == "PUT")
    assert json.loads(put.content) == {"end_date": target.strftime("%Y-%m-%d %H:%M")}


@pytest.mark.parametrize("status", [200, 204])
async def test_release_deletes_the_lease_by_its_uuid(site, provider, status):
    site.delete_status = status
    ref = await acquired(provider)
    assert ref.config["project_id"] == PROJECT
    receipt = await provider.release(ref, intent())
    assert receipt.outcome == "confirmed"
    assert receipt.observation is not None and receipt.observation.state == "terminated"
    # The lease's own project no longer finds it: the lease is gone.
    replay = await provider.release(ref, intent())
    assert replay.outcome == "confirmed"
    assert replay.observation is not None and replay.observation.raw_state == "lease_absent"
    assert (await provider.inspect(ref)).state == "terminated"


async def test_a_404_from_another_project_proves_nothing(site, provider):
    ref = await acquired(provider)
    del site.leases[ref.external_id]
    for elsewhere in (
        ResourceRef(external_id=ref.external_id, config={**ref.config, "project_id": "other"}),
        ResourceRef(
            external_id=ref.external_id,
            config={k: v for k, v in ref.config.items() if k != "project_id"},
        ),
    ):
        assert (await provider.release(elsewhere, intent())).outcome == "unknown"
        with pytest.raises(ProviderError) as unseen:
            await provider.inspect(elsewhere)
        assert unseen.value.code == "resource_visibility_unknown"


async def test_an_administrators_lease_name_must_be_free(site, provider):
    named = {**PROVISION, "name": "my-node"}
    request = AcquireRequest(mode="provision", config=named, registration=registration())
    first = await provider.acquire(request, intent(request))
    assert first.outcome == "pending"
    sent = len(site.leases)
    with pytest.raises(ProviderError) as taken:
        await provider.acquire(request, intent(request))
    assert taken.value.code == "invalid_configuration"
    assert "my-node" in str(taken.value)
    assert len(site.leases) == sent  # nothing was created


def _server_posts(site: Site) -> int:
    return sum(1 for r in site.requests if r.method == "POST" and r.url.path == "/v2.1/servers")


async def test_an_unanswered_boot_is_found_on_the_next_poll(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    site.lose_server_reply = True
    with pytest.raises(ProviderError) as unknown:
        await provider.advance(ref, registration=_mint)
    assert unknown.value.code == "result_unknown"
    site.lose_server_reply = False
    assert _server_posts(site) == 1
    assert await provider.advance(ref, registration=_mint) is False  # still building
    assert _server_posts(site) == 1 and len(site.servers) == 1
    observed = await provider.inspect(ref)
    assert observed.raw_state == "server_build" and len(observed.nodes) == 1


async def test_a_boot_still_unconfirmed_is_not_sent_again_until_it_settles(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    minted: list[NodeRegistration] = []

    async def mint() -> NodeRegistration:
        minted.append(registration())
        return minted[-1]

    # The earlier create went unanswered and is not visible yet: wait for it.
    recent = datetime.now(UTC) - timedelta(minutes=2)
    assert await provider.advance(ref, registration=mint, unconfirmed_since=recent) is False
    assert _server_posts(site) == 0 and minted == []
    # Long after, nothing appeared: the create did not commit, so boot.
    settled = datetime.now(UTC) - timedelta(minutes=11)
    assert await provider.advance(ref, registration=mint, unconfirmed_since=settled) is True
    assert _server_posts(site) == 1 and len(minted) == 1


async def test_a_boot_is_recorded_just_before_it_is_sent(site, provider):
    ref = await acquired(provider)
    recorded: list[int] = []

    async def record() -> None:
        recorded.append(_server_posts(site))

    # The lease has not started: nothing is created, so nothing is recorded.
    assert await provider.advance(ref, registration=_mint, before_create=record) is False
    assert recorded == []
    site.leases[ref.external_id]["status"] = "ACTIVE"

    async def cannot_record() -> None:
        raise RuntimeError("the database is gone")

    with pytest.raises(RuntimeError):
        await provider.advance(ref, registration=_mint, before_create=cannot_record)
    assert _server_posts(site) == 0

    assert await provider.advance(ref, registration=_mint, before_create=record) is True
    assert recorded == [0] and _server_posts(site) == 1


async def test_only_a_one_host_lease_can_be_attached(site, provider):
    ref = await acquired(provider)
    lease = site.leases[ref.external_id]
    lease["status"] = "ACTIVE"
    await provider.advance(ref, registration=_mint)
    server = next(iter(site.servers.values()))
    lease["reservations"][0]["max"] = 3
    config = {
        "credential_ref": "account",
        "external_id": ref.external_id,
        "server_id": server["id"],
    }
    attach = AcquireRequest(mode="attach", config=config)
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(attach, intent(attach))
    assert refused.value.code == "invalid_configuration"
    # Its other instances were never inventoried, so the scope is never complete.
    assert (await provider.inspect(ref)).scope_complete is False


async def test_a_revoked_token_is_replaced_once(site, provider):
    await provider.validate_connection("account")
    site.revoked.add(site.token())
    await provider.validate_connection("account")
    assert site.tokens_issued == 2
    # When every token is refused, one fresh token is tried and the refusal stands.
    site.reject_every_token = True
    with pytest.raises(ProviderError) as refused:
        await provider.validate_connection("account")
    assert refused.value.code == "credential_invalid"
    assert site.tokens_issued == 3
    assert SECRET not in str(refused.value)


async def test_attach_observes_an_existing_lease_without_changing_it(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    await provider.advance(ref, registration=_mint)
    server = next(iter(site.servers.values()))
    server["status"] = "ACTIVE"
    site.floating["port_id"] = site.port
    config = {
        "credential_ref": "account",
        "external_id": ref.external_id,
        "server_id": server["id"],
    }
    attach = AcquireRequest(mode="attach", config=config)
    sent = len(site.requests)
    receipt = await provider.acquire(attach, intent(attach))
    assert receipt.outcome == "confirmed"
    assert receipt.observation is not None and receipt.observation.state == "ready"
    assert all(r.method == "GET" for r in site.requests[sent:])
    attached = ResourceRef(
        external_id=ref.external_id, config=provider.validate_config("attach", config)
    )
    assert await provider.advance(attached) is False


def test_user_data_refuses_a_token_that_could_reach_a_shell():
    bad = NodeRegistration(
        url="https://agent.example.org/v1/compute/node-registrations",
        token=SecretStr("x" * 40 + "'; reboot"),
    )
    with pytest.raises(ProviderError):
        user_data(bad)


def _cloud_config(document: str) -> dict[str, Any]:
    text = base64.b64decode(document).decode()
    assert text.startswith("#cloud-config\n")
    return json.loads(text.split("\n", 1)[1])


def test_every_node_binds_its_sandbox_storage_at_every_boot(tmp_path):
    # Chameleon's node types have one disk: the node binds a folder on it onto
    # itself, as Add server no longer asks for a path. Run the real command
    # against a scratch fstab and folder, with mount stubbed, twice.
    (command,) = _cloud_config(user_data(None))["bootcmd"]
    assert command[:2] == ["sh", "-c"]
    folder, fstab, stubs = tmp_path / "srv" / "cloud-agent", tmp_path / "fstab", tmp_path / "bin"
    stubs.mkdir()
    (stubs / "mountpoint").write_text(f'#!/bin/sh\n[ -e "{tmp_path}/mounted" ]\n')
    (stubs / "mount").write_text(f'#!/bin/sh\necho "$@" >> "{tmp_path}/mounted"\n')
    for stub in stubs.iterdir():
        stub.chmod(0o755)
    fstab.write_text("UUID=root / ext4 defaults 0 1")  # no final newline
    script = (
        command[2]
        .replace(CHAMELEON_SANDBOX_STORAGE_PATH, str(folder))
        .replace("/etc/fstab", str(fstab))
    )
    assert script != command[2] and "/etc/fstab" not in script
    environment = {"PATH": f"{stubs}:/usr/bin:/bin"}
    for _ in range(2):
        subprocess.run(["sh", "-c", script], check=True, env=environment)
    assert folder.is_dir()
    assert fstab.read_text() == f"UUID=root / ext4 defaults 0 1\n{folder} {folder} none bind 0 0\n"
    assert (tmp_path / "mounted").read_text() == f"--bind {folder} {folder}\n"
    # Without registration or keys the document still prepares the storage.
    assert set(_cloud_config(user_data(None))) == {"bootcmd"}


def test_blazar_dates_are_utc():
    assert blazar_moment("2026-12-13T12:00:00.000000") == datetime(2026, 12, 13, 12, tzinfo=UTC)
    assert blazar_moment("2026-12-13 12:00") == datetime(2026, 12, 13, 12, tzinfo=UTC)
    assert blazar_moment("garbage") is None


def test_a_replacement_reserves_its_own_lease():
    source = {
        "credential_ref": "account",
        "external_id": str(uuid4()),
        "name": "cloud-agent-x",
        "node_type": "compute_zen3",
        "host_reservation_id": str(uuid4()),
        "floatingip_reservation_id": str(uuid4()),
        "public_network_id": PUBLIC,
        "floating_ip": "on_demand",
        "floating_ip_marker": MARKER,
        "image_id": IMAGE,
        "flavor_id": FLAVOR,
        "network_id": NETWORK,
        "image": "CC-Ubuntu24.04",
    }
    policy = RenewalPolicy(
        enabled=True,
        reason="replace",
        rotation_enabled=True,
        node_types=["compute_skylake"],
    )
    derived = candidate_configuration(source, policy, "compute_skylake", "chameleon")
    assert derived == {
        "credential_ref": "account",
        "node_type": "compute_skylake",
        "image": "CC-Ubuntu24.04",
    }


# Chameleon's portal words each refusal; Blazar relays it with 400.
@pytest.mark.parametrize(
    ("status", "message", "code", "reason"),
    [
        (
            400,
            "Reservation for project CHI-123456 would spend 24.00 SUs, only 3.50 left",
            "permission_denied",
            "allocation_exhausted",
        ),
        (
            400,
            "Reservation for user alice would spend 24.00 SUs, only 3.50 left in user budget",
            "permission_denied",
            "allocation_exhausted",
        ),
        (
            400,
            "Cannot create a lease beyond Chameleon project expiration date. Please ask your "
            "PI to request an allocation renewal. https://chameleoncloud.readthedocs.io/",
            "permission_denied",
            "allocation_expired",
        ),
        (
            400,
            "Lease duration of 1209599.0 seconds must be less than or equal to the maximum "
            "lease duration of 604800 seconds",
            "invalid_configuration",
            "lease_too_long",
        ),
        (
            403,
            "Lease duration exceeds this site's limit of 604800 seconds",
            "invalid_configuration",
            "lease_too_long",
        ),
        (
            400,
            "Project CHI-123456 is not permitted to reserve GPU nodes",
            "permission_denied",
            "reservation_not_permitted",
        ),
    ],
)
async def test_usage_enforcement_refusals_are_named_in_fixed_words(
    site, provider, status, message, code, reason
):
    site.enforcement = (status, message)
    request = AcquireRequest(mode="provision", config=PROVISION, registration=registration())
    with pytest.raises(ProviderError) as refused:
        await provider.acquire(request, intent(request))
    error = refused.value
    assert (error.code, error.retryable) == (code, False)
    leaks = ("CHI-123456", "alice", "24.00", "3.50", "1209599", "604800")
    assert not [leak for leak in leaks if leak in str(error)]
    assert site.leases == {}
    public = provider_diagnostic_result(error, {"step": "acquiring"}, outcome="blocked")
    assert {
        key: public["provider_diagnostic"][key]
        for key in ("provider_operation", "provider_reason_code", "http_status")
    } == {
        "provider_operation": "reservation.leases.post",
        "provider_reason_code": reason,
        "http_status": status,
    }
    assert public["provider_diagnostic"]["provider_request_id"] == REQUEST


async def test_an_extension_before_the_window_names_the_window(site, provider):
    ref = await acquired(provider)
    site.enforcement = (
        400,
        "Lease can only be extended within 172800 seconds of the leases current end time.",
    )
    target = datetime.now(UTC) + timedelta(days=3)
    with pytest.raises(ProviderError) as refused:
        await provider.extend(ref, ExtendRequest(target_expires_at=target, reason="renewal"))
    assert provider.capabilities().extends_within_seconds == 172800
    # The window opens as the lease nears its end, so renewal tries again.
    assert (refused.value.code, refused.value.retryable) == ("invalid_configuration", True)
    assert refused.value.diagnostics["provider_reason_code"] == "lease_extension_window"
    assert "last 48 hours (2880 minutes), so renewal tries again until then." in str(refused.value)
    assert "Set Request before expiry to no more than that." in str(refused.value)


async def test_every_request_has_an_operation_name_diagnostics_keep(site, provider):
    ref = await acquired(provider)
    site.leases[ref.external_id]["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint)
    next(iter(site.servers.values()))["status"] = "ACTIVE"
    assert await provider.advance(ref, registration=_mint)
    assert (await provider.inspect(ref)).state == "ready"
    target = datetime.now(UTC) + timedelta(hours=30)
    await provider.extend(ref, ExtendRequest(target_expires_at=target, reason="renewal"))
    await provider.release(ref, intent())
    services = {5000: "identity", 1234: "reservation", 8774: "compute", 9696: "network"}
    names = {
        operation_name(services.get(r.url.port, "image"), r.method, r.url.path)
        for r in site.requests
    }
    assert len(names) == 13
    for name in names:
        error = ProviderError(
            "request_rejected", "refused", diagnostics={"provider_operation": name}
        )
        public = provider_diagnostic_result(error, {}, outcome="blocked")
        assert public["provider_diagnostic"].get("provider_operation") == name
