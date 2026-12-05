"""Tests for the shared CI fleet's runner provisioning script.

The script prepares a machine that takes jobs from three repositories, under
runner accounts that have no sudo, so the cases that matter are what it puts on
the host, what it must leave alone (a running Docker daemon, a runner's group
until it restarts), and that its report names everything a machine still lacks.
Each case runs the real script against a temporary root, with the commands that
would change the host (apt, dpkg, docker, systemd, usermod, modprobe) and the
Kata installer faked on PATH and logging what they were asked to do. The
accounts are faked too (id, getent, and stat for who owns a runner directory),
so a case means the same whoever runs it, root included.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "deploy/ci-runner/provision.sh"

#: What the report looks for on PATH, and what the fakes stand in for. None of
#: them may leak in from the machine running the tests.
JOB_COMMANDS = (
    "git",
    "ssh",
    "make",
    "python3",
    "gcc",
    "pkg-config",
    "curl",
    "gpg",
    "jq",
    "unzip",
    "xz",
    "zstd",
    "tar",
    "gh",
)
FAKED = (
    "apt-get",
    "apt-cache",
    "dpkg-query",
    "docker",
    "systemctl",
    "usermod",
    "modprobe",
    "uname",
    "id",
    "getent",
    "stat",
)
#: Ubuntu 24.04's t64 renames among Chromium's libraries.
T64 = (
    "libasound2t64",
    "libatk-bridge2.0-0t64",
    "libatk1.0-0t64",
    "libatspi2.0-0t64",
    "libcups2t64",
    "libglib2.0-0t64",
)
CHROMIUM = (
    "libasound2",
    "libatk-bridge2.0-0",
    "libatk1.0-0",
    "libatspi2.0-0",
    "libcairo2",
    "libcups2",
    "libdbus-1-3",
    "libdrm2",
    "libgbm1",
    "libglib2.0-0",
    "libnspr4",
    "libnss3",
    "libpango-1.0-0",
    "libwayland-client0",
    "libx11-6",
    "libxcb1",
    "libxcomposite1",
    "libxdamage1",
    "libxext6",
    "libxfixes3",
    "libxkbcommon0",
    "libxrandr2",
    "xvfb",
    "fonts-noto-color-emoji",
    "fonts-unifont",
    "libfontconfig1",
    "libfreetype6",
    "xfonts-cyrillic",
    "xfonts-scalable",
    "fonts-liberation",
    "fonts-ipafont-gothic",
    "fonts-wqy-zenhei",
    "fonts-tlwg-loma-otf",
    "fonts-freefont-ttf",
)
#: The runner account the fake machine has: never the user running the tests,
#: who may be root, which the script leaves out (root reaches Docker without
#: the group).
RUNNER = "fleet-runner"

FAKE_APT_GET = """#!/bin/sh
echo "apt-get $*" >> "$CALL_LOG"
[ "${1:-}" = install ] || [ "${1:-}" = update ] || exit 1
[ "$1" = install ] || exit 0
shift
for arg in "$@"; do
  case "$arg" in
    -*) ;;
    *)
      echo "$arg" >> "$FAKE_INSTALLED"
      case "$arg" in
        docker.io|docker-ce) cp "$FAKE_DOCKER_TEMPLATE" "$FAKE_BIN/docker" ;;
      esac
      ;;
  esac
done
"""
FAKE_APT_CACHE = """#!/bin/sh
[ "$1" = show ] && grep -qx -- "$2" "$FAKE_KNOWN" && exit 0
exit 100
"""
FAKE_DPKG_QUERY = """#!/bin/sh
[ "$1" = -s ] || exit 2
if ! grep -qx -- "$2" "$FAKE_INSTALLED"; then
  echo "dpkg-query: package '$2' is not installed" >&2
  exit 1
