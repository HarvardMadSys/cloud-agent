"""The Engine API answers a plain inspect exactly as the Docker CLI would.

A fake daemon serves the API on a unix socket. Each test drives the same code
a deployment does: :func:`run_docker` and the manager's ``_run``, whose callers
parse the answer, so a difference from the CLI's shape fails a real reader.
"""

from __future__ import annotations

import http.server
import json
import shutil
import socketserver
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
from cloud_agent_host.container.chat_sandbox_inspect import (
    containers_by_ref,
    inspect_containers,
    inspect_each,
)
from cloud_agent_host.container.docker_engine import (
    API_VERSION,
    DEFAULT_SOCKET,
    DockerEngine,
    DockerTimedOut,
    engine_from_env,
    run_docker,
)
from cloud_agent_host.container.sandbox import (
    ContainerBackend,
    SandboxError,
    build_backend_from_env,
)


class _Daemon(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


def _handler(state: SimpleNamespace) -> type[http.server.BaseHTTPRequestHandler]:
    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            state.requests.append(self.path)
            time.sleep(state.delay)
            prefix = f"/v{API_VERSION}/"
            kind, _, rest = self.path.removeprefix(prefix).partition("/")
            ref = rest.removesuffix("/json")
            if state.status is not None:
                self._answer(state.status, {"message": "daemon trouble"})
            elif kind == "containers" and rest in state.archives:
                self.send_response(200)
                self.send_header("Content-Type", "application/x-tar")
                self.end_headers()
                self._send(state.archives[rest])
            elif kind == "containers" and ref in state.containers:
                self._answer(200, state.containers[ref])
            elif kind == "containers":
                self._answer(404, {"message": f"No such container: {ref}"})
            elif kind == "networks" and ref in state.networks:
                self._answer(200, state.networks[ref])
            else:
                self._answer(404, {"message": f"network {ref} not found"})

        def _send(self, data: bytes) -> None:
            """The body at once, or one byte every ``state.trickle`` seconds."""
            if not state.trickle:
                self.wfile.write(data)
                return
            for index in range(len(data)):
                try:
                    self.wfile.write(data[index : index + 1])
                except OSError:
                    return
                time.sleep(state.trickle)

        def _answer(self, status: int, body: object) -> None:
            data = state.raw if state.raw is not None else json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *_args: object) -> None:
            return

    return Handler


@pytest.fixture
def daemon():
    # Short: a unix socket path may not exceed about 100 bytes.
    directory = tempfile.mkdtemp(prefix="engine")
    path = str(Path(directory, "docker.sock"))
    state = SimpleNamespace(
        containers={},
        networks={},
        archives={},
        requests=[],
        delay=0.0,
        trickle=0.0,
        status=None,
        raw=None,
    )
    server = _Daemon(path, _handler(state))
    # A short poll: ``shutdown`` waits for the loop to notice, 0.5 s by default.
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
    )
    thread.start()
    try:
        yield SimpleNamespace(path=path, state=state, engine=DockerEngine(path))
    finally:
        server.shutdown()
        server.server_close()
        shutil.rmtree(directory, ignore_errors=True)


def _container(container_id: str, name: str) -> dict[str, object]:
    return {
        "Id": container_id,
        "Name": f"/{name}",
        "State": {"Status": "running", "Running": True, "StartedAt": "2026-10-28T00:00:00Z"},
        "Config": {"Image": "sha256:image", "Labels": {"owner": "test"}},
    }


def _forbid_cli(monkeypatch):
    def cli(argv, **_kwargs):
        raise AssertionError(f"the CLI ran for {argv!r}")

    monkeypatch.setattr(subprocess, "run", cli)


def test_a_found_and_a_missing_container_read_as_the_cli_prints_them(daemon, monkeypatch):
    daemon.state.containers["chat-1"] = _container("abc123", "chat-1")
    _forbid_cli(monkeypatch)

    result = run_docker(
        ["docker", "container", "inspect", "chat-1", "gone"], timeout=5, engine=daemon.engine
    )

    assert result.returncode == 1
    assert [item["Id"] for item in json.loads(result.stdout)] == ["abc123"]
    assert result.stderr == "Error response from daemon: No such container: gone\n"
    assert daemon.state.requests == [
        f"/v{API_VERSION}/containers/chat-1/json",
        f"/v{API_VERSION}/containers/gone/json",
    ]


def test_a_missing_network_reads_as_the_cli_prints_it(daemon, monkeypatch):
    _forbid_cli(monkeypatch)

    result = run_docker(["docker", "network", "inspect", "net-a"], timeout=5, engine=daemon.engine)

    assert (result.returncode, result.stdout) == (1, "[]")
    assert result.stderr == "Error response from daemon: network net-a not found\n"


