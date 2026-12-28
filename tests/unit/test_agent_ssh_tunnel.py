"""A host's tunnel comes back after the network lost it, against a real sshd.

The shipped tunnel script and the policy automatic setup writes, with both sides' probes
sped up from 15 seconds to 1. A far machine that accepts and then says nothing is a socket
nobody reads, with the script's limit on connecting sped up from 20 seconds to 1.
"""

from __future__ import annotations

import contextlib
import getpass
import os
import select
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from cloud_agent.providers.compute.setup_tunnels import _REMOTE_SCRIPT

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "deploy/host/agent-ssh-tunnel.sh"
SSHD = Path("/usr/sbin/sshd")

pytestmark = pytest.mark.skipif(
    not SSHD.is_file() or shutil.which("ssh") is None, reason="OpenSSH is not installed"
)


class _Network:
    """A path to sshd that can lose the connections it carries without ending them."""

    def __init__(self, target: int) -> None:
        self._target = target
        self._era = 0
        self._sockets: list[socket.socket] = []
        self._listener = socket.create_server(("127.0.0.1", 0))
        self.port = self._listener.getsockname()[1]
        threading.Thread(target=self._accept, daemon=True).start()

    def lose_open_connections(self) -> None:
        """No byte and no close passes on them again; new connections work."""
        self._era += 1

    def close(self) -> None:
        for held in (self._listener, *self._sockets):
            held.close()

    def _accept(self) -> None:
        with contextlib.suppress(OSError):
            while True:
                near, _ = self._listener.accept()
                try:
                    far = socket.create_connection(("127.0.0.1", self._target))
                except ConnectionRefusedError:
                    near.close()  # sshd is still starting. The tunnel tries again.
                    continue
                self._sockets += [near, far]
                threading.Thread(target=self._carry, args=(near, far), daemon=True).start()

    def _carry(self, near: socket.socket, far: socket.socket) -> None:
        era = self._era
        with contextlib.suppress(OSError, ValueError):
            while era == self._era:
                for ready in select.select([near, far], [], [], 0.05)[0]:
                    data = ready.recv(65536)
                    if era != self._era:
                        return
                    if not data:
                        near.close()
                        far.close()
                        return
                    (far if ready is near else near).sendall(data)


@pytest.fixture
def control_plane(
    tmp_path: Path, free_port: Callable[[], int]
) -> Iterator[tuple[dict[str, str], _Network]]:
    """sshd with the generated policy, a service behind it, and the tunnel's environment."""
    for name in ("host", "client"):
        subprocess.run(
            ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", tmp_path / name], check=True
        )
    service = socket.create_server(("127.0.0.1", 0))
    service_port = service.getsockname()[1]

    def serve() -> None:
        with contextlib.suppress(OSError):
            while True:
                connection, _ = service.accept()
                connection.sendall(b"ok")
                connection.close()

    threading.Thread(target=serve, daemon=True).start()
    reverse, daemon_port = free_port(), free_port()
    account = getpass.getuser()
    namespace: dict = {"__name__": "remote"}
    exec(compile(_REMOTE_SCRIPT, "setup_tunnels", "exec"), namespace)
    _, policy = namespace["desired_policy"](account, service_port, f"127.0.0.1:{reverse}")
    policy = policy.replace(".ssh/authorized_keys", f"{tmp_path}/client.pub")
    policy = policy.replace("clientaliveinterval 15", "clientaliveinterval 1")
    config = tmp_path / "sshd_config"
    config.write_text(
        f"Port {daemon_port}\nListenAddress 127.0.0.1\nHostKey {tmp_path}/host\n"
        f"PidFile none\nUsePAM no\nStrictModes no\n{policy}"
    )
    log = (tmp_path / "sshd.log").open("w")
    daemon = subprocess.Popen([SSHD, "-D", "-e", "-f", config], stderr=log)
    network = _Network(daemon_port)
    host_key = " ".join((tmp_path / "host.pub").read_text().split()[:2])
    (tmp_path / "known_hosts").write_text(f"[127.0.0.1]:{network.port} {host_key}\n")
    try:
        yield (
            {
                "TUNNEL_SSH_KEY": f"{tmp_path}/client",
                "TUNNEL_SSH_KNOWN_HOSTS": f"{tmp_path}/known_hosts",
                "TUNNEL_SSH_DESTINATION": f"{account}@127.0.0.1",
                "TUNNEL_SSH_PORT": str(network.port),
                "TUNNEL_REMOTE_PORT": str(service_port),
                "TUNNEL_LISTEN_PORT": str(free_port()),
                "TUNNEL_REVERSE_BIND": "127.0.0.1",
                "TUNNEL_REVERSE_PORT": str(reverse),
                "TUNNEL_REVERSE_TARGET_HOST": "127.0.0.1",
                "TUNNEL_REVERSE_TARGET_PORT": str(service_port),
            },
            network,
        )
    finally:
        network.close()
        daemon.terminate()
        daemon.wait()
        log.close()
        service.close()


