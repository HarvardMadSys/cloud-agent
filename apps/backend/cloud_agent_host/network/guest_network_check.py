"""The in-guest check that a started sandbox sits behind its group's network rules."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import RetainedChatFailStopped
from cloud_agent_host.container.sandbox import KATA_RUNTIME, SandboxError
from cloud_agent_host.guest_json import load_guest_json

if TYPE_CHECKING:
    import subprocess

    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec
    from cloud_agent_host.container.sandbox import ContainerBackend
    from cloud_agent_host.network.chat_sandbox_network import ChatNetworkContainers
    from cloud_agent_shared.egress import SandboxNetwork

# Run in a guest as the sandbox user after every cold start, with the resolver it should use and the
# relays as JSON. Prints a JSON list of problems. The boundary probes aim at the host and at two
# platform addresses (cloud metadata and Azure's WireServer), which the rules must refuse at once
# with their own ICMP "administratively prohibited"; a host without them would answer "port
# unreachable" for itself and route the others onwards. The default route is waited for: Kata
# adds the interface and its routes to a guest that is already booting, and `docker start` can
# return before they land.

_GUEST_NETWORK_CHECK = """
import errno, json, socket, struct, sys, time
resolver, relays = sys.argv[1], json.loads(sys.argv[2])
problems = []
def default_gateway():
    for row in [line.split() for line in open('/proc/net/route').read().splitlines()[1:]]:
        if len(row) > 2 and row[1] == '00000000':
            return socket.inet_ntoa(struct.pack('<L', int(row[2], 16)))
    return None
deadline = time.monotonic() + 10
gateway = default_gateway()
while gateway is None and time.monotonic() < deadline:
    time.sleep(0.05)
    gateway = default_gateway()
if gateway is None:
    problems.append('no default route')
servers = [line.split()[1] for line in open('/etc/resolv.conf')
           if line.startswith('nameserver') and len(line.split()) > 1]
if servers != [resolver]:
    problems.append('resolver is %r, expected %r' % (servers, [resolver]))
query = bytes.fromhex('4321 0100 0001 0000 0000 0000 00 0002 0001'.replace(' ', ''))
try:
    dns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    dns.settimeout(3)
    dns.connect((resolver, 53))
    dns.send(query)
    answer = dns.recv(512)
    if len(answer) < 12 or answer[:2] != query[:2] or not answer[2] & 0x80 or answer[3] & 0x0F:
        problems.append('resolver %s did not answer the query usefully' % resolver)
except OSError as exc:
    problems.append('resolver %s did not answer: %s' % (resolver, exc))
for host, port in relays:
    try:
        socket.create_connection((host, port), timeout=5).close()
    except OSError as exc:
        problems.append('relay %s:%d unreachable: %s' % (host, port, exc))
def refused_by_rules(label, attempt):
    try:
        attempt()
    except TimeoutError:
        problems.append('%s was not refused within 2s' % label)
    except OSError as exc:
        if exc.errno != errno.EHOSTUNREACH:
            name = errno.errorcode.get(exc.errno or 0, str(exc.errno))
            problems.append('%s was refused by %s, not by the network rules' % (label, name))
    else:
        problems.append("%s answered; the network rules are not in this guest's path" % label)
def host_udp():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    probe.settimeout(2)
    probe.connect((gateway, 9))
    probe.send(b'x')
    probe.recv(1)
if gateway is not None:
    refused_by_rules('the host at %s:9/udp' % gateway, host_udp)
for label, address in (
    ('the metadata address 169.254.169.254:80', '169.254.169.254'),
    ('the platform address 168.63.129.16:80', '168.63.129.16'),
):
    refused_by_rules(
        label, lambda address=address: socket.create_connection((address, 80), timeout=2).close()
    )
print(json.dumps(problems))
"""


class GuestNetworkCheckMixin:
    """Prove a started guest is behind the group's rules; part of ``ChatSandboxNetwork``."""

    _containers: ChatNetworkContainers

    if TYPE_CHECKING:

        @property
        def backend(self) -> ContainerBackend:
            """Return the owning manager's deployment configuration."""
            ...

        def _network(self) -> SandboxNetwork:
            """This deployment's network; only group-network work needs it."""
            ...

    def _guest_check_argv(self) -> list[str]:
        """The check's command in the guest, with this deployment's resolver and relays."""
        network = self._network()
        expected_resolver = (
            str(network.dns_server) if self.backend.runtime == KATA_RUNTIME else "127.0.0.11"
        )
        relays = [[relay.host, relay.port] for relay in network.relays]
        # Isolated Python from / never imports a json.py or socket.py that a turn planted in the
        # workspace, so the check can neither be spoofed nor stalled.
        return [
            "/usr/bin/python3",
            "-I",
            "-c",
            _GUEST_NETWORK_CHECK,
            expected_resolver,
            json.dumps(relays),
        ]

    def _verify_guest_network(
        self,
        spec: ChatSandboxSpec,
        *,
        expected_container_id: str | None = None,
        defer_network_release: bool = False,
    ) -> None:
        """Check, as the sandbox user, that the guest sits behind the group's rules.

        The guard proves that the host's rules exist; this proves that the guest is behind them.
        Reaching the public internet is no condition: an outside outage is not a broken boundary. A
        failure stops the sandbox, which releases the bridge and keeps the workspace.
        """
        result = self._containers.exec_capture(
            spec, self._guest_check_argv(), workdir="/", timeout_s=45
        )
        self._require_guest_check_passed(
            spec,
            result,
            expected_container_id=expected_container_id,
            defer_network_release=defer_network_release,
        )

    def _require_guest_check_passed(
        self,
        spec: ChatSandboxSpec,
        result: subprocess.CompletedProcess[bytes],
        *,
        expected_container_id: str | None,
        defer_network_release: bool,
    ) -> None:
        """Accept only the check's own empty list of problems; stop the sandbox for anything else."""
        try:
            problems = load_guest_json(result.stdout.decode(errors="replace").strip() or "null")
        except ValueError:
            problems = None
        if result.returncode == 0 and problems == []:
            return
        # Anything but strings is not the check's answer, and may be nested too deeply for ``str``.
        named = (
            [item for item in problems if isinstance(item, str)]
            if isinstance(problems, list)
            else []
        )
        detail = "; ".join(named)[:2000] or result.stderr.decode(errors="replace").strip()[:300]
        try:
            stopped = self._containers.stop(
                spec,
                expected_container_id=expected_container_id,
                release_networks=not defer_network_release,
            )
        except SandboxError as exc:
            raise SandboxError(
                f"group network check failed inside the sandbox ({detail}), and stopping "
                f"it failed too: {exc}"
            ) from exc
        raise RetainedChatFailStopped(
            f"group network check failed inside the sandbox: {detail}",
            stopped,
        )
