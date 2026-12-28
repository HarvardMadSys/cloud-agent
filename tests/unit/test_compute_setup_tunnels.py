"""Automatic setup discovers one deployment and limits each generated SSH identity."""

from __future__ import annotations

import errno
import json
import os
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from cryptography.hazmat.primitives import serialization
from pydantic import ValidationError

from cloud_agent.ports.external.compute_provider import ProviderError, SshConnection
from cloud_agent.providers.compute.setup_tunnels import (
    _REMOTE_SCRIPT,
    FIREWALL_RULES,
    FIREWALL_TABLE,
    FIREWALL_UNIT,
    REVERSE_PORTS,
    TUNNEL_POLICY_DIRECTORY,
    TUNNEL_POLICY_PREFIX,
    ControlPlaneEndpoint,
    SshTunnelSetup,
    generate_tunnel_key,
    tunnel_leftovers,
    tunnel_username,
)

REPO_ROOT = Path(__file__).resolve().parents[2]

SHA = "a" * 40
IDENTITY = "b" * 64
SSH = SshConnection(
    address="control.example.org",
    username="admin",
    credential_ref="management-key",
    known_hosts_ref="verified-control-host-key",
)
ENDPOINT = ControlPlaneEndpoint(
    main_port=8100,
    mcp_port=8101,
    model_port=8102,
    gateway_ip="172.20.0.1",
    machine_identity=IDENTITY,
)


def remote():
    """Load trusted script functions without executing its remote entry point."""
    namespace = {"__name__": "test_remote_script"}
    exec(compile(_REMOTE_SCRIPT, "setup_tunnels", "exec"), namespace)
    return namespace


def test_generated_keys_are_distinct_valid_and_redacted():
    first, second = generate_tunnel_key(), generate_tunnel_key()
    assert first.public_key != second.public_key
    assert first.private_key.get_secret_value() not in repr(first)
    loaded = serialization.load_ssh_private_key(first.private_key.get_secret_value().encode(), None)
    assert (
        loaded.public_key()
        .public_bytes(serialization.Encoding.OpenSSH, serialization.PublicFormat.OpenSSH)
        .decode()
        == first.public_key
    )


def test_tunnel_accounts_are_stable_distinct_and_never_management_user():
    names = {tunnel_username("setup-1", role) for role in ("mcp", "control", "model")}
    assert len(names) == 3
    # The accounts already provisioned keep their names.
    assert tunnel_username("setup-1", "mcp").startswith("ca-m-")
    assert tunnel_username("setup-1", "control").startswith("ca-c-")
    assert all(name.startswith("ca-") and len(name) < 32 and name != "admin" for name in names)
    assert tunnel_username("setup-1", "mcp") == tunnel_username("setup-1", "mcp")
    assert tunnel_username("setup-2", "mcp") not in names
    for setup_id, role in [("bad\nMatch all", "mcp"), ("okay", "shell"), ("okay", "inference")]:
        with pytest.raises(ProviderError):
            tunnel_username(setup_id, role)


def test_leftovers_name_the_accounts_and_sshd_files_the_script_creates():
    leftovers = tunnel_leftovers("setup-1")

    roles = ("control", "mcp", "model")
    assert leftovers["accounts"] == [tunnel_username("setup-1", role) for role in roles]
    assert leftovers["ssh_policy_files"] == [
        f"{TUNNEL_POLICY_DIRECTORY}/{TUNNEL_POLICY_PREFIX}{account}.conf"
        for account in leftovers["accounts"]
    ]
    # The remote script names each account's policy file the same way.
    assert f"Path('{TUNNEL_POLICY_DIRECTORY}')" in _REMOTE_SCRIPT
    assert f"('{TUNNEL_POLICY_PREFIX}' + username + '.conf')" in _REMOTE_SCRIPT


@pytest.mark.parametrize(
    "address", ["0.0.0.0", "127.0.0.1", "169.254.1.2", "8.8.8.8", "::1", "192.0.2.1"]
)
def test_endpoint_rejects_non_bridge_addresses(address):
    with pytest.raises(ValidationError):
        ControlPlaneEndpoint.model_validate({**ENDPOINT.model_dump(), "gateway_ip": address})


@pytest.mark.asyncio
async def test_provision_uses_fixed_script_and_stdin_and_model_has_own_account_and_port():
    transport = AsyncMock()
    transport.run.return_value = json.dumps({"ok": True})
    helper = SshTunnelSetup(transport=transport)
    key = generate_tunnel_key()
    mcp, control, model = key.public_key, *(generate_tunnel_key().public_key for _ in range(2))
    await helper.provision_control(SSH, mcp, control, ENDPOINT, 18092, "setup-1", model)
    call = transport.run.call_args
    assert call.args[0] == SSH
    assert call.args[1].startswith("sudo -n python3 -c ")
    assert mcp not in call.args[1]
    params = json.loads(call.kwargs["stdin"])
    assert params["mcp_key"] == mcp
    assert params["mcp_username"] == tunnel_username("setup-1", "mcp")
    assert key.private_key.get_secret_value() not in call.kwargs["stdin"].decode()
    # The model tunnel has its own key, account and port.
    assert params["model_key"] == model
    assert params["model_username"] == tunnel_username("setup-1", "model")
    transport.run.reset_mock()
    for model_key, endpoint, reverse in [
        (mcp, ENDPOINT, 18092),
        (model, ENDPOINT.model_copy(update={"model_port": 8101}), 18092),
        (model, ENDPOINT, 8102),
    ]:
        with pytest.raises(ProviderError):
            await helper.provision_control(
                SSH, mcp, control, endpoint, reverse, "setup-1", model_key
            )
    transport.run.assert_not_awaited()


@pytest.mark.asyncio
async def test_discovery_parses_endpoint_and_failures_do_not_echo_remote_material():
    transport = AsyncMock()
    helper = SshTunnelSetup(transport=transport)
    transport.run.return_value = json.dumps({"ok": True, "endpoint": ENDPOINT.model_dump()})
    assert await helper.discover_control_plane(SSH, SHA) == ENDPOINT
    transport.run.return_value = json.dumps({"ok": False, "reason": "control_plane_ambiguous"})
    with pytest.raises(ProviderError, match="Several control planes") as exc:
        await helper.discover_control_plane(SSH, SHA)
    assert exc.value.code == "control_plane_ambiguous"
    transport.run.return_value = "PRIVATE KEY SECRET ENV"
    with pytest.raises(ProviderError) as exc:
        await helper.discover_control_plane(SSH, SHA)
    assert "PRIVATE" not in str(exc.value)


