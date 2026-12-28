"""Shared SSH deployment protects credentials, retained state and repeatability."""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hashlib
import io
import json
import os
import shlex
import tarfile
import threading
from typing import TYPE_CHECKING
from unittest.mock import AsyncMock

import httpx
import pytest
from dotenv import dotenv_values
from pydantic import SecretStr, ValidationError
from tests.support.archive_policy import hooked_supervisor
from tests.support.host_docker import Docker, probe, sandbox, service, work
from tests.support.sigstore_signing import (
    Sigstore,
    attestation_service,
    provenance_statement,
    publish_claims,
)

from cloud_agent.ports.external.compute_provider import (
    NodeObservation,
    ProviderError,
    SshConnection,
)
from cloud_agent.ports.external.host_bootstrap import BootstrapIntent, DeploymentProfile
from cloud_agent.providers.compute.host_bootstrap import (
    _DEPLOY,
    _INVENTORY,
    _PREFLIGHT,
    _QUIESCE,
    _READINESS,
    _REQUIRED_ENV,
    SshHostBootstrap,
)
from cloud_agent.providers.compute.sandbox_image import pin_sandbox_image
from cloud_agent.providers.compute.sandbox_provenance import ProvenanceRefused, SandboxProvenance
from cloud_agent.tokens import ENV_SIGNING_SECRET, sandbox_manager_token
from cloud_agent_host.runtime_images import (
    NAMESPACE_LABEL,
    RUNTIME_LABEL,
    VERSION_LABEL,
    WORK_LABEL,
)

if TYPE_CHECKING:
    from pathlib import Path

NODE = NodeObservation(
    provider_node_id="node-1",
    instance_identity="allocation:machine",
    display_name="one",
    machine_identity="verified",
    connection=SshConnection(
        address="node.example.org",
        username="agent",
        credential_ref="ssh-1",
        known_hosts_ref="ssh-1:known_hosts",
    ),
)


@pytest.fixture(autouse=True)
def _signing_key(monkeypatch):
    """Every host's sandbox manager credential is derived from it."""
    monkeypatch.setenv(ENV_SIGNING_SECRET, "a-signing-key-only-this-test-uses")


INTENT = BootstrapIntent(
    operation_id="operation-1",
    allocation_id="allocation-1",
    node_id="node-1",
    host="managed-host-1",
)
PREFLIGHT = {
    "machine_identity": "verified",
    "operating_system": "ubuntu:22.04",
    "architecture": "x86_64",
    "checks": {
        "supported_os": True,
        "architecture": True,
        "privileged_deploy": True,
        "kvm": True,
        "docker": False,
        "compose": False,
    },
}


def setup(tmp_path, *, unsafe_member=None, sandbox_image=None):
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for filename in [
            "deploy/host/sandbox_host.sh",
            "deploy/host/setup_kata_runtime.sh",
            "deploy/host/docker-compose.sandbox.yml",
            "pyproject.toml",
            ".dockerignore",
        ]:
            member = tarfile.TarInfo(filename)
            data = b".env\n" if filename == ".dockerignore" else b"# reviewed source\n"
            member.size, member.mode = len(data), 0o755
            archive.addfile(member, io.BytesIO(data))
        if unsafe_member:
            archive.addfile(unsafe_member)
    bundles = {"stored-profile:pilot:bundle": buffer.getvalue()}
    env = dict.fromkeys(_REQUIRED_ENV, "value")
    files = {}
    secrets = {}
    for prefix in ("AGENT_MCP_TUNNEL", "AGENT_CONTROL_PLANE_TUNNEL"):
        for suffix in ("SSH_KEY", "SSH_KNOWN_HOSTS"):
            filename = ".compute-secrets/" + prefix.lower() + "-" + suffix.lower()
            ref = "stored-profile:pilot:file:" + filename
            env[prefix + "_" + suffix] = "{deploy_root}/" + filename
            files[filename] = ref
            secrets[ref] = "DEDICATED TUNNEL KEY" if suffix == "SSH_KEY" else "verified-host-key"
    # What an earlier release's setup stored: one value for every host.
    env["AGENT_SANDBOX_MANAGER_TOKEN"] = "pool-wide-secret"
    env["AGENT_EGRESS_PROTECTED_CIDRS"] = "a-$literal"
    secrets["stored-profile:pilot:environment"] = "\n".join(
        f"{key}={value}" for key, value in env.items()
    )
    profile = DeploymentProfile(
        id="pilot",
        label="Pilot",
        source_bundle="stored-profile:pilot:bundle",
        source_sha256=hashlib.sha256(buffer.getvalue()).hexdigest(),
        deployment_sha="a" * 40,
        environment_ref="stored-profile:pilot:environment",
        files=files,
    )
    resolver = AsyncMock()
    resolver.resolve.side_effect = lambda ref: secrets[ref]
    resolver.bundle.side_effect = lambda ref: bundles[ref]
    transport = AsyncMock()
    transport.run.side_effect = [
        json.dumps(PREFLIGHT),
        json.dumps({"ready": True, "blocked_reasons": []}),
    ]
    options = {} if sandbox_image is None else {"sandbox_image": sandbox_image}
    bootstrap = SshHostBootstrap(transport=transport, resolver=resolver, **options)
    return bootstrap, profile, transport, secrets


@pytest.mark.asyncio
async def test_vanilla_node_bootstrap_uses_one_recipe_and_secrets_stay_out_of_arguments(tmp_path):
    bootstrap, profile, transport, _secrets = setup(tmp_path)
    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("one-time-enrollment"))
    assert result.ready
    deploy_call = transport.run.call_args
    command = deploy_call.args[1]
    credential = sandbox_manager_token(host=INTENT.host)
    assert "one-time-enrollment" not in command and credential not in command
    assert "StrictHostKeyChecking=no" not in command
    assert "sandbox_host.sh" in command and "setup_kata_runtime.sh" in command
    assert deploy_call.kwargs["timeout"] == profile.deploy_seconds
    with tarfile.open(fileobj=io.BytesIO(deploy_call.kwargs["stdin"]), mode="r:gz") as archive:
        env = dotenv_values(
            stream=io.StringIO(archive.extractfile(".env").read().decode()), interpolate=False
        )
        assert env["AGENT_ENROLL_TOKEN"] == "one-time-enrollment"
        assert env["AGENT_RUNNER_HOST"] == INTENT.host
        assert env["AGENT_SANDBOX_BACKEND"] == "kata"
        assert env["AGENT_SANDBOX_MANAGER_TOKEN"] == credential
        assert env["AGENT_EGRESS_PROTECTED_CIDRS"] == "a-$literal"
        assert "AGENT_MCP_TUNNEL_SSH_DESTINATION" in env
        assert "AGENT_CONTROL_PLANE_TUNNEL_SSH_DESTINATION" in env
        assert archive.getmember(".env").mode == 0o600
        assert b".compute-secrets" in archive.extractfile(".dockerignore").read()
        assert all(name.startswith(".compute-secrets/") for name in profile.files)
        assert b"account-token" not in deploy_call.kwargs["stdin"]


@pytest.mark.asyncio
async def test_two_hosts_of_one_profile_get_credentials_of_their_own(tmp_path):
    written = {}
    for host in ("host-one", "host-two"):
        bootstrap, profile, transport, _secrets = setup(tmp_path)
        intent = INTENT.model_copy(update={"host": host})
        assert (await bootstrap.deploy(NODE, profile, intent, None)).ready
        payload = io.BytesIO(transport.run.call_args.kwargs["stdin"])
        with tarfile.open(fileobj=payload, mode="r:gz") as archive:
            env = dotenv_values(
                stream=io.StringIO(archive.extractfile(".env").read().decode()), interpolate=False
            )
        written[host] = env["AGENT_SANDBOX_MANAGER_TOKEN"]
    assert written == {host: sandbox_manager_token(host=host) for host in written}
    assert len(set(written.values())) == 2


@pytest.mark.asyncio
async def test_no_host_is_deployed_without_a_signing_key(tmp_path, monkeypatch):
    bootstrap, profile, transport, _secrets = setup(tmp_path)
    monkeypatch.delenv(ENV_SIGNING_SECRET)
    with pytest.raises(ProviderError, match="signing key"):
        await bootstrap.deploy(NODE, profile, INTENT, None)
    # The preflight alone.
    assert transport.run.await_count == 1


