"""Automatic setup checkpoints credentials and admits only fully provisioned routes."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
import tarfile
import threading
from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
from dotenv import dotenv_values
from pydantic import ValidationError
from tests.support.audit import BY_ADMIN
from tests.support.storage import partial_storage

from cloud_agent import settings
from cloud_agent.application.compute import compute_setup
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.application.compute.compute_setup import (
    AutomaticComputeSetup,
    validate_host_bundle,
)
from cloud_agent.domain.compute import ComputeRefusal
from cloud_agent.domain.compute_values import AutomaticDeploymentSetup
from cloud_agent.domain.configuration import ConfigurationChanged
from cloud_agent.ports.errors import ConflictCode, StorageConflict
from cloud_agent.ports.external.compute_provider import ProviderError, SshConnection
from cloud_agent.providers.compute.compute_registry import ComputeProviderRegistry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretResolver, ComputeSecretStore
from cloud_agent.providers.compute.setup_tunnels import (
    REVERSE_PORTS,
    ControlPlaneEndpoint,
    generate_tunnel_key,
    tunnel_username,
)

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path

SHA = "a" * 40
SIGNING_KEY = "private-existing-host-and-worker-signing-key"
ENDPOINT = ControlPlaneEndpoint(
    main_port=8000,
    mcp_port=8001,
    model_port=8002,
    gateway_ip="172.30.0.1",
    machine_identity="b" * 64,
)


class MemoryRepository:
    """Persist committed profile checkpoints across application restarts."""

    def __init__(self) -> None:
        self.connections: dict[str, dict[str, Any]] = {}
        self.profiles: dict[str, dict[str, Any]] = {}
        self.defaults: dict[str, dict[str, Any]] = {}
        self.yield_on_insert = False
        self.activation_calls = 0
        #: The revision of the values that each run was made from.
        self.reviewed: list[int | None] = []
        self.changed_meanwhile = False
        #: The one SSH key every machine signs in with.
        self.key: str | None = "control-key"

    async def get_connection(self, connection_id: str) -> dict[str, Any] | None:
        return deepcopy(self.connections.get(connection_id))

    async def provider_defaults(self, provider_id: str) -> dict[str, Any]:
        return deepcopy(self.defaults.get(provider_id, {}))

    async def compute_defaults_revision(self) -> int:
        return 0

    async def sign_in_key(self) -> str | None:
        return self.key

    async def compare_setup_request(self, saved: dict[str, Any], *, reviewed_revision: int) -> None:
        if self.changed_meanwhile:
            raise ConfigurationChanged([])

    async def save_setup_request(
        self,
        saved: dict[str, Any],
        *,
        reviewed_revision: int | None = None,
        actor_id: str,
        admin_ip: str,
    ) -> None:
        # As the store does: only while its key exists.
        named = saved.get("request", {}).get("control", {}).get("connection_id")
        if named and named not in self.connections:
            raise StorageConflict(ConflictCode.RECORD_NOT_FOUND)
        self.reviewed.append(reviewed_revision)
        self.defaults["automatic_setup"] = deepcopy(saved)

    async def list_deployment_profiles(self) -> list[dict[str, Any]]:
        return [
            deepcopy(
                {
                    key: value
                    for key, value in row.items()
                    if key not in {"source_bundle", "secret_ciphertext"}
                }
            )
            for row in self.profiles.values()
        ]

    async def get_deployment_profile(self, profile_id: str) -> dict[str, Any] | None:
        return deepcopy(self.profiles.get(profile_id))

    async def save_deployment_profile(self, *, profile_id: str, **inputs: Any) -> dict[str, Any]:
        if self.yield_on_insert:
            await asyncio.sleep(0)
        if profile_id in self.profiles:
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_EXISTS)
        metadata = inputs["configuration"].get("automatic_setup", {})
        if metadata and any(
            row["configuration"].get("automatic_setup", {}).get("request_id")
            == metadata["request_id"]
            and row["configuration"]["automatic_setup"].get("slot") == metadata["slot"]
            for row in self.profiles.values()
        ):
            raise StorageConflict(ConflictCode.DEPLOYMENT_PROFILE_EXISTS)
        self.profiles[profile_id] = deepcopy({"id": profile_id, **inputs})
        return deepcopy(self.profiles[profile_id])

    async def activate_automatic_profiles(
        self, *, profile_ids: list[str], request_id: str, request_fingerprint: str
    ) -> None:
        rows = [self.profiles[profile_id] for profile_id in profile_ids]
        for row in rows:
            metadata = row["configuration"]["automatic_setup"]
            if (
                metadata["request_id"] != request_id
                or metadata["fingerprint"] != request_fingerprint
            ):
                raise StorageConflict(ConflictCode.IDEMPOTENCY_CONFLICT)
        self.activation_calls += 1
        for row in rows:
            row["configuration"]["automatic_setup"]["ready"] = True
        saved = self.defaults.get("automatic_setup", {})
        if saved.get("request", {}).get("request_id") == request_id:
            saved["completed"] = True


class FakeTunnels:
    """Represent external idempotent authorizations and a recoverable partial failure."""

    def __init__(self, repository: MemoryRepository) -> None:
        self.repository = repository
        self.endpoint = ENDPOINT
        self.fail_control_once = False
        self.calls: list[tuple[Any, ...]] = []
        self.authorizations: dict[tuple[str, str], str] = {}
        #: The model tunnel key each profile was provisioned with.
        self.model_keys: dict[str, str] = {}

    async def discover_control_plane(
        self, connection: SshConnection, deployment_sha: str
    ) -> ControlPlaneEndpoint:
        self.calls.append(("discover", connection.address, deployment_sha))
        await asyncio.sleep(0)
        return self.endpoint

    def authorize(self, profile_id: str, role: str, key: str) -> None:
        # Remote mutations may begin only after every slot has a durable checkpoint.
        metadata = self.repository.profiles[profile_id]["configuration"]["automatic_setup"]
        assert (
            len(
                [
                    row
                    for row in self.repository.profiles.values()
                    if row["configuration"].get("automatic_setup", {}).get("request_id")
                    == metadata["request_id"]
                ]
            )
            == metadata["slots"]
        )
        previous = self.authorizations.setdefault((profile_id, role), key)
        assert previous == key, "a retry attempted to replace a provisioned tunnel key"

    async def provision_control(
        self,
        connection: SshConnection,
        mcp_key: str,
        control_key: str,
        endpoint: ControlPlaneEndpoint,
        reverse_port: int,
        profile_id: str,
        model_key: str,
    ) -> None:
        self.calls.append(
            ("control", connection.address, mcp_key, control_key, reverse_port, profile_id)
        )
        self.model_keys[profile_id] = model_key
        if self.fail_control_once:
            self.fail_control_once = False
            raise ProviderError("setup_failed", "Stable machine temporarily unavailable")
        self.authorize(profile_id, "mcp", mcp_key)
        self.authorize(profile_id, "control", control_key)
        self.authorize(profile_id, "model", model_key)
        await asyncio.sleep(0)


@dataclass
class Harness:
    repository: MemoryRepository
    secrets: ComputeSecretStore
    resolver: ComputeSecretResolver
    tunnels: FakeTunnels
    release_directory: Path
    #: What the registry answers for the release's published sandbox image.
    published_image: str | None = None

    async def _published_image(self, _commit: str) -> str | None:
        return self.published_image

    def restart(self) -> AutomaticComputeSetup:
        return AutomaticComputeSetup(
            store=partial_storage(compute_resources=self.repository),
            secrets=self.secrets,
            resolver=self.resolver,
            tunnels=self.tunnels,
            release_directory=self.release_directory,
            published_sandbox_image=self._published_image,
        )

    def commands(self) -> ComputeCommands:
        return ComputeCommands(
            store=partial_storage(compute_resources=self.repository),
            registry=ComputeProviderRegistry([]),
            secrets=self.secrets,
            automatic_setup=self.restart(),
        )

    def assets(self, profile_id: str) -> dict[str, Any]:
        row = self.repository.profiles[profile_id]
        return json.loads(
            self.secrets.decrypt(
                "profile:" + profile_id, "deployment_profile", row["secret_ciphertext"]
            )
        )


def request(**updates: Any) -> AutomaticDeploymentSetup:
    return AutomaticDeploymentSetup.model_validate(
        {
            "request_id": "prepare-one",
            "control": {
                "address": "control.example.org",
                "username": "operator",
            },
            "chat_network_pool": "172.29.0.0/16",
            "dns_server": "1.1.1.1",
            "protected_cidrs": ["192.0.2.0/24"],
            "slots": 2,
            **updates,
        }
    )


@pytest.fixture
def harness(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Harness]:
    settings.reset_settings()
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "s" * 32)
    settings.apply_settings(1, settings.encode_changes({"control_signing_secret": SIGNING_KEY}))
    monkeypatch.setenv("AGENT_DEPLOYMENT_SHA", SHA)
    directory = tmp_path / "release"
    directory.mkdir()
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode="w:gz") as archive:
        for name in (
            "deploy/host/sandbox_host.sh",
            "deploy/host/setup_kata_runtime.sh",
            "deploy/host/docker-compose.sandbox.yml",
            "pyproject.toml",
        ):
            info = tarfile.TarInfo(name)
            info.size = 1
            archive.addfile(info, io.BytesIO(b"x"))
    bundle = output.getvalue()
    (directory / "source.tar.gz").write_bytes(bundle)
    (directory / "release.json").write_text(
        json.dumps(
            {
                "format_version": 1,
                "source_commit": SHA,
                "source_sha256": hashlib.sha256(bundle).hexdigest(),
                "bundle": "source.tar.gz",
            }
        )
    )
    repository = MemoryRepository()
    secrets = ComputeSecretStore(repository, key="k" * 32)
    resolver = ComputeSecretResolver(secrets)
    for connection_id, address in (("control-key", "control.example.org"),):
        repository.connections[connection_id] = {
            "id": connection_id,
            "provider_id": "existing_ssh",
            "status": "verified",
            "configuration": {"known_hosts": address + " " + generate_tunnel_key().public_key},
            "secret_ciphertext": secrets.encrypt(
                connection_id, "existing_ssh", "private-management-key"
            ),
        }
    yield Harness(repository, secrets, resolver, FakeTunnels(repository), directory)
    settings.reset_settings()


@pytest.mark.asyncio
async def test_initial_machine_defaults_use_the_service_node_without_provisioning(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_PLANE_SSH_HOST", "service-node.example.org")

    status = await harness.commands().automatic_setup_status()

    assert status["machine_defaults"] == {
        "control": {"address": "service-node.example.org"},
    }
    assert "defaults" not in status
    assert not {"pending_request_id", "finished_request_ids"} & set(status)
    assert harness.tunnels.calls == []
    assert harness.repository.profiles == {}
    assert harness.repository.defaults == {}
    assert SIGNING_KEY not in json.dumps(status)


@pytest.mark.asyncio
async def test_missing_service_node_address_does_not_use_a_container_hostname(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("AGENT_CONTROL_PLANE_SSH_HOST", raising=False)
    monkeypatch.setenv("HOSTNAME", "api-container")

    status = await harness.commands().automatic_setup_status()

    assert status["machine_defaults"]["control"]["address"] == ""


@pytest.mark.asyncio
async def test_failed_provisioning_stays_unavailable_and_restart_reuses_persisted_keys(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AGENT_CONTROL_PLANE_SSH_HOST", "new-control.example.org")
    harness.tunnels.fail_control_once = True
    with pytest.raises(ProviderError, match="temporarily unavailable"):
        await harness.restart().create(request(), **BY_ADMIN)
    assert len(harness.repository.profiles) == 2
    ciphertexts = {
        key: row["secret_ciphertext"] for key, row in harness.repository.profiles.items()
    }
    assets = {key: harness.assets(key) for key in ciphertexts}
    assert harness.repository.activation_calls == 0
    assert await harness.commands().deployment_profiles() == {}
    assert (await harness.commands().catalog())["deployment_profiles"] == []
    interrupted_status = await harness.commands().automatic_setup_status()
    assert interrupted_status["pending_request_id"] == "prepare-one"
    assert interrupted_status["finished_request_ids"] == []
    # The saved request names the one key the machine signed in with.
    expected = request().model_dump(mode="json", exclude={"request_id"})
    expected["control"]["connection_id"] = "control-key"
    assert interrupted_status["defaults"] == expected
    assert "machine_defaults" not in interrupted_status

    result = await harness.restart().create(request(), **BY_ADMIN)
    assert {profile["id"] for profile in result["profiles"]} == set(ciphertexts)
    assert {
        key: row["secret_ciphertext"] for key, row in harness.repository.profiles.items()
    } == ciphertexts
    assert {key: harness.assets(key) for key in ciphertexts} == assets
    assert set(await harness.commands().deployment_profiles()) == set(ciphertexts)
    calls = list(harness.tunnels.calls)
    assert await harness.restart().create(request(), **BY_ADMIN) == result
    assert harness.tunnels.calls == calls
    finished_status = await harness.commands().automatic_setup_status()
    assert finished_status["pending_request_id"] is None
    assert finished_status["finished_request_ids"] == ["prepare-one"]


@pytest.mark.asyncio
async def test_responses_expose_only_profile_names_and_credentials_are_encrypted(
    harness: Harness,
) -> None:
    result = await harness.commands().create_automatic_setup(request(), **BY_ADMIN)
    responses = json.dumps(
        [
            result,
            await harness.commands().catalog(),
            await harness.commands().automatic_setup_status(),
        ]
    )
    assert all(set(profile) == {"id", "label"} for profile in result["profiles"])
    assert SIGNING_KEY not in responses
    assert "private-management-key" not in responses
    assert "OPENSSH PRIVATE KEY" not in responses
    for profile in result["profiles"]:
        assets = harness.assets(profile["id"])
        assert len(set(assets["public_keys"].values())) == 3
        assert len(assets["files"]) == 6
        # Hosts of a profile share this template; each gets its own when it is deployed.
        assert "AGENT_SANDBOX_MANAGER_TOKEN" not in assets["environment"]
        for value in assets["files"].values():
            assert value not in responses
        row = harness.repository.profiles[profile["id"]]
        assert SIGNING_KEY not in json.dumps(
            {key: value for key, value in row.items() if key != "source_bundle"}
        )


@pytest.mark.asyncio
async def test_setup_signs_in_with_the_one_key_and_asks_for_it_when_none_is_named(
    harness: Harness,
) -> None:
    harness.repository.key = None
    with pytest.raises(ComputeRefusal) as refused:
        await harness.commands().create_automatic_setup(request(), **BY_ADMIN)
    assert refused.value.code == "ssh_connection_required"
    assert "Settings → Servers" in str(refused.value)
    assert harness.repository.profiles == {}


@pytest.mark.asyncio
async def test_request_id_cannot_be_reused_for_different_configuration(harness: Harness) -> None:
    await harness.restart().create(request(), **BY_ADMIN)
    calls = list(harness.tunnels.calls)
    with pytest.raises(ComputeRefusal) as exc:
        await harness.restart().create(request(dns_server="9.9.9.9"), **BY_ADMIN)
    assert exc.value.code == "idempotency_conflict"
    assert harness.tunnels.calls == calls
    assert len(harness.repository.profiles) == 2


@pytest.mark.parametrize(
    "defect", ["digest", "revision", "missing", "symlink", "filename", "format"]
)
def test_release_integrity_and_revision_fail_before_provisioning(
    harness: Harness, defect: str
) -> None:
    directory = harness.release_directory
    manifest = json.loads((directory / "release.json").read_text())
    if defect == "digest":
        (directory / "source.tar.gz").write_bytes(b"corrupted")
    elif defect == "revision":
        manifest["source_commit"] = "b" * 40
    elif defect == "missing":
        (directory / "source.tar.gz").unlink()
    elif defect == "symlink":
        source = directory / "source.tar.gz"
        source.rename(directory / "external.tar.gz")
        source.symlink_to(directory / "external.tar.gz")
    elif defect == "filename":
        manifest["bundle"] = "../other.tar.gz"
    else:
        manifest["format_version"] = 2
    (directory / "release.json").write_text(json.dumps(manifest))
    status = harness.restart().status()
    assert status["available"] is False
    assert status["blocked_reasons"][0]["code"] == (
        "automatic_release_mismatch" if defect == "revision" else "automatic_release_unavailable"
    )
    assert harness.tunnels.calls == []
    assert harness.repository.profiles == {}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("commit", "code"),
    [(None, "automatic_release_unavailable"), ("b" * 40, "automatic_release_mismatch")],
)
async def test_create_refuses_an_unusable_release_with_its_own_code(
    harness: Harness, commit: str | None, code: str
) -> None:
    manifest_path = harness.release_directory / "release.json"
    if commit is None:
        manifest_path.unlink()
    else:
        manifest = json.loads(manifest_path.read_text())
        manifest_path.write_text(json.dumps({**manifest, "source_commit": commit}))
    with pytest.raises(ComputeRefusal) as refused:
        await harness.restart().create(request(), **BY_ADMIN)
    assert (refused.value.code, refused.value.status) == (code, 503)
    assert harness.tunnels.calls == []


@pytest.mark.asyncio
async def test_create_reads_the_release_bundle_once_and_off_the_event_loop(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    on_loop: list[bool] = []

    def observed(bundle: bytes) -> None:
        on_loop.append(threading.current_thread() is threading.main_thread())
        validate_host_bundle(bundle)

    monkeypatch.setattr(compute_setup, "validate_host_bundle", observed)
    await harness.restart().create(request(), **BY_ADMIN)
    assert on_loop == [False]


@pytest.mark.asyncio
@pytest.mark.parametrize("defect", ["wrong-provider", "unverified", "no-host-keys", "missing"])
async def test_only_existing_verified_ssh_connections_with_host_keys_can_provision(
    harness: Harness, defect: str
) -> None:
    if defect == "wrong-provider":
        harness.repository.connections["control-key"]["provider_id"] = "cloudlab"
    elif defect == "unverified":
        harness.repository.connections["control-key"]["status"] = "unverified"
    elif defect == "no-host-keys":
        # Check verifies a key without host keys, as nodes that register their
        # own need none, so verified alone must not let setup connect.
        harness.repository.connections["control-key"]["configuration"] = {
            "known_hosts": "",
            "public_key": generate_tunnel_key().public_key,
        }
    else:
        del harness.repository.connections["control-key"]
    with pytest.raises(ComputeRefusal) as exc:
        await harness.restart().create(request(), **BY_ADMIN)
    assert exc.value.code == "ssh_configuration"
    assert ("under SSH keys" in str(exc.value)) is (defect == "no-host-keys")
    assert harness.tunnels.calls == []
    assert harness.repository.profiles == {}


@pytest.mark.asyncio
async def test_a_key_removed_while_setup_starts_is_refused_before_anything_is_saved(
    harness: Harness,
) -> None:
    discover = harness.tunnels.discover_control_plane

    async def removed_meanwhile(connection: SshConnection, deployment_sha: str) -> Any:
        del harness.repository.connections["control-key"]
        return await discover(connection, deployment_sha)

    harness.tunnels.discover_control_plane = removed_meanwhile  # type: ignore[method-assign]
    with pytest.raises(ComputeRefusal) as exc:
        await harness.restart().create(request(), **BY_ADMIN)
    assert exc.value.code == "ssh_configuration"
    assert "automatic_setup" not in harness.repository.defaults
    assert harness.repository.profiles == {}


@pytest.mark.asyncio
async def test_changed_infrastructure_cannot_rewrite_pending_profile_inputs(
    harness: Harness,
) -> None:
    harness.tunnels.fail_control_once = True
    with pytest.raises(ProviderError):
        await harness.restart().create(request(), **BY_ADMIN)
    before = deepcopy(harness.repository.profiles)
    harness.tunnels.endpoint = ENDPOINT.model_copy(update={"machine_identity": "c" * 64})
    with pytest.raises(ComputeRefusal) as exc:
        await harness.restart().create(request(), **BY_ADMIN)
    assert exc.value.code == "automatic_infrastructure_changed"
    assert harness.repository.profiles == before


@pytest.mark.asyncio
@pytest.mark.parametrize("changed_field", ["main_port", "machine_identity"])
async def test_concurrent_checkpoint_discovery_rejects_changed_endpoint_before_authorization(
    harness: Harness, monkeypatch: pytest.MonkeyPatch, changed_field: str
) -> None:
    harness.tunnels.fail_control_once = True
    with pytest.raises(ProviderError):
        await harness.restart().create(request(), **BY_ADMIN)
    before = deepcopy(harness.repository.profiles)
    authorized = dict(harness.tunnels.authorizations)
    list_profiles = harness.repository.list_deployment_profiles
    first_snapshot = True

    async def snapshot_before_concurrent_insert() -> list[dict[str, Any]]:
        nonlocal first_snapshot
        if first_snapshot:
            first_snapshot = False
            return []
        return await list_profiles()

    monkeypatch.setattr(
        harness.repository, "list_deployment_profiles", snapshot_before_concurrent_insert
    )
    harness.tunnels.endpoint = ENDPOINT.model_copy(
        update={changed_field: 8010 if changed_field == "main_port" else "d" * 64}
    )
    calls = len(harness.tunnels.calls)
    with pytest.raises(ComputeRefusal) as exc:
        await harness.restart().create(request(), **BY_ADMIN)
    assert exc.value.code == "automatic_infrastructure_changed"
    assert harness.repository.profiles == before
    assert harness.tunnels.authorizations == authorized
    assert all(call[0] != "control" for call in harness.tunnels.calls[calls:])


@pytest.mark.asyncio
async def test_generated_sandbox_manager_route_skips_both_control_plane_listener_ports(
    harness: Harness,
) -> None:
    first = int(hashlib.sha256(b"prepare-one").hexdigest()[:8], 16) % 30000
    main_port = 20000 + first
    mcp_port = 20000 + (first + 1) % 30000
    harness.tunnels.endpoint = ENDPOINT.model_copy(
        update={"main_port": main_port, "mcp_port": mcp_port}
    )
    result = await harness.restart().create(request(slots=1), **BY_ADMIN)
    metadata = harness.repository.profiles[result["profiles"][0]["id"]]["configuration"][
        "automatic_setup"
    ]
    assert metadata["reverse_port"] == 20000 + (first + 2) % 30000


@pytest.mark.asyncio
async def test_every_route_is_a_port_the_control_plane_firewall_keeps_on_the_bridge(
    harness: Harness,
) -> None:
    """The machine's firewall drops traffic to these ports from off the bridge, and no other."""
    result = await harness.restart().create(request(), **BY_ADMIN)
    ports = [
        harness.repository.profiles[profile["id"]]["configuration"]["automatic_setup"][
            "reverse_port"
        ]
        for profile in result["profiles"]
    ]
    provisioned = [call[4] for call in harness.tunnels.calls if call[0] == "control"]
    assert len(ports) == 2
    assert sorted(provisioned) == sorted(ports)
    assert all(port in REVERSE_PORTS for port in ports)