fi
printf 'Package: %s\\nStatus: install ok installed\\nPriority: optional\\n' "$2"
"""
FAKE_DOCKER = """#!/bin/sh
case "$1 ${2:-}" in
  "version -f") echo "${FAKE_DOCKER_VERSION:-27.5.1}" ;;
  "buildx version") grep -qx -e docker-buildx -e docker-buildx-plugin "$FAKE_INSTALLED" ;;
  "compose version") grep -qx -e docker-compose-v2 -e docker-compose-plugin "$FAKE_INSTALLED" ;;
  "info -f") echo /var/lib/docker ;;
  "system df") echo "TYPE TOTAL ACTIVE SIZE RECLAIMABLE" ;;
  *) exit 1 ;;
esac
"""
FAKE_SYSTEMCTL = """#!/bin/sh
case "$1" in
  list-units) cat "$FAKE_UNITS" ;;
  show) echo "${FAKE_UNIT_USER:-}" ;;
  *) echo "systemctl $*" >> "$CALL_LOG" ;;
esac
"""
FAKE_ID = """#!/bin/sh
case "$1" in
  -u) echo "${FAKE_UID:-0}" ;;
  -un) echo tester ;;
  -nG) sed -n "s/^$2://p" "$FAKE_GROUPS" ;;
  *) grep -q "^$1:" "$FAKE_GROUPS" ;;
esac
"""
FAKE_GETENT = """#!/bin/sh
[ "$1" = passwd ] && grep -q "^$2:" "$FAKE_GROUPS" || exit 2
printf '%s:x:1001:1001::/home/%s:/bin/bash\\n' "$2" "$2"
"""
# Who owns a path, from the test's map; the script asks only about runner
# directories.
FAKE_STAT = """#!/bin/sh
[ "$#" -eq 3 ] && [ "$1" = -c ] && [ "$2" = %U ] || exit 2
STAT_PATH="$3" awk -F '\\t' '
  $1 == ENVIRON["STAT_PATH"] { print $2; found = 1 }
  END { exit(found ? 0 : 1) }
' "$FAKE_OWNERS"
"""
FAKE_USERMOD = """#!/bin/sh
echo "usermod $*" >> "$CALL_LOG"
for user; do :; done
sed -i "s/^$user:\\(.*\\)$/$user:\\1 docker/" "$FAKE_GROUPS"
"""
FAKE_MODPROBE = """#!/bin/sh
echo "modprobe $*" >> "$CALL_LOG"
"""
FAKE_UNAME = """#!/bin/sh
case "$1" in
  -m) echo "${FAKE_MACHINE:-x86_64}" ;;
  *) echo Linux ;;
esac
"""
FAKE_KATA_SETUP = """#!/bin/sh
echo "kata ${1:-install}" >> "$CALL_LOG"
[ "${1:-}" = --check ] && exit "${FAKE_KATA_CHECK:-0}"
exit 0
"""


def _write_executable(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


def _path_without(tmp_path: Path, names: set[str]) -> str:
    """This machine's PATH, minus every command the fakes stand in for."""
    mirror = tmp_path / "host-path"
    mirror.mkdir()
    for directory in os.environ["PATH"].split(os.pathsep):
        if not os.path.isdir(directory):
            continue
        with os.scandir(directory) as entries:
            for entry in entries:
                link = mirror / entry.name
                if entry.name not in names and not os.path.lexists(link):
                    link.symlink_to(os.path.abspath(entry.path))
    return str(mirror)