def _reaches_the_service(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), 30) as connection:
            connection.settimeout(30)
            return connection.recv(2) == b"ok"
    except OSError:
        return False


def test_a_tunnel_the_network_lost_comes_back_with_its_reverse_port(
    tmp_path: Path, control_plane: tuple[dict[str, str], _Network]
) -> None:
    """sshd has to let go of the lost session, or it refuses the new one the port."""
    environment, network = control_plane
    script = tmp_path / "tunnel.sh"
    script.write_text(
        SCRIPT.read_text()
        .replace("/tmp/tunnel-key", f"{tmp_path}/tunnel-key")
        .replace("ServerAliveInterval=15", "ServerAliveInterval=1")
    )
    listen = int(environment["TUNNEL_LISTEN_PORT"])
    reverse = int(environment["TUNNEL_REVERSE_PORT"])
    tunnel: subprocess.Popen | None = None

    def wait_until_up(seconds: float) -> bool:
        nonlocal tunnel
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if tunnel is None or tunnel.poll() is not None:
                # As the container's restart policy.
                tunnel = subprocess.Popen(
                    ["sh", script],
                    env={**os.environ, **environment},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            if _reaches_the_service(listen) and _reaches_the_service(reverse):
                return True
            time.sleep(0.2)
        return False

    try:
        assert wait_until_up(20), (tmp_path / "sshd.log").read_text()
        assert tunnel is not None
        network.lose_open_connections()
        tunnel.wait(20)
        assert wait_until_up(20), (tmp_path / "sshd.log").read_text()
    finally:
        if tunnel is not None and tunnel.poll() is None:
            tunnel.terminate()
            tunnel.wait()


def test_a_tunnel_ends_when_the_far_sshd_accepts_and_never_answers(
    tmp_path: Path, control_plane: tuple[dict[str, str], _Network]
) -> None:
    """Only a tunnel that ends is started again: one that waits keeps its host offline."""
    environment, _ = control_plane
    text = SCRIPT.read_text()
    assert "-o ConnectTimeout=20 " in text
    script = tmp_path / "tunnel.sh"
    script.write_text(
        text.replace("/tmp/tunnel-key", f"{tmp_path}/tunnel-key").replace(
            "ConnectTimeout=20", "ConnectTimeout=1"
        )
    )
    # The kernel completes the connection, as on a machine too short of memory to run sshd.
    with socket.create_server(("127.0.0.1", 0)) as silent:
        port = silent.getsockname()[1]
        tunnel = subprocess.Popen(
            ["sh", script],
            env={**os.environ, **environment, "TUNNEL_SSH_PORT": str(port)},
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            _, said = tunnel.communicate(timeout=20)
        finally:
            tunnel.kill()
            tunnel.wait()
    assert tunnel.returncode == 255
    assert "timed out" in said