@pytest.mark.asyncio
async def test_control_requires_distinct_keys_ports_and_safe_identifiers():
    transport = AsyncMock()
    helper = SshTunnelSetup(transport=transport)
    key, model = (generate_tunnel_key().public_key for _ in range(2))
    for other, reverse, setup_id in [
        (key, 8092, "setup-1"),
        (generate_tunnel_key().public_key, 8100, "setup-1"),
        (generate_tunnel_key().public_key, 8092, "bad;useradd root"),
        (key + "\nother-key", 8092, "setup-1"),
    ]:
        with pytest.raises(ProviderError):
            await helper.provision_control(SSH, key, other, ENDPOINT, reverse, setup_id, model)
    transport.run.assert_not_awaited()
    with pytest.raises(ProviderError):
        await helper.discover_control_plane(SSH, "HEAD")


def inventory(
    namespace,
    tmp_path,
    *,
    ambiguous=False,
    same_image=True,
    gateway="172.20.0.1",
    model_relay=True,
    model_image="control-image",
):
    containers = {
        "main": {
            "id": "main",
            "image": "control-image",
            "labels": {
                "com.docker.compose.project": "release-project",
                "io.hybridinference.deployment.sha": SHA,
            },
            "ports": {"8000/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8100"}]},
            "networks": {"control-net": {}, "other-net": {}},
        },
        "relay": {
            "id": "relay",
            "image": "control-image" if same_image else "foreign-image",
            "labels": {},
            "ports": {"8001/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8101"}]},
            "networks": {"control-net": {}},
        },
        "model": {
            "id": "model",
            "image": model_image,
            "labels": {},
            "ports": {"8002/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8102"}]},
            "networks": {"control-net": {}},
        },
    }
    commands = []

    def command(args):
        commands.append(args)
        if args[:3] == ["docker", "container", "ls"]:
            if "label=com.docker.compose.service=control-plane" in args:
                return "main main" if ambiguous else "main"
            assert "label=com.docker.compose.project=release-project" in args
            if "label=com.docker.compose.service=model-relay" in args:
                return "model" if model_relay else ""
            return "relay"
        if args[:3] == ["docker", "container", "inspect"]:
            assert ".Config.Env" not in args[4]
            return json.dumps(containers[args[-1]])
        if args[:3] == ["docker", "network", "inspect"]:
            return json.dumps(
                {
                    "Driver": "bridge",
                    "Labels": {
                        "com.docker.compose.project": "release-project",
                        "com.docker.compose.network": "control-plane",
                    },
                    "IPAM": {"Config": [{"Gateway": gateway, "Subnet": "172.20.0.0/16"}]},
                }
            )
        raise AssertionError(args)

    identity_path = tmp_path / "machine-id"
    identity_path.write_text("f" * 32 + "\n")
    namespace["command"] = command
    namespace["Path"] = lambda _: identity_path
    namespace["listening"] = lambda port: None
    return commands, containers


def test_remote_discovery_selects_exact_release_project_and_reads_no_environment(tmp_path):
    namespace = remote()
    commands, containers = inventory(namespace, tmp_path)
    result = namespace["discover"]({"deployment_sha": SHA})
    assert result["gateway_ip"] == "172.20.0.1"
    assert result["main_port"] == 8100 and result["mcp_port"] == 8101
    assert result["model_port"] == 8102
    assert len(result["machine_identity"]) == 64
    assert all(".Config.Env" not in " ".join(args) for args in commands)
    containers["main"]["labels"]["io.hybridinference.deployment.sha"] = "c" * 40
    with pytest.raises(namespace["Blocked"], match="control_plane_missing"):
        namespace["discover"]({"deployment_sha": SHA})


@pytest.mark.parametrize(
    "updates,reason",
    [
        ({"ambiguous": True}, "control_plane_ambiguous"),
        ({"same_image": False}, "control_plane_missing"),
        ({"gateway": "0.0.0.0"}, "control_plane_network"),
        ({"model_relay": False}, "model_relay_missing"),
        ({"model_image": "foreign-image"}, "model_relay_missing"),
    ],
)
def test_remote_discovery_refuses_ambiguous_release_or_wrong_listener(tmp_path, updates, reason):
    namespace = remote()
    inventory(namespace, tmp_path, **updates)
    with pytest.raises(namespace["Blocked"], match=reason):
        namespace["discover"]({"deployment_sha": SHA})


def test_remote_role_policies_and_key_options_enforce_separate_audiences():
    namespace = remote()
    local, text = namespace["desired_policy"]("ca-i-test", 8080)
    assert local["allowtcpforwarding"] == "local"
    assert local["permitlisten"] == "none"
    assert local["permitopen"] == "127.0.0.1:8080"
    assert local["allowstreamlocalforwarding"] == "no"
    assert local["forcecommand"] == "/usr/sbin/nologin"
    assert local["permittunnel"] == "no"
    assert "Match User ca-i-test\n" in text and text.endswith("Match all\n")
    control, _ = namespace["desired_policy"]("ca-c-test", 8100, "172.20.0.1:18092")
    assert control["permitopen"] == "127.0.0.1:8100"
    assert control["permitlisten"] == "172.20.0.1:18092"
    assert control["gatewayports"] == "clientspecified"
    keys = namespace["entries"](
        {
            "action": "control",
            "setup_id": "slot-1",
            "mcp_key": "ssh-ed25519 MCP",
            "control_key": "ssh-ed25519 CONTROL",
            "model_key": "ssh-ed25519 MODEL",
            "endpoint": ENDPOINT.model_dump(),
            "reverse_port": 18092,
        }
    )
    assert 'command="",restrict,port-forwarding,permitopen="127.0.0.1:8101"' in keys[0]
    assert "8100" not in keys[0] and "permitlisten" not in keys[0]
    assert 'permitlisten="172.20.0.1:18092"' in keys[1]
    assert "8101" not in keys[1]
    assert keys[2] == (
        'command="",restrict,port-forwarding,permitopen="127.0.0.1:8102" ssh-ed25519 MODEL'
        " cloud-agent-setup:slot-1:model"
    )