@pytest.mark.asyncio
async def test_machine_aliases_share_route_reservations(harness: Harness) -> None:
    first = await harness.restart().create(request(slots=1), **BY_ADMIN)
    other = request(request_id="alias-request", slots=1)
    other.control.address = "control-alias.example.org"
    second = await harness.restart().create(other, **BY_ADMIN)
    assert first["profiles"][0]["id"] != second["profiles"][0]["id"]
    ports = {
        row["configuration"]["automatic_setup"]["reverse_port"]
        for row in harness.repository.profiles.values()
    }
    assert len(ports) == 2
    assert {
        row["configuration"]["automatic_setup"]["endpoint"]["machine_identity"]
        for row in harness.repository.profiles.values()
    } == {ENDPOINT.machine_identity}


@pytest.mark.asyncio
async def test_custom_routes_are_not_reused(harness: Harness) -> None:
    first_port = 20000 + int(hashlib.sha256(b"prepare-one").hexdigest()[:8], 16) % 30000
    custom_assets = {
        "environment": f"AGENT_SANDBOX_MANAGER_REVERSE_BIND={ENDPOINT.gateway_ip}\nAGENT_SANDBOX_MANAGER_REVERSE_PORT={first_port}\n",
        "files": {},
    }
    harness.repository.profiles["custom"] = {
        "id": "custom",
        "label": "Custom",
        "source_sha256": "c" * 64,
        "configuration": {"deployment_sha": SHA, "deploy_root": "/opt/custom", "files": []},
        "secret_ciphertext": harness.secrets.encrypt(
            "profile:custom", "deployment_profile", json.dumps(custom_assets)
        ),
    }
    result = await harness.restart().create(request(slots=1), **BY_ADMIN)
    metadata = harness.repository.profiles[result["profiles"][0]["id"]]["configuration"][
        "automatic_setup"
    ]
    assert metadata["reverse_port"] != first_port


