"""Tests for the throwaway-VM CI runners (deploy/ci-runner/vm).

`ci-vm` runs here as the units run it, against a stand-in for GitHub's API and
for `systemctl` and `ip`. That a VM keeps nothing from the last one and cannot
reach the host's network needs root and a hypervisor, so it is not covered here;
README.md beside the scripts says how to check a host.
"""

from __future__ import annotations

import base64
import errno
import importlib.machinery
import importlib.util
import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

if TYPE_CHECKING:
    from collections.abc import Iterator
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
VM = REPO_ROOT / "deploy/ci-runner/vm"
SCRIPT = VM / "ci-vm"
CONFIG = """# a comment
GITHUB_ORG=example-org
GITHUB_APP_ID=1234
RUNNER_LABEL=ci-vm
VM_IMAGE=/var/lib/ci-vm/image.qcow2
VM_ACCEL=kvm
VM_CPU=host,vmx=off,svm=off
VM_CPUS=4
VM_MEMORY_GIB=16
VM_DISK_GIB=60
DENIED=10.0.0.0/8 127.0.0.0/8 203.0.113.0/24 ::/0
"""
RUNNERS = "/orgs/example-org/actions/runners"


@dataclass
class GitHub:
    """What the stand-in was asked, and what it answers."""

    url: str = ""
    requests: list[tuple[str, str, str, dict]] = field(default_factory=list)
    #: Status codes to answer the next requests with, before behaving.
    failures: list[int] = field(default_factory=list)
    #: Runner id to its state; one that is not here is gone (404).
    runners: dict[int, dict] = field(default_factory=dict)
    delete_status: int = 204

    def answer(self, method: str, path: str) -> tuple[int, dict]:
        if self.failures:
            return self.failures.pop(0), {}
        if path == "/orgs/example-org/installation":
            return 200, {"id": 77}
        if path == "/app/installations/77/access_tokens":
            return 201, {"token": "runner-token"}
        if path == f"{RUNNERS}/generate-jitconfig":
            return 201, {"runner": {"id": 501}, "encoded_jit_config": "aml0"}
        runner = int(path.rpartition("/")[2])
        if method == "DELETE":
            return self.delete_status, {}
        return (200, self.runners[runner]) if runner in self.runners else (404, {})

    def calls(self) -> list[tuple[str, str]]:
        return [(method, path) for method, path, _, _ in self.requests]


@pytest.fixture
def github() -> Iterator[GitHub]:
    state = GitHub()

    class Handler(BaseHTTPRequestHandler):
        def handle_any(self) -> None:
            body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            token = self.headers["Authorization"].removeprefix("Bearer ")
            state.requests.append((self.command, self.path, token, json.loads(body or b"{}")))
            status, answer = state.answer(self.command, self.path)
            payload = b"" if status == 204 else json.dumps(answer).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        do_GET = do_POST = do_DELETE = handle_any

        def log_message(self, *_: object) -> None: ...

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    state.url = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield state
    server.shutdown()
    server.server_close()
    thread.join()