def test_remote_provision_is_atomic_idempotent_and_refuses_key_conflicts(tmp_path):
    namespace = remote()
    path = tmp_path / "authorized_keys"
    user = SimpleNamespace(pw_uid=1000, pw_gid=1000)
    namespace["key_path"] = lambda username: (path, user)
    namespace["ensure_policy"] = lambda *args: None
    writes = []

    def write(target, content, uid, gid, mode):
        assert target == path and mode == 0o600 and uid == 1000 and gid == 1000
        writes.append(content)
        target.write_text(content)

    namespace["atomic_write"] = write
    namespace["provision_account"]("ca-m-test", "restricted public-key marker", 8101)
    namespace["provision_account"]("ca-m-test", "restricted public-key marker", 8101)
    assert writes == ["restricted public-key marker\n"]
    with pytest.raises(namespace["Blocked"], match="setup_key_conflict"):
        namespace["provision_account"]("ca-m-test", "different public-key marker", 8101)


def test_keys_that_cannot_be_read_are_not_replaced(tmp_path, monkeypatch):
    """From Python 3.14 on ``Path.exists`` answers False when the disk cannot be read."""
    namespace, path, stat = remote(), tmp_path / "authorized_keys", os.stat
    path.write_text("another setup's key\n")
    namespace["key_path"] = lambda username: (path, SimpleNamespace(pw_uid=1000, pw_gid=1000))
    namespace["ensure_policy"] = lambda *args: None
    namespace["atomic_write"] = lambda target, content, *_: target.write_text(content)

    def unreadable(name, *args, **kwargs):
        if str(name) == str(path):
            raise OSError(errno.EIO, "Input/output error")
        return stat(name, *args, **kwargs)

    with monkeypatch.context() as broken:
        broken.setattr(os, "stat", unreadable)
        broken.setattr(Path, "exists", os.path.exists)
        with pytest.raises(OSError, match="Input/output error"):
            namespace["provision_account"]("ca-m-test", "restricted public-key marker", 8101)
    assert path.read_text() == "another setup's key\n"


def test_reverse_port_must_be_free_but_saved_setup_retry_preserves_live_tunnel(tmp_path):
    namespace = remote()
    path = tmp_path / "authorized_keys"
    namespace["key_path"] = lambda username: (path, SimpleNamespace(pw_uid=1000, pw_gid=1000))
    namespace["ensure_policy"] = lambda *args: None

    class BusySocket:
        def bind(self, address):
            raise OSError("address in use")

        def close(self):
            pass

    namespace["socket"] = SimpleNamespace(
        AF_INET=2, SOCK_STREAM=1, socket=lambda *args: BusySocket()
    )
    with pytest.raises(namespace["Blocked"], match="reverse_port_unavailable"):
        namespace["provision_account"]("ca-c-test", "saved entry", 8100, "172.20.0.1:18092")
    assert not path.exists()
    path.write_text("saved entry\n")
    namespace["provision_account"]("ca-c-test", "saved entry", 8100, "172.20.0.1:18092")


def test_policy_validation_rolls_back_fragment_before_authorizing_keys(tmp_path):
    namespace = remote()
    directory = tmp_path / "sshd_config.d"
    directory.mkdir()
    namespace["Path"] = lambda _: directory
    namespace["ssh_policy"] = lambda _: {}
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["check_conditional_policy"] = lambda *args: None
    namespace["atomic_write"] = lambda path, content, *args: path.write_text(content)
    namespace["command"] = lambda args: ""
    with pytest.raises(namespace["Blocked"], match="ssh_policy_conflict"):
        namespace["ensure_policy"]("ca-c-test", 8100, "172.20.0.1:18092")
    assert list(directory.iterdir()) == []


def test_policy_failure_restores_existing_fragment_and_never_reloads(tmp_path):
    namespace = remote()
    directory = tmp_path / "sshd_config.d"
    directory.mkdir()
    fragment = directory / "00-cloud-agent-tunnels-ca-c-test.conf"
    fragment.write_text("original policy\n")
    namespace["Path"] = lambda _: directory
    namespace["ssh_policy"] = lambda _: {}
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["check_conditional_policy"] = lambda *args: None
    namespace["atomic_write"] = lambda path, content, *args: path.write_text(content)
    commands = []

    def command(args):
        commands.append(args)
        namespace["refuse"]("setup_failed")

    namespace["command"] = command
    with pytest.raises(namespace["Blocked"], match="setup_failed"):
        namespace["ensure_policy"]("ca-c-test", 8100, "172.20.0.1:18092")
    assert fragment.read_text() == "original policy\n"
    assert commands == [["/usr/sbin/sshd", "-t"]]


def test_completed_policy_retry_validates_and_reloads_without_rewriting_files(tmp_path):
    namespace = remote()
    directory = tmp_path / "sshd_config.d"
    directory.mkdir()
    namespace["Path"] = lambda _: directory
    desired, content = namespace["desired_policy"]("ca-m-test", 8101)
    policies = iter([{}, desired, desired, desired])
    namespace["ssh_policy"] = lambda _: next(policies)
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["check_conditional_policy"] = lambda *args: None
    writes, validations = [], []

    def write(path, content, *args):
        writes.append(path)
        path.write_text(content)

    namespace["atomic_write"] = write
    namespace["command"] = lambda args: validations.append(args) or ""
    reloads = []

    def reload(args, **kwargs):
        reloads.append(args)
        return SimpleNamespace(returncode=0)

    namespace["subprocess"] = SimpleNamespace(run=reload, DEVNULL=-3)
    namespace["ensure_policy"]("ca-m-test", 8101)
    assert reloads == [["systemctl", "reload", "ssh"]]
    assert (directory / "00-cloud-agent-tunnels-ca-m-test.conf").read_text() == content
    namespace["ensure_policy"]("ca-m-test", 8101)
    assert len(reloads) == 2
    assert writes == [directory / "00-cloud-agent-tunnels-ca-m-test.conf"]
    assert validations == [["/usr/sbin/sshd", "-t"], ["/usr/sbin/sshd", "-t"]]


def test_a_policy_with_another_probe_interval_is_rewritten_and_reloaded(tmp_path):
    """An operator's own that sshd reads first stays in force."""
    namespace = remote()
    config = tmp_path / "sshd_config"
    config.write_text("Match Address 192.0.2.0/24\nClientAliveInterval 300\n")
    paths = {"/etc/ssh/sshd_config": config, "/etc/ssh/sshd_config.d": tmp_path}
    namespace["Path"] = lambda path: paths.get(path) or Path(path)
    desired, content = namespace["desired_policy"]("ca-m-test", 8101)
    namespace["ssh_policy"] = lambda _: {**desired, "clientaliveinterval": "300"}
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["atomic_write"] = lambda path, content, *args: path.write_text(content)
    namespace["command"] = lambda args: ""
    reloads = []
    namespace["subprocess"] = SimpleNamespace(
        run=lambda args, **_: reloads.append(args) or SimpleNamespace(returncode=0), DEVNULL=-3
    )
    namespace["ensure_policy"]("ca-m-test", 8101)
    assert (tmp_path / "00-cloud-agent-tunnels-ca-m-test.conf").read_text() == content
    assert reloads == [["systemctl", "reload", "ssh"]]