@pytest.mark.asyncio
async def test_selected_storage_path_is_used_by_bootstrap_and_daemon_attestation(tmp_path):
    bootstrap, profile, transport, secrets = setup(tmp_path)
    profile = profile.model_copy(
        update={"data_mount": "/profile-disk", "sandbox_storage_path": "/sandbox-disk"}
    )
    transport.run.side_effect = [
        json.dumps(
            {
                **PREFLIGHT,
                "checks": {
                    **PREFLIGHT["checks"],
                    "data_mount_available": True,
                    "data_mount_conflict_free": True,
                },
            }
        ),
        json.dumps({"ready": True, "blocked_reasons": []}),
    ]
    secrets["stored-profile:pilot:environment"] += (
        "\nAGENT_RETAINED_DOCKER_DATA_ROOT=/profile-docker"
    )
    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert result.ready
    params = json.loads(shlex.split(transport.run.call_args.args[1])[-1])
    assert params["data_mount"] == "/sandbox-disk"
    assert params["identity"]["sandbox_storage_path"] == "/sandbox-disk"
    preflight_params = json.loads(shlex.split(transport.run.await_args_list[0].args[1])[-1])
    assert preflight_params["deployment"] == {
        "root": params["root"],
        "identity": params["identity"],
    }
    with tarfile.open(
        fileobj=io.BytesIO(transport.run.call_args.kwargs["stdin"]), mode="r:gz"
    ) as archive:
        env = dotenv_values(
            stream=io.StringIO(archive.extractfile(".env").read().decode()), interpolate=False
        )
    assert env["AGENT_RETAINED_DOCKER_DATA_ROOT"] == "/var/lib/docker"


def test_bootstrap_keeps_the_legacy_profile_storage_when_no_path_is_selected(tmp_path):
    _, profile, _, _ = setup(tmp_path)
    profile = profile.model_copy(update={"data_mount": "/profile-disk"})
    params = SshHostBootstrap._params(profile, INTENT)
    assert params["data_mount"] == "/profile-disk"
    assert "sandbox_storage_path" not in params["identity"]


@pytest.mark.asyncio
async def test_retry_without_enrollment_uses_persisted_host_credential(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    await bootstrap.deploy(NODE, profile, INTENT, None)
    with tarfile.open(
        fileobj=io.BytesIO(transport.run.call_args.kwargs["stdin"]), mode="r:gz"
    ) as archive:
        assert b"AGENT_ENROLL_TOKEN" not in archive.extractfile(".env").read()
    params = json.loads(shlex.split(transport.run.call_args.args[1])[-1])
    assert params["reenroll"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("check", ["privileged_deploy", "kvm"])
async def test_preflight_blocks_install_when_prerequisite_cannot_be_installed(tmp_path, check):
    bootstrap, profile, transport, _ = setup(tmp_path)
    transport.run.side_effect = [
        json.dumps({**PREFLIGHT, "checks": {**PREFLIGHT["checks"], check: False}})
    ]
    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert not result.ready and check in result.blocked_reasons
    assert transport.run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("selected_path", "storage_checks", "blocked"),
    [
        (None, {}, "data_mount_unavailable"),
        (
            None,
            {"data_mount_available": True, "data_mount_conflict_free": False},
            "data_mount_conflict",
        ),
        ("/selected-disk", {"data_mount_available": True, "data_mount_conflict_free": True}, None),
    ],
)
async def test_storage_preflight_uses_effective_disk_and_preserves_failure_codes(
    tmp_path, selected_path, storage_checks, blocked
):
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(
        update={"data_mount": "/profile-disk", "sandbox_storage_path": selected_path}
    )
    transport.run.side_effect = [
        json.dumps({**PREFLIGHT, "checks": {**PREFLIGHT["checks"], **storage_checks}})
    ]
    result = await bootstrap.preflight(NODE, profile)
    command = shlex.split(transport.run.call_args.args[1])
    assert command[:2] == ["python3", "-c"]
    assert command[2] == _PREFLIGHT
    assert json.loads(command[3]) == {
        "data_mount": selected_path or "/profile-disk",
        "install_prerequisites": True,
    }
    assert result.ready is (blocked is None)
    assert result.blocked_reasons == (() if blocked is None else (blocked,))


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mounted", "blocked"),
    [
        (True, ("privileged_deploy",)),
        (False, ("privileged_deploy", "data_mount_unavailable")),
    ],
)
async def test_without_sudo_storage_is_reported_only_as_far_as_it_was_checked(
    tmp_path, mounted, blocked
):
    """The unread daemon stores are sudo's reason, never a claimed storage conflict."""
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(update={"sandbox_storage_path": "/selected-disk"})
    checks = {
        **PREFLIGHT["checks"],
        "privileged_deploy": False,
        "data_mount_available": mounted,
        "data_mount_conflict_free": False,
    }
    transport.run.side_effect = [json.dumps({**PREFLIGHT, "checks": checks})]
    result = await bootstrap.preflight(NODE, profile)
    assert not result.ready
    assert result.blocked_reasons == blocked


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failed", "install", "tools", "blocked"),
    [
        # Every part's own reason, in order.
        (
            ["daemon_storage_default", "daemon_mounts_compatible", "daemon_data_releasable"],
            True,
            {},
            ("daemon_storage_customized", "daemon_mount_conflict", "daemon_data_present"),
        ),
        # Docker that is not installed has no services either: "docker" says so once.
        (["daemon_services_installed"], False, {}, ("compose", "docker")),
        # Settings a Docker installed later would pick up are named in the same check.
        (
            ["daemon_storage_default", "daemon_services_installed", "daemon_data_releasable"],
            False,
            {},
            ("compose", "docker", "daemon_storage_customized", "daemon_data_present"),
        ),
        # Docker on the PATH without its services, as from a snap, is not what setup runs.
        (["daemon_services_installed"], False, {"docker": True, "compose": True}, ("docker",)),
    ],
)
async def test_a_storage_conflict_names_each_part_that_failed(
    tmp_path, failed, install, tools, blocked
):
    """Each part of the storage check has its own reason, so one check lists every fix."""
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(
        update={"sandbox_storage_path": "/selected-disk", "install_prerequisites": install}
    )
    parts = (
        "daemon_storage_default",
        "daemon_services_installed",
        "daemon_mounts_compatible",
        "daemon_data_releasable",
    )
    checks = {
        **PREFLIGHT["checks"],
        **tools,
        "data_mount_available": True,
        "data_mount_conflict_free": False,
        **{part: part not in failed for part in parts},
    }
    transport.run.side_effect = [json.dumps({**PREFLIGHT, "checks": checks})]
    result = await bootstrap.preflight(NODE, profile)
    assert not result.ready
    assert result.blocked_reasons == blocked


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("privileged", "compose", "blocked"),
    [
        (False, False, ("privileged_deploy",)),
        (True, False, ("compose",)),
        (True, True, ()),
    ],
)
async def test_compose_is_judged_only_where_sudo_could_ask_for_it(
    tmp_path, privileged, compose, blocked
):
    """Compose is asked for through sudo: without sudo, only sudo's reason is reported."""
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(update={"install_prerequisites": False})
    checks = {
        **PREFLIGHT["checks"],
        "docker": True,
        "privileged_deploy": privileged,
        "compose": compose,
    }
    transport.run.side_effect = [json.dumps({**PREFLIGHT, "checks": checks})]
    result = await bootstrap.preflight(NODE, profile)
    assert result.ready is (not blocked)
    assert result.blocked_reasons == blocked


@pytest.mark.asyncio
async def test_remote_blocked_reasons_are_limited_to_our_vocabulary(tmp_path):
    """A node reports why it is not ready only in codes this control plane defines."""
    bootstrap, profile, transport, _ = setup(tmp_path)
    remote = ["kata_install_failed", "<img src=x onerror=alert(1)>", "y" * 10_000]
    transport.run.side_effect = [
        json.dumps(PREFLIGHT),
        json.dumps({"ready": False, "blocked_reasons": remote}),
    ]
    deployed = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert deployed.blocked_reasons == ("kata_install_failed",)
    transport.run.side_effect = [json.dumps({"ready": False, "blocked_reasons": remote})]
    checked = await bootstrap.readiness(NODE, profile, INTENT)
    assert checked.blocked_reasons == ("kata_install_failed",)
    transport.run.side_effect = [
        json.dumps({"ready": False, "blocked_reasons": "host_deployment_failed"})
    ]
    assert (await bootstrap.readiness(NODE, profile, INTENT)).blocked_reasons == ()


