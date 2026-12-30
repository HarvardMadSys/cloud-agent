"""A machine is checked against server setup before it is added, and nothing is recorded."""

from __future__ import annotations

import hashlib
import json
import logging
import shlex
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from tests.servers.test_admin_compute import ADMIN, MemoryResources
from tests.support.saved_settings import adopt_settings
from tests.support.services import use_services
from tests.support.storage import partial_storage

from cloud_agent.api import admin_compute
from cloud_agent.application.compute.compute_resources import ComputeCommands
from cloud_agent.domain.compute import BOOTSTRAP_REASONS
from cloud_agent.ports.external.compute_provider import ProviderError
from cloud_agent.providers.compute.compute_registry import build_registry
from cloud_agent.providers.compute.compute_secrets import ComputeSecretError, ComputeSecretStore
from cloud_agent.providers.compute.host_bootstrap import _PREFLIGHT, SshHostBootstrap

MACHINE_ID = "0123456789abcdef0123456789abcdef"
READY = {
    "supported_os": True,
    "architecture": True,
    "privileged_deploy": True,
    "kvm": True,
    "docker": False,
    "compose": False,
    "data_mount_available": True,
    "data_mount_conflict_free": True,
    "daemon_storage_default": True,
    "daemon_services_installed": True,
    "daemon_mounts_compatible": True,
    "daemon_data_releasable": True,
}


class Machine:
    """An SSH machine that answers only the two reads a check makes."""

    def __init__(self) -> None:
        self.checks = dict(READY)
        self.error: Exception | None = None
        # What the machine prints for the preflight in place of the script's answer.
        self.answer: str | None = None
        self.calls: list[tuple[Any, str]] = []

    async def run(self, connection, script, *, stdin=None, timeout=30):
        self.calls.append((connection, script))
        assert stdin is None, "a check uploads nothing"
        if self.error is not None:
            raise self.error
        if script == "cat /etc/machine-id":
            return MACHINE_ID + "\n"
        command = shlex.split(script)
        assert command[:3] == ["python3", "-c", _PREFLIGHT], "a check runs only the preflight"
        if self.answer is not None:
            return self.answer
        return json.dumps(
            {
                # What the real script reports: the same machine as the read before.
                "machine_identity": hashlib.sha256(MACHINE_ID.encode()).hexdigest(),
                "operating_system": "ubuntu:26.04",
                "architecture": "x86_64",
                "checks": self.checks,
            }
        )

    def preflight_parameters(self) -> dict[str, Any]:
        (script,) = [script for _, script in self.calls if script.startswith("python3")]
        return json.loads(shlex.split(script)[3])


