"""Tests for the shared CI fleet's runner provisioning script.

The script prepares a machine that takes jobs from three repositories, under
runner accounts that have no sudo, so the cases that matter are what it puts on
the host, what it must leave alone (a running Docker daemon, a runner's group
until it restarts), and that its report names everything a machine still lacks.
Each case runs the real script against a temporary root, with the commands that
would change the host (apt, dpkg, docker, systemd, usermod, modprobe) and the
Kata installer faked on PATH and logging what they were asked to do. The
accounts are faked too (id, getent, chown, stat for who owns a runner
directory, the directories above it or the hook, and setpriv, which logs the
account it would run its command as and then runs it as the tester), so a case
means the same whoever runs it, root included.

The script also installs the runners' job-started hook, which keeps a fork's
pull request from running code on these machines. Its cases run the real hook
as the runner does, `bash -e <hook>`, against event payloads trimmed to what it
reads, and under a stand-in for the runner's worker process where it matters.
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import stat
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "deploy/ci-runner/provision.sh"
HOOK = REPO_ROOT / "deploy/ci-runner/job-started.sh"
#: Where the install puts the hook, and the line that names it in a runner's .env.
HOOK_PATH = "/usr/local/libexec/ci-runner/job-started.sh"
HOOK_LINE = f"ACTIONS_RUNNER_HOOK_JOB_STARTED={HOOK_PATH}"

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
    "chown",
    "setpriv",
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
case "$1 ${3:-}" in
  list-units*) cat "$FAKE_UNITS" ;;
  "show User") echo "${FAKE_UNIT_USER:-}" ;;
  "show WorkingDirectory") echo "${FAKE_UNIT_DIR:-}" ;;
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
printf '%s:x:1001:1001::%s/%s:/bin/bash\\n' "$2" "${FAKE_HOME_BASE:-/home}" "$2"
"""
# Who owns a path, from the test's map; the script asks only about runner
# directories and the hook's.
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
# Giving a file to root, or to a runner account, needs root.
FAKE_CHOWN = """#!/bin/sh
echo "chown $*" >> "$CALL_LOG"
"""
# Logs the account and groups it was asked for, and the command it runs, but
# runs that command as whoever runs the tests: only root could switch.
FAKE_SETPRIV = """#!/bin/sh
options=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --) shift; break ;;
    -*) options="$options $1"; shift ;;
    *) break ;;
  esac
done
echo "setpriv${options} -- $1" >> "$CALL_LOG"
exec "$@"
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
                if entry.name in names or os.path.lexists(link):
                    continue
                # Only what a shell would run from here: uv's installer leaves a file named `env`
                # to be sourced in ~/.local/bin, and linked it would hide /usr/bin/env.
                if entry.is_file() and os.access(entry.path, os.X_OK):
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
    #: The job-started hook installed and named in the runner's .env.
    hook: bool = False
    #: The working directory of the runner service in ``units``, if any.
    unit_dir: str = ""
    #: The account the runner service in ``units`` runs as; root if empty.
    unit_user: str = ""
    #: Where the accounts' homes are.
    home_base: str = "/home"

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
        self.runner = self.root / "home" / RUNNER / "actions-runner"
        self.runner.mkdir(parents=True)
        (self.runner / ".runner").write_text("{}")
        self.hook_file = self.root / HOOK_PATH.lstrip("/")
        self.owners = tmp / "owners"
        self.owners.write_text(f"{self.hook_file.parent}\troot\n{self.hook_file}\troot\n")
        # The runner account's home and runner, under root's alone above them.
        self.own(self.root, "root")
        self.own(self.root / "home", "root")
        self.own(self.runner.parent, RUNNER)
        self.own(self.runner, RUNNER)
        if self.hook:
            self.hook_file.parent.mkdir(parents=True)
            self.hook_file.parent.chmod(0o755)
            shutil.copyfile(HOOK, self.hook_file)
            self.hook_file.chmod(0o755)
            (self.runner / ".env").write_text(f"LANG=C.UTF-8\n{HOOK_LINE}\n")

        # A copy of the script and its hook, beside a stand-in for the Kata
        # installer it calls.
        repo = tmp / "repo"
        (repo / "deploy/ci-runner").mkdir(parents=True)
        (repo / "deploy/host").mkdir(parents=True)
        self.script = repo / "deploy/ci-runner/provision.sh"
        shutil.copy2(SCRIPT, self.script)
        shutil.copy2(HOOK, repo / "deploy/ci-runner/job-started.sh")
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
            ("chown", FAKE_CHOWN),
            ("setpriv", FAKE_SETPRIV),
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
            "FAKE_UNIT_DIR": self.unit_dir,
            "FAKE_UNIT_USER": self.unit_user,
            "FAKE_HOME_BASE": self.home_base,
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

    def own(self, path: Path, owner: str) -> None:
        """Give ``path`` to ``owner`` for the fake stat; root's are root's alone."""
        if owner == "root":
            path.chmod(0o755)
        others = [
            line
            for line in self.owners.read_text().splitlines()
            if line.split("\t")[0] != str(path)
        ]
        self.owners.write_text("".join(f"{line}\n" for line in [*others, f"{path}\t{owner}"]))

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


def _as_runner(calls: list[str]) -> int:
    """How many times the install ran a command as the runner account."""
    return calls.count(f"setpriv --reuid={RUNNER} --regid=1001 --init-groups -- env")


def _root_chowned_inside(calls: list[str], directory: Path) -> list[str]:
    """Every chown root ran on a path inside ``directory``."""
    return [call for call in calls if call.startswith("chown") and f"{directory}/" in call]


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
    host = Host(
        tmp_path,
        kvm=kvm,
        vsock=vsock,
        installed=installed,
        missing_commands=missing_commands,
        runner_groups=runner_groups,
        kata_check=kata_check,
        hook=True,
        # Its runner is a service of that account, which vouches for it.
        unit_user=RUNNER,
    )
    host.units.write_text("actions.runner.org.vm-1.service loaded active running Runner\n")
    return host


def test_a_provisioned_machine_reports_ready(tmp_path: Path) -> None:
    host = _provisioned(tmp_path)
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ready: this machine can take every job of the chameleon fleet" in result.stdout
    assert f"runner account {RUNNER} is in the docker group" in result.stdout
    assert f"job-started hook {HOOK_PATH}: as in this checkout, root's alone" in result.stdout
    assert f"runner {host.runner} names the job-started hook in its .env" in result.stdout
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
    result = host.run("--runner-user", RUNNER, "--min-free-gib", "0")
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
    # The hook, root's alone, and a .env for the runner that names it, which
    # the runner account writes itself, in the directory it controls.
    assert host.hook_file.read_bytes() == HOOK.read_bytes()
    assert stat.S_IMODE(host.hook_file.stat().st_mode) == 0o755
    assert stat.S_IMODE(host.hook_file.parent.stat().st_mode) == 0o755
    assert f"chown root:root {host.hook_file.parent}" in calls
    assert f"chown root:root {host.hook_file}" in calls
    env = host.runner / ".env"
    assert env.read_text() == f"{HOOK_LINE}\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o644
    assert _as_runner(calls) == 1
    assert not _root_chowned_inside(calls, host.runner)
    assert "a runner reads its .env only when it starts" in result.stderr
    assert calls.index("modprobe vhost_vsock") < calls.index("kata install")
    assert "modprobe vhost_net" in calls
    modules = host.root / "etc/modules-load.d/ci-runner-kata.conf"
    assert modules.read_text().splitlines()[1:] == ["vhost_vsock", "vhost_net"]
    # The install ends with the report, which now passes.
    assert calls[-1] == "kata --check"
    assert "ready: this machine can take every job" in result.stdout


def test_install_takes_docker_ces_own_plugins_where_docker_ce_is_installed(tmp_path: Path) -> None:
    host = Host(tmp_path, docker="docker-ce")
    result = host.run("--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    installs = host.installs()
    assert installs[-2:] == ["docker-buildx-plugin", "docker-compose-plugin"]
    # Ubuntu's plugin packages would conflict with Docker CE's files.
    assert not {"docker.io", "docker-buildx", "docker-compose-v2"} & set(installs)
    assert not [call for call in host.calls if call.startswith("usermod")]


def test_a_machine_whose_jobs_start_no_kata_vm_is_ready_without_it(tmp_path: Path) -> None:
    # The image of the throwaway VMs (deploy/ci-runner/vm), which have no KVM.
    host = Host(tmp_path, kvm=False)
    result = host.run("--no-kata", "--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "ready: this machine can take every job that starts no Kata VM" in result.stdout
    assert not [call for call in host.calls if call.startswith(("modprobe", "kata"))]
    assert "gh" in host.installs()


def test_install_leaves_kata_alone_on_a_machine_without_kvm(tmp_path: Path) -> None:
    host = Host(tmp_path, kvm=False)
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 1
    assert "skipping the Kata modules and runtime" in result.stderr
    assert "cannot start a Kata VM" in result.stdout
    assert "take the chameleon label off its runners" in result.stdout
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
    result = host.run("--runner-user", "ci-runner", "--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "usermod -aG docker ci-runner" in host.calls
    assert f"usermod -aG docker {RUNNER}" not in host.calls
    assert "usermod -aG docker root" not in host.calls
    assert "runner account root" not in result.stdout


def test_install_grants_docker_only_to_accounts_the_operator_vouched_for(tmp_path: Path) -> None:
    """A runner directory under /home proves nothing: any account can make one.

    The group makes an account root here, so only a --runner-user or a runner
    service's User= gets it. The report names the directory's owner instead,
    for the operator to name it if it really runs a runner.
    """
    host = Host(tmp_path, runner_groups="", unit_user="svc-runner")
    with host.groups.open("a") as groups:
        groups.write("svc-runner:svc-runner\n")
    host.units.write_text("actions.runner.org.vm-1.service loaded active running Runner\n")
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 1
    assert [call for call in host.calls if call.startswith("usermod")] == [
        "usermod -aG docker svc-runner"
    ]
    assert (
        f"PROBLEM: runner account {RUNNER} is not in the docker group, and was not named"
        in result.stdout
    )
    assert f"re-run the install with --runner-user {RUNNER}" in result.stdout
    assert "NOT READY: 1 problem(s) above." in result.stderr
    # Its runner still gets the hook, written as the account itself.
    assert (host.runner / ".env").read_text() == f"{HOOK_LINE}\n"
    assert _as_runner(host.calls) == 1


def test_the_report_names_an_unvouched_account_that_already_has_docker(tmp_path: Path) -> None:
    """An older install granted the group to any runner directory's owner.

    Such an account may have made the directory only to get root, so the report
    says how to vouch for it or take the group away, rather than calling it fine.
    """
    host = _provisioned(tmp_path)
    host.units.write_text("")
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 1
    assert (
        f"PROBLEM: runner account {RUNNER} is in the docker group but was not named"
        in result.stdout
    )
    assert f"gpasswd -d {RUNNER} docker" in result.stdout
    assert f"--runner-user {RUNNER}" in result.stdout


def test_install_warns_when_others_can_write_a_runner_accounts_directory(tmp_path: Path) -> None:
    host = Host(tmp_path)
    host.runner.chmod(0o777)
    result = host.run("--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"{host.runner} is writable by accounts other than {RUNNER}" in result.stderr
    # Still named, as the account itself.
    assert (host.runner / ".env").read_text() == f"{HOOK_LINE}\n"
    assert _as_runner(host.calls) == 1


@pytest.mark.parametrize(
    ("args", "message"),
    [
        (("--min-free-gib", "lots"), "--min-free-gib needs a whole number of GiB"),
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


# ── The job-started hook, as provisioned ────────────────────────────────────


def test_install_names_the_job_started_hook_once_and_keeps_the_rest_of_the_env(
    tmp_path: Path,
) -> None:
    host = Host(tmp_path)
    env = host.runner / ".env"
    env.write_text("LANG=C.UTF-8\nACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/cleanup.sh\nTZ=UTC\n")
    env.chmod(0o640)
    result = host.run("--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    # One line for the hook, last, where the runner reads the value that wins.
    assert env.read_text() == f"LANG=C.UTF-8\nTZ=UTC\n{HOOK_LINE}\n"
    assert stat.S_IMODE(env.stat().st_mode) == 0o640
    assert _as_runner(host.calls) == 1
    assert not _root_chowned_inside(host.calls, host.runner)
    assert "named another job-started hook, /opt/cleanup.sh" in result.stderr
    assert "restart them (./svc.sh stop && ./svc.sh start) once idle" in result.stderr

    # Again: the same file, and nothing for anyone to restart.
    before = env.stat()
    again = host.run("--runner-user", RUNNER, "--min-free-gib", "0")
    assert again.returncode == 0, again.stdout + again.stderr
    assert env.read_text() == f"LANG=C.UTF-8\nTZ=UTC\n{HOOK_LINE}\n"
    assert env.stat().st_ino == before.st_ino
    assert "job-started hook" not in again.stderr
    assert "installed the job-started hook" not in again.stdout


def test_install_names_the_hook_for_a_service_and_a_named_accounts_runners(
    tmp_path: Path,
) -> None:
    """Runners outside /home: a service's working directory, a named account's home."""
    host = Host(tmp_path, unit_dir="/opt/actions-runner", home_base="/srv")
    service = host.root / "opt/actions-runner"
    named = host.root / "srv/ci-runner/runners/actions-runner-2"
    for runner in (service, named):
        runner.mkdir(parents=True)
        (runner / ".runner").write_text("{}")
    # The service's directory is root's; the named account's home is its own.
    for path in (host.root / "opt", service, host.root / "srv"):
        host.own(path, "root")
    for path in (named.parents[1], named.parent, named):
        host.own(path, "ci-runner")
    host.units.write_text("actions.runner.org.vm-1.service loaded active running Runner\n")
    with host.groups.open("a") as groups:
        groups.write("ci-runner:ci-runner docker\n")
    result = host.run("--runner-user", "ci-runner", "--runner-user", RUNNER, "--min-free-gib", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    for runner in (host.runner, service, named):
        assert (runner / ".env").read_text() == f"{HOOK_LINE}\n", runner
        assert f"runner {runner} names the job-started hook in its .env" in result.stdout
    # Root writes only the .env of the runner root alone controls.
    assert f"chown --reference={service} {service}/.env." in "\n".join(host.calls)
    assert "setpriv --reuid=ci-runner --regid=1001 --init-groups -- env" in host.calls
    for runner in (host.runner, named):
        assert not _root_chowned_inside(host.calls, runner)


def test_install_writes_a_runner_accounts_env_only_as_that_account(tmp_path: Path) -> None:
    """Root never follows a path in a directory a runner account controls.

    Root making a temporary file there, then opening, chmodding and chowning it
    by name, would let the account swap in a symlink between two steps and have
    root write into, and give it, any file on the machine.
    """
    host = Host(tmp_path)
    env = host.runner / ".env"
    env.write_text("LANG=C.UTF-8\n")
    # A privilege drop that fails: root must not write the .env itself instead.
    _write_executable(host.bin / "setpriv", FAKE_SETPRIV.replace('exec "$@"', "exit 1"))
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 1
    assert _as_runner(host.calls) == 1
    assert env.read_text() == "LANG=C.UTF-8\n"
    assert sorted(path.name for path in host.runner.iterdir()) == [".env", ".runner"]
    assert not _root_chowned_inside(host.calls, host.runner)
    assert f"could not rewrite {env} as {RUNNER}" in result.stderr


@pytest.mark.parametrize("path", ["through a symlink", "in two accounts' directories"])
def test_install_leaves_alone_a_runner_no_single_account_controls(
    tmp_path: Path, path: str
) -> None:
    """Whoever could swap a directory on the path could redirect any write there."""
    host = Host(tmp_path)
    if path == "through a symlink":
        # An account points its "runner" at a directory only root may write to.
        target = host.root / "etc/cron.d"
        target.mkdir(parents=True)
        (target / ".runner").write_text("{}")
        host.own(host.root / "etc", "root")
        host.own(target, "root")
        home = host.root / "home/mallory"
        home.mkdir()
        host.own(home, "mallory")
        (home / "actions-runner").symlink_to(target)
        runner, written = home / "actions-runner", target
    else:
        host.own(host.runner.parent, "mallory")
        runner, written = host.runner, host.runner
    result = host.run("--min-free-gib", "0")
    assert result.returncode == 1
    assert f"no single account controls the path to {runner}" in result.stderr
    assert not (written / ".env").exists()
    assert not _root_chowned_inside(host.calls, written)
    # Nothing ran as the other account; only the fake machine's own runner,
    # where it alone controls the path, was written, as itself.
    assert not [call for call in host.calls if "mallory" in call]
    assert _as_runner(host.calls) == (runner != host.runner)


@pytest.mark.parametrize(
    ("env", "message"),
    [
        (None, "has no job-started hook: its .env does not set ACTIONS_RUNNER_HOOK_JOB_STARTED"),
        # The runner sets the lines in order, and an empty value unsets the hook.
        (f"{HOOK_LINE}\nACTIONS_RUNNER_HOOK_JOB_STARTED=\n", "has no job-started hook"),
        (
            f"{HOOK_LINE}\nACTIONS_RUNNER_HOOK_JOB_STARTED=/opt/cleanup.sh\n",
            f"names the job-started hook /opt/cleanup.sh, not {HOOK_PATH}",
        ),
    ],
)
def test_the_report_flags_a_runner_whose_env_does_not_name_the_hook(
    tmp_path: Path, env: str | None, message: str
) -> None:
    host = _provisioned(tmp_path)
    if env is None:
        (host.runner / ".env").unlink()
    else:
        (host.runner / ".env").write_text(env)
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 1
    assert f"PROBLEM: runner {host.runner} {message}" in result.stdout
    assert "NOT READY: 1 problem(s) above." in result.stderr
    assert host.calls == ["kata --check"]


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        ("missing", "is not installed"),
        ("stale", "differs from deploy/ci-runner/job-started.sh in this checkout"),
        ("writable", "or its directory is not root's alone"),
        ("not root's", "or its directory is not root's alone"),
    ],
)
def test_the_report_flags_a_hook_that_is_missing_stale_or_not_roots_alone(
    tmp_path: Path, damage: str, message: str
) -> None:
    host = _provisioned(tmp_path)
    if damage == "missing":
        host.hook_file.unlink()
    elif damage == "stale":
        host.hook_file.write_text(HOOK.read_text().replace("refuse", "allow"))
    elif damage == "writable":
        host.hook_file.parent.chmod(0o777)
    else:
        host.owners.write_text(
            host.owners.read_text().replace(
                f"{host.hook_file}\troot", f"{host.hook_file}\t{RUNNER}"
            )
        )
    result = host.run("--check", "--min-free-gib", "0")
    assert result.returncode == 1
    assert f"PROBLEM: the job-started hook {HOOK_PATH} {message}" in result.stdout
    assert "NOT READY: 1 problem(s) above." in result.stderr


# ── The job-started hook, as the runner runs it ─────────────────────────────

#: The repository a job belongs to, and a fork of it.
REPOSITORY = "example-org/cloud-agent"
UPSTREAM = {"id": 1, "full_name": REPOSITORY, "fork": False}
FORK = {"id": 2, "full_name": "contributor/cloud-agent", "fork": True}
REFUSED = "::error title=Job refused by this self-hosted runner::"
#: Found here, so that a case may give the hook a PATH without it.
BASH = shutil.which("bash") or "/bin/bash"

# Stands in for the runner's Runner.Worker, which starts the hook as its
# child: the hook looks for its parent under that name. Run directly, so that
# the kernel names the process after this file.
FAKE_WORKER = """#!/bin/sh
bash -e "$HOOK" &
wait "$!"
echo "$?" > "$HOOK_STATUS"
"""


def _pull_request(head: dict | None, base: dict | None = None) -> dict:
    """A pull_request* event's payload, trimmed to what the hook reads."""
    base = base or UPSTREAM
    return {
        "pull_request": {
            "head": {"ref": "topic", "repo": head},
            "base": {"ref": "dev", "repo": base},
        },
        "repository": base,
    }