@pytest.mark.parametrize(
    ("earlier", "refused"),
    [
        ("Match User ca-m-test\n    ClientAliveInterval 0\nMatch all\n", True),
        ("Match User ca-m-test\n    ClientAliveCountMax 0\nMatch all\n", True),
        # Not in force for the localhost probe, but for a host at that address.
        ("Match Address 192.0.2.0/24\n    ClientAliveInterval 0m\nMatch all\n", True),
        # OpenSSH up to 9.7 takes a signed time.
        ("Match Address 192.0.2.0/24\n    ClientAliveInterval +0\nMatch all\n", True),
        ("Match Address 192.0.2.0/24\n    ClientAliveCountMax -0\nMatch all\n", True),
        # This Include does not read setup's own file: sshd's `*` stops at a slash.
        (
            "Include /etc/ssh/*.conf\n"
            "Match Address 192.0.2.0/24\n    ClientAliveInterval 0\nMatch all\n",
            True,
        ),
        ("Match User ca-m-test\n    ClientAliveInterval 300\nMatch all\n", False),
        ("ClientAliveInterval 0\n", False),
    ],
)
def test_probes_an_earlier_block_turns_off_are_refused_by_name(tmp_path, earlier, refused):
    """Read by the real sshd, which takes the first matching block's value."""
    if not Path("/usr/sbin/sshd").is_file():
        pytest.skip("OpenSSH server parser is not installed")
    namespace = remote()
    host_key = tmp_path / "host-key"
    host_key.write_text(generate_tunnel_key().private_key.get_secret_value())
    host_key.chmod(0o600)
    fragments, config = tmp_path / "sshd_config.d", tmp_path / "sshd_config"
    fragments.mkdir()
    own = fragments / "00-cloud-agent-tunnels-ca-m-test.conf"
    own.write_text("# before\n")
    head = f"HostKey {host_key}\n"
    # Below the Include, a 0 decides nothing: setup's own block came first.
    tail = "Match Address 198.51.100.0/24\n    ClientAliveInterval 0\n"
    config.write_text(head + earlier + f"Include {fragments}/*.conf\n" + tail)
    # The parser's walk reads the paths sshd has by default.
    walked = tmp_path / "walked_config"
    walked.write_text(head + earlier + "Include /etc/ssh/sshd_config.d/*.conf\n" + tail)
    paths = {"/etc/ssh/sshd_config": walked, "/etc/ssh/sshd_config.d": fragments}
    namespace["Path"] = lambda path: paths.get(str(path)) or Path(path)
    namespace["glob"] = SimpleNamespace(glob=lambda _: [])
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["atomic_write"] = lambda path, content, *args: path.write_text(content)

    def sshd(args):
        command = [args[0], "-f", str(config), *args[1:]]
        read = subprocess.run(command, capture_output=True, text=True)
        if "Interval +0" in earlier and "invalid time value" in read.stderr:
            pytest.skip("this OpenSSH refuses a signed time, so no server has one in force")
        assert read.returncode == 0, read.stderr
        return read.stdout

    namespace["command"] = sshd
    reloads = []
    namespace["subprocess"] = SimpleNamespace(
        run=lambda args, **_: reloads.append(args) or SimpleNamespace(returncode=0), DEVNULL=-3
    )
    if refused:
        with pytest.raises(namespace["Blocked"], match="ssh_probes_disabled"):
            namespace["ensure_policy"]("ca-m-test", 8101)
        assert own.read_text() == "# before\n" and reloads == []
    else:
        namespace["ensure_policy"]("ca-m-test", 8101)
        assert "clientaliveinterval 15" in own.read_text()
        assert reloads == [["systemctl", "reload", "ssh"]]


def test_interrupted_policy_write_requires_successful_reload_before_authorizing_key(tmp_path):
    namespace = remote()
    directory = tmp_path / "sshd_config.d"
    directory.mkdir()
    desired, content = namespace["desired_policy"]("ca-m-test", 8101)
    fragment = directory / "00-cloud-agent-tunnels-ca-m-test.conf"
    fragment.write_text(content)
    keys = tmp_path / "authorized_keys"
    namespace["key_path"] = lambda _: (keys, SimpleNamespace(pw_uid=1000, pw_gid=1000))
    namespace["ssh_policy"] = lambda _: desired
    namespace["user_groups"] = lambda _: {"tunnel"}
    namespace["check_conditional_policy"] = lambda *args: None
    validations = []
    namespace["command"] = lambda args: validations.append(args) or ""
    daemon_restricted = False
    reload_succeeds = False

    def reload(args, **kwargs):
        nonlocal daemon_restricted
        assert not keys.exists()
        if reload_succeeds:
            daemon_restricted = True
        return SimpleNamespace(returncode=0 if reload_succeeds else 1)

    def authorize(path, content, *args):
        assert path == keys and daemon_restricted
        path.write_text(content)

    namespace["subprocess"] = SimpleNamespace(run=reload, DEVNULL=-3)
    namespace["atomic_write"] = authorize
    with pytest.raises(namespace["Blocked"], match="ssh_reload_failed"):
        namespace["provision_account"]("ca-m-test", "restricted saved key", 8101)
    assert not keys.exists()
    assert fragment.read_text() == content
    assert not daemon_restricted
    reload_succeeds = True
    namespace["provision_account"]("ca-m-test", "restricted saved key", 8101)
    assert daemon_restricted and keys.read_text() == "restricted saved key\n"
    assert fragment.read_text() == content
    assert validations == [["/usr/sbin/sshd", "-t"], ["/usr/sbin/sshd", "-t"]]