@pytest.mark.asyncio
async def test_concurrent_identical_requests_reuse_the_winners_saved_keys(harness: Harness) -> None:
    harness.repository.yield_on_insert = True
    first, second = await asyncio.gather(
        harness.restart().create(request(), **BY_ADMIN),
        harness.restart().create(request(), **BY_ADMIN),
    )
    assert first == second
    assert len(harness.repository.profiles) == 2
    assert len(harness.tunnels.authorizations) == 6


@pytest.mark.asyncio
async def test_concurrent_different_inputs_for_one_request_admit_only_the_winner(
    harness: Harness,
) -> None:
    harness.repository.yield_on_insert = True
    outcomes = await asyncio.gather(
        harness.restart().create(request(slots=1), **BY_ADMIN),
        harness.restart().create(request(slots=1, dns_server="9.9.9.9"), **BY_ADMIN),
        return_exceptions=True,
    )
    successes = [outcome for outcome in outcomes if isinstance(outcome, dict)]
    refusals = [outcome for outcome in outcomes if isinstance(outcome, ComputeRefusal)]
    assert len(successes) == len(refusals) == 1
    assert refusals[0].code == "idempotency_conflict"
    assert len(harness.repository.profiles) == 1
    assert len(harness.tunnels.authorizations) == 3