@dataclass
class Host:
    """A machine for the script to provision, described by its fakes' files."""

    tmp_path: Path
    release: str = 'ID=ubuntu\nVERSION_ID="24.04"\nPRETTY_NAME="Ubuntu 24.04.3 LTS"\n'
    kvm: bool = True
    vsock: bool = True
    docker: str | None = "docker.io"
    installed: list[str] = field(default_factory=list)
    missing_commands: tuple[str, ...] = ()
    runner_groups: str = "docker"
    kata_check: int = 0
    machine: str = "x86_64"
    uid: int = 0

    def __post_init__(self) -> None:
        tmp = self.tmp_path
        self.root = tmp / "root"
        (self.root / "etc").mkdir(parents=True)
        (self.root / "etc/os-release").write_text(self.release)
        (self.root / "dev").mkdir()
        if self.kvm:
            (self.root / "dev/kvm").write_text("")
        if self.vsock:
            (self.root / "dev/vhost-vsock").write_text("")
        (self.root / "var/lib/docker").mkdir(parents=True)
        runner = self.root / "home" / RUNNER / "actions-runner"
        runner.mkdir(parents=True)
        (runner / ".runner").write_text("{}")
        self.owners = tmp / "owners"
        self.owners.write_text(f"{runner}\t{RUNNER}\n")

        # A copy of the script, beside a stand-in for the Kata installer it calls.
        repo = tmp / "repo"
        (repo / "deploy/ci-runner").mkdir(parents=True)
        (repo / "deploy/host").mkdir(parents=True)
        self.script = repo / "deploy/ci-runner/provision.sh"
        shutil.copy2(SCRIPT, self.script)
        _write_executable(repo / "deploy/host/setup_kata_runtime.sh", FAKE_KATA_SETUP)

        self.bin = tmp / "bin"
        self.bin.mkdir()
        for name, body in (
            ("apt-get", FAKE_APT_GET),
            ("apt-cache", FAKE_APT_CACHE),
            ("dpkg-query", FAKE_DPKG_QUERY),
            ("systemctl", FAKE_SYSTEMCTL),
            ("id", FAKE_ID),
            ("getent", FAKE_GETENT),
            ("stat", FAKE_STAT),
            ("usermod", FAKE_USERMOD),
            ("modprobe", FAKE_MODPROBE),
            ("uname", FAKE_UNAME),
        ):
            _write_executable(self.bin / name, body)
        for name in JOB_COMMANDS:
            if name not in self.missing_commands:
                _write_executable(self.bin / name, "#!/bin/sh\nexit 0\n")
        self.docker_template = tmp / "docker-template"
        _write_executable(self.docker_template, FAKE_DOCKER)
        if self.docker:
            shutil.copy2(self.docker_template, self.bin / "docker")

        self.call_log = tmp / "calls.log"
        self.call_log.write_text("")
        self.installed_file = tmp / "installed"
        packages = list(self.installed)
        if self.docker:
            packages.append(self.docker)
        self.installed_file.write_text("".join(f"{p}\n" for p in packages))
        self.known = tmp / "known"
        self.known.write_text("".join(f"{p}\n" for p in T64))
        self.groups = tmp / "groups"
        self.groups.write_text(f"{RUNNER}:{RUNNER} {self.runner_groups}\n")
        self.units = tmp / "units"
        self.units.write_text("")
        self.path = f"{self.bin}{os.pathsep}{_path_without(tmp, set(JOB_COMMANDS) | set(FAKED))}"

    def run(self, *args: str) -> subprocess.CompletedProcess[str]:
        env = {
            "PATH": self.path,
            "HOME": str(self.tmp_path),
            "CI_RUNNER_ROOT": str(self.root),
            "CALL_LOG": str(self.call_log),
            "FAKE_BIN": str(self.bin),
            "FAKE_DOCKER_TEMPLATE": str(self.docker_template),
            "FAKE_INSTALLED": str(self.installed_file),
            "FAKE_KNOWN": str(self.known),
            "FAKE_GROUPS": str(self.groups),
            "FAKE_OWNERS": str(self.owners),
            "FAKE_UNITS": str(self.units),
            "FAKE_UID": str(self.uid),
            "FAKE_MACHINE": self.machine,
            "FAKE_KATA_CHECK": str(self.kata_check),
        }
        return subprocess.run(
            ["bash", str(self.script), *args],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    @property
    def calls(self) -> list[str]:
        return self.call_log.read_text().splitlines()

    def installs(self) -> list[str]:
        """Every package an ``apt-get install`` was asked for, in order."""
        return [
            word
            for call in self.calls
            if call.startswith("apt-get install")
            for word in call.split()[2:]
            if not word.startswith("-")
        ]


def _resolved(name: str) -> str:
    """The name Ubuntu 24.04 gives a Chromium package."""
    return f"{name}t64" if f"{name}t64" in T64 else name


def _provisioned(
    tmp_path: Path,
    *,
    kvm: bool = True,
    vsock: bool = True,
    missing_commands: tuple[str, ...] = (),
    runner_groups: str = "docker",
    kata_check: int = 0,
) -> Host:
    """A machine that already has everything, unless an argument takes it away."""
    installed = [_resolved(name) for name in CHROMIUM] + ["docker-buildx", "docker-compose-v2"]
    return Host(
        tmp_path,
        kvm=kvm,
        vsock=vsock,
        installed=installed,
        missing_commands=missing_commands,
        runner_groups=runner_groups,
        kata_check=kata_check,
    )


def test_a_provisioned_machine_reports_ready(tmp_path: Path) -> None:
    host = _provisioned(tmp_path)
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ready: this machine can take every job of the chameleon fleet" in result.stdout
    assert f"runner account {RUNNER} is in the docker group" in result.stdout
    assert "kata --check" in host.calls


def test_the_report_names_everything_a_machine_lacks_and_changes_nothing(tmp_path: Path) -> None:
    host = _provisioned(tmp_path, missing_commands=("gh", "zstd"), runner_groups="")
    host.installed_file.write_text(
        "".join(
            f"{p}\n"
            for p in host.installed_file.read_text().split()
            if p not in {"libasound2t64", "docker-buildx"}
        )
    )
    result = host.run("--check", "--min-free-gib", "999999999")
    assert result.returncode == 1
    out = result.stdout
    assert "commands jobs run: zstd gh" in out
    assert "Chromium runtime packages: libasound2t64" in out
    assert "the docker buildx plugin" in out
    assert f"runner account {RUNNER} is not in the docker group" in out
    assert "GiB free of" in out and "jobs need 999999999" in out
    assert "NOT READY: 5 problem(s) above." in result.stderr
    # A report: nothing was installed, loaded, granted or started.
    assert host.calls == ["kata --check"]


def test_a_machine_without_kvm_is_told_it_cannot_run_the_kata_check(tmp_path: Path) -> None:
    host = _provisioned(tmp_path, kvm=False)
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 1
    assert "cannot start a Kata VM" in result.stdout
    assert "take the chameleon label off its runners" in result.stdout
    assert "kata --check" not in host.calls


def test_a_kata_install_that_does_not_pass_its_own_check_is_reported(tmp_path: Path) -> None:
    host = _provisioned(tmp_path, kata_check=1, vsock=False)
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 1
    assert "vhost-vsock: load vhost_vsock" in result.stdout
    assert "Kata at the version deploy/host/setup_kata_runtime.sh pins" in result.stdout


def test_install_needs_root_and_changes_nothing_without_it(tmp_path: Path) -> None:
    host = Host(tmp_path, uid=1000)
    result = host.run()
    assert result.returncode == 1
    assert "installing needs root: re-run with sudo" in result.stderr
    assert host.calls == []


@pytest.mark.parametrize(
    ("release", "machine", "message"),
    [
        ('ID=debian\nVERSION_ID="12"\n', "x86_64", "this is debian, not Ubuntu"),
        ('ID=ubuntu\nVERSION_ID="20.04"\n', "x86_64", "the fleet needs 22.04 or later"),
        ('ID=ubuntu\nVERSION_ID="24.04"\n', "aarch64", "the fleet and its Kata pin are x86_64"),
    ],
)
def test_install_refuses_a_machine_the_fleet_cannot_use(
    tmp_path: Path, release: str, machine: str, message: str
) -> None:
    host = Host(tmp_path, release=release, machine=machine)
    result = host.run()
    assert result.returncode == 1
    assert message in result.stderr
    assert host.calls == []


def test_install_provisions_a_bare_machine_from_ubuntus_archive(tmp_path: Path) -> None:
    host = Host(tmp_path, docker=None, runner_groups="")
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr

    installs = host.installs()
    # The job tools, and Chromium's libraries by this release's names.
    for package in ("git", "make", "python3", "gh", "zstd", "build-essential"):
        assert package in installs
    assert "libasound2t64" in installs and "libasound2" not in installs
    assert "libwayland-client0" in installs
    # Docker and its plugins come from Ubuntu's archive, never Docker CE's.
    assert installs[-3:] == ["docker.io", "docker-buildx", "docker-compose-v2"]
    assert "docker-ce" not in installs

    calls = host.calls
    assert calls[0] == "apt-get update -q"
    # Enabled and started, never restarted: jobs may be running.
    assert "systemctl enable --now docker" in calls
    assert not [call for call in calls if "restart" in call or "stop" in call]
    assert f"usermod -aG docker {RUNNER}" in calls
    assert "restart their runners" in result.stderr
    assert calls.index("modprobe vhost_vsock") < calls.index("kata install")
    assert "modprobe vhost_net" in calls
    modules = host.root / "etc/modules-load.d/ci-runner-kata.conf"
    assert modules.read_text().splitlines()[1:] == ["vhost_vsock", "vhost_net"]
    # The install ends with the report, which now passes.
    assert calls[-1] == "kata --check"
    assert "ready: this machine can take every job" in result.stdout


def test_install_takes_docker_ces_own_plugins_where_docker_ce_is_installed(tmp_path: Path) -> None:
    host = Host(tmp_path, docker="docker-ce")
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    installs = host.installs()
    assert installs[-2:] == ["docker-buildx-plugin", "docker-compose-plugin"]
    # Ubuntu's plugin packages would conflict with Docker CE's files.
    assert not {"docker.io", "docker-buildx", "docker-compose-v2"} & set(installs)
    assert not [call for call in host.calls if call.startswith("usermod")]


def test_install_leaves_kata_alone_on_a_machine_without_kvm(tmp_path: Path) -> None:
    host = Host(tmp_path, kvm=False)
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 1
    assert "skipping the Kata modules and runtime" in result.stderr
    assert "cannot start a Kata VM" in result.stdout
    calls = host.calls
    assert not [call for call in calls if call.startswith(("modprobe", "kata"))]
    assert not (host.root / "etc/modules-load.d").exists()
    # Everything else is still installed.
    assert "gh" in host.installs()


def test_install_grants_docker_to_a_named_runner_account(tmp_path: Path) -> None:
    host = Host(tmp_path)
    with host.groups.open("a") as groups:
        groups.write("ci-runner:ci-runner\nroot:root\n")
    # A runner service started without a User= runs as root, which needs no group.
    host.units.write_text("actions.runner.org.vm-1.service loaded active running Runner\n")
    result = host.run("--runner-user", "ci-runner", "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usermod -aG docker ci-runner" in host.calls
    assert f"usermod -aG docker {RUNNER}" not in host.calls
    assert "usermod -aG docker root" not in host.calls
    assert "runner account root" not in result.stdout


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--min-free-gib", "lots"), "--min-free-gib needs a whole number of GiB"),
        (("--runner-user",), "--runner-user needs an account name"),
        (("--reinstall",), "unknown argument '--reinstall'"),
    ],
)
def test_bad_arguments_are_refused_before_anything_runs(
    tmp_path: Path, args: tuple[str, ...], message: str
) -> None:
    host = Host(tmp_path)
    result = host.run(*args)
    assert result.returncode == 1
    assert message in result.stderr
    assert host.calls == []


def test_help_prints_the_header_and_nothing_of_the_code() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), "--help"], capture_output=True, text=True, check=True, timeout=30
    )
    assert result.stdout.startswith("#\n# Provision a machine of the shared self-hosted CI fleet")
    assert "CI_RUNNER_ROOT" in result.stdout
    assert "set -Eeuo pipefail" not in result.stdout