@dataclass
class Host:
    root: Path
    github: GitHub

    @property
    def tickets(self) -> Path:
        return self.root / "tickets"

    def run(
        self, *arguments: str, timeout: float = 60, **environment: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-I", str(SCRIPT), *arguments],
            env={
                "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}",
                "CI_VM_CONFIG": str(self.root / "config"),
                "CI_VM_KEY": str(self.root / "key.pem"),
                "CI_VM_TICKETS": str(self.tickets),
                "CI_VM_API": self.github.url,
                "CI_VM_RETRY_SECONDS": "0",
                **environment,
            },
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def record(self, slot: str, runner: int, age: float) -> None:
        folder = self.tickets / slot
        folder.mkdir(parents=True)
        created = time.time() - age
        (folder / "runner.json").write_text(
            json.dumps({"id": runner, "name": f"vm-{slot}", "created": created})
        )

    def restarted(self) -> list[str]:
        """The slots whose VM was replaced."""
        log = self.root / "systemctl.log"
        lines = log.read_text().splitlines() if log.exists() else []
        slots = [
            re.fullmatch(r"try-restart --no-block ci-vm@(\d+)\.service", line) for line in lines
        ]
        assert all(slots), lines
        return [slot[1] for slot in slots if slot]

    def addresses(self, *cidrs: str) -> None:
        """What the machine's network cards have."""
        shown = [
            {"addr_info": [{"local": cidr.split("/")[0], "prefixlen": int(cidr.split("/")[1])}]}
            for cidr in cidrs
        ]
        fake = self.root / "bin/ip"
        fake.write_text(f"#!/bin/sh\ncat <<'JSON'\n{json.dumps(shown)}\nJSON\n")
        fake.chmod(0o755)


@pytest.fixture
def host(tmp_path: Path, github: GitHub) -> Host:
    openssl = shutil.which("openssl")
    if openssl is None:
        pytest.skip("needs openssl")
    (tmp_path / "config").write_text(CONFIG)
    subprocess.run(
        [
            openssl,
            "genpkey",
            "-algorithm",
            "RSA",
            "-pkeyopt",
            "rsa_keygen_bits:2048",
            "-out",
            tmp_path / "key.pem",
        ],
        check=True,
        capture_output=True,
    )
    fake = tmp_path / "bin/systemctl"
    fake.parent.mkdir()
    fake.write_text(f'#!/bin/sh\necho "$*" >> "{tmp_path}/systemctl.log"\n')
    fake.chmod(0o755)
    host = Host(tmp_path, github)
    host.addresses("127.0.0.1/8", "10.1.2.3/24", "203.0.113.9/28")
    return host


def _load() -> ModuleType:
    loader = importlib.machinery.SourceFileLoader("ci_vm", str(SCRIPT))
    spec = importlib.util.spec_from_loader("ci_vm", loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


# ── Registering a runner ─────────────────────────────────────────────────


def test_a_ticket_is_a_one_job_runner_that_only_root_can_read(host: Host) -> None:
    result = host.run("ticket", "3")
    assert result.returncode == 0, result.stderr

    ticket = host.tickets / "3/jitconfig"
    assert ticket.read_text() == "io.systemd.credential:jitconfig=aml0"
    assert stat.S_IMODE(ticket.stat().st_mode) == 0o600
    assert stat.S_IMODE(ticket.parent.stat().st_mode) == 0o700
    assert json.loads((host.tickets / "3/runner.json").read_text())["id"] == 501

    # `generate-jitconfig` is the endpoint whose runners take one job.
    method, path, token, body = host.github.requests[-1]
    assert (method, path, token) == ("POST", f"{RUNNERS}/generate-jitconfig", "runner-token")
    assert body["labels"] == ["self-hosted", "Linux", "X64", "ci-vm"]
    assert re.fullmatch(r"ci-vm-[\w-]+-3-[0-9a-f]{8}", body["name"])


def test_the_token_can_manage_runners_and_nothing_else(host: Host) -> None:
    host.run("ticket", "1")
    asked = [body for _, path, _, body in host.github.requests if path.endswith("/access_tokens")]
    assert asked == [{"permissions": {"organization_self_hosted_runners": "write"}}]


def test_the_app_signs_in_with_a_short_lived_token_of_its_own(host: Host) -> None:
    host.run("ticket", "1")
    jwt = host.github.requests[0][2]
    header, claims, signature = (
        base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)) for part in jwt.split(".")
    )
    assert json.loads(header)["alg"] == "RS256"
    assert json.loads(claims)["iss"] == "1234"
    # GitHub refuses one that lasts longer than ten minutes.
    assert json.loads(claims)["exp"] - json.loads(claims)["iat"] <= 600
    (host.root / "signature").write_bytes(signature)
    verified = subprocess.run(
        [
            "openssl",
            "dgst",
            "-sha256",
            "-prverify",
            host.root / "key.pem",
            "-signature",
            host.root / "signature",
        ],
        input=jwt.rpartition(".")[0].encode(),
        capture_output=True,
        check=False,
    )
    assert verified.returncode == 0, verified.stdout


@pytest.mark.parametrize("status", [204, 404, 422])
def test_the_slots_last_runner_is_forgotten_first(host: Host, status: int) -> None:
    host.record("1", 400, age=60)
    host.github.delete_status = status
    assert host.run("ticket", "1").returncode == 0
    assert host.github.calls()[-2:] == [
        ("DELETE", f"{RUNNERS}/400"),
        ("POST", f"{RUNNERS}/generate-jitconfig"),
    ]
    assert json.loads((host.tickets / "1/runner.json").read_text())["id"] == 501