@pytest.mark.asyncio
async def test_concurrent_different_requests_do_not_share_a_colliding_route(
    harness: Harness,
) -> None:
    seen: dict[int, str] = {}
    for index in range(10000):
        candidate = f"request-{index}"
        offset = int(hashlib.sha256(candidate.encode()).hexdigest()[:8], 16) % 30000
        if offset in seen:
            first_id, second_id = seen[offset], candidate
            break
        seen[offset] = candidate
    else:
        raise AssertionError("No colliding request fixture found")
    harness.repository.yield_on_insert = True
    results = await asyncio.gather(
        harness.restart().create(request(request_id=first_id, slots=1), **BY_ADMIN),
        harness.restart().create(request(request_id=second_id, slots=1), **BY_ADMIN),
    )
    assert results[0]["profiles"][0]["id"] != results[1]["profiles"][0]["id"]
    assert (
        len(
            {
                row["configuration"]["automatic_setup"]["reverse_port"]
                for row in harness.repository.profiles.values()
            }
        )
        == 2
    )


_PUBLISHED = "ghcr.io/harvardmadsys/cloud-agent-sandbox@sha256:" + "a" * 64


@pytest.mark.asyncio
@pytest.mark.parametrize("published", [_PUBLISHED, None])
async def test_hosts_pull_the_release_s_published_sandbox_image_when_there_is_one(
    harness: Harness, published: str | None
) -> None:
    harness.published_image = published

    result = await harness.commands().create_automatic_setup(request(), **BY_ADMIN)

    for profile in result["profiles"]:
        environment = dotenv_values(
            stream=io.StringIO(harness.assets(profile["id"])["environment"])
        )
        metadata = harness.repository.profiles[profile["id"]]["configuration"]["automatic_setup"]
        if published:
            # Filled in by the bootstrap from the profile's current revision,
            # which advances with each release.
            assert environment["AGENT_SANDBOX_IMAGE"] == (
                "ghcr.io/harvardmadsys/cloud-agent-sandbox:sandbox-{deployment_sha}"
            )
            assert environment["AGENT_SANDBOX_IMAGE_PULL"] == "true"
            assert metadata["sandbox_image"] == "published"
        else:
            assert environment["AGENT_SANDBOX_IMAGE"] == "cloud-agent-sandbox:" + profile["id"]
            assert "AGENT_SANDBOX_IMAGE_PULL" not in environment
            assert metadata["sandbox_image"] == "built"