def test_the_batch_readers_parse_an_engine_answer(daemon, monkeypatch):
    """The readers that tolerate a vanished object do so for an API answer too."""
    for ref in ("one", "id-one"):
        daemon.state.containers[ref] = _container("id-one", "one")
    daemon.state.networks["net-a"] = {"Name": "net-a", "Id": "nid"}
    _forbid_cli(monkeypatch)

    def run(argv, *, timeout):
        return run_docker(argv, timeout=timeout, engine=daemon.engine)

    assert list(inspect_containers(run, "docker", ["id-one", "two"], timeout=5)) == ["id-one"]
    found, failed = inspect_each(run, "docker", ["net-a", "net-b"])
    assert ([raw["Id"] for raw in found], failed) == (["nid"], {})
    assert list(containers_by_ref(run, "docker", ["one", "two"])) == ["one"]


def test_the_manager_reads_through_the_engine_its_backend_carries(daemon, monkeypatch):
    daemon.state.containers["chat-1"] = _container("abc123", "chat-1")
    _forbid_cli(monkeypatch)
    manager = ChatSandboxManager(ContainerBackend(image="image", engine=daemon.engine))

    found = manager.inspect("chat-1", verify_mounts=False)

    assert found is not None and (found.container_id, found.running) == ("abc123", True)
    assert manager.inspect("gone", verify_mounts=False) is None


def test_a_backend_without_an_engine_keeps_every_read_on_the_cli(monkeypatch):
    calls: list[list[str]] = []

    def cli(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 1, "[]", "Error: No such object: gone\n")

    monkeypatch.setattr(subprocess, "run", cli)
    manager = ChatSandboxManager(ContainerBackend(image="image"))

    assert manager.inspect("gone") is None
    assert calls == [["docker", "container", "inspect", "gone"]]