@pytest.fixture
async def check_api(monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-compute-admin")
    repo = MemoryResources()
    repo.profiles["kata"] = {
        "id": "kata",
        "label": "Kata",
        "source_sha256": "a" * 64,
        "configuration": {"deployment_sha": "b" * 40, "deploy_root": "/opt/cloud-agent"},
        "revision": 1,
    }
    repo.connections["machine-key"] = {
        "id": "machine-key",
        "name": "Machine key",
        "provider_id": "existing_ssh",
        "configuration": {"known_hosts": "machine.example ssh-ed25519 verified"},
        "secret_ciphertext": "machine-private-canary",
        "masked_summary": "SSH private key configured",
        "status": "unverified",
        "revision": 1,
    }
    # Every server signs in with the one key named in Settings.
    repo.key = "machine-key"
    machine = Machine()
    adopt_settings(monkeypatch, {"compute.observation_seconds": 75})
    commands = ComputeCommands(
        store=partial_storage(compute_resources=repo),
        # The real existing-SSH registration and bootstrap, over a fake transport.
        registry=build_registry(resolver=AsyncMock(), transport=machine),
        secrets=ComputeSecretStore(repo, key="test-compute-key-material" * 2),
        bootstrap=SshHostBootstrap(transport=machine, resolver=AsyncMock()),
    )
    app = FastAPI()
    use_services(
        app, compute_commands=commands, storage=SimpleNamespace(audit=repo, audit_log=repo)
    )
    app.include_router(admin_compute.router)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, repo, machine


def check_body(**over: Any) -> dict[str, Any]:
    return {
        "provider_id": "existing_ssh",
        "configuration": {"address": "machine.example", "port": 2222, "username": "agent"},
        "sandbox_storage_path": "/home/agent/cloud-agent",
        **over,
    }


def assert_nothing_recorded(repo: MemoryResources) -> None:
    assert not repo.allocations and not repo.operations and not repo.audit_rows
    assert repo.connections["machine-key"]["revision"] == 1


@pytest.mark.asyncio
async def test_a_machine_without_sudo_or_a_mounted_disk_is_told_both_before_it_is_added(
    check_api, caplog
):
    client, repo, machine = check_api
    machine.checks.update(
        privileged_deploy=False, data_mount_available=False, data_mount_conflict_free=False
    )
    with caplog.at_level(logging.INFO, logger="cloud_agent.application.compute_resources"):
        response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 200, response.text
    assert response.json()["check"] == {
        "ready": False,
        "reachable": True,
        "operating_system": "ubuntu:26.04",
        "architecture": "x86_64",
        "blocked_reasons": [
            {"code": code, "message": BOOTSTRAP_REASONS[code]}
            for code in ("privileged_deploy", "data_mount_unavailable")
        ],
    }
    assert "sudo" in BOOTSTRAP_REASONS["privileged_deploy"]
    assert "mount point" in BOOTSTRAP_REASONS["data_mount_unavailable"]
    # The machine is read with the one SSH key and its host keys, at the
    # address it would be added with; it is only read.
    connections = {connection for connection, _ in machine.calls}
    assert [
        (item.address, item.port, item.username, item.credential_ref, item.known_hosts_ref)
        for item in connections
    ] == [("machine.example", 2222, "agent", "machine-key", "machine-key:known_hosts")]
    assert len(machine.calls) == 2 and machine.calls[0][1] == "cat /etc/machine-id"
    assert machine.preflight_parameters() == {
        "data_mount": "/home/agent/cloud-agent",
        "install_prerequisites": True,
    }
    # The check is not audited, but every outbound SSH attempt stays traceable.
    (record,) = [item for item in caplog.records if item.getMessage() == "compute_server_checked"]
    logged = {
        key: getattr(record, key)
        for key in ("actor", "connection_id", "address", "port", "ready", "reachable", "blocked")
    }
    assert logged == {
        "actor": "admin-token",
        "connection_id": "machine-key",
        "address": "machine.example",
        "port": 2222,
        "ready": False,
        "reachable": True,
        "blocked": ["privileged_deploy", "data_mount_unavailable"],
    }
    assert "machine-private-canary" not in caplog.text
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
async def test_a_ready_machine_passes_and_is_still_not_added(check_api):
    client, repo, machine = check_api
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    assert check["ready"] is True and check["reachable"] is True
    assert check["blocked_reasons"] == []
    assert len(machine.calls) == 2
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
async def test_a_machine_that_already_ran_docker_is_told_to_move_its_data_aside(check_api):
    client, repo, machine = check_api
    machine.checks.update(data_mount_conflict_free=False, daemon_data_releasable=False)
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 200, response.text
    assert response.json()["check"]["blocked_reasons"] == [
        {"code": "daemon_data_present", "message": BOOTSTRAP_REASONS["daemon_data_present"]}
    ]
    assert "move that data aside" in BOOTSTRAP_REASONS["daemon_data_present"]
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "code", "says"),
    [
        (ProviderError("ssh_connection_failed", "SSH failed"), None, "authorized_keys"),
        # Reading the identity changes nothing, so a timeout is only unavailability.
        (ProviderError("result_unknown", "SSH timed out"), "temporarily_unavailable", "in time"),
        (ProviderError("remote_step_failed", "SSH failed"), None, "Python 3"),
        (
            ProviderError("machine_identity_unavailable", "Identity unreadable"),
            None,
            "/etc/machine-id",
        ),
    ],
)
async def test_a_machine_that_cannot_be_checked_says_why_without_its_output(
    check_api, error, code, says
):
    client, repo, machine = check_api
    machine.error = error
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    assert check["ready"] is False and check["reachable"] is False
    assert [reason["code"] for reason in check["blocked_reasons"]] == [code or error.code]
    assert says in check["blocked_reasons"][0]["message"]
    assert "canary" not in response.text
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "answer",
    ["Welcome to the lab!\n{}", json.dumps({"checks": ["kvm"]}), json.dumps(["ready"])],
    ids=["startup-file-banner", "checks-not-an-object", "not-an-object"],
)
async def test_an_answer_the_check_cannot_read_is_a_reason_not_a_fault(check_api, answer):
    """The machine is untrusted: whatever it prints, the form gets a reason, never a 500."""
    client, repo, machine = check_api
    machine.answer = answer
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 200, response.text
    check = response.json()["check"]
    assert check["ready"] is False and check["reachable"] is False
    assert [reason["code"] for reason in check["blocked_reasons"]] == ["invalid_response"]
    assert "shell startup files" in check["blocked_reasons"][0]["message"]
    assert "Welcome" not in response.text
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "status"),
    [
        (check_body(provider_id="cloudlab"), 422),
        (check_body(sandbox_storage_path="/var/lib/docker"), 422),
        (check_body(configuration={"address": "machine.example", "username": "agent;id"}), 422),
        (check_body(configuration={"address": "machine.example", "shell": "x"}), 422),
        (check_body(connection_id="machine-key"), 422),
        (check_body(request_id="check-a"), 422),
    ],
    ids=["cloudlab", "storage", "username", "unknown-field", "named-key", "extra-field"],
)
async def test_invalid_input_is_refused_before_the_machine_is_reached(check_api, body, status):
    client, repo, machine = check_api
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=body)
    assert response.status_code == status, response.text
    assert not machine.calls
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
async def test_a_check_asks_for_the_one_key_when_settings_name_none(check_api):
    client, repo, machine = check_api
    repo.key = None
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 422, response.text
    assert response.json()["detail"]["code"] == "ssh_connection_required"
    assert "Settings → Servers" in response.json()["detail"]["message"]
    assert not machine.calls
    assert_nothing_recorded(repo)


@pytest.mark.asyncio
async def test_a_check_needs_a_free_server_setup_as_adding_would(check_api):
    client, repo, machine = check_api
    repo.allocations["taken"] = {
        "id": "taken",
        "observed_state": "ready",
        "deployment_profile": {"id": "kata"},
    }
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "profile_unavailable"
    assert not machine.calls


@pytest.mark.asyncio
async def test_a_key_the_control_plane_cannot_read_is_a_clean_refusal(check_api):
    """Besides ProviderError, the SSH transport raises only this, for its stored key."""
    client, repo, machine = check_api
    machine.error = ComputeSecretError("The SSH key could not be decrypted.")
    response = await client.post("/admin/agent/servers/check", headers=ADMIN, json=check_body())
    assert response.status_code == 503, response.text
    assert response.json()["detail"]["code"] == "credential_unavailable"
    assert "decrypted" not in response.text
    assert_nothing_recorded(repo)