@pytest.mark.asyncio
async def test_values_saved_since_a_run_are_what_the_next_one_starts_from(
    harness: Harness,
) -> None:
    harness.tunnels.fail_control_once = True
    with pytest.raises(ProviderError):
        await harness.restart().create(request(), **BY_ADMIN)
    status = await harness.restart().read_status()
    assert (status["values_changed"], status["pending_request_id"]) == (False, "prepare-one")

    saved = harness.repository.defaults["automatic_setup"]
    values = {key: value for key, value in saved["request"].items() if key != "request_id"}
    # As a save stores them, with the key the run named.
    saved["values"] = values
    assert (await harness.restart().read_status())["values_changed"] is False

    saved["values"] = {**values, "slots": 5}
    del saved["values"]["dns_server"]
    status = await harness.restart().read_status()
    # The interrupted run had other values, so it is not offered again.
    assert (status["values_changed"], status["pending_request_id"]) == (True, None)
    control = {k: v for k, v in values["control"].items() if k != "connection_id"}
    # A value that was cleared stays so.
    del values["dns_server"]
    assert status["defaults"] == {**values, "control": control, "slots": 5}


@pytest.mark.asyncio
async def test_a_run_that_is_offered_again_is_not_said_to_have_finished(
    harness: Harness,
) -> None:
    """An earlier release kept no word that a run finished, and one of its slots was removed."""
    result = await harness.restart().create(request(), **BY_ADMIN)
    del harness.repository.defaults["automatic_setup"]["completed"]
    del harness.repository.profiles[result["profiles"][0]["id"]]

    status = await harness.restart().read_status()

    assert status["pending_request_id"] == "prepare-one"
    assert status["finished_request_ids"] == []