def _workflow_run(head: dict | None) -> dict:
    """A workflow_run event's payload: a run of CI for a pull request from ``head``."""
    run = {"event": "pull_request", "head_branch": "dev", "head_repository": head}
    return {"workflow_run": {**run, "repository": UPSTREAM}, "repository": UPSTREAM}


def _job(tmp_path: Path, event: str | None, payload: object, **variables: str) -> dict[str, str]:
    """The variables the runner gives the hook, with the payload written where they say."""
    path = tmp_path / "event.json"
    if payload is not None:
        path.write_text(payload if isinstance(payload, str) else json.dumps(payload))
    env = {
        # The interpreter running the tests, for the hook's python3.
        "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}",
        "GITHUB_EVENT_PATH": str(path),
        "GITHUB_REPOSITORY": REPOSITORY,
    }
    if event is not None:
        env["GITHUB_EVENT_NAME"] = event
    return {**env, **variables}


def _job_started(
    tmp_path: Path, event: str | None, payload: object = None, **variables: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [BASH, "-e", str(HOOK)],
        env=_job(tmp_path, event, payload, **variables),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


@pytest.mark.parametrize(
    "event",
    ["pull_request", "pull_request_target"],
)
def test_the_hook_refuses_a_pull_request_from_a_fork(tmp_path: Path, event: str) -> None:
    result = _job_started(tmp_path, event, _pull_request(FORK))
    assert result.returncode == 1
    assert result.stdout.startswith(
        f"{REFUSED}The pull request comes from contributor/cloud-agent, not {REPOSITORY}. "
        "This runner takes no job for a pull request from another repository"
    )
    # Run by hand, as here, it has no worker to stop, and says so.
    assert "found no Runner.Worker parent to stop" in result.stdout


@pytest.mark.parametrize(
    ("event", "payload", "reason"),
    [
        (
            "pull_request",
            _pull_request(None),
            "The head repository of the pull request no longer exists",
        ),
        (
            "pull_request",
            _pull_request({**UPSTREAM, "id": 3}),
            "The head repository of the pull request is not its base repository",
        ),
        (
            "pull_request_target",
            _pull_request({**UPSTREAM, "fork": True}),
            "The head repository of the pull request is a fork",
        ),
        (
            "workflow_run",
            _workflow_run(FORK),
            f"The run that triggered this workflow comes from contributor/cloud-agent, not {REPOSITORY}",
        ),
        (
            "workflow_run",
            _workflow_run(None),
            "The head repository of the run that triggered this workflow no longer exists",
        ),
        # Only the characters GitHub allows in a name reach the log.
        (
            "pull_request",
            _pull_request({**FORK, "full_name": "evil/x\n::warning::y%0A"}),
            f"The pull request comes from evil/x???warning??y?0A, not {REPOSITORY}",
        ),
    ],
)
def test_the_hook_refuses_what_another_repository_started(
    tmp_path: Path, event: str, payload: dict, reason: str
) -> None:
    result = _job_started(tmp_path, event, payload)
    assert result.returncode == 1
    assert result.stdout.startswith(f"{REFUSED}{reason}. ")
    assert result.stdout.count("\n") == 2


@pytest.mark.parametrize(
    ("event", "payload", "variables", "reason"),
    [
        ("pull_request", None, {}, "Cannot read the event payload (FileNotFoundError)"),
        ("pull_request_review", "[]", {}, "The event payload is not a JSON object"),
        ("pull_request", {"action": "opened"}, {}, "The event payload names no pull request"),
        ("workflow_run", {"action": "completed"}, {}, "The event payload names no workflow run"),
        (
            "pull_request",
            _pull_request(UPSTREAM),
            {"GITHUB_REPOSITORY": ""},
            "The runner names no repository for this job",
        ),
        (None, {"ref": "refs/heads/dev"}, {}, "The runner names no event for this job"),
    ],
)
def test_the_hook_refuses_a_job_it_cannot_judge(
    tmp_path: Path, event: str | None, payload: object, variables: dict[str, str], reason: str
) -> None:
    result = _job_started(tmp_path, event, payload, **variables)
    assert result.returncode == 1
    assert result.stdout.startswith(f"{REFUSED}{reason}. ")


@pytest.mark.parametrize(
    "python3",
    [None, "#!/bin/sh\necho allow\nexit 1\n"],
    ids=["missing", "allowing, then failing"],
)
def test_the_hook_refuses_a_pull_request_without_a_verdict(
    tmp_path: Path, python3: str | None
) -> None:
    """Only an ``allow`` from a judge that ran to its end lets a pull request's job run."""
    tools = tmp_path / "tools"
    tools.mkdir()
    if python3 is not None:
        _write_executable(tools / "python3", python3)
    result = _job_started(tmp_path, "pull_request", _pull_request(UPSTREAM), PATH=str(tools))
    assert result.returncode == 1
    assert result.stdout.startswith(f"{REFUSED}This runner could not judge the event payload. ")


@pytest.mark.parametrize(
    ("event", "payload"),
    [
        ("push", {"ref": "refs/heads/dev", "repository": UPSTREAM}),
        # Events whose payload the hook does not need to read.
        ("push", None),
        ("issue_comment", "{not json"),
        # A branch of the repository itself.
        ("pull_request", _pull_request(UPSTREAM)),
        ("workflow_run", _workflow_run(UPSTREAM)),
        # GitHub's names ignore case.
        ("pull_request", _pull_request({**UPSTREAM, "full_name": "Example-Org/Cloud-Agent"})),
        # A repository that is itself a fork runs its own branches' pull requests.
        ("pull_request", _pull_request({**UPSTREAM, "fork": True}, {**UPSTREAM, "fork": True})),
    ],
)
def test_the_hook_lets_every_other_job_run(tmp_path: Path, event: str, payload: object) -> None:
    result = _job_started(tmp_path, event, payload)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout == result.stderr == ""


@pytest.mark.parametrize(
    ("refused", "payload"), [(True, _pull_request(FORK)), (False, _pull_request(UPSTREAM))]
)
def test_a_refusal_kills_the_runner_worker_before_any_later_step(
    tmp_path: Path, refused: bool, payload: dict
) -> None:
    """A failed hook fails its job, but the worker would still run `if: always()` steps."""
    worker = tmp_path / "bin/Runner.Worker"
    worker.parent.mkdir()
    _write_executable(worker, FAKE_WORKER)
    # The hook gives a real worker 3s to report the refusal; this one reports nothing.
    _write_executable(worker.parent / "sleep", "#!/bin/sh\nexit 0\n")
    status = tmp_path / "hook-status"
    env = _job(tmp_path, "pull_request", payload, HOOK=str(HOOK), HOOK_STATUS=str(status))
    env["PATH"] = f"{worker.parent}{os.pathsep}{env['PATH']}"
    result = subprocess.run(
        [str(worker)], env=env, capture_output=True, text=True, timeout=30, check=False
    )
    if refused:
        assert result.returncode == -signal.SIGKILL
        assert result.stdout.startswith(REFUSED)
        assert "found no Runner.Worker" not in result.stdout
        assert not status.exists()
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert status.read_text() == "0\n"