def test_a_ticket_outlasts_an_outage_of_github(host: Host) -> None:
    # A failed ticket would leave the slot without a VM for good.
    host.github.failures = [502, 503, 401]
    result = host.run("ticket", "1")
    assert result.returncode == 0
    assert result.stderr.count("trying again") == 3
    assert (host.tickets / "1/jitconfig").exists()


def test_a_ticket_outlasts_an_answer_that_is_not_githubs(host: Host) -> None:
    # A proxy's page, or an answer of another shape, with status 200.
    host.github.failures = [200, 200]
    result = host.run("ticket", "1")
    assert result.returncode == 0
    assert result.stderr.count("trying again") == 2


def test_a_ticket_does_not_need_the_last_ones_record(host: Host) -> None:
    (host.tickets / "1").mkdir(parents=True)
    (host.tickets / "1/runner.json").write_text("")
    assert host.run("ticket", "1").returncode == 0
    assert json.loads((host.tickets / "1/runner.json").read_text())["id"] == 501


def test_a_slot_that_cannot_start_does_not_use_up_githubs_patience(host: Host) -> None:
    host.record("1", 400, age=0)
    stamped = json.loads((host.tickets / "1/runner.json").read_text())["created"]
    assert host.run("ticket", "1", CI_VM_RETRY_SECONDS="1").returncode == 0
    # Twice the retry after the last one, however long ago that was when the script started.
    assert time.time() - stamped > 1.9
    # One whose last VM did some work gets the next at once.
    host.record("2", 401, age=41)
    started = time.monotonic()
    assert host.run("ticket", "2", CI_VM_RETRY_SECONDS="20").returncode == 0
    assert time.monotonic() - started < 20


# ── Replacing VMs that outlive their job ─────────────────────────────────


def test_reap_replaces_only_vms_whose_job_is_over_or_that_never_came_up(host: Host) -> None:
    host.record("1", 1, age=3600)  # gone: it did its job
    host.record("2", 2, age=3600)  # doing its job
    host.record("3", 3, age=3600)  # waiting for a job
    host.record("4", 4, age=3600)  # never reached GitHub
    host.record("5", 5, age=60)  # still booting
    host.record("6", 6, age=3600)  # lost its connection during a job
    host.github.runners = {
        2: {"status": "online", "busy": True},
        3: {"status": "online", "busy": False},
        4: {"status": "offline", "busy": False},
        5: {"status": "offline", "busy": False},
        6: {"status": "offline", "busy": True},
    }
    result = host.run("reap")
    assert result.returncode == 0, result.stderr
    # try-restart: a slot an administrator stopped stays stopped.
    assert host.restarted() == ["1", "4"]


def test_a_job_cannot_keep_its_vm_by_never_ending(host: Host) -> None:
    host.record("1", 1, age=90_000)
    host.github.runners = {1: {"status": "online", "busy": True}}
    host.run("reap")
    assert host.restarted() == []
    # Six hours after `reap` first saw it at work.
    busy = host.tickets / "1/busy.json"
    busy.write_text(
        json.dumps({**json.loads(busy.read_text()), "since": time.time() - 6 * 3600 - 1})
    )
    host.run("reap")
    assert host.restarted() == ["1"]


def test_a_job_cannot_keep_its_vm_by_posing_as_a_waiting_runner(host: Host) -> None:
    host.record("1", 1, age=3600)
    host.github.runners = {1: {"status": "online", "busy": True}}
    host.run("reap")
    host.github.runners = {1: {"status": "online", "busy": False}}
    host.run("reap")
    assert host.restarted() == ["1"]


def test_what_was_seen_of_an_earlier_vm_says_nothing_of_the_next(host: Host) -> None:
    host.record("1", 2, age=3600)
    (host.tickets / "1/busy.json").write_text(json.dumps({"id": 1, "since": 0}))
    host.github.runners = {2: {"status": "online", "busy": False}}
    host.run("reap")
    assert host.restarted() == []


def test_reap_leaves_a_vm_it_cannot_judge_and_sees_to_the_others(host: Host) -> None:
    host.record("1", 1, age=3600)
    host.record("2", 2, age=3600)
    # Signing in works; the question about the first runner does not.
    answer = host.github.answer
    host.github.answer = lambda method, path: (  # type: ignore[method-assign]
        (500, {}) if path == f"{RUNNERS}/1" else answer(method, path)
    )
    assert host.run("reap").returncode == 1
    assert host.restarted() == ["2"]