@pytest.mark.asyncio
async def test_a_run_says_which_saved_values_it_was_made_from(harness: Harness) -> None:
    first = await harness.commands().create_automatic_setup(
        request(reviewed_revision=7), **BY_ADMIN
    )
    assert harness.repository.reviewed == [7]
    # They are no input of it: it is the same run after a later review.
    again = await harness.commands().create_automatic_setup(
        request(reviewed_revision=9), **BY_ADMIN
    )
    assert again == first
    saved = harness.repository.defaults["automatic_setup"]["request"]
    assert "reviewed_revision" not in saved


@pytest.mark.asyncio
async def test_a_run_that_is_refused_signs_in_to_no_machine(harness: Harness) -> None:
    """Somebody else may have changed the address since the form was opened."""
    harness.repository.changed_meanwhile = True
    with pytest.raises(ConfigurationChanged):
        await harness.restart().create(request(reviewed_revision=7), **BY_ADMIN)
    assert harness.tunnels.calls == []
    assert harness.repository.defaults == {}


@pytest.mark.asyncio
async def test_setup_uses_only_the_control_machine_and_records_no_inference_machine(
    harness: Harness,
) -> None:
    result = await harness.restart().create(request(), **BY_ADMIN)
    assert result["profiles"]
    assert {call[0] for call in harness.tunnels.calls} == {"discover", "control"}
    saved = harness.repository.defaults["automatic_setup"]["request"]
    assert "gateway" not in saved and "gateway_port" not in saved
    status_defaults = (await harness.restart().read_status())["defaults"]
    assert "gateway" not in status_defaults and "gateway_port" not in status_defaults
    for profile in result["profiles"]:
        assets = harness.assets(profile["id"])
        env = dotenv_values(stream=io.StringIO(assets["environment"]))
        assert "AGENT_AUTH_MODE" not in env
        assert not any(name.startswith("AGENT_TUNNEL_") for name in env)
        assert set(assets["public_keys"]) == {"mcp", "control", "model"}
        assert set(assets["files"]) == {
            ".compute-secrets/mcp.key",
            ".compute-secrets/mcp.known_hosts",
            ".compute-secrets/control.key",
            ".compute-secrets/control.known_hosts",
            ".compute-secrets/model.key",
            ".compute-secrets/model.known_hosts",
        }
    calls = len(harness.tunnels.calls)
    assert await harness.restart().create(request(), **BY_ADMIN) == result
    assert len(harness.tunnels.calls) == calls