def test_actual_sshd_parser_restores_include_context_and_preserves_other_users(tmp_path):
    """Exercise the production fragments against OpenSSH without starting a daemon."""
    daemon = Path("/usr/sbin/sshd")
    if not daemon.is_file():
        pytest.skip("OpenSSH server parser is not installed")
    host_key = tmp_path / "host-key"
    host_key.write_text(generate_tunnel_key().private_key.get_secret_value())
    host_key.chmod(0o600)
    fragments = tmp_path / "sshd_config.d"
    fragments.mkdir()
    namespace = remote()
    expected = {}
    for username, port, reverse in [
        ("ca-i-test", 8080, None),
        ("ca-m-test", 8101, None),
        ("ca-c-test", 8100, "172.20.0.1:18092"),
    ]:
        policy, content = namespace["desired_policy"](username, port, reverse)
        expected[username] = policy
        (fragments / (username + ".conf")).write_text(content)
    config = tmp_path / "sshd_config"
    global_options = "UsePAM yes\nSubsystem sftp internal-sftp\n"
    config.write_text(f"HostKey {host_key}\nInclude {fragments}/*.conf\n" + global_options)
    baseline = tmp_path / "baseline_config"
    baseline.write_text(f"HostKey {host_key}\n" + global_options)

    def inspected(configuration, username, address="127.0.0.1"):
        result = subprocess.run(
            [
                str(daemon),
                "-T",
                "-f",
                str(configuration),
                "-C",
                "user=" + username + ",host=localhost,addr=" + address,
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        return dict(line.split(" ", 1) for line in result.stdout.splitlines() if " " in line)

    # OpenSSH restores the containing file's Match state after each Include:
    # https://github.com/openssh/openssh-portable/blob/V_8_9_P1/servconf.c#L1980-L1999
    for username, policy in expected.items():
        actual = inspected(config, username)
        assert all(actual.get(key) == value for key, value in policy.items())
        assert actual["usepam"] == "yes"
    assert inspected(config, "admin") == inspected(baseline, "admin")
    assert inspected(config, "other-service") == inspected(baseline, "other-service")

    # Earlier matching restrictions retain precedence; ensure_policy's exact
    # comparison must reject them instead of authorizing keys under another policy.
    config.write_text(
        f"HostKey {host_key}\n"
        + global_options
        + "Match User ca-i-test\n    AllowTcpForwarding no\nMatch all\n"
        + f"Include {fragments}/*.conf\n"
    )
    assert inspected(config, "ca-i-test")["allowtcpforwarding"] == "no"
    config.write_text(
        f"HostKey {host_key}\n"
        + global_options
        + "Match User ca-i-test Address 192.0.2.*\n"
        + " AllowTcpForwarding yes\n ChallengeResponseAuthentication yes\nMatch all\n"
        + f"Include {fragments}/*.conf\n"
    )
    local = inspected(config, "ca-i-test")
    remote_address = inspected(config, "ca-i-test", "192.0.2.1")
    assert local["allowtcpforwarding"] == "local" and local["kbdinteractiveauthentication"] == "no"
    assert remote_address["allowtcpforwarding"] == "yes"
    assert remote_address["kbdinteractiveauthentication"] == "yes"
    config.write_text(
        f"HostKey {host_key}\n"
        + global_options
        + "AllowUsers ca-* admin\nDenyUsers blocked-* other\n"
    )
    namespace["command"] = lambda args: (
        subprocess.run(
            [
                str(daemon),
                "-T",
                "-f",
                str(config),
                "-C",
                "user=ca-m-test,host=localhost,addr=127.0.0.1",
            ],
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        ).stdout
    )
    policy = namespace["ssh_policy"]("ca-m-test")
    assert policy["allowusers"] == "ca-* admin"
    assert policy["denyusers"] == "blocked-* other"
    namespace["check_admission"]("ca-m-test", {"tunnel"}, policy)


@pytest.mark.parametrize(
    "policy",
    [
        {"allowusers": "admin"},
        {"allowusers": "ca-m-test@192.0.2.*"},
        {"allowusers": "ca-[mc]-test"},
        {"denyusers": "ca-*"},
        {"denyusers": "ca-m-test@192.0.2.*"},
        {"allowgroups": "admins"},
        {"denygroups": "tunnel"},
        {"pubkeyacceptedalgorithms": "rsa-sha2-256,rsa-sha2-512"},
    ],
)
def test_admission_refuses_existing_user_or_group_restrictions(policy):
    namespace = remote()
    with pytest.raises(namespace["Blocked"], match="ssh_admission_blocked"):
        namespace["check_admission"]("ca-m-test", {"tunnel"}, policy)


def test_admission_accepts_unconditional_accounts_and_exact_ssh_wildcard_semantics():
    namespace = remote()
    namespace["check_admission"](
        "ca-m-test",
        {"tunnel", "services"},
        {
            "allowusers": "admin ca-?-*",
            "denyusers": "blocked-* admin@192.0.2.*",
            "allowgroups": "admins services",
            "denygroups": "blocked-*",
        },
    )
    assert not namespace["pattern_matches"]("ca-m-test", "ca-[mc]-test")
    assert namespace["pattern_list_matches"]({"ca-m-test"}, "ca-*,!ca-i-*")
    assert not namespace["pattern_list_matches"]({"ca-m-test"}, "*,!ca-m-test")


def test_effective_policy_retains_every_admission_pattern():
    namespace = remote()
    namespace["command"] = lambda args: (
        "allowusers ca-*\nallowusers admin\nallowgroups tunnel\nallowgroups admins\n"
        "denyusers other\ndenyusers blocked-*\ndenygroups blocked\ndenygroups banned\n"
        "allowtcpforwarding local\n"
    )
    policy = namespace["ssh_policy"]("ca-m-test")
    assert policy["allowusers"] == "ca-* admin"
    assert policy["denyusers"] == "other blocked-*"
    assert policy["allowgroups"] == "tunnel admins"
    assert policy["denygroups"] == "blocked banned"
    namespace["check_admission"]("ca-m-test", {"tunnel"}, policy)


def test_admission_checks_all_nss_supplementary_groups():
    namespace = remote()
    namespace["pwd"] = SimpleNamespace(getpwnam=lambda _: SimpleNamespace(pw_gid=1000))
    namespace["os"] = SimpleNamespace(getgrouplist=lambda username, primary: [primary, 2000])
    namespace["grp"] = SimpleNamespace(
        getgrgid=lambda identity: SimpleNamespace(
            gr_name="tunnel" if identity == 1000 else "blocked-supplementary"
        )
    )
    groups = namespace["user_groups"]("ca-m-test")
    assert groups == {"tunnel", "blocked-supplementary"}
    with pytest.raises(namespace["Blocked"], match="ssh_admission_blocked"):
        namespace["check_admission"]("ca-m-test", groups, {"denygroups": "blocked-*"})


@pytest.mark.parametrize(
    "pattern,matched",
    [
        ("*,!blocked", False),
        ("!blocked,*", False),
        ("tunnel,!blocked", False),
        ("tunnel,!other", True),
        ("!other", False),
    ],
)
def test_conditional_match_group_negation_vetoes_all_other_memberships(tmp_path, pattern, matched):
    """Preserve OpenSSH's global negation veto across primary and NSS groups."""
    # ga_match_pattern_list returns 0 immediately on any membership's -1 result:
    # https://github.com/openssh/openssh-portable/blob/V_9_6_P1/groupaccess.c#L94-L110
    namespace = remote()
    groups = {"tunnel", "blocked"}
    assert namespace["match_context"](
        ["Group", pattern, "Address", "192.0.2.0/24"], "ca-m-test", groups
    ) == (matched, True)
    config = tmp_path / "sshd_config"
    config.write_text(f"Match Group {pattern} Address 192.0.2.0/24\n AllowTcpForwarding yes\n")
    namespace["Path"] = lambda path: config if path == "/etc/ssh/sshd_config" else Path(path)
    desired, _ = namespace["desired_policy"]("ca-m-test", 8101)
    if matched:
        with pytest.raises(namespace["Blocked"], match="ssh_conditional_policy"):
            namespace["check_conditional_policy"]("ca-m-test", groups, desired)
    else:
        namespace["check_conditional_policy"]("ca-m-test", groups, desired)


@pytest.mark.parametrize(
    "configuration,blocked",
    [
        ("Match Address 192.0.2.0/24\n AllowTcpForwarding yes\n", True),
        ("Match Address 192.0.2.0/24\n PermitListen 0.0.0.0:8092\n", True),
        ("Match Host *.example.org\n GatewayPorts yes\n", True),
        ("Match LocalAddress 192.0.2.1\n PermitTunnel yes\n", True),
        ("Match LocalPort 2222\n DenyUsers ca-*\n", True),
        ("Match Address 192.0.2.0/24\n ChallengeResponseAuthentication yes\n", True),
        ("Match Address 192.0.2.0/24\n PubkeyAcceptedKeyTypes -ssh-ed25519\n", True),
        ("Match User ca-* Address 192.0.2.0/24\n PermitOpen 127.0.0.1:8100\n", True),
        ("Match User admin Address 192.0.2.0/24\n AllowTcpForwarding yes\n", False),
        ("Match User *,!ca-m-test Address 192.0.2.0/24\n AllowTcpForwarding yes\n", False),
        ("Match Group admins Address 192.0.2.0/24\n AllowTcpForwarding yes\n", False),
        ("Match Group *,!tunnel Address 192.0.2.0/24\n AllowTcpForwarding yes\n", False),
        ("Match Address 192.0.2.0/24\n PermitOpen 127.0.0.1:8101\n", False),
        ("Match Address 192.0.2.0/24\n LogLevel DEBUG\n", False),
    ],
)
def test_conditional_policy_checks_future_addresses_and_skips_excluded_identities(
    tmp_path, configuration, blocked
):
    namespace = remote()
    config = tmp_path / "sshd_config"
    config.write_text(configuration)
    namespace["Path"] = lambda path: config if path == "/etc/ssh/sshd_config" else Path(path)
    desired, _ = namespace["desired_policy"]("ca-m-test", 8101)
    if blocked:
        with pytest.raises(namespace["Blocked"], match="ssh_conditional_policy"):
            namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)
    else:
        namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)


