"""Every process in a sandbox trusts the GitHub relay, credential or not."""

from __future__ import annotations

import os
import stat
import subprocess
from types import SimpleNamespace

import pytest
from tests.unit.test_chat_sandbox import _inspect_payload

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.exact_container import ExactContainer
from cloud_agent_host.container.github_relay_trust import (
    _INSTALL,
    CA_BUNDLE_PATH,
    RELAY_CA_PATH,
    TRUST_DIR,
    ensure_github_relay_trust,
    trust_env,
)
from cloud_agent_host.container.retained_backend import RetainedChatBackend
from cloud_agent_host.container.sandbox import ContainerBackend, SandboxSpec
from cloud_agent_host.turn import source_preparation

_CA = "-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----\n"


def _spec() -> ChatSandboxSpec:
    return ChatSandboxSpec(
        thread_id="athr_trust",
        sandbox_id="asbx_trust",
        generation=1,
        runtime_id="claude-code",
        resident_slot_capacity=2,
    )


def _fake_manager(exec_results):
    execs = []

    def exec_capture(spec, argv, **kwargs):
        execs.append({"argv": argv, **kwargs})
        returncode, stderr = exec_results.pop(0) if exec_results else (0, b"")
        return subprocess.CompletedProcess(argv, returncode, b"", stderr)

    # Its proofs are recorded straight into the store: these stand-ins are no
    # container an inspection could verify.
    exact = ExactContainer(SimpleNamespace(), state_roots=("/workspace",))  # type: ignore[arg-type]
    manager = SimpleNamespace(exact=exact, exec_capture=exec_capture)
    return manager, exact.proven, execs


def _relay(monkeypatch, tmp_path, pem=_CA):
    ca = tmp_path / "ca.pem"
    ca.write_text(pem)
    monkeypatch.setenv("AGENT_SANDBOX_GITHUB_RELAY_CA_FILE", str(ca))
    return ca


def test_without_a_relay_nothing_is_installed_or_set(monkeypatch):
    monkeypatch.delenv("AGENT_SANDBOX_GITHUB_RELAY_CA_FILE", raising=False)
    manager, _, execs = _fake_manager([])

    assert ensure_github_relay_trust(manager, _spec()) == {}
    assert execs == []


def test_the_trust_is_installed_once_per_container_and_ca_as_root(monkeypatch, tmp_path):
    first, second = _CA, _CA.replace("AAAA", "BBBB")
    ca = _relay(monkeypatch, tmp_path, first)
    spec = _spec()
    manager, proven, execs = _fake_manager([])
    proven.record(spec, SimpleNamespace(container_id="sha256:one"))

    assert ensure_github_relay_trust(manager, spec) == trust_env()
    assert ensure_github_relay_trust(manager, spec) == trust_env()

    assert len(execs) == 1
    install = execs[0]
    assert install["user_uid"] == 0 and install["user_gid"] == 0
    assert install["input_bytes"] == _CA.encode()
    assert install["argv"][-3:] == [TRUST_DIR, RELAY_CA_PATH, CA_BUNDLE_PATH]

    # A rotated CA is written again rather than taken as current.
    ca.write_text(second)
    assert ensure_github_relay_trust(manager, spec) == trust_env()
    assert len(execs) == 2

    # Rolled back to A in one sandbox manager process: the container holds B,
    # so A is written again rather than A's earlier record taken as current.
    ca.write_text(first)
    assert ensure_github_relay_trust(manager, spec) == trust_env()

    assert [install["input_bytes"] for install in execs] == [
        first.encode(),
        second.encode(),
        first.encode(),
    ]
    # And the CA now in place is remembered: no fourth install.
    assert ensure_github_relay_trust(manager, spec) == trust_env()
    assert len(execs) == 3


def test_a_failed_install_leaves_the_process_on_the_images_roots(monkeypatch, tmp_path):
    _relay(monkeypatch, tmp_path)
    spec = _spec()
    manager, proven, execs = _fake_manager([(1, b"read-only file system")])
    proven.record(spec, SimpleNamespace(container_id="sha256:one"))

    assert ensure_github_relay_trust(manager, spec) == {}
    # Not remembered as installed: the next process tries again.
    assert ensure_github_relay_trust(manager, spec) == trust_env()
    assert len(execs) == 2