@pytest.mark.asyncio
async def test_machine_replacement_stops_bootstrap_even_when_address_unchanged(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    transport.run.side_effect = [json.dumps({**PREFLIGHT, "machine_identity": "replacement"})]
    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert not result.ready and "machine_identity_changed" in result.blocked_reasons
    assert transport.run.await_count == 1


@pytest.mark.asyncio
async def test_profile_cannot_copy_management_credentials_or_widen_isolation(tmp_path):
    bootstrap, profile, transport, secrets = setup(tmp_path)
    secrets["stored-profile:pilot:environment"] += "\nAGENT_SANDBOX_BACKEND=container"
    with pytest.raises(ProviderError, match="security boundary"):
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert transport.run.await_count == 1
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(
        update={"files": {".compute-secrets/api-token": "cloudlab-account-1"}}
    )
    with pytest.raises(ProviderError, match="dedicated deployment secrets"):
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert transport.run.await_count == 1


@pytest.mark.asyncio
async def test_bundle_digest_and_archive_paths_are_verified_before_upload(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    profile = profile.model_copy(update={"source_sha256": "0" * 64})
    with pytest.raises(ProviderError, match="digest"):
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    member = tarfile.TarInfo("outside")
    member.type, member.linkname = tarfile.SYMTYPE, "/etc/passwd"
    bootstrap, profile, transport, _ = setup(tmp_path, unsafe_member=member)
    with pytest.raises(ProviderError, match="unsafe path"):
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("token"))
    assert transport.run.await_count == 1


def _host_bundle(source: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        for filename in [
            "deploy/host/sandbox_host.sh",
            "deploy/host/setup_kata_runtime.sh",
            "deploy/host/docker-compose.sandbox.yml",
            "pyproject.toml",
        ]:
            member = tarfile.TarInfo(filename)
            member.size, member.mode = len(source), 0o755
            archive.addfile(member, io.BytesIO(source))
    return buffer.getvalue()


@pytest.mark.asyncio
async def test_a_host_release_installs_the_bundle_it_is_given_not_the_stored_one(tmp_path):
    """An upgrade rolls out the control plane's release before any stored profile records it."""
    bootstrap, profile, transport, _ = setup(tmp_path)
    release = _host_bundle(b"# the control plane's release\n")
    profile = profile.model_copy(
        update={"source_sha256": hashlib.sha256(release).hexdigest(), "deployment_sha": "c" * 40}
    )
    result = await bootstrap.deploy(
        NODE, profile, INTENT, None, prerequisites=False, bundle=release
    )
    assert result.ready
    stdin = transport.run.call_args.kwargs["stdin"]
    with tarfile.open(fileobj=io.BytesIO(stdin), mode="r:gz") as archive:
        assert archive.extractfile("pyproject.toml").read() == b"# the control plane's release\n"
        env = dotenv_values(
            stream=io.StringIO(archive.extractfile(".env").read().decode()), interpolate=False
        )
    assert env["AGENT_DEPLOYMENT_SHA"] == "c" * 40


@pytest.mark.asyncio
async def test_a_given_bundle_is_held_to_the_profiles_digest(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    with pytest.raises(ProviderError, match="digest"):
        await bootstrap.deploy(NODE, profile, INTENT, None, bundle=_host_bundle(b"# other\n"))
    assert transport.run.await_count == 1


@pytest.mark.asyncio
async def test_the_bundle_is_repacked_without_holding_the_event_loop(tmp_path, monkeypatch):
    """API requests and Host heartbeats share this loop; packing a release must not stall them."""
    bootstrap, profile, _, _ = setup(tmp_path)
    packing, served = threading.Event(), threading.Event()
    answered: list[bool] = []
    original = tarfile.TarFile.addfile

    def addfile(self, *args, **kwargs):
        if not packing.is_set():
            packing.set()
            # Only the event loop can answer; packing on it would wait in vain.
            answered.append(served.wait(timeout=30))
        return original(self, *args, **kwargs)

    async def serve() -> None:
        while not packing.is_set():
            await asyncio.sleep(0.001)
        served.set()

    monkeypatch.setattr(tarfile.TarFile, "addfile", addfile)
    server = asyncio.create_task(serve())
    payload = await bootstrap._archive(profile, INTENT, SecretStr("token"))
    await asyncio.wait_for(server, timeout=30)
    assert answered == [True]
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        assert "deploy/host/sandbox_host.sh" in archive.getnames()


def test_remote_scripts_compile_and_deployment_refuses_existing_unowned_root(
    tmp_path, monkeypatch, capsys
):
    for script in (_PREFLIGHT, _DEPLOY, _READINESS, _INVENTORY, _QUIESCE):
        compile(script, "remote-bootstrap", "exec")
    root = tmp_path / "existing-host"
    root.mkdir()
    original = root / ".env"
    original.write_text("existing secret")
    params = {"root": str(root), "sha": "a" * 40, "install": True, "identity": {"host": "other"}}
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    # A refusal exits cleanly with its reason: the transport drops stderr and
    # reports any other exit only as an opaque remote failure.
    with pytest.raises(SystemExit) as refused:
        exec(_DEPLOY, {})
    assert refused.value.code == 0
    assert json.loads(capsys.readouterr().out) == {
        "ready": False,
        "blocked_reasons": ["deployment_identity_conflict"],
    }
    assert original.read_text() == "existing secret"


def _deploy_refusal(tmp_path, monkeypatch, capsys, root, archive: bytes) -> dict:
    from types import SimpleNamespace

    params = {"root": str(root), "sha": "a" * 40, "install": False, "identity": {"host": "h"}}
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(archive)))
    with pytest.raises(SystemExit) as refused:
        exec(_DEPLOY, {})
    assert refused.value.code == 0
    return json.loads(capsys.readouterr().out)


def _payload(member: tarfile.TarInfo) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as archive:
        archive.addfile(member, io.BytesIO(b"") if member.isfile() else None)
    return buffer.getvalue()


def test_remote_deployment_reports_each_unsafe_state_as_a_reason(tmp_path, monkeypatch, capsys):
    """Unsafe paths and archives are named, so an operator need not log in to tell them apart."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    linked_root = tmp_path / "linked"
    linked_root.symlink_to(elsewhere)
    harmless = _payload(tarfile.TarInfo("pyproject.toml"))
    assert _deploy_refusal(tmp_path, monkeypatch, capsys, linked_root, harmless) == {
        "ready": False,
        "blocked_reasons": ["unsafe_deployment_path"],
    }
    lock_root = tmp_path / "locked"
    (tmp_path / ".locked.compute-lock").symlink_to(elsewhere / "lock")
    assert _deploy_refusal(tmp_path, monkeypatch, capsys, lock_root, harmless) == {
        "ready": False,
        "blocked_reasons": ["unsafe_deployment_path"],
    }
    link = tarfile.TarInfo("escape")
    link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
    assert _deploy_refusal(tmp_path, monkeypatch, capsys, tmp_path / "archive", _payload(link)) == {
        "ready": False,
        "blocked_reasons": ["invalid_deployment_archive"],
    }
    planted = tmp_path / "planted"
    planted.mkdir()
    (planted / ".compute-identity.json").write_text(json.dumps({"host": "h"}))
    (planted / "deploy").symlink_to(elsewhere)
    nested = _payload(tarfile.TarInfo("deploy/host/sandbox_host.sh"))
    assert _deploy_refusal(tmp_path, monkeypatch, capsys, planted, nested) == {
        "ready": False,
        "blocked_reasons": ["unsafe_deployment_path"],
    }
    assert not any(elsewhere.iterdir())


@pytest.mark.parametrize("install", [False, True])
def test_remote_deployment_retry_identity_and_enrollment_cleanup(
    tmp_path, monkeypatch, capsys, install
):
    import subprocess
    from types import SimpleNamespace

    root = tmp_path / "managed"
    params = {
        "root": str(root),
        "sha": "a" * 40,
        "install": install,
        "identity": {"host": "managed"},
    }
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as archive:
        data = b"A='keep'\nAGENT_ENROLL_TOKEN='spent-token'\nB='keep-too'\n"
        member = tarfile.TarInfo(".env")
        member.size, member.mode = len(data), 0o600
        archive.addfile(member, io.BytesIO(data))
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    calls = []

    def run(args, **kwargs):
        calls.append(args)
        return subprocess.CompletedProcess(args, 0)

    monkeypatch.setattr("subprocess.run", run)
    for _ in range(2):
        monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(payload.getvalue())))
        exec(_DEPLOY, {})
    assert (root / ".deployed-sha").read_text() == "a" * 40 + "\n"
    assert (root / ".env").read_text() == "A='keep'\nB='keep-too'\n"
    assert (root / ".env").stat().st_mode & 0o777 == 0o600
    assert calls.count(["bash", "deploy/host/sandbox_host.sh", "up"]) == 2
    installations = [args for args in calls if args[:2] == ["apt-get", "install"]]
    assert len(installations) == (2 if install else 0)
    for args in installations:
        # The host recipe uses Buildx's --provenance flag and extracts Kata's
        # zstd archive; Ubuntu's Docker and Compose packages do not supply them.
        assert {"docker-buildx", "zstd"}.issubset(args)
        assert calls.index(args) < calls.index(["bash", "deploy/host/sandbox_host.sh", "up"])
    assert all(json.loads(line)["ready"] for line in capsys.readouterr().out.splitlines())


def _release_payload() -> bytes:
    payload = io.BytesIO()
    with tarfile.open(fileobj=payload, mode="w:gz") as archive:
        data = b"A='keep'\nAGENT_ENROLL_TOKEN='spent-token'\n"
        member = tarfile.TarInfo(".env")
        member.size, member.mode = len(data), 0o600
        archive.addfile(member, io.BytesIO(data))
    return payload.getvalue()


def test_same_owner_advances_the_release_only_after_the_recipe_succeeds(
    tmp_path, monkeypatch, capsys
):
    import subprocess
    from types import SimpleNamespace

    root = tmp_path / "managed"
    root.mkdir()
    old = {
        "allocation_id": "alloc",
        "node_id": "node",
        "host": "managed",
        "deployment_sha": "a" * 40,
    }
    (root / ".compute-identity.json").write_text(json.dumps(old))
    new = {**old, "deployment_sha": "b" * 40}
    params = {"root": str(root), "sha": "b" * 40, "install": False, "identity": new}
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(_release_payload())))
    monkeypatch.setattr(
        "subprocess.run", lambda args, **kwargs: subprocess.CompletedProcess(args, 0)
    )
    exec(_DEPLOY, {})
    assert json.loads((root / ".compute-identity.json").read_text()) == new
    assert (root / ".deployed-sha").read_text() == "b" * 40 + "\n"
    assert json.loads(capsys.readouterr().out)["ready"] is True


@pytest.mark.parametrize("still_advertising", [True, False])
def test_failed_rollout_keeps_the_previous_marker(tmp_path, monkeypatch, capsys, still_advertising):
    import subprocess
    from types import SimpleNamespace

    root = tmp_path / "managed"
    root.mkdir()
    old = {
        "allocation_id": "alloc",
        "node_id": "node",
        "host": "managed",
        "deployment_sha": "a" * 40,
    }
    (root / ".compute-identity.json").write_text(json.dumps(old))
    if still_advertising:
        (root / ".shared-live-ready").write_text("a" * 40 + "\n")
    params = {
        "root": str(root),
        "sha": "b" * 40,
        "install": False,
        "identity": {**old, "deployment_sha": "b" * 40},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(_release_payload())))

    def run(args, **kwargs):
        code = 1 if args == ["bash", "deploy/host/sandbox_host.sh", "up"] else 0
        return subprocess.CompletedProcess(args, code)

    monkeypatch.setattr("subprocess.run", run)
    try:
        exec(_DEPLOY, {})
    except SystemExit as exc:
        assert exc.code in (0, None)
    result = json.loads(capsys.readouterr().out)
    assert result == {
        "ready": False,
        "blocked_reasons": ["host_deployment_failed"],
        "advertising": still_advertising,
    }
    assert json.loads((root / ".compute-identity.json").read_text()) == old
    assert not (root / ".deployed-sha").exists()


def _deployed_node(tmp_path, monkeypatch, sha: str):
    """A node that runs release ``a``, asked to deploy ``sha``; return its root and the commands."""
    import subprocess
    from types import SimpleNamespace

    root = tmp_path / "managed"
    root.mkdir()
    owner = {"allocation_id": "alloc", "node_id": "node", "host": "managed"}
    (root / ".compute-identity.json").write_text(json.dumps({**owner, "deployment_sha": "a" * 40}))
    for name in (".deployed-sha", ".shared-live-ready"):
        (root / name).write_text("a" * 40 + "\n")
    params = {
        "root": str(root),
        "sha": sha,
        "install": False,
        "resume": True,
        "identity": {**owner, "deployment_sha": sha},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(_release_payload())))
    commands, failing = [], set()

    def run(args, **kwargs):
        commands.append(args[-1])
        return subprocess.CompletedProcess(args, int(args[-1] in failing))

    monkeypatch.setattr("subprocess.run", run)
    return root, commands, failing


@pytest.mark.parametrize(
    ("sha", "unhealthy", "started"),
    [("a" * 40, False, False), ("a" * 40, True, True), ("b" * 40, False, True)],
)
def test_a_resumed_deployment_starts_nothing_that_already_serves(
    tmp_path, monkeypatch, capsys, sha, unhealthy, started
):
    _, commands, failing = _deployed_node(tmp_path, monkeypatch, sha)
    if unhealthy:
        failing.add("check")
    with contextlib.suppress(SystemExit):
        exec(_DEPLOY, {})
    assert ("up" in commands) is started
    assert json.loads(capsys.readouterr().out)["ready"] is not unhealthy


def test_a_deployment_that_waited_behind_a_newer_one_does_nothing(tmp_path, monkeypatch, capsys):
    """Its connection is gone, and the newer one may have put back the previous release."""
    import fcntl

    root, commands, _ = _deployed_node(tmp_path, monkeypatch, "b" * 40)
    monkeypatch.setattr(
        fcntl, "flock", lambda *_: (tmp_path / ".managed.compute-latest").write_text("newer")
    )
    with pytest.raises(SystemExit):
        exec(_DEPLOY, {})
    assert json.loads(capsys.readouterr().out)["blocked_reasons"] == ["deployment_superseded"]
    assert commands == []
    assert json.loads((root / ".compute-identity.json").read_text())["deployment_sha"] == "a" * 40


def test_profile_rejects_system_root_or_traversal():
    kwargs = {
        "id": "id",
        "label": "label",
        "source_bundle": "/bundle",
        "source_sha256": "a" * 64,
        "deployment_sha": "b" * 40,
        "environment_ref": "stored-profile:pilot:environment",
    }
    with pytest.raises(ValidationError):
        DeploymentProfile(**kwargs, deploy_root="/opt")
    with pytest.raises(ValidationError):
        DeploymentProfile(**kwargs, files={"../outside": "stored-profile:id:file:outside"})


@pytest.mark.parametrize(
    "extra",
    [
        None,
        "other-host/credential",
        "managed-host-1/nested/credential",
        "symlink",
    ],
)
def test_remote_inventory_only_exempts_exact_current_host_enrollment_files(
    tmp_path, monkeypatch, capsys, extra
):
    """Run the shipped inventory script against isolated real filesystem state."""
    import pathlib

    filesystem = tmp_path / "machine"
    state = filesystem / "var/lib/cloud-agent" / INTENT.host
    state.mkdir(parents=True)
    (state / "credential").write_text("persisted enrollment")
    (state / ".enroll.lock").touch()
    if extra == "symlink":
        (state / "credential").unlink()
        (state / "credential").symlink_to(tmp_path / "unobserved")
    elif extra:
        unexpected = state.parent / extra
        unexpected.parent.mkdir(parents=True, exist_ok=True)
        unexpected.write_text("retained or unmanaged")
    original_path = pathlib.Path

    def isolated_path(value):
        value = str(value)
        return (
            filesystem / value.lstrip("/")
            if value.startswith("/var/lib/")
            else original_path(value)
        )

    params = {
        "root": str(tmp_path / "no-deploy-yet"),
        "identity": {"host": INTENT.host, "node_id": INTENT.node_id},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")
    # The complete Docker inventory is empty; only on-disk state distinguishes
    # the safe fresh Host from another Host's unobserved retained files.
    monkeypatch.setattr("subprocess.check_output", lambda args, **kwargs: "")
    with monkeypatch.context() as local:
        local.setattr("pathlib.Path", isolated_path)
        exec(_INVENTORY, {})
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["orphan_state"] is (extra is not None)
    assert ("orphan_state_present" in result["blocked_reasons"]) is (extra is not None)


def _run_inventory(tmp_path, monkeypatch, capsys, recorded=None, docker=None) -> dict:
    import pathlib

    filesystem = tmp_path / "machine"
    original_path = pathlib.Path

    def isolated_path(value):
        value = str(value)
        return (
            filesystem / value.lstrip("/")
            if value.startswith("/var/lib/")
            else original_path(value)
        )

    params = {
        "root": str(tmp_path / "no-deploy-yet"),
        "identity": {"host": INTENT.host, "node_id": INTENT.node_id},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr(
        "sys.stdin", io.StringIO(json.dumps(recorded or {"checkpoints": {}, "removals": {}}))
    )
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")
    monkeypatch.setattr("subprocess.check_output", (docker or Docker()).check_output)
    with monkeypatch.context() as local:
        local.setattr("pathlib.Path", isolated_path)
        exec(_INVENTORY, {})
    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    return result


def _host_archives(tmp_path) -> Path:
    state = tmp_path / "machine/var/lib/cloud-agent" / INTENT.host
    state.mkdir(parents=True)
    (state / "credential").write_text("persisted enrollment")
    return state / "sandbox-archives"


#: The checkpoint fields the control plane records, as ``recorded_host_state`` returns them.
_CHECKPOINT_FIELDS = (
    "checkpoint_id",
    "sandbox_id",
    "generation",
    "container_id",
    "base_image",
    "runtime_id",
    "runtime_version",
    "object_key",
    "version_id",
    "sha256",
    "size_bytes",
    "new_layer_bytes",
    "layer_count",
    "format_version",
    "start_seq",
)

#: What the control plane recorded of the removal ``_discarded`` carries out.
_REMOVAL = {
    "thread_id": "thread-origin",
    "sandbox_id": "sandbox-1",
    "generation": 2,
    "container_id": "container-1",
}


def _saved_checkpoint(archives: Path, sandbox_id: str = "asbx_one") -> dict:
    from tests.unit.test_sandbox_checkpoints import _receipt

    from cloud_agent_host.archive.sandbox_checkpoints import SandboxCheckpointStore

    receipt = _receipt(sandbox_id)
    SandboxCheckpointStore(archives / "checkpoints").save(receipt)
    return {key: receipt.as_dict()[key] for key in _CHECKPOINT_FIELDS}


def _discarded(
    archives: Path, request_id: str, *, finish: bool = True, absent: bool = False
) -> None:
    from tests.unit.test_sandbox_deletion_backup import _Manager

    from cloud_agent_host.archive.sandbox_deletion_backup import (
        ArchiveIdentity,
        SandboxDeletionBackupService,
    )
    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedMemberManifest

    spec = ChatSandboxSpec(
        thread_id="thread-origin", sandbox_id="sandbox-1", generation=2, runtime_id="claude-code"
    )
    manager = _Manager(spec)
    supervisor = hooked_supervisor(manager)
    if absent:
        manager.current = None
    else:
        supervisor.register_manifest(
            spec,
            [
                SharedMemberManifest(
                    thread_id="thread-origin", native_session_id="native", resident_slot_id=0
                )
            ],
            expected_container_id="container-1",
        )
    service = SandboxDeletionBackupService(supervisor, state_dir=archives)
    identity = ArchiveIdentity("thread-origin", request_id, 2, "container-1", "")
    service.discard(identity, sandbox_id="sandbox-1")
    assert manager.removals == (0 if absent else 1)
    if not finish:
        (service._directory(identity) / "discarded.json").unlink()


def test_inventory_excuses_the_checkpoint_receipt_the_control_plane_recorded(
    tmp_path, monkeypatch, capsys
):
    """A Host keeps each sandbox's latest checkpoint receipt; its data is in object storage."""
    archives = _host_archives(tmp_path)
    expected = _saved_checkpoint(archives)

    recorded = {"checkpoints": {"asbx_one": expected}, "removals": {}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is False
    assert _run_inventory(tmp_path, monkeypatch, capsys)["orphan_state"] is True


@pytest.mark.parametrize(
    "changed",
    [
        {"checkpoint_id": "f" * 32},
        {"sha256": "f" * 64},
    ],
)
def test_inventory_counts_a_checkpoint_receipt_that_differs_from_the_record(
    tmp_path, monkeypatch, capsys, changed
):
    archives = _host_archives(tmp_path)
    expected = _saved_checkpoint(archives)

    recorded = {"checkpoints": {"asbx_one": {**expected, **changed}}, "removals": {}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


@pytest.mark.parametrize("kept", [("sandbox_id", "checkpoint_id")])
def test_inventory_counts_a_checkpoint_receipt_missing_what_was_recorded(
    tmp_path, monkeypatch, capsys, kept
):
    archives = _host_archives(tmp_path)
    expected = _saved_checkpoint(archives)
    path = archives / "checkpoints" / (hashlib.sha256(b"asbx_one").hexdigest() + ".json")
    stored = json.loads(path.read_text())
    path.write_text(json.dumps({key: stored[key] for key in kept}))

    recorded = {"checkpoints": {"asbx_one": expected}, "removals": {}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


def test_inventory_never_excuses_a_receipt_filed_under_another_sandbox(
    tmp_path, monkeypatch, capsys
):
    archives = _host_archives(tmp_path)
    expected = _saved_checkpoint(archives)
    one = archives / "checkpoints" / (hashlib.sha256(b"asbx_one").hexdigest() + ".json")
    one.rename(one.with_name(hashlib.sha256(b"asbx_two").hexdigest() + ".json"))

    recorded = {"checkpoints": {"asbx_two": {**expected, "sandbox_id": "asbx_two"}}, "removals": {}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


@pytest.mark.parametrize(
    ("change", "orphaned"),
    [
        (lambda _path: None, False),
        (lambda path: path.rename(path.with_name("0" * 64 + ".json")), True),
        (
            lambda path: path.write_text(
                '{"sandbox_id": "asbx_one", "generation": 1, "data": "kept"}'
            ),
            True,
        ),
        # What a crash leaves of a write.
        (lambda path: path.rename(path.with_name(f".{path.name}.k3_x9qza.tmp")), False),
        (lambda path: path.rename(path.with_name(".archive.tar.tmp")), True),
        (lambda path: path.write_text("not a record"), True),
        (lambda path: (path.parent / "archive.tar").write_text("retained data"), True),
    ],
)
def test_inventory_excuses_only_the_refusals_to_create_a_deleted_sandbox(
    tmp_path, monkeypatch, capsys, change, orphaned
):
    from cloud_agent_host.archive.deleted_sandboxes import DeletedSandboxes

    archives = _host_archives(tmp_path)
    DeletedSandboxes(archives).add("asbx_one", 1)
    [path] = (archives / "deleted-sandboxes").iterdir()
    change(path)

    assert _run_inventory(tmp_path, monkeypatch, capsys)["orphan_state"] is orphaned


@pytest.mark.parametrize("absent", [False, True])
def test_inventory_excuses_a_confirmed_removals_finished_receipts(
    tmp_path, monkeypatch, capsys, absent
):
    """Both forms the Host writes: the container it removed, or one it proved gone."""
    archives = _host_archives(tmp_path)
    _discarded(archives, "superseded-1", absent=absent)

    recorded = {"checkpoints": {}, "removals": {"superseded-1": _REMOVAL}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is False


@pytest.mark.parametrize(
    ("removals", "finish", "extra"),
    [
        ({}, True, None),
        # The Host recorded the request but never finished it.
        ({"superseded-1": _REMOVAL}, False, None),
        ({"superseded-1": _REMOVAL}, True, "archive.tar"),
        ({"superseded-1": {**_REMOVAL, "thread_id": "thread-other"}}, True, None),
    ],
)
def test_inventory_counts_receipts_of_any_other_removal(
    tmp_path, monkeypatch, capsys, removals, finish, extra
):
    archives = _host_archives(tmp_path)
    _discarded(archives, "superseded-1", finish=finish)
    if extra:
        directory = archives / hashlib.sha256(b"superseded-1").hexdigest()
        (directory / extra).write_text("retained data")

    result = _run_inventory(
        tmp_path, monkeypatch, capsys, {"checkpoints": {}, "removals": removals}
    )
    assert result["orphan_state"] is True


@pytest.mark.parametrize("names", [("discard.json",), ("discarded.json",)])
@pytest.mark.parametrize(
    "rewrite",
    [
        # Another removal, the receipts agreeing with each other where both change.
        lambda receipt: {
            **receipt,
            "identity": {**receipt["identity"], "generation": 999, "container_id": "other"},
        },
        lambda receipt: {"identity": {"request_id": receipt["identity"]["request_id"]}},
        lambda receipt: {**receipt, "sandbox_id": "sandbox-1", "target_absent": True},
    ],
)
def test_inventory_counts_receipts_that_do_not_record_the_removal(
    tmp_path, monkeypatch, capsys, names, rewrite
):
    archives = _host_archives(tmp_path)
    _discarded(archives, "superseded-1")
    directory = archives / hashlib.sha256(b"superseded-1").hexdigest()
    for name in names:
        path = directory / name
        path.write_text(json.dumps(rewrite(json.loads(path.read_text()))))

    recorded = {"checkpoints": {}, "removals": {"superseded-1": _REMOVAL}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


def test_inventory_counts_a_discard_whose_spec_names_another_group(tmp_path, monkeypatch, capsys):
    archives = _host_archives(tmp_path)
    _discarded(archives, "superseded-1")
    path = archives / hashlib.sha256(b"superseded-1").hexdigest() / "discard.json"
    started = json.loads(path.read_text())
    started["spec"]["sandbox_id"] = "sandbox-other"
    path.write_text(json.dumps(started))

    recorded = {"checkpoints": {}, "removals": {"superseded-1": _REMOVAL}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


def test_inventory_never_excuses_receipts_filed_under_another_request(
    tmp_path, monkeypatch, capsys
):
    archives = _host_archives(tmp_path)
    _discarded(archives, "superseded-other")
    (archives / hashlib.sha256(b"superseded-other").hexdigest()).rename(
        archives / hashlib.sha256(b"superseded-1").hexdigest()
    )

    recorded = {"checkpoints": {}, "removals": {"superseded-1": _REMOVAL}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


@pytest.mark.asyncio
async def test_inventory_records_travel_on_stdin_through_a_real_ssh_client_process(
    tmp_path, monkeypatch
):
    """A Host with a long history still gets a command line of fixed length."""
    from cloud_agent.ports.external.host_bootstrap import RecordedHostState
    from cloud_agent.providers.compute.ssh import OpenSshTransport

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    seen = tmp_path / "seen"
    ssh = bin_dir / "ssh"
    ssh.write_text(
        "#!/bin/sh\n"
        f'for last; do :; done; printf "%s" "$last" > {seen}.command\n'
        f"cat > {seen}.stdin\n"
        """printf '{"complete": true}'\n"""
    )
    ssh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}:{os.environ['PATH']}")
    resolver = AsyncMock()
    resolver.resolve.side_effect = lambda ref: (
        "PRIVATE KEY\n" if ref == "ssh-1" else "node.example.org ssh-ed25519 VERIFIED\n"
    )
    _, profile, _, _ = setup(tmp_path)
    bootstrap = SshHostBootstrap(transport=OpenSshTransport(resolver), resolver=resolver)

    async def command_for(groups: int) -> tuple[int, dict]:
        recorded = RecordedHostState(
            checkpoints={
                f"asbx_{i}": {"checkpoint_id": f"{i:032x}", "sandbox_id": f"asbx_{i}"}
                for i in range(groups)
            },
            removals={f"superseded-{i:064x}": dict(_REMOVAL) for i in range(groups)},
        )
        result = await bootstrap.inventory(NODE, profile, INTENT, recorded)
        assert result.complete
        sent = json.loads((tmp_path / "seen.stdin").read_text())
        assert sent == recorded.model_dump(mode="json")
        return len((tmp_path / "seen.command").read_text()), sent

    small, _ = await command_for(1)
    large, sent = await command_for(5000)
    assert len(sent["checkpoints"]) == len(sent["removals"]) == 5000
    assert large == small < 64 * 1024


def test_inventory_still_counts_an_administrators_archive_request(tmp_path, monkeypatch, capsys):
    """Archive-before-delete receipts are not a confirmed removal, whatever their id."""
    archives = _host_archives(tmp_path)
    directory = archives / hashlib.sha256(b"delete-1").hexdigest()
    directory.mkdir(parents=True)
    for name in ("prepare.json", "upload.json", "commit.json", "deleted.json"):
        (directory / name).write_text(json.dumps({"receipt": {}}))

    recorded = {"checkpoints": {}, "removals": {"delete-1": _REMOVAL}}
    assert _run_inventory(tmp_path, monkeypatch, capsys, recorded)["orphan_state"] is True


#: The Compose project, and sandbox namespace, of the deployment on ``INTENT``'s node.
_PROJECT = "ca-" + INTENT.node_id.replace("-", "").lower()


def _quiesce(tmp_path, monkeypatch, capsys, docker: Docker, root=None) -> dict:
    params = {
        "root": str(root or tmp_path / "no-deploy-yet"),
        "identity": {"host": INTENT.host, "node_id": INTENT.node_id},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")
    monkeypatch.setattr("subprocess.check_output", docker.check_output)
    monkeypatch.setattr("subprocess.check_call", docker.check_call)
    with pytest.raises(SystemExit) as answered:
        exec(_QUIESCE, {})
    assert answered.value.code == 0
    return json.loads(capsys.readouterr().out)


def test_quiesce_stops_the_runner_and_removes_only_its_own_self_tests(
    tmp_path, monkeypatch, capsys
):
    docker = Docker(
        service("runner-1", _PROJECT, "runner"),
        service("manager", _PROJECT, "sandbox-manager"),
        probe("probe-mine", _PROJECT),
        # Left by a runner stopped mid-test: no longer running, still there.
        {**probe("probe-stopped", _PROJECT), "running": False},
        probe("probe-elsewhere", "ca-another"),
        sandbox("chat", _PROJECT, **{"org.freeinference.chat-probe-created": "1760000000"}),
        sandbox("chat-plain", _PROJECT),
        # Each of the three marks is required, not just one.
        sandbox("chat-unmarked", _PROJECT, runtime="preflight"),
    )

    assert _quiesce(tmp_path, monkeypatch, capsys, docker) == {
        "quiesced": True,
        "probes_removed": 2,
    }
    assert docker.changes[0] == ["docker", "stop", "-t", "60", "runner-1"]
    assert sorted(docker.changes[1][3:]) == ["probe-mine", "probe-stopped"]
    assert len(docker.changes) == 2
    # The release still removes through the sandbox manager; chats are its to keep.
    assert docker.containers["manager"]["running"] is True
    assert {"probe-elsewhere", "chat", "chat-plain", "chat-unmarked"} <= set(docker.containers)


def test_quiesce_reports_a_runner_still_running(tmp_path, monkeypatch, capsys):
    docker = Docker(
        service("runner-1", _PROJECT, "runner"),
        probe("probe", _PROJECT),
        {**work("download", _PROJECT), "running": False},
        stops=False,
    )

    assert _quiesce(tmp_path, monkeypatch, capsys, docker) == {
        "quiesced": False,
        "reason": "host_quiesce_failed",
    }
    # Nothing is removed while something could still be making more.
    assert {"probe", "download"} <= set(docker.containers)
    assert [change[1] for change in docker.changes] == ["stop"]


def test_quiesce_removes_the_runtime_download_work_its_runner_left(tmp_path, monkeypatch, capsys):
    """A runner stopped mid-download leaves its install and check containers behind."""
    docker = Docker(
        service("runner-1", _PROJECT, "runner"),
        service("manager", _PROJECT, "sandbox-manager"),
        # The fetch, still running once the runner that attached to it is gone.
        work("fetch", _PROJECT, **{"org.freeinference.runtime.codex.version": "0.1.0"}),
        # The install scripts, finished before anything removed them.
        {**work("scripts", _PROJECT), "running": False},
        # The check, made from the candidate image, which names its namespace.
        {
            **work(
                "check",
                _PROJECT,
                **{NAMESPACE_LABEL: _PROJECT, RUNTIME_LABEL: "codex", VERSION_LABEL: "0.2.0"},
            ),
            "running": False,
        },
        probe("probe", _PROJECT),
    )

    assert _quiesce(tmp_path, monkeypatch, capsys, docker) == {
        "quiesced": True,
        # Self-tests only: the work is not counted as one.
        "probes_removed": 1,
    }
    assert docker.changes[0] == ["docker", "stop", "-t", "60", "runner-1"]
    removed = [change[3:] for change in docker.changes if change[1:3] == ["rm", "--force"]]
    assert removed == [["probe"], ["fetch", "scripts", "check"]]
    assert set(docker.containers) == {"runner-1", "manager"}


def test_quiesce_removes_no_work_but_its_own_deployments(tmp_path, monkeypatch, capsys):
    docker = Docker(
        service("runner-1", _PROJECT, "runner"),
        work("mine", _PROJECT),
        work("elsewhere", "ca-another"),
        # Docker matches a label's value whole: this is a different namespace.
        work("longer", _PROJECT + "0"),
        {"id": "unlabeled", "running": False, "labels": {}},
        # A container of a kept version: its image empties the work label.
        {**work("kept", ""), "running": False},
    )

    assert _quiesce(tmp_path, monkeypatch, capsys, docker) == {
        "quiesced": True,
        "probes_removed": 0,
    }
    assert docker.changes[1:] == [["docker", "rm", "--force", "mine"]]
    assert set(docker.containers) == {"runner-1", "elsewhere", "longer", "unlabeled", "kept"}


@pytest.mark.parametrize(
    "refused",
    [
        # The listing of this deployment's work.
        f"label={WORK_LABEL}=",
        # Removing it, as when one went meanwhile.
        "rm --force mine",
    ],
)
def test_quiesce_that_cannot_remove_its_work_fails(tmp_path, monkeypatch, capsys, refused):
    docker = Docker(
        service("runner-1", _PROJECT, "runner"), work("mine", _PROJECT), fails=(refused,)
    )

    assert _quiesce(tmp_path, monkeypatch, capsys, docker) == {
        "quiesced": False,
        "reason": "host_quiesce_failed",
    }
    assert "mine" in docker.containers


def test_a_node_whose_docker_a_move_stopped_is_not_taken_for_an_empty_one(
    tmp_path, monkeypatch, capsys
):
    """The old node of a move keeps its stopped sandboxes, which only a running Docker lists."""
    left = [
        {**service("runner-1", _PROJECT, "runner"), "running": False},
        {**sandbox("chat", _PROJECT), "running": False},
    ]
    stopped = Docker(*left, fails=("docker ps",))

    assert _quiesce(tmp_path, monkeypatch, capsys, stopped) == {
        "quiesced": False,
        "reason": "host_quiesce_failed",
    }
    # Somebody started Docker; the runner stays stopped.
    started = Docker(*left)
    assert _quiesce(tmp_path, monkeypatch, capsys, started)["quiesced"] is True
    result = _run_inventory(tmp_path, monkeypatch, capsys, docker=started)
    assert result["retained_containers"] == 1
    assert result["container_ids"] == ["chat"]
    assert result["blocked_reasons"] == ["retained_containers_present"]
    assert set(started.containers) == {"runner-1", "chat"}


def test_quiesce_never_touches_another_deployment(tmp_path, monkeypatch, capsys):
    root = tmp_path / "deployed"
    root.mkdir()
    (root / ".compute-identity.json").write_text(json.dumps({"host": "someone-else"}))
    docker = Docker(service("runner-1", _PROJECT, "runner"), probe("probe", _PROJECT))

    assert _quiesce(tmp_path, monkeypatch, capsys, docker, root=root) == {
        "quiesced": False,
        "reason": "deployment_identity_conflict",
    }
    assert docker.changes == []


@pytest.mark.parametrize(
    ("change", "accepted"),
    [
        pytest.param({"deployment_sha": "f" * 40}, True, id="another-release"),
        # A node given to another Host of ours, then every single field of that.
        pytest.param(
            {"allocation_id": "other", "node_id": "other", "host": "other"}, False, id="reused"
        ),
        pytest.param({"allocation_id": "other"}, False, id="allocation"),
        pytest.param({"node_id": "other"}, False, id="node"),
        pytest.param({"host": "other"}, False, id="host"),
        pytest.param({"namespace": "ca-other"}, False, id="namespace"),
        pytest.param({"namespace": None}, False, id="no-namespace"),
        pytest.param({"sandbox_storage_path": "/other"}, False, id="storage"),
    ],
)
def test_a_release_takes_the_node_with_any_release_of_the_same_host(
    tmp_path, monkeypatch, capsys, change, accepted
):
    """An update writes its release on the node before the control plane records it."""
    _, profile, _, _ = setup(tmp_path)
    intent = INTENT.model_copy(update={"namespace": "ca-moved"})
    params = {**SshHostBootstrap._params(profile, intent), "root": str(tmp_path / "deployed")}
    assert params["identity"]["namespace"] == "ca-moved"
    stored = {**params["identity"], **change}
    (tmp_path / "deployed").mkdir()
    (tmp_path / "deployed/.compute-identity.json").write_text(
        json.dumps({key: value for key, value in stored.items() if value is not None})
    )
    docker = Docker(service("runner-1", "ca-moved", "runner"), probe("probe", "ca-moved"))
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")
    monkeypatch.setattr("subprocess.check_output", docker.check_output)
    monkeypatch.setattr("subprocess.check_call", docker.check_call)

    with pytest.raises(SystemExit):
        exec(_QUIESCE, {})
    quiesced = json.loads(capsys.readouterr().out)
    exec(_INVENTORY.replace("'/var/lib/", f"'{tmp_path}/var/lib/"), {})
    inventory = json.loads(capsys.readouterr().out)

    assert quiesced["quiesced"] is accepted
    assert (docker.changes != []) is accepted
    assert inventory["complete"] is accepted
    conflicts = ["deployment_identity_conflict"] if not accepted else []
    assert inventory["blocked_reasons"] == conflicts


@pytest.mark.parametrize("text", ["", '{"host": "h', "\xff"], ids=["empty", "half", "binary"])
def test_a_release_names_an_identity_file_it_cannot_read(tmp_path, monkeypatch, capsys, text):
    """Such a file proves no owner: nothing on the node is stopped, and its release is refused."""
    root = tmp_path / "deployed"
    root.mkdir()
    (root / ".compute-identity.json").write_bytes(text.encode("latin-1"))
    docker = Docker(service("runner-1", _PROJECT, "runner"), probe("probe", _PROJECT))

    assert _quiesce(tmp_path, monkeypatch, capsys, docker, root=root) == {
        "quiesced": False,
        "reason": "deployment_identity_unreadable",
    }
    assert docker.changes == []
    exec(_INVENTORY, {})
    inventory = json.loads(capsys.readouterr().out)
    assert inventory["complete"] is False
    assert inventory["blocked_reasons"] == ["deployment_identity_unreadable"]


def test_a_release_passes_over_an_identity_file_that_was_never_put_in_place(
    tmp_path, monkeypatch, capsys
):
    """A first deployment that was cut off there has started nothing."""
    root = tmp_path / "no-deploy-yet"
    root.mkdir()
    (root / ".compute-identity.json.new").write_text('{"host": "h')

    assert _quiesce(tmp_path, monkeypatch, capsys, Docker(), root=root) == {
        "quiesced": True,
        "probes_removed": 0,
    }
    assert _run_inventory(tmp_path, monkeypatch, capsys)["blocked_reasons"] == []

    # Beside other files it says nothing about whose they are.
    (root / "docker-compose.yml").touch()
    assert _quiesce(tmp_path, monkeypatch, capsys, Docker(), root=root) == {
        "quiesced": False,
        "reason": "deployment_identity_conflict",
    }


async def test_a_release_is_not_repeated_for_an_identity_file_it_cannot_read(tmp_path):
    _, profile, _, _ = setup(tmp_path)
    transport = AsyncMock()
    transport.run.return_value = json.dumps(
        {"quiesced": False, "reason": "deployment_identity_unreadable"}
    )
    bootstrap = SshHostBootstrap(transport=transport, resolver=AsyncMock())
    with pytest.raises(ProviderError) as refused:
        await bootstrap.quiesce(NODE, profile, INTENT)
    assert refused.value.code == "deployment_identity_unreadable"
    assert ".compute-identity.json" in str(refused.value)
    assert not refused.value.retryable


def test_inventory_reads_every_container_from_one_listing(tmp_path, monkeypatch, capsys):
    """A container that goes between two Docker calls cannot fail the read."""
    docker = Docker(
        service("runner-1", _PROJECT, "runner"),
        {**sandbox("chat", _PROJECT), "running": False},
        {"id": "stray", "running": True, "labels": {}},
    )
    monkeypatch.setattr("subprocess.check_output", docker.check_output)
    params = {
        "root": str(tmp_path / "no-deploy-yet"),
        "identity": {"host": INTENT.host, "node_id": INTENT.node_id},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")

    exec(_INVENTORY.replace("'/var/lib/", f"'{tmp_path}/var/lib/"), {})

    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is True
    assert result["retained_containers"] == 1
    assert result["unknown_containers"] == 1


def test_inventory_that_cannot_read_a_listing_is_incomplete(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        "subprocess.check_output",
        lambda args, **kwargs: "not json" if args[:2] == ["docker", "ps"] else "",
    )
    params = {
        "root": str(tmp_path / "no-deploy-yet"),
        "identity": {"host": INTENT.host, "node_id": INTENT.node_id},
    }
    monkeypatch.setattr("sys.argv", ["remote", json.dumps(params)])
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    monkeypatch.setattr("shutil.which", lambda command: "/usr/bin/docker")

    exec(_INVENTORY, {})

    result = json.loads(capsys.readouterr().out)
    assert result["complete"] is False
    assert result["blocked_reasons"] == ["host_inventory_unavailable"]


@pytest.mark.asyncio
async def test_quiesce_returns_how_many_self_tests_it_removed(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    transport.run.side_effect = [json.dumps({"quiesced": True, "probes_removed": 3})]

    assert await bootstrap.quiesce(NODE, profile, INTENT) == 3
    script = shlex.split(transport.run.call_args.args[1])[4]
    assert script == _QUIESCE


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("answer", "code", "retryable"),
    [
        ({"quiesced": False, "reason": "host_quiesce_failed"}, "host_quiesce_failed", True),
        (
            {"quiesced": False, "reason": "deployment_identity_conflict"},
            "deployment_identity_conflict",
            False,
        ),
        # A node can print anything; it is believed only in our vocabulary.
        ({"quiesced": False, "reason": "rm -rf /"}, "host_quiesce_failed", True),
        ({"quiesced": True}, "host_quiesce_failed", True),
    ],
)
async def test_quiesce_failures_keep_the_inventory_from_running(tmp_path, answer, code, retryable):
    bootstrap, profile, transport, _ = setup(tmp_path)
    transport.run.side_effect = [json.dumps(answer)]

    with pytest.raises(ProviderError) as refused:
        await bootstrap.quiesce(NODE, profile, INTENT)
    assert refused.value.code == code
    assert refused.value.retryable is retryable
    # Only what is tried again can be helped by starting Docker.
    assert ("start it there" in str(refused.value)) is retryable


@pytest.mark.asyncio
async def test_inventory_believes_only_its_own_reasons(tmp_path):
    bootstrap, profile, transport, _ = setup(tmp_path)
    transport.run.side_effect = [
        json.dumps(
            {
                "complete": False,
                "blocked_reasons": ["host_inventory_unavailable", "<script>alert(1)</script>"],
            }
        )
    ]

    inventory = await bootstrap.inventory(NODE, profile, INTENT)
    assert inventory.blocked_reasons == ("host_inventory_unavailable",)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "name",
    [
        "UNRELATED_DATABASE_PASSWORD",
        "AGENT_COMPUTE_SECRET_KEY",
        "AGENT_CONTROL_TOKEN_SECRET",
    ],
)
async def test_deployment_environment_rejects_unrelated_and_control_plane_authority(tmp_path, name):
    bootstrap, profile, transport, secrets = setup(tmp_path)
    secrets["stored-profile:pilot:environment"] += f"\n{name}=must-not-leave-control-plane"
    with pytest.raises(ProviderError, match="security boundary"):
        await bootstrap._archive(profile, INTENT, SecretStr("enrollment"))
    transport.run.assert_not_awaited()
    with pytest.raises(ProviderError, match="security boundary"):
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("enrollment"))
    assert transport.run.await_count == 1


_PUBLISHED = "ghcr.io/harvardmadsys/cloud-agent-sandbox"
_SANDBOX_DIGEST = "sha256:" + "d" * 64


@pytest.fixture(scope="module")
def sigstore() -> Sigstore:
    return Sigstore()


def _pull_the_published_image(secrets: dict[str, str]) -> None:
    secrets["stored-profile:pilot:environment"] += (
        f"\nAGENT_SANDBOX_IMAGE={_PUBLISHED}:sandbox-{{deployment_sha}}"
        "\nAGENT_SANDBOX_IMAGE_PULL=true"
    )


def _deployed_environment(transport: AsyncMock) -> dict[str, str | None]:
    stdin = transport.run.call_args.kwargs["stdin"]
    with tarfile.open(fileobj=io.BytesIO(stdin), mode="r:gz") as archive:
        return dotenv_values(
            stream=io.StringIO(archive.extractfile(".env").read().decode()), interpolate=False
        )


def _published_image(sigstore: Sigstore, tmp_path: Path, *, built_from: str):
    deployed = "a" * 40

    def registry(request: httpx.Request) -> httpx.Response:
        assert request.method == "HEAD"
        assert str(request.url) == (
            "https://ghcr.io/v2/harvardmadsys/cloud-agent-sandbox/manifests/sandbox-" + deployed
        )
        return httpx.Response(200, headers={"docker-content-digest": _SANDBOX_DIGEST})

    attestation = sigstore.bundle(provenance_statement(_SANDBOX_DIGEST), publish_claims(built_from))
    transport, _ = attestation_service({_SANDBOX_DIGEST: [attestation]}, fallback=registry)
    return functools.partial(
        pin_sandbox_image,
        transport=transport,
        provenance=SandboxProvenance(transport=transport, verifier=sigstore.verifier(tmp_path)),
    )


@pytest.mark.asyncio
async def test_a_pulling_host_is_given_the_digest_proven_for_the_deployed_commit(
    sigstore, tmp_path
):
    """The template names the deployed commit's tag; the Host is given the digest
    behind it, once the publish workflow's attestation proves it built that
    digest from that commit. The tag itself never reaches the Host."""
    bootstrap, profile, transport, secrets = setup(
        tmp_path, sandbox_image=_published_image(sigstore, tmp_path, built_from="a" * 40)
    )
    _pull_the_published_image(secrets)

    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("one-time-enrollment"))

    assert result.ready
    env = _deployed_environment(transport)
    assert env["AGENT_SANDBOX_IMAGE"] == f"{_PUBLISHED}@{_SANDBOX_DIGEST}"
    assert env["AGENT_SANDBOX_IMAGE_PULL"] == "true"


@pytest.mark.asyncio
async def test_a_tag_moved_to_an_image_built_from_another_commit_is_never_deployed(
    sigstore, tmp_path
):
    bootstrap, profile, transport, secrets = setup(
        tmp_path, sandbox_image=_published_image(sigstore, tmp_path, built_from="b" * 40)
    )
    _pull_the_published_image(secrets)

    with pytest.raises(ProviderError, match="was not deployed") as refused:
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("one-time-enrollment"))

    assert refused.value.code == "sandbox_image_unverified"
    assert not refused.value.retryable
    # The preflight ran; nothing was installed.
    assert transport.run.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("retryable", [True])
async def test_an_image_that_cannot_be_proven_stops_the_deploy(tmp_path, retryable):
    """No tag to fall back to: the deploy waits for the proof, or is blocked."""
    prove = AsyncMock(side_effect=ProvenanceRefused("GitHub answered 503", retryable=retryable))
    bootstrap, profile, transport, secrets = setup(tmp_path, sandbox_image=prove)
    _pull_the_published_image(secrets)

    with pytest.raises(ProviderError, match="GitHub answered 503") as refused:
        await bootstrap.deploy(NODE, profile, INTENT, SecretStr("one-time-enrollment"))

    assert refused.value.code == "sandbox_image_unverified"
    assert refused.value.retryable is retryable
    prove.assert_awaited_once_with(
        f"{_PUBLISHED}:sandbox-{profile.deployment_sha}", profile.deployment_sha
    )
    assert transport.run.await_count == 1


@pytest.mark.asyncio
async def test_a_host_that_builds_its_sandbox_image_needs_no_proof(tmp_path):
    prove = AsyncMock(side_effect=AssertionError("a built image is not looked up"))
    bootstrap, profile, transport, secrets = setup(tmp_path, sandbox_image=prove)
    secrets["stored-profile:pilot:environment"] += "\nAGENT_SANDBOX_IMAGE=cloud-agent-sandbox:pilot"

    result = await bootstrap.deploy(NODE, profile, INTENT, SecretStr("one-time-enrollment"))

    assert result.ready
    prove.assert_not_awaited()
    assert _deployed_environment(transport)["AGENT_SANDBOX_IMAGE"] == "cloud-agent-sandbox:pilot"


@pytest.mark.asyncio
async def test_a_profile_with_the_model_tunnel_must_carry_its_own_key_files(tmp_path):
    """The model relay's tunnel is optional, but present it is held to the rule
    the other two are: its key and known_hosts are this profile's own files."""
    bootstrap, profile, _transport, secrets = setup(tmp_path)
    secrets["stored-profile:pilot:environment"] += (
        "\nAGENT_SANDBOX_MODEL_RELAY_URL=http://agent-models:8000"
        "\nAGENT_MODEL_TUNNEL_SSH_DESTINATION=ca-md-x@control.example.org"
        "\nAGENT_MODEL_TUNNEL_SSH_KEY=/etc/somewhere/else"
        "\nAGENT_MODEL_TUNNEL_SSH_KNOWN_HOSTS={deploy_root}/.compute-secrets/model.known_hosts"
    )
    with pytest.raises(ProviderError, match="dedicated deployed files"):
        await bootstrap._archive(profile, INTENT, None)

    bootstrap, profile, _transport, secrets = setup(tmp_path)
    for name in ("model.key", "model.known_hosts"):
        profile.files[".compute-secrets/" + name] = "stored-profile:pilot:file:" + name
        secrets["stored-profile:pilot:file:" + name] = "DEDICATED MODEL TUNNEL " + name
    secrets["stored-profile:pilot:environment"] += (
        "\nAGENT_SANDBOX_MODEL_RELAY_URL=http://agent-models:8000"
        "\nAGENT_MODEL_TUNNEL_SSH_DESTINATION=ca-md-x@control.example.org"
        "\nAGENT_MODEL_TUNNEL_SSH_KEY={deploy_root}/.compute-secrets/model.key"
        "\nAGENT_MODEL_TUNNEL_SSH_KNOWN_HOSTS={deploy_root}/.compute-secrets/model.known_hosts"
    )
    payload = await bootstrap._archive(profile, INTENT, None)
    with tarfile.open(fileobj=io.BytesIO(payload), mode="r:gz") as archive:
        assert ".compute-secrets/model.key" in archive.getnames()
        env = dotenv_values(stream=io.StringIO(archive.extractfile(".env").read().decode()))
    assert env["AGENT_SANDBOX_MODEL_RELAY_URL"] == "http://agent-models:8000"