def test_conditional_policy_include_recursion_restores_parent_and_bounds_cycles(tmp_path):
    namespace = remote()
    config = tmp_path / "sshd_config"
    child = tmp_path / "conditional.conf"
    child.write_text("Match Address 192.0.2.0/24\nPermitOpen 127.0.0.1:8101\n")
    config.write_text(f"Include {child}\nAllowTcpForwarding yes\n")
    namespace["Path"] = lambda path: config if path == "/etc/ssh/sshd_config" else Path(path)
    desired, _ = namespace["desired_policy"]("ca-m-test", 8101)
    namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)
    child.write_text("Match all\nAllowTCPForwarding =yes\n")
    config.write_text(f"Match User admin\nInclude {child}\n")
    namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)
    config.write_text(f"Match Address 192.0.2.0/24\nInclude {child}\n")
    with pytest.raises(namespace["Blocked"], match="ssh_conditional_policy"):
        namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)
    config.write_text(f"Include {config}\n")
    with pytest.raises(namespace["Blocked"], match="ssh_conditional_policy"):
        namespace["check_conditional_policy"]("ca-m-test", {"tunnel"}, desired)


def test_operator_admission_failure_happens_before_fragment_or_key_authorization():
    namespace = remote()
    namespace["ssh_policy"] = lambda _: {"allowusers": "admin"}
    namespace["user_groups"] = lambda _: {"tunnel"}
    writes = []
    namespace["atomic_write"] = lambda *args: writes.append(args)
    with pytest.raises(namespace["Blocked"], match="ssh_admission_blocked"):
        namespace["ensure_policy"]("ca-m-test", 8101)
    assert writes == []


def test_remote_provision_gives_the_model_key_its_own_account_and_port():
    namespace = remote()
    accounts = []
    # The firewall comes first: no key that can open a reverse listener is
    # authorized before the bridge keeps that listener.
    namespace["ensure_firewall"] = lambda gateway: accounts.append(("firewall", gateway))
    namespace["provision_account"] = lambda username, entry, port, reverse=None: accounts.append(
        (username, port, reverse, entry.split(" ")[-1])
    )
    params = {
        "action": "control",
        "setup_id": "slot-1",
        "mcp_key": "ssh-ed25519 MCP",
        "control_key": "ssh-ed25519 CONTROL",
        "model_key": "ssh-ed25519 MODEL",
        "endpoint": ENDPOINT.model_dump(),
        "reverse_port": 18092,
        "mcp_username": "ca-m-x",
        "control_username": "ca-c-x",
        "model_username": "ca-md-x",
    }
    namespace["provision"](params)
    assert accounts == [
        ("firewall", "172.20.0.1"),
        ("ca-m-x", 8101, None, "cloud-agent-setup:slot-1:mcp"),
        ("ca-c-x", 8100, "172.20.0.1:18092", "cloud-agent-setup:slot-1:control"),
        ("ca-md-x", 8102, None, "cloud-agent-setup:slot-1:model"),
    ]