def test_the_install_script_writes_a_read_only_bundle_of_the_roots_and_the_ca(tmp_path):
    roots = next(
        (
            path
            for path in (
                "/etc/ssl/certs/ca-certificates.crt",
                "/etc/pki/tls/certs/ca-bundle.crt",
                "/etc/ssl/cert.pem",
            )
            if os.access(path, os.R_OK)
        ),
        None,
    )
    if roots is None:
        pytest.skip("this machine has no system CA bundle")
    directory = tmp_path / "etc-freeinference"
    ca, bundle = directory / "github-relay-ca.pem", directory / "ca-bundle.pem"

    result = subprocess.run(
        ["/bin/sh", "-c", _INSTALL, "sh", str(directory), str(ca), str(bundle)],
        input=_CA.encode(),
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert ca.read_text() == _CA
    with open(roots, "rb") as handle:
        assert bundle.read_bytes() == handle.read() + b"\n" + _CA.encode()
    for path in (ca, bundle):
        assert stat.S_IMODE(path.stat().st_mode) == 0o444
    assert not [name for name in os.listdir(directory) if ".tmp." in name]


def _spawn_harness(monkeypatch):
    spec = _spec()
    manager = ChatSandboxManager(ContainerBackend(image="img"))
    payload = _inspect_payload(spec, status="running", running=True)
    popens: list[tuple[list[str], dict]] = []

    class Process:
        stdin = stdout = stderr = None

        def poll(self):
            return None

    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox.subprocess.run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout=payload, stderr=""),
    )
    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox.subprocess.Popen",
        lambda argv, **kwargs: popens.append((list(argv), kwargs)) or Process(),
    )
    return spec, manager, popens


def _exec_env(command: list[str], client_env: dict[str, str]) -> dict[str, str]:
    env = {}
    for at, part in enumerate(command):
        if part == "--env":
            entry = command[at + 1]
            key, _, value = entry.partition("=")
            env[key] = value if "=" in entry else client_env[key]
    return env


def test_every_spawned_process_trusts_the_relay_and_its_own_value_wins(monkeypatch):
    spec, manager, popens = _spawn_harness(monkeypatch)
    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox_exec.ensure_github_relay_trust",
        lambda _manager, _spec: trust_env(),
    )

    # A setup script's process: no placeholder, no GitHub credential at all.
    manager.spawn(spec, ["/bin/sh", "-c", "git clone https://github.com/a/b"], user_uid=30000)
    # A member whose owner set a TLS bundle of their own.
    manager.spawn(
        spec,
        ["claude"],
        env={"REQUESTS_CA_BUNDLE": "/workspace/corp.pem"},
        user_uid=MEMBER_UID_BASE,
    )

    script, member = (_exec_env(argv, kwargs.get("env") or {}) for argv, kwargs in popens)
    assert {key: script[key] for key in trust_env()} == trust_env()
    assert member["REQUESTS_CA_BUNDLE"] == "/workspace/corp.pem"
    assert member["SSL_CERT_FILE"] == CA_BUNDLE_PATH


def test_a_command_that_opens_no_connection_installs_no_trust(monkeypatch):
    """The install is a root exec of its own, paid by every follow-up's base check."""
    spec, manager, popens = _spawn_harness(monkeypatch)
    installs = []

    def install(_manager, _spec):
        installs.append(_spec)
        return trust_env()

    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox_exec.ensure_github_relay_trust", install
    )
    monkeypatch.setattr(manager, "require_network", lambda _spec, **_kwargs: None)
    monkeypatch.setattr(source_preparation, "_read_bounded", lambda *_args, **_kwargs: "")
    backend = RetainedChatBackend(manager, spec)

    assert source_preparation._sandbox_has_commit("/workspace", "a" * 40, backend)
    source_preparation._retained_head(backend)

    assert installs == []
    for argv, kwargs in popens:
        env = _exec_env(argv, kwargs.get("env") or {})
        assert not env.keys() & trust_env().keys()
        # What makes them offline: Git may open no transport and fetch no missing object.
        assert (env["GIT_ALLOW_PROTOCOL"], env["GIT_NO_LAZY_FETCH"]) == ("", "1")

    # A setup script on the same backend may clone, so it gets the trust.
    backend.spawn(SandboxSpec(argv=["/bin/sh", "-c", "true"], workdir="/workspace"))
    assert installs == [spec]


def test_a_terminal_trusts_the_relay(monkeypatch):
    spec, manager, popens = _spawn_harness(monkeypatch)
    monkeypatch.setattr(
        "cloud_agent_host.container.chat_sandbox_exec.ensure_github_relay_trust",
        lambda _manager, _spec: trust_env(),
    )

    manager.terminals.spawn(spec, rows=24, cols=80)

    argv, kwargs = popens[0]
    terminal = _exec_env(argv, kwargs.get("env") or {})
    assert {key: terminal[key] for key in trust_env()} == trust_env()