def test_reap_leaves_a_slot_that_has_moved_on_to_its_next_vm(host: Host) -> None:
    host.record("1", 1, age=3600)
    answer = host.github.answer

    def moved_on(method: str, path: str) -> tuple[int, dict]:
        # The next ticket is written while GitHub answers about the last one.
        if path == f"{RUNNERS}/1":
            (host.tickets / "1/runner.json").write_text(
                json.dumps({"id": 9, "name": "next", "created": 0})
            )
        return answer(method, path)

    host.github.answer = moved_on  # type: ignore[method-assign]
    assert host.run("reap").returncode == 0
    assert host.restarted() == []


def test_reap_asks_github_nothing_when_no_vm_was_started(host: Host) -> None:
    assert host.run("reap").returncode == 0
    assert host.github.requests == []


# ── Isolation ────────────────────────────────────────────────────────────


def test_a_vm_does_not_start_where_the_address_filter_is_missing(host: Host) -> None:
    # Nothing filters this process, so the machine's own address answers.
    (host.root / "config").write_text("DENIED=127.0.0.0/8\n")
    result = host.run("sealed")
    assert result.returncode == 1
    assert "127.0.0.0/8 is reachable" in result.stderr


def test_a_vm_does_not_start_where_no_address_is_denied(host: Host) -> None:
    (host.root / "config").write_text("GITHUB_ORG=example-org\n")
    result = host.run("sealed")
    assert result.returncode == 1
    assert "names no address range" in result.stderr