@pytest.mark.parametrize("stale", ["gateway"])
def test_a_setup_request_naming_an_inference_machine_is_refused(stale: str) -> None:
    with pytest.raises(ValidationError):
        request(**{stale: 8080})


async def test_a_host_gets_the_model_relays_tunnel_on_its_own_account(harness: Harness) -> None:
    result = await harness.restart().create(request(slots=1), **BY_ADMIN)
    profile = result["profiles"][0]["id"]
    assets = harness.assets(profile)
    env = dotenv_values(stream=io.StringIO(assets["environment"]))
    assert env["AGENT_SANDBOX_MODEL_RELAY_URL"] == "http://agent-models:8000"
    assert env["AGENT_MODEL_TUNNEL_SSH_DESTINATION"].startswith(
        tunnel_username(profile, "model") + "@"
    )
    assert env["AGENT_MODEL_TUNNEL_REMOTE_HOST"] == "127.0.0.1"
    assert env["AGENT_MODEL_TUNNEL_REMOTE_PORT"] == str(ENDPOINT.model_port)
    assert env["AGENT_MODEL_TUNNEL_SSH_KEY"] == "{deploy_root}/.compute-secrets/model.key"
    # Its own key, authorized on its own account, never one of the others'.
    assert harness.tunnels.model_keys[profile] == assets["public_keys"]["model"]
    assert len(set(assets["public_keys"].values())) == 3
    assert tunnel_username(profile, "model") not in {
        tunnel_username(profile, "mcp"),
        tunnel_username(profile, "control"),
    }