@pytest.mark.parametrize(
    "argv",
    [
        ["docker", "container", "inspect", "--format", "{{.Id}}", "chat-1"],
        ["docker", "image", "inspect", "sha256:image"],
        ["docker", "container", "inspect"],
        ["docker", "start", "chat-1"],
    ],
)
def test_anything_but_a_plain_inspect_runs_the_cli(daemon, monkeypatch, argv):
    calls: list[list[str]] = []

    def cli(command, **_kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(subprocess, "run", cli)

    run_docker(list(argv), timeout=5, engine=daemon.engine)

    assert calls == [argv]
    assert daemon.state.requests == []


@pytest.mark.parametrize("trouble", ["status", "body", "socket"])
def test_an_answer_the_api_cannot_give_plainly_falls_back_to_the_cli(daemon, monkeypatch, trouble):
    """A server error, a body that is not JSON or no daemon at all: the CLI decides."""
    daemon.state.containers["chat-1"] = _container("abc123", "chat-1")
    engine = daemon.engine
    if trouble == "status":
        daemon.state.status = 500
    elif trouble == "body":
        daemon.state.raw = b"<html>proxy error</html>"
    else:
        engine = DockerEngine(daemon.path + ".missing")
    calls: list[list[str]] = []

    def cli(argv, **_kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, "[]", "")

    monkeypatch.setattr(subprocess, "run", cli)

    run_docker(["docker", "container", "inspect", "chat-1"], timeout=5, engine=engine)

    assert calls == [["docker", "container", "inspect", "chat-1"]]


def test_a_daemon_that_does_not_answer_in_time_fails_as_the_cli_would(daemon, monkeypatch):
    """A hung daemon would hang the CLI too, so its read is not tried twice."""
    daemon.state.delay = 2.0
    _forbid_cli(monkeypatch)

    with pytest.raises(SandboxError, match="Docker lifecycle command failed"):
        run_docker(["docker", "container", "inspect", "chat-1"], timeout=0.2, engine=daemon.engine)


@pytest.mark.parametrize("through", ["api", "cli"])
def test_only_an_answer_that_did_not_come_in_time_is_a_timeout(daemon, tmp_path, through):
    """The network guard tells a container Docker has locked from one it cannot read."""
    daemon.state.delay = 2.0
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\nexec sleep 60\n")
    docker.chmod(0o755)
    engine = daemon.engine if through == "api" else None

    with pytest.raises(DockerTimedOut):
        run_docker([str(docker), "container", "inspect", "chat-1"], timeout=0.2, engine=engine)

    with pytest.raises(SandboxError) as unstarted:
        run_docker([str(tmp_path / "none"), "container", "inspect", "chat-1"], timeout=5)
    assert not isinstance(unstarted.value, DockerTimedOut)


_HOSTS_ARCHIVE = "abc123/archive?path=%2Fetc%2Fhosts"


def test_an_archive_is_read_whole_from_the_api(daemon, monkeypatch):
    """``docker cp``'s tar stream of one file, for the Kata guest network check."""
    daemon.state.archives[_HOSTS_ARCHIVE] = b"tar stream"
    _forbid_cli(monkeypatch)

    found = daemon.engine.archive("abc123", "/etc/hosts", max_bytes=10, timeout=5)

    assert found == b"tar stream"
    assert daemon.state.requests == [f"/v{API_VERSION}/containers/{_HOSTS_ARCHIVE}"]


@pytest.mark.parametrize("trouble", ["missing", "status", "too_long", "socket", "slow"])
def test_an_archive_that_cannot_be_read_whole_is_no_answer(daemon, trouble):
    """No partial stream, no exception: the caller rewrites the files instead."""
    daemon.state.archives[_HOSTS_ARCHIVE] = b"tar stream"
    engine, max_bytes, timeout = daemon.engine, 10, 5.0
    if trouble == "missing":
        daemon.state.archives.clear()
    elif trouble == "status":
        daemon.state.status = 500
    elif trouble == "too_long":
        max_bytes = 9
    elif trouble == "socket":
        engine = DockerEngine(daemon.path + ".missing")
    else:
        daemon.state.delay, timeout = 2.0, 0.2

    assert engine.archive("abc123", "/etc/hosts", max_bytes=max_bytes, timeout=timeout) is None


def test_an_archive_trickling_past_its_timeout_is_no_answer(daemon):
    """The timeout bounds the whole read, not each wait for the next bytes."""
    daemon.state.archives[_HOSTS_ARCHIVE] = b"x" * 100
    daemon.state.trickle = 0.05

    started = time.monotonic()
    found = daemon.engine.archive("abc123", "/etc/hosts", max_bytes=200, timeout=0.5)

    assert found is None
    assert time.monotonic() - started < 3.0, "100 bytes 50 ms apart take 5 s"


def _env(tmp_path, **values: str) -> dict[str, str]:
    return {"HOME": str(tmp_path), **values}


def test_the_default_context_reads_the_default_socket(tmp_path):
    engine = engine_from_env(_env(tmp_path))
    assert engine is not None and engine.socket_path == DEFAULT_SOCKET
    engine = engine_from_env(_env(tmp_path, DOCKER_CONTEXT="default"))
    assert engine is not None and engine.socket_path == DEFAULT_SOCKET


def test_docker_host_names_the_socket_and_overrides_any_context(tmp_path):
    """The CLI's precedence: ``DOCKER_HOST`` wins over a context, as it does there."""
    env = _env(tmp_path, DOCKER_HOST="unix:///run/user/docker.sock", DOCKER_CONTEXT="remote")
    engine = engine_from_env(env)
    assert engine is not None and engine.socket_path == "/run/user/docker.sock"


@pytest.mark.parametrize(
    "values",
    [
        {"DOCKER_HOST": "tcp://10.0.0.5:2376"},
        {"DOCKER_HOST": "unix://"},
        {"DOCKER_CONTEXT": "remote"},
    ],
)
def test_a_daemon_the_cli_may_reach_elsewhere_keeps_the_cli(tmp_path, values):
    assert engine_from_env(_env(tmp_path, **values)) is None


@pytest.mark.parametrize(
    ("config", "expected"),
    [
        ({"currentContext": "default"}, DEFAULT_SOCKET),
        ({"currentContext": "remote"}, None),
        ("not json", None),
    ],
)
def test_the_cli_configuration_s_current_context_is_honoured(tmp_path, config, expected):
    directory = tmp_path / "docker-config"
    directory.mkdir()
    text = config if isinstance(config, str) else json.dumps(config)
    (directory / "config.json").write_text(text, encoding="utf-8")

    engine = engine_from_env(_env(tmp_path, DOCKER_CONFIG=str(directory)))

    assert (engine.socket_path if engine is not None else None) == expected


def test_a_backend_built_from_the_environment_carries_the_engine(tmp_path):
    env = {
        "AGENT_SANDBOX_BACKEND": "container",
        "AGENT_SANDBOX_IMAGE": "sandbox@sha256:abc",
        "HOME": str(tmp_path),
    }
    backend = build_backend_from_env(env, with_network=False)
    assert isinstance(backend, ContainerBackend)
    assert isinstance(backend.engine, DockerEngine)

    assert ContainerBackend(image="image").engine is None


@pytest.mark.parametrize("removal", [["container", "rm"], ["rm", "--force"], ["image", "rm"]])
def test_a_removal_that_hangs_is_named_in_the_log(tmp_path, caplog, removal):
    """One sandbox that no longer answers keeps Docker from removing any image of the host."""
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\nexec sleep 60\n")
    docker.chmod(0o755)

    with pytest.raises(SandboxError):
        run_docker([str(docker), *removal, "container-one"], timeout=0.1)
    with pytest.raises(SandboxError):
        run_docker([str(docker), "start", "container-two"], timeout=0.1)

    [record] = [entry for entry in caplog.records if entry.levelname == "ERROR"]
    assert (record.event, record.removed) == ("docker_removal_hung", "container-one")