def test_every_denied_range_is_tried(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    module = _load()
    tried = []

    class Socket:
        def __init__(self, *_: object) -> None: ...

        def __enter__(self) -> Socket:
            return self

        def __exit__(self, *_: object) -> None: ...

        def sendto(self, _: bytes, address: tuple[str, int]) -> None:
            tried.append(address[0])
            raise PermissionError(1, "Operation not permitted")

    (tmp_path / "config").write_text("DENIED=0.0.0.0/8 10.0.0.0/8 203.0.113.7/32 ::/0\n")
    monkeypatch.setattr(module, "CONFIG", tmp_path / "config")
    monkeypatch.setattr(module.socket, "socket", Socket)
    module.sealed()
    assert tried == ["0.0.0.1", "10.0.0.1", "203.0.113.7", "::1"]


def test_a_machine_that_joined_another_network_starts_no_vm(host: Host) -> None:
    host.addresses("10.1.2.3/24", "198.51.100.4/24")
    with pytest.raises(subprocess.TimeoutExpired) as waiting:
        host.run("ticket", "1", timeout=3, CI_VM_RETRY_SECONDS="0.2")
    assert b"198.51.100.0/24, which is open to the VMs" in (waiting.value.stderr or b"")
    # It asks GitHub for no runner while it waits for the installer.
    assert host.github.requests == []


def test_a_range_that_cannot_be_judged_counts_as_open(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _load()
    (tmp_path / "config").write_text("DENIED=10.0.0.0/8\n")
    monkeypatch.setattr(module, "CONFIG", tmp_path / "config")

    def refuse(*_: object) -> None:
        raise OSError(errno.ENOBUFS, "No buffer space available")

    monkeypatch.setattr(module.socket, "socket", refuse)
    with pytest.raises(module.Failure, match="cannot tell whether"):
        module.sealed()


def test_the_vm_is_given_no_way_around_the_filter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    module = _load()
    (tmp_path / "config").write_text(CONFIG)
    monkeypatch.setattr(module, "CONFIG", tmp_path / "config")
    monkeypatch.setenv("STATE_DIRECTORY", "/state")
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", "/credentials")
    command = module.qemu_command()
    options = dict(itertools.pairwise(command))
    # QEMU's own network stack, so every connection is the filtered unit's; no
    # bridge to the host's network, and no port of the host's forwarded in.
    assert command.count("-netdev") == 1
    assert options["-netdev"] == "user,id=net,ipv6=off"
    assert "-nic" not in command
    # No directory of the host's, and no control channel.
    assert not {"-virtfs", "-fsdev", "-monitor", "-qmp", "-gdb", "-s"} & set(command)
    assert options["-sandbox"].startswith("on,") and "spawn=deny" in options["-sandbox"]
    assert options["-cpu"] == "host,vmx=off,svm=off"
    assert "-no-reboot" in command
    # The runner's configuration, by file: a command line is anyone's to read.
    assert options["-smbios"] == "type=11,path=/credentials/jitconfig"


def test_the_vms_unit_checks_the_filter_before_it_starts_the_vm() -> None:
    unit = (VM / "units/ci-vm@.service").read_text()
    commands = [line for line in unit.splitlines() if line.startswith(("ExecStart", "ExecStop"))]
    assert commands == [
        "ExecStartPre=/usr/local/libexec/ci-vm/ci-vm sealed",
        "ExecStartPre=/usr/local/libexec/ci-vm/ci-vm disk",
        "ExecStart=/usr/local/libexec/ci-vm/ci-vm run",
        "ExecStopPost=/bin/rm -f ${STATE_DIRECTORY}/disk.qcow2",
    ]
    # An account for each slot: without `%i` systemd names one for all of them,
    # and an escape from one VM would reach the others.
    wanted = {"DynamicUser=yes", "User=ci-vm-%i", "CapabilityBoundingSet=", "NoNewPrivileges=yes"}
    assert wanted <= set(unit.splitlines())


def test_the_units_say_what_the_design_rests_on() -> None:
    expected = [
        # A new ticket for every VM, and a new VM after every one.
        (
            "units/ci-vm@.service",
            ["Requires=ci-vm-ticket@%i.service", "Restart=always", "StartLimitIntervalSec=0"],
        ),
        # The console is the job's to flood.
        ("units/ci-vm@.service", ["LogRateLimitIntervalSec=30s", "LogRateLimitBurst=1000"]),
        (
            "units/ci-vm-ticket@.service",
            ["TimeoutStartSec=infinity", "ReadWritePaths=/run/ci-vm-tickets"],
        ),
        ("units/ci-vm-reap.service", ["ReadWritePaths=/run/ci-vm-tickets"]),
        # One job, then off; and what it printed reaches the server's journal.
        ("guest/ci-runner.service", ["ExecStopPost=+/usr/bin/systemctl --no-block poweroff"]),
        ("guest/ci-runner.service", ["StandardOutput=file:/dev/ttyS0", "LoadCredential=jitconfig"]),
    ]
    for unit, directives in expected:
        assert set(directives) <= set((VM / unit).read_text().splitlines()), unit


# ── The installer and the image ──────────────────────────────────────────


def _write_files(root: Path, deny: str, *extra: str) -> subprocess.CompletedProcess[str]:
    """Run the installer's `write_files` with every path under `root`."""
    functions = (VM / "install.sh").read_text().partition('\nORG=""')[0]
    fakes = root / "bin"
    fakes.mkdir(exist_ok=True)
    for name, body in {
        "systemctl": "",
        "systemd-tmpfiles": "",
        "ip": """echo '[{"addr_info": [{"local": "198.51.100.4", "prefixlen": 24}]}]'""",
        "openssl": "",
    }.items():
        (fakes / name).write_text(f"#!/bin/sh\n{body}\n")
        (fakes / name).chmod(0o755)
    for folder in ("settings", "tmpfiles"):
        (root / folder).mkdir(exist_ok=True)
    (root / "settings/deny").write_text(deny)
    (root / "key").write_text("key")
    # An administrator's shell may give what it writes to no one else.
    script = root / "write-files.sh"
    script.write_text(f"""umask 077
{functions}
HERE={VM} LIBEXEC={root}/libexec SETTINGS={root}/settings UNITS={root}/units
TMPFILES={root}/tmpfiles IMAGES={root}/images APP_KEY={root}/key
ORG=o APP_ID=1 LABEL=ci-vm ACCEL=kvm CPU=host SLOTS=1 EXTRA_DENIED=({" ".join(extra)})
write_files
""")
    # From a file, as the installer finds its own directory; `bash -c` has none to give.
    return subprocess.run(
        ["bash", str(script)],
        env={"PATH": f"{fakes}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )


def test_the_installer_closes_the_same_ranges_in_the_unit_and_in_the_settings(
    tmp_path: Path,
) -> None:
    # As someone may leave the file: a comment, and no newline at the end.
    deny = "# the lab\n203.0.113.0/24 # its public range"
    result = _write_files(tmp_path, deny, "192.0.2.0/24")
    assert result.returncode == 0, result.stderr
    drop_in = (tmp_path / "units/ci-vm@.service.d/network.conf").read_text()
    closed = re.findall(r"^IPAddressDeny=(.*)$", drop_in, re.MULTILINE)
    settings = (tmp_path / "settings/config").read_text()
    assert re.findall(r"^DENIED=(.*)$", settings, re.MULTILINE) == [" ".join(closed)]
    assert {
        "0.0.0.0/8",
        "127.0.0.0/8",
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",  # cloud metadata
        "::/0",
        "203.0.113.0/24",  # from the file
        "192.0.2.0/24",  # from --deny
        "198.51.100.0/24",  # the machine's own network
    } <= set(closed)
    # Kept for the next install.
    assert "192.0.2.0/24" in (tmp_path / "settings/deny").read_text().splitlines()


def test_the_vms_accounts_can_read_the_settings_and_not_the_key(tmp_path: Path) -> None:
    assert _write_files(tmp_path, "").returncode == 0
    settings = tmp_path / "settings"
    assert stat.S_IMODE((settings / "app-key.pem").stat().st_mode) == 0o600
    assert stat.S_IMODE((settings / "config").stat().st_mode) == 0o644
    assert stat.S_IMODE((tmp_path / "libexec/ci-vm").stat().st_mode) == 0o755
    assert stat.S_IMODE(settings.stat().st_mode) == 0o755


@pytest.mark.parametrize("line", ["203.0.113.5/24", "example", "2001:db8::/32"])
def test_the_installer_refuses_a_deny_file_it_cannot_read(tmp_path: Path, line: str) -> None:
    result = _write_files(tmp_path, f"203.0.113.0/24\n{line}\n")
    assert result.returncode == 1
    assert f"deny: {line} is not an IPv4 range" in result.stderr
    # Before it changed anything a slot reads.
    assert not (tmp_path / "settings/config").exists()


@pytest.mark.parametrize("cidr", ["10.0.0.1/8", "example", "2001:db8::/32"])
def test_the_installer_refuses_a_range_it_would_not_filter(cidr: str) -> None:
    result = subprocess.run(
        ["bash", str(VM / "install.sh"), "--deny", cidr],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 1
    assert "is not an IPv4 range" in result.stderr


def _install_image(root: Path) -> bool:
    """Run what root does after a build, with its paths under `root`."""
    unit = (VM / "units/ci-vm-image.service").read_text()
    steps = re.findall(r"^ExecStartPost=\+(.*)$", unit, re.MULTILINE)
    assert steps
    return all(
        subprocess.run(
            [word.replace("/var/lib/", f"{root}/") for word in step.split()],
            capture_output=True,
            check=False,
            umask=0o022,
        ).returncode
        == 0
        for step in steps
    )


@pytest.mark.skipif(sys.platform != "linux", reason="runs the unit's GNU commands")
def test_root_installs_only_an_image_that_is_a_file_of_the_builds_own(tmp_path: Path) -> None:
    built = tmp_path / "private/ci-vm-image/image.qcow2"
    installed = tmp_path / "ci-vm/image.qcow2"
    built.parent.mkdir(parents=True)
    installed.parent.mkdir()
    built.write_text("first")
    built.chmod(0o600)
    assert _install_image(tmp_path)
    assert installed.read_text() == "first"
    # The VMs' accounts read it.
    assert stat.S_IMODE(installed.stat().st_mode) == 0o644

    built.unlink()
    (tmp_path / "elsewhere").write_text("not an image")
    built.symlink_to(tmp_path / "elsewhere")
    assert not _install_image(tmp_path)
    assert installed.read_text() == "first" and not installed.is_symlink()

    # The next build replaces what the refused one left.
    built.unlink()
    built.write_text("second")
    assert _install_image(tmp_path)
    assert installed.read_text() == "second"


def test_the_image_holds_the_service_containers_ci_uses() -> None:
    # A job that has to pull one is at the mercy of Docker Hub's anonymous limit.
    jobs = yaml.safe_load((REPO_ROOT / ".github/workflows/ci.yml").read_text())["jobs"].values()
    used = {
        service["image"]
        for job in jobs
        if "outputs.general" in str(job.get("runs-on"))
        for service in (job.get("services") or {}).values()
    }
    held = re.search(r"^IMAGES=\((.*)\)$", (VM / "guest/setup.sh").read_text(), re.MULTILINE)
    assert held is not None
    assert used == set(held[1].split())