# ── the control-plane machine's firewall for the reverse routes ─────────


def _listing(gateways: set[str]) -> dict:
    table = {"family": "ip", "table": FIREWALL_TABLE}
    tcp = {"payload": {"protocol": "tcp", "field": "dport"}}
    rule = [
        {
            "match": {
                "op": "==",
                "left": {"payload": {"protocol": "ip", "field": "daddr"}},
                "right": "@gateways",
            }
        },
        {"match": {"op": "==", "left": tcp, "right": {"range": [20000, 49999]}}},
        {"match": {"op": "!=", "left": {"meta": {"key": "iifname"}}, "right": "lo"}},
        {
            "match": {
                "op": "!=",
                "left": {"fib": {"result": "type", "flags": ["daddr", "iif"]}},
                "right": "local",
            }
        },
        {"counter": {"packets": 0, "bytes": 0}},
        {"drop": None},
    ]
    return {
        "nftables": [
            {"metainfo": {"version": "1.0.9", "json_schema_version": 1}},
            {"table": {"family": "ip", "name": FIREWALL_TABLE, "handle": 3}},
            {"set": {**table, "name": "gateways", "type": "ipv4_addr", "elem": sorted(gateways)}},
            {
                "chain": {
                    **table,
                    "name": "input",
                    "type": "filter",
                    "hook": "input",
                    "prio": 0,
                    "policy": "accept",
                }
            },
            {"rule": {**table, "chain": "input", "handle": 4, "expr": rule}},
        ]
    }


class Machine:
    """The control-plane machine as the firewall step meets it: nft, systemd and sshd."""

    def __init__(self, namespace: dict, tmp_path: Path) -> None:
        self.nft = tmp_path / "nft"
        self.nft.write_text("")
        self.nft.chmod(0o755)
        self.rules = tmp_path / "cloud-agent-tunnels.nft"
        self.unit = tmp_path / "cloud-agent-tunnels-firewall.service"
        namespace.update(NFT=str(self.nft), FIREWALL_RULES=str(self.rules))
        namespace["FIREWALL_UNIT"] = str(self.unit)
        namespace["atomic_write"] = lambda path, content, *args: path.write_text(content)
        namespace["subprocess"] = SimpleNamespace(run=self.run, DEVNULL=-3)
        self.namespace = namespace
        self.loaded: str | None = None
        self.refuse_load = False
        self.tamper = lambda items: None
        self.ssh = "port 22\nlistenaddress 0.0.0.0:22\n"
        self.enabled = False
        self.calls: list[list[str]] = []

    def run(self, argv: list[str], **kwargs) -> SimpleNamespace:
        self.calls.append(argv)
        stdout, failed = "", False
        if argv[:2] == [str(self.nft), "-f"]:
            # nft applies a file whole or not at all.
            failed = self.refuse_load
            if not failed:
                self.loaded = Path(argv[2]).read_text()
        elif argv[:3] == [str(self.nft), "delete", "table"]:
            self.loaded = None
        elif argv[:2] == [str(self.nft), "-j"]:
            listing = _listing(self.namespace["firewall_gateways"](self.loaded))
            self.tamper(listing["nftables"])
            stdout = json.dumps(listing)
        elif argv[:2] == ["systemctl", "enable"]:
            self.enabled = True
        elif argv[:2] == ["systemctl", "is-enabled"]:
            stdout, failed = ("enabled\n", False) if self.enabled else ("disabled\n", True)
        elif argv[0] == "/usr/sbin/sshd":
            stdout = self.ssh
        return SimpleNamespace(returncode=int(failed), stdout=stdout, stderr="")

    def systemd(self) -> list[list[str]]:
        return [call for call in self.calls if call[0] == "systemctl"]


def test_the_firewall_drops_only_what_reaches_a_reverse_port_from_off_its_bridge():
    """Linux delivers a packet for any of its addresses on any interface."""
    namespace = remote()
    assert (namespace["FIREWALL_TABLE"], namespace["FIREWALL_RULES"]) == (
        FIREWALL_TABLE,
        FIREWALL_RULES,
    )
    assert namespace["FIREWALL_UNIT"] == FIREWALL_UNIT
    assert namespace["REVERSE_PORTS"] == (REVERSE_PORTS[0], REVERSE_PORTS[-1])
    text = namespace["firewall_rules"]({"172.20.0.1", "10.1.0.1"}, [])

    # Its own table, replaced whole in one transaction; nobody else's rules,
    # Docker's included, and never the whole ruleset.
    assert re.findall(r"\btable (\w+) (\w+)", text) == [("ip", FIREWALL_TABLE)] * 3
    assert "flush" not in text
    assert "elements = { 10.1.0.1, 172.20.0.1 }" in text
    assert "type filter hook input priority 0; policy accept;" in text
    (rule,) = [line.strip() for line in text.splitlines() if line.strip().endswith("drop")]
    assert rule == (
        "ip daddr @gateways tcp dport 20000-49999 "
        'iifname != "lo" fib daddr . iif type != local counter drop'
    )
    # The policy is its one accept: the table only ever takes traffic away.
    assert text.count("accept") == 1
    assert text.count("drop") == 1
    runbook = (REPO_ROOT / "docs/developer/operations-compute.md").read_text()
    for name in (FIREWALL_TABLE, FIREWALL_RULES, Path(FIREWALL_UNIT).stem):
        assert name in runbook, f"the compute runbook no longer names {name}"


def test_the_firewall_is_read_back_before_any_key_and_loaded_again_at_boot(tmp_path):
    namespace = remote()
    machine = Machine(namespace, tmp_path)
    namespace["ensure_firewall"]("172.20.0.1")

    assert machine.rules.read_text() == namespace["firewall_rules"]({"172.20.0.1"}, [])
    # The file the unit loads at boot is the one that was loaded and read back.
    assert machine.loaded == machine.rules.read_text()
    unit = machine.unit.read_text()
    assert f"ExecStart={machine.nft} -f {machine.rules}\n" in unit
    # After an nftables.service that may flush the ruleset, before the network.
    assert "After=nftables.service\n" in unit
    assert "Before=network-pre.target\n" in unit
    assert "WantedBy=multi-user.target\n" in unit
    assert machine.systemd() == [
        ["systemctl", "daemon-reload"],
        ["systemctl", "enable", machine.unit.name],
        ["systemctl", "is-enabled", machine.unit.name],
    ]

    # A second control plane's gateway joins the first, and a retry loads and
    # reads back again without rewriting the unit.
    namespace["ensure_firewall"]("172.21.0.1")
    namespace["ensure_firewall"]("172.20.0.1")
    held = namespace["firewall_gateways"](machine.rules.read_text())
    assert held == {"172.20.0.1", "172.21.0.1"}
    assert machine.loaded == machine.rules.read_text()
    assert [call for call in machine.calls if call[1:2] == ["-f"]] == 3 * [
        [str(machine.nft), "-f", str(machine.rules)]
    ]
    assert machine.systemd().count(["systemctl", "daemon-reload"]) == 1


def test_the_firewall_refuses_without_nft_and_keeps_the_last_file_that_loaded(tmp_path):
    namespace = remote()
    machine = Machine(namespace, tmp_path)
    namespace["NFT"] = str(tmp_path / "missing")
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_unavailable"):
        namespace["ensure_firewall"]("172.20.0.1")
    assert machine.calls == []
    assert not machine.rules.exists()

    namespace["NFT"] = str(machine.nft)
    machine.refuse_load = True
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_failed"):
        namespace["ensure_firewall"]("172.20.0.1")
    assert not machine.rules.exists()
    assert not machine.unit.exists()

    machine.refuse_load = False
    namespace["ensure_firewall"]("172.20.0.1")
    installed = machine.rules.read_text()
    machine.refuse_load = True
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_failed"):
        namespace["ensure_firewall"]("172.21.0.1")
    assert machine.rules.read_text() == installed


@pytest.mark.parametrize(
    "tamper",
    [
        # Another gateway than the one the routes listen on.
        lambda items: items[2]["set"].update(elem=["172.21.0.1"]),
        # Only part of the reverse ports.
        lambda items: items[4]["rule"]["expr"][1]["match"].update(right={"range": [20000, 29999]}),
        # Without the bridge's or the machine's own exemption, the rule would
        # drop the control plane's own traffic to the routes.
        lambda items: items[4]["rule"]["expr"].pop(3),
        lambda items: items[4]["rule"]["expr"].pop(2),
        # Not hooked, or not dropping.
        lambda items: items[3]["chain"].pop("hook"),
        lambda items: items[4]["rule"]["expr"].__setitem__(-1, {"accept": None}),
        lambda items: items.pop(4),
    ],
)
def test_the_firewall_read_back_refuses_what_setup_did_not_write(tmp_path, tamper):
    namespace = remote()
    machine = Machine(namespace, tmp_path)
    machine.tamper = tamper
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_failed"):
        namespace["ensure_firewall"]("172.20.0.1")
    assert not machine.rules.exists()
    assert machine.loaded is None
    assert machine.systemd() == []


@pytest.mark.parametrize("failing", ["read back", "boot unit"])
def test_a_failed_step_leaves_the_file_and_the_loaded_table_as_it_found_them(tmp_path, failing):
    """What nft loaded is undone with the file, the boot unit's step included."""
    namespace = remote()
    machine = Machine(namespace, tmp_path)
    namespace["ensure_firewall"]("172.20.0.1")
    installed = machine.rules.read_text()
    assert machine.loaded == installed

    if failing == "read back":
        machine.tamper = lambda items: items.pop(4)
    else:
        namespace["systemctl"] = lambda args: namespace["refuse"]("tunnel_firewall_failed")
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_failed"):
        namespace["ensure_firewall"]("172.21.0.1")
    assert machine.rules.read_text() == installed
    assert machine.loaded == installed

    # Where no earlier setup left a file, the table goes with the file.
    machine.rules.unlink()
    machine.loaded = None
    with pytest.raises(namespace["Blocked"], match="tunnel_firewall_failed"):
        namespace["ensure_firewall"]("172.21.0.1")
    assert not machine.rules.exists()
    assert machine.loaded is None


def test_the_firewall_never_drops_a_port_sshd_listens_on(tmp_path):
    namespace = remote()
    machine = Machine(namespace, tmp_path)
    machine.ssh = (
        "port 22\nport 30022\naddressfamily any\nlistenaddress [::]:22\n"
        "listenaddress 192.0.2.1:44444 rdomain blue\nlistenaddress 0.0.0.0:50000\n"
    )
    assert namespace["ssh_ports"]() == [30022, 44444]
    namespace["ensure_firewall"]("172.20.0.1")
    assert "tcp dport 20000-49999 tcp dport != { 30022, 44444 } " in machine.rules.read_text()


def test_actual_nft_loads_the_firewall_twice_and_its_listing_reads_back(tmp_path):
    """Exercise the generated table against nftables, in a network namespace of its own."""
    nft, unshare = Path("/usr/sbin/nft"), shutil.which("unshare")
    if not nft.is_file() or unshare is None:
        pytest.skip("nftables or unshare is not installed")
    namespace = remote()
    rules = tmp_path / "rules.nft"
    rules.write_text(namespace["firewall_rules"]({"172.20.0.1", "172.21.0.1"}, [30022]))
    # The same expressions on a table of its own, to tell a sandbox or kernel
    # without them from a table nft refuses.
    probe = tmp_path / "probe.nft"
    probe.write_text(
        "table ip probe {\n set s { type ipv4_addr; }\n chain input {\n"
        "  type filter hook input priority 0; policy accept;\n"
        '  ip daddr @s tcp dport 1-2 tcp dport != { 1 } iifname != "lo"'
        " fib daddr . iif type != local counter drop\n }\n}\n"
    )

    def isolated(script: str) -> subprocess.CompletedProcess[str]:
        # A new network namespace: nothing here touches this machine's rules.
        command = [unshare, "--user", "--map-root-user", "--net", "sh", "-ec", script]
        return subprocess.run(command, capture_output=True, text=True, timeout=30)

    if isolated(f"{nft} -f {probe}").returncode:
        pytest.skip("this sandbox or kernel gives no nftables to a network namespace")
    loaded = isolated(f"{nft} -f {rules}; {nft} -f {rules}; {nft} -j list ruleset")
    assert loaded.returncode == 0, loaded.stderr
    tables = [item["table"] for item in json.loads(loaded.stdout)["nftables"] if "table" in item]
    assert [(table["family"], table["name"]) for table in tables] == [("ip", FIREWALL_TABLE)]
    namespace["nft"] = lambda args: loaded.stdout
    namespace["verify_firewall"]({"172.20.0.1", "172.21.0.1"})
