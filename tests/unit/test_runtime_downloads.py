"""A host downloads an updated agent CLI, checks it, and copies it into a chat."""

from __future__ import annotations

import errno
import hashlib
import io
import json
import logging
import re
import shlex
import subprocess
import tarfile
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any, ClassVar

import pytest
from tests.support.runner_fakes import NoRuntimeDownloads
from tests.unit.test_runner_host_service import (
    FakeHeartbeat,
    _qualifications,
    _qualified_backend,
    service as service,
)

from cloud_agent_host.cli_versions import runtime_downloads
from cloud_agent_host.cli_versions.runtime_downloads import RuntimeDownloads
from cloud_agent_host.cli_versions.runtime_probe import ContainerBounds, ProbeResult
from cloud_agent_host.container import runtime_images
from cloud_agent_host.container.chat_sandbox_models import (
    CHAT_NAMESPACE_LABEL,
    CHAT_RUNTIME_LABEL,
    CHAT_RUNTIME_VERSION_LABEL,
    checkpoint_image_reference,
)
from cloud_agent_host.container.runtime_images import (
    by_runtime,
    discover,
    image_ref,
    repository,
    short_id,
)
from cloud_agent_host.container.sandbox import RUNTIME_VERSION_LABEL_PREFIX
from cloud_agent_host.member_setup import runtime_install, tree_copy
from cloud_agent_host.service import host_service, runner_stop
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.runtime_catalog import runtime_release

if TYPE_CHECKING:
    from collections.abc import Callable

    from cloud_agent_shared.runtime_downloads import DownloadTarget

NAMESPACE = "freeinference-cloud-agent-sandbox-staging"
IMAGE = "freeinference-cloud-agent-job:staging"
BASE = "sha256:" + "ab12" * 16
OLD_BASE = "sha256:" + "cd34" * 16
NONCE = "0123456789abcdef0123456789abcdef"
BEFORE = "2026-10-15T00:00:00Z"
#: A namespace that reads the same as this one once folded.
NEIGHBOUR = NAMESPACE.replace("-", "_")
#: Docker's grammar for a repository name of one path component.
DOCKER_REPOSITORY = re.compile(r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*")


def _target(version: str = "2.1.300", nonce: str = NONCE, runtime: str = "claude-code"):
    return {"runtime": runtime, "version": version, "before": BEFORE, "nonce": nonce}


def _kept_labels(version: str, namespace: str = NAMESPACE) -> dict[str, str]:
    """What a kept claude-code ``version``, and its candidate, are labelled (``_keep_tree``)."""
    return {
        runtime_images.WORK_LABEL: "",
        runtime_images.NAMESPACE_LABEL: namespace,
        runtime_images.RUNTIME_LABEL: "claude-code",
        runtime_images.VERSION_LABEL: version,
    }


class FakeDocker:
    """Just enough of the Docker CLI for one install, recording every call."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.images: dict[str, str] = {IMAGE: BASE}
        self.fetch_exit = 0
        self.fetch_output = "added 2 packages in 2s"
        self.scripts_output = "2.1.300 (Claude Code)\n"
        self.scripts_stderr = ""
        self.scripts_exit = 0
        #: Refuse to create a container from a committed image, as a full disk does.
        self.refuse_committed_create = False
        #: Every image ``commit`` made, tagged or not, in order.
        self.committed: list[str] = []
        #: Every image ID ``rmi`` deleted.
        self.deleted: set[str] = set()
        self.containers: dict[str, list[str]] = {}
        self.leftover_containers: list[str] = []
        #: Labels by container and by image ID, inherited the way Docker does:
        #: a container takes its image's, under its own ``--label``; ``commit``
        #: takes the container's, under its ``--change LABEL``.
        self.labels: dict[str, dict[str, str]] = {}
        self.removed: set[str] = set()
        #: Refs ``rmi`` refuses, as Docker does an image a container uses…
        self.refuse_rmi: set[str] = set()
        #: …and refs it never answers for.
        self.hang_rmi: set[str] = set()
        #: What ``ps`` exits with; not 0 is a daemon that cannot answer.
        self.ps_exit = 0
        #: The CPUs ``info`` counts, as Docker does before it refuses a
        #: ``--cpus`` above them, and what ``info`` exits with.
        self.ncpu = 8
        self.info_exit = 0
        #: The sandbox image's architecture, as Docker names it.
        self.architecture = "amd64"
        #: What listing this deployment's downloaded versions exits with.
        self.held_ls_exit = 0
        #: The daemon's clock, in seconds, and when each container was made,
        #: from which image: ``rmi`` refuses an image a container still uses,
        #: and ``container prune --filter until=`` goes by the age.
        self.now = 0.0
        self.created: dict[str, float] = {}
        self.made_from: dict[str, str] = {}

    def __call__(self, argv: list[str], **_kwargs: Any) -> SimpleNamespace:
        args = argv[1:]
        self.calls.append(args)
        verb = args[0]
        if args[:4] == ["image", "inspect", "--format", "{{.Architecture}}"]:
            return self._done(f"{self.architecture}\n")
        if args[:3] == ["image", "inspect", "--format"]:
            # ``{{json .Config.Labels}}`` of each image named.
            return self._done("\n".join(json.dumps(self.labels.get(i)) for i in args[4:]))
        if args[:2] == ["image", "inspect"]:
            found = self.images.get(args[2])
            return self._done(found or "", 0 if found else 1)
        if args[:2] == ["image", "ls"]:
            wanted = self._wanted(args)
            if "--quiet" in args:
                tagged = set(self.images.values())
                # Docker 29 lists an image without a tag only when asked.
                untagged = set(self.committed) - tagged - self.deleted
                found = {
                    image
                    for image in (untagged if "dangling=true" in args else tagged)
                    if all(self._matches(self.labels.get(image, {}), label) for label in wanted)
                }
                return self._done("\n".join(sorted(found)))
            if args[2] == "--filter" and self.held_ls_exit:
                return self._done("", self.held_ls_exit, "Cannot connect to the Docker daemon")
            # Each tag of every image with the labels named, in the one
            # repository named if there is one: the label decides, not the name.
            named = None if args[2].startswith("--") else args[2]
            refs = [
                ref
                for ref, image in self.images.items()
                if named in (None, ref.rpartition(":")[0])
                and all(self._matches(self.labels.get(image, {}), label) for label in wanted)
            ]
            return self._done("\n".join(refs))
        if args == ["info", "--format", "{{.NCPU}}"]:
            if self.info_exit:
                return self._done("", self.info_exit, "Cannot connect to the Docker daemon")
            return self._done(f"{self.ncpu}\n")
        if verb == "create":
            if self.refuse_committed_create and any(arg in self.committed for arg in args):
                return self._done("", 1, "Error response from daemon: no space left on device")
            container = f"c{len(self.containers)}"
            self.containers[container] = args
            image = args[args.index("--entrypoint") + 2]
            self.labels[container] = {
                **self.labels.get(self.images.get(image, image), {}),
                **self._pairs(args, "--label"),
            }
            self.created[container] = self.now
            self.made_from[container] = image
            return self._done(container)
        if verb == "start":
            created = self.containers[args[-1]]
            if "none" not in created:
                return self._done(self.fetch_output, self.fetch_exit)
            return self._done(self.scripts_output, self.scripts_exit, self.scripts_stderr)
        if verb == "commit":
            ref = args[-1] if ":" in args[-1] else None
            image = "sha256:" + f"{len(self.calls):064x}"
            self.committed.append(image)
            self.labels[image] = {
                **self.labels.get(args[-2] if ref else args[-1], {}),
                **self._pairs(args, "--change", "LABEL "),
            }
            if ref:
                self.images[ref] = image
            return self._done(image)
        if verb == "tag":
            self.images[args[2]] = self.images[args[1]]
            return self._done("")
        if verb == "rmi":
            if args[1] in self.hang_rmi:
                raise subprocess.TimeoutExpired(argv, 120)
            in_use = any(
                self.made_from.get(container) == args[1]
                for container in self.containers
                if container not in self.removed
            )
            if in_use or args[1] in self.refuse_rmi:
                return self._done("", 1, "conflict: unable to remove repository reference")
            # By ID or by tag; the image goes with its last tag.
            image = self.images.pop(args[1], args[1])
            if image not in self.images.values():
                self.deleted.add(image)
            return self._done("")
        if verb == "rm":
            self.removed.add(args[-1])
            return self._done("")
        if args[:2] == ["container", "prune"]:
            # Every container not running, which a never-started one is not,
            # with the labels named, made before ``until`` ago.
            wanted = self._wanted(args)
            (until,) = (arg.removeprefix("until=") for arg in args if arg.startswith("until="))
            age = sum(
                int(count) * {"h": 3600, "m": 60, "s": 1}[unit]
                for count, unit in re.findall(r"(\d+)([hms])", until)
            )
            pruned = [
                container
                for container in self.containers
                if container not in self.removed
                and self.created.get(container, 0.0) <= self.now - age
                and all(self._matches(self.labels[container], label) for label in wanted)
            ]
            self.removed.update(pruned)
            return self._done("Deleted Containers:\n" + "\n".join(pruned))
        if verb == "ps":
            if self.ps_exit:
                return self._done("", self.ps_exit, "Cannot connect to the Docker daemon")
            wanted = self._wanted(args)
            live = [
                container
                for container in self.containers
                if container not in self.removed
                and all(self._matches(self.labels[container], label) for label in wanted)
            ]
            if "--format" in args:
                template = args[args.index("--format") + 1]
                return self._done(
                    "\n".join(self._render(template, self.labels[container]) for container in live)
                )
            return self._done("\n".join([*self.leftover_containers, *live]))
        return self._done("")

    @staticmethod
    def _wanted(args: list[str]) -> list[str]:
        """The ``label=`` filters a call names."""
        return [arg.removeprefix("label=") for arg in args if arg.startswith("label=")]

    @staticmethod
    def _render(template: str, labels: dict[str, str]) -> str:
        """One ``ps --format`` line: each ``{{.Label "KEY"}}`` is that label's value."""
        return re.sub(
            r'\{\{\.Label "([^"]+)"\}\}', lambda found: labels.get(found[1], ""), template
        )

    @staticmethod
    def _pairs(args: list[str], flag: str, prefix: str = "") -> dict[str, str]:
        """``KEY=VALUE`` after each ``flag`` whose value starts with ``prefix``."""
        pairs: dict[str, str] = {}
        for at, arg in enumerate(args[:-1]):
            if arg == flag and args[at + 1].startswith(prefix):
                key, _, value = args[at + 1].removeprefix(prefix).partition("=")
                pairs[key] = value
        return pairs

    @staticmethod
    def _matches(labels: dict[str, str], wanted: str) -> bool:
        """Docker's ``label=`` filter: ``KEY`` is present, ``KEY=VALUE`` equal."""
        key, equals, value = wanted.partition("=")
        return key in labels and (not equals or labels[key] == value)

    @staticmethod
    def _done(stdout: str, code: int = 0, stderr: str = "") -> SimpleNamespace:
        return SimpleNamespace(returncode=code, stdout=stdout, stderr=stderr)

    def ran(self, verb: str) -> list[list[str]]:
        return [call for call in self.calls if call[0] == verb]


class _Reader:
    """``docker cp <container>:<path> -``, streaming a tree that always arrives."""

    returncode = 0

    def __init__(self, argv: list[str], **_kwargs: Any) -> None:
        self.argv = argv
        self.stdout = SimpleNamespace(close=lambda: None)

    def wait(self, timeout: float | None = None) -> int:
        return 0

    def communicate(self, timeout: float | None = None) -> tuple[None, bytes]:
        return None, b""


def _answers_docker(monkeypatch, run: Callable[..., Any]) -> None:
    """Have ``run`` answer each Docker command, an attached container's as bytes."""

    def capture(argv: list[str], **kwargs: Any) -> SimpleNamespace:
        done = run(argv, **kwargs)
        streams = {
            name: text if isinstance(text, bytes) else text.encode()
            for name, text in (("stdout", done.stdout), ("stderr", done.stderr))
        }
        return SimpleNamespace(returncode=done.returncode, **streams)

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr(runtime_downloads, "capture_bounded", capture)


@pytest.fixture
def docker(monkeypatch) -> FakeDocker:
    fake = FakeDocker()
    _answers_docker(monkeypatch, fake)
    monkeypatch.setattr(subprocess, "Popen", _Reader)
    return fake


class Probe:
    def __init__(self, result: ProbeResult = ProbeResult(True)) -> None:
        self.result = result
        self.calls: list[dict[str, Any]] = []

    def __call__(self, **kwargs: Any) -> ProbeResult:
        self.calls.append(kwargs)
        return self.result


#: A new sandbox's size on the host these tests stand for: the settings' defaults.
SANDBOX_SETTINGS = {"sandbox_memory_mib": 4096, "sandbox_cpu_millicores": 2000}


def _downloads(
    probe: Probe | None = None, namespace: str = NAMESPACE, **kwargs: Any
) -> RuntimeDownloads:
    # Not the environment of whoever runs the tests (see the bounds tests).
    kwargs.setdefault("sandbox_settings", lambda: SANDBOX_SETTINGS)
    return RuntimeDownloads(
        docker="docker",
        image=IMAGE,
        namespace=namespace,
        image_menu=lambda: {"claude-code": ["2.1.220"], "codex": ["0.145.0"]},
        probe=probe or Probe(),
        **kwargs,
    )


def _run_once(downloads: RuntimeDownloads) -> DownloadTarget | None:
    """One pass of the worker loop, on this thread."""
    target = downloads._next(BASE, runtime_images.discover("docker", downloads._namespace))
    if target is not None:
        downloads._attempted[(target.runtime, target.version)] = (target.nonce, BASE)
        downloads._download(target, BASE)
    return target


def _reported(
    downloads: RuntimeDownloads, version: str = "2.1.300", runtime: str = "claude-code"
) -> dict[str, Any]:
    """This host's report on one target."""
    (report,) = (
        report
        for report in downloads.report()
        if (report["runtime"], report["version"]) == (runtime, version)
    )
    return report


# ── the install ───────────────────────────────────────────────────────────


def test_only_npm_has_a_network_and_only_a_checked_version_is_kept(docker):
    probe = Probe()
    changes: list[dict[str, Any]] = []
    downloads = _downloads(probe)
    downloads._on_change = lambda: changes.append(_reported(downloads))
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    fetch, scripts, clean = (call for call in docker.ran("create"))
    # Step 1: the network, and npm with every package script off. npm 10, which
    # the image ships, runs a git dependency's ``prepare`` with ``--ignore-scripts``
    # all the same (as it packs the clone, and in the install it starts there),
    # both through npm's script shell: ``/bin/false`` there fails such a tree
    # rather than running its script with a network.
    assert fetch[fetch.index("--network") + 1] == "bridge"
    npm = shlex.split(fetch[fetch.index("-c") + 1])
    assert {"--ignore-scripts", "--script-shell=/bin/false"} <= set(npm)
    for step in (fetch, scripts):
        assert step[step.index("--cap-drop") + 1] == "ALL"
        assert "no-new-privileges" in step
    # A host on Docker's default runtime names none.
    assert all("--runtime" not in step for step in (fetch, scripts, clean))
    assert fetch[-3:] == [
        "/opt/runtimes/claude-code/2.1.300",
        BEFORE,
        "@anthropic-ai/claude-code@2.1.300",
    ]
    # Step 2: the packages' own scripts, with no network at all, in npm's own shell…
    assert scripts[scripts.index("--network") + 1] == "none"
    assert scripts[scripts.index("-c") + 1].startswith("set -e; npm rebuild")
    assert "--script-shell" not in scripts[scripts.index("-c") + 1]
    # …and the finished tree, alone, onto a fresh copy of the sandbox image.
    assert clean[clean.index("--network") + 1] == "none"
    assert clean[-1] == IMAGE
    assert ["cp", "-", "c2:/opt/runtimes/claude-code"] in docker.calls
    # Step 3: the check runs on the candidate, which hosts do not look at…
    (checked,) = probe.calls
    candidate = checked["image"]
    assert candidate.startswith(f"{repository(NAMESPACE)}-candidate:")
    assert (checked["runtime_id"], checked["version"]) == ("claude-code", "2.1.300")
    # …and only then is it kept where they do.
    final = image_ref(NAMESPACE, "claude-code", "2.1.300", BASE)
    assert ["tag", candidate, final] in docker.calls
    assert candidate not in docker.images
    assert [image.version for image in discover("docker", NAMESPACE)] == ["2.1.300"]
    commit = next(call for call in docker.ran("commit") if call[-1] == candidate)
    assert f"LABEL {runtime_images.NAMESPACE_LABEL}={NAMESPACE}" in commit
    # Progress only moves forward, and finishes at ready.
    assert [change["progress"] for change in changes] == [5, 55, 75, 100]
    assert changes[-1]["state"] == "ready"
    # Every work container is removed.
    removed = {call[-1] for call in docker.ran("rm")}
    assert set(docker.containers) <= removed


def test_a_failed_fetch_is_reported_and_not_retried_until_asked_again(docker):
    docker.fetch_exit = 1
    docker.fetch_output = "npm error code ECONNRESET\nnpm error network aborted"
    downloads = _downloads()
    downloads.apply([_target()])

    _run_once(downloads)

    report = _reported(downloads)
    assert report["state"] == "failed"
    assert report["error"].startswith("npm could not download claude-code 2.1.300:")
    assert "ECONNRESET" in report["error"]
    assert downloads._next(BASE, []) is None
    # The admin pressing Try again sends a new nonce.
    downloads.apply([_target(nonce="f" * 32)])
    assert downloads._next(BASE, []) is not None


def test_a_scripts_step_docker_refuses_still_removes_the_fetched_tree(docker):
    """The fetch is committed as an untagged image holding the whole tree again."""
    docker.refuse_committed_create = True
    downloads = _downloads()
    downloads.apply([_target()])

    _run_once(downloads)

    report = _reported(downloads)
    assert report["state"] == "failed"
    assert report["error"].startswith("could not create an install container:")
    (fetched,) = docker.committed
    assert ["rmi", fetched] in docker.calls


def test_a_binary_reporting_another_version_is_not_kept(docker):
    docker.scripts_output = "2.1.299 (Claude Code)\n"
    probe = Probe()
    downloads = _downloads(probe)
    downloads.apply([_target()])

    _run_once(downloads)

    assert _reported(downloads)["error"].startswith(
        "claude-code 2.1.300 reports a different version"
    )
    assert probe.calls == []
    assert discover("docker", NAMESPACE) == []


def test_a_binary_that_reports_its_version_on_stderr_is_kept(docker):
    """pi before 0.84.0 prints ``--version`` to stderr, after npm's line on stdout."""
    docker.scripts_output = "rebuilt dependencies successfully\n"
    docker.scripts_stderr = "2.1.300\n"
    probe = Probe()
    downloads = _downloads(probe)
    downloads.apply([_target()])

    _run_once(downloads)

    assert _reported(downloads)["state"] == "ready"
    assert len(probe.calls) == 1


def test_a_version_that_fails_its_check_is_removed(docker):
    probe = Probe(
        ProbeResult(False, "claude-code 2.1.300 completed a turn without the model's answer")
    )
    downloads = _downloads(probe)
    downloads.apply([_target()])

    _run_once(downloads)

    assert downloads.report() == [
        {
            "runtime": "claude-code",
            "version": "2.1.300",
            "nonce": NONCE,
            "state": "failed",
            "progress": 0,
            "error": "claude-code 2.1.300 completed a turn without the model's answer",
        }
    ]
    assert docker.ran("tag") == []
    assert discover("docker", NAMESPACE) == []


def test_a_version_the_image_already_holds_is_ready_at_once(docker):
    downloads = _downloads()
    downloads.apply([_target("2.1.220")])

    assert _run_once(downloads) is None
    assert _reported(downloads, "2.1.220")["state"] == "ready"
    assert docker.ran("create") == []


def test_a_new_sandbox_image_downloads_and_checks_its_targets_again(docker):
    """The check was against the old image's wrappers; the old build then goes."""
    old = image_ref(NAMESPACE, "claude-code", "2.1.300", OLD_BASE)
    docker.images[old] = "sha256:" + "ee" * 32
    docker.labels[docker.images[old]] = _kept_labels("2.1.300")
    downloads = _downloads()
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    assert old not in docker.images
    assert [image.base for image in discover("docker", NAMESPACE)] == [short_id(BASE)]


def test_kilo_and_unknown_runtimes_are_never_targets(docker):
    downloads = _downloads()
    downloads.apply([_target(runtime="kilo"), _target(runtime="emacs"), {"runtime": "codex"}])
    assert downloads._targets == {}


def test_the_version_in_use_is_held_beside_the_update_in_the_order_sent(docker):
    """A host that joins mid-update must still run what every other host runs."""
    docker.scripts_output = "2.1.235 (Claude Code)\n"
    downloads = _downloads()
    held = _target("2.1.235", nonce="a" * 32)
    downloads.apply([held, _target(), _target("2.1.299", nonce="b" * 32)])
    # Two per runtime: a third is not a control plane of this release.
    assert sorted(version for _, version in downloads._targets) == ["2.1.235", "2.1.300"]

    first = _run_once(downloads)
    assert first is not None and first.version == "2.1.235"
    docker.scripts_output = "2.1.300 (Claude Code)\n"
    second = _run_once(downloads)
    assert second is not None and second.version == "2.1.300"
    assert _run_once(downloads) is None
    assert {(report["version"], report["state"]) for report in downloads.report()} == {
        ("2.1.235", "ready"),
        ("2.1.300", "ready"),
    }
    assert sorted(image.version for image in discover("docker", NAMESPACE)) == [
        "2.1.235",
        "2.1.300",
    ]

    # The update switched new chats: the held version is no longer sent, and
    # its report goes, but the image stays for any chat that may still need
    # it. It goes only once nothing has needed it for a while (see below).
    downloads.apply([_target()])
    assert [report["version"] for report in downloads.report()] == ["2.1.300"]
    assert "2.1.235" in {image.version for image in discover("docker", NAMESPACE)}
    # A replaced target takes its report with it too, and an answer naming
    # nothing leaves no target.
    downloads.apply([_target("2.1.301", nonce="e" * 32)])
    assert downloads.report() == []
    downloads.apply([])
    assert downloads._targets == {}


def test_a_restarted_runner_removes_what_a_stopped_download_left(docker):
    docker.leftover_containers = ["dead1", "dead2"]
    docker.images[f"{repository(NAMESPACE)}-candidate:claude-code_2.1.300_{short_id(BASE)}"] = "x"
    docker.labels["x"] = _kept_labels("2.1.300")

    _downloads()._remove_leftovers()

    assert ["rm", "-f", "dead1"] in docker.calls and ["rm", "-f", "dead2"] in docker.calls
    assert not any("-candidate:" in ref for ref in docker.images)


class _Killed(BaseException):
    """The process is gone: nothing runs after this, no ``finally`` block either."""


def test_a_restarted_runner_leaves_no_image_wherever_the_download_was_stopped(monkeypatch):
    points = 0
    for kill_at in range(1, 60):
        fake = FakeDocker()
        dead = False

        def run(argv, _fake=fake, _at=kill_at, **kwargs):
            nonlocal dead
            dead = dead or len(_fake.calls) >= _at
            if dead:
                raise _Killed
            return _fake(argv, **kwargs)

        _answers_docker(monkeypatch, run)
        killed = _downloads()
        killed.apply([_target()])
        try:
            killed._reconcile()
        except _Killed:
            points += 1
        else:
            break

        _answers_docker(monkeypatch, fake)
        _downloads()._remove_leftovers()

        left = set(fake.committed) - fake.deleted
        # A version that was already kept stays.
        kept = {image for ref, image in fake.images.items() if "-candidate:" not in ref} - {BASE}
        assert left == kept, f"stopped after {fake.calls[kill_at - 1]}"
        assert fake.images[IMAGE] == BASE
    assert points > 10


@pytest.mark.parametrize(
    ("writes", "refused"),
    [
        ("head -c 3000000 /dev/zero", "the install wrote more than 1 MiB of output"),
        ("head -c 3000000 /dev/zero >&2", "the install wrote more than 1 MiB of output"),
        ("exec sleep 30", "docker start timed out after 1s"),
    ],
    ids=["stdout", "stderr", "no end"],
)
def test_an_install_that_writes_or_runs_without_end_is_stopped_and_removed(
    tmp_path, monkeypatch, writes, refused
):
    monkeypatch.setattr(runtime_downloads, "_INSTALL_OUTPUT_BYTES", 1024 * 1024)
    calls = tmp_path / "calls"
    docker = tmp_path / "docker"
    docker.write_text(
        f'#!/bin/sh\necho "$@" >> "{calls}"\nif test "$1" = start; then {writes}; fi\n'
    )
    docker.chmod(0o755)
    downloads = RuntimeDownloads(
        docker=str(docker), image=IMAGE, namespace=NAMESPACE, image_menu=dict
    )

    with pytest.raises(runtime_downloads._StepError, match=refused):
        downloads._attach("c0", 1)

    assert calls.read_text().splitlines() == ["start --attach c0", "rm -f c0"]


def test_an_installs_output_need_not_be_text(tmp_path):
    docker = tmp_path / "docker"
    docker.write_text("#!/bin/sh\nprintf '\\377 2.1.300\\n'\n")
    docker.chmod(0o755)
    downloads = RuntimeDownloads(
        docker=str(docker), image=IMAGE, namespace=NAMESPACE, image_menu=dict
    )

    assert downloads._attach("c0", 5).stdout == "\ufffd 2.1.300\n"


def test_package_code_runs_bounded_and_under_the_sandboxes_runtime(docker):
    """Install scripts are a registry package's code: a sandbox's bounds, not the host's."""
    docker.ncpu = 1
    probe = Probe()
    downloads = _downloads(
        probe,
        container_runtime="kata",
        sandbox_settings=lambda: {"sandbox_memory_mib": 1024, "sandbox_cpu_millicores": 500},
    )
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    fetch, scripts, _clean = (call for call in docker.ran("create"))
    for step in (fetch, scripts):
        assert step[step.index("--memory") + 1] == "1024m"
        assert step[step.index("--memory-swap") + 1] == "1024m"
        assert step[step.index("--cpus") + 1] == "0.5"
    assert scripts[scripts.index("--runtime") + 1] == "kata"
    (checked,) = probe.calls
    assert checked["container_runtime"] == "kata"
    assert checked["bounds"] == ContainerBounds(memory="1024m", cpus="0.5")


@pytest.mark.parametrize(
    ("ncpu", "info_exit", "cpus"),
    [(1, 0, "1"), (1, 1, "2")],
    ids=["one-cpu-host", "daemon-cannot-say"],
)
def test_package_code_never_asks_docker_for_more_cpus_than_it_has(docker, ncpu, info_exit, cpus):
    """Docker refuses a ``--cpus`` above the CPUs it counts."""
    docker.ncpu, docker.info_exit = ncpu, info_exit
    probe = Probe()
    downloads = _downloads(probe)
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    fetch, scripts, _clean = (call for call in docker.ran("create"))
    assert [step[step.index("--cpus") + 1] for step in (fetch, scripts)] == [cpus, cpus]
    (checked,) = probe.calls
    assert checked["bounds"] == ContainerBounds(memory="4096m", cpus=cpus)


def test_a_sandbox_size_the_host_refuses_fails_the_download_in_its_words(docker):
    """As a new sandbox of that size is refused, so is the download, before any container."""
    downloads = _downloads(
        sandbox_settings=lambda: {"sandbox_memory_mib": 64, "sandbox_cpu_millicores": 2000}
    )
    downloads.apply([_target()])

    _run_once(downloads)

    report = _reported(downloads)
    assert report["state"] == "failed"
    assert report["error"].startswith("Memory (sandbox_memory_mib) must be a whole number from 128")
    assert docker.ran("create") == []


def test_with_no_settings_a_download_takes_the_hosts_own_sandbox_size(docker, monkeypatch):
    """Its environment, as the host's first turns read it before an admin's answer."""
    monkeypatch.setenv("AGENT_SANDBOX_MEMORY_MIB", "2048")
    monkeypatch.setenv("AGENT_SANDBOX_CPU_MILLICORES", "1500")
    downloads = _downloads(sandbox_settings=None)
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    fetch, _scripts, _clean = (call for call in docker.ran("create"))
    assert fetch[fetch.index("--memory") + 1] == "2048m"
    assert fetch[fetch.index("--cpus") + 1] == "1.5"


def test_the_host_sizes_its_downloads_by_the_settings_its_turns_use(service, monkeypatch):
    """The host service hands the worker its runner settings, read at each download."""
    made: dict[str, Any] = {}

    class Recorded(NoRuntimeDownloads):
        def __init__(self, **kwargs: Any) -> None:
            made.update(kwargs)

    monkeypatch.setattr(host_service, "RuntimeDownloads", Recorded)
    events: list[str] = []
    backend = _qualified_backend(monkeypatch, events)
    monkeypatch.setattr(host_service, "HostQualification", _qualifications([True], events))
    monkeypatch.setattr(host_service, "claim_payload", lambda **_k: runner_stop.STOPPING.set())

    host_service.run_forever(
        base_url="http://control", worker_id="runner-a", backend=backend, host="host-a"
    )

    assert FakeHeartbeat.last is not None
    FakeHeartbeat.last.kwargs["on_settings"](
        {"sandbox_memory_mib": 1024, "sandbox_cpu_millicores": 500}
    )
    settings = made["sandbox_settings"]()
    assert (settings["sandbox_memory_mib"], settings["sandbox_cpu_millicores"]) == (1024, 500)


def _runtime_of(step: list[str]) -> str | None:
    """The ``--runtime`` a ``docker create`` names, or ``None`` for Docker's default."""
    return step[step.index("--runtime") + 1] if "--runtime" in step else None


@pytest.mark.parametrize(
    ("network", "fetched_under"),
    [("bridge", "kata"), ("registry-mirror", None)],
    ids=["default-bridge", "named-network"],
)
def test_the_fetch_leaves_the_sandboxes_runtime_only_for_a_network_a_host_names(
    docker, network, fetched_under
):
    """A Kata guest has neither the host's network nor Docker's resolver on its own."""
    downloads = _downloads(container_runtime="kata", network=network)
    downloads.apply([_target()])

    assert _run_once(downloads) is not None

    fetch, scripts, _clean = (call for call in docker.ran("create"))
    assert fetch[fetch.index("--network") + 1] == network
    assert _runtime_of(fetch) == fetched_under
    assert _runtime_of(scripts) == "kata"
    assert _reported(downloads)["state"] == "ready"


def test_a_container_made_from_a_kept_version_is_not_install_work(docker):
    """``docker commit`` keeps a container's labels; the kept version drops this one."""
    downloads = _downloads()
    downloads.apply([_target()])
    _run_once(downloads)
    final = image_ref(NAMESPACE, "claude-code", "2.1.300", BASE)
    # Docker cannot unset a label; an empty one is what the filter skips.
    assert docker.labels[docker.images[final]][runtime_images.WORK_LABEL] == ""
    source = docker(["docker", "create", "--network", "none", "--entrypoint", "/bin/true", final])

    downloads._remove_leftovers()

    assert ["rm", "-f", source.stdout] not in docker.calls


def test_with_nothing_to_hold_the_worker_only_cleans_up(docker):
    """Every host runs the worker; one never asked to download leaves Docker alone."""
    downloads = _downloads()
    downloads.start()
    downloads.stop()

    assert downloads._thread is not None and not downloads._thread.is_alive()
    asked = {tuple(call[:2]) for call in docker.calls if isinstance(call, list)}
    assert asked == {("ps", "--all"), ("image", "ls")}


def test_a_ready_worker_reuses_one_inventory_and_moves_to_the_settled_audit(docker):
    """Unchanged READY targets do only one low-frequency Docker inventory."""
    _held(docker, "2.1.300")
    downloads = _downloads()
    downloads.apply([_target()])
    docker.calls.clear()

    delay = downloads._reconcile()

    assert delay == runtime_downloads._SETTLED_AUDIT_S
    assert [call[:2] for call in docker.calls] == [
        ["image", "inspect"],
        ["image", "ls"],
        ["container", "prune"],
    ]
    assert _reported(downloads)["state"] == "ready"


def test_failed_targets_keep_the_short_base_image_audit(docker):
    """A new base remains an automatic retry signal after a failed attempt."""
    downloads = _downloads()
    downloads.apply([_target()])
    target = next(iter(downloads._targets.values()))
    downloads._set(target, runtime_downloads.FAILED, 0, "failed")

    assert downloads._poll_interval() == runtime_downloads._POLL_S


def test_ready_targets_keep_the_short_retry_when_stale_image_removal_times_out(docker):
    clock = Clock()
    _held(docker, "2.1.300")
    stale = _held(docker, "2.1.200")
    downloads = _downloads(clock=clock)
    downloads.apply([_target()])
    assert downloads._reconcile() == runtime_downloads._POLL_S
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    docker.hang_rmi = {stale}

    assert downloads._reconcile() == runtime_downloads._POLL_S

    assert _reported(downloads)["state"] == "ready"
    assert downloads._cleanup_due
    assert stale in docker.images
    assert ["rmi", stale] in docker.calls


# ── a vendor's release ────────────────────────────────────────────────────

MUSE = "1.4.25-R9361.1"


def test_a_vendor_release_is_fetched_at_its_pinned_digest_and_only_asked_its_version(docker):
    """Meta's file for the image's architecture; nothing of it runs but ``--version``."""
    docker.scripts_output = f"Muse Code 1.4.25 ({MUSE})\n"
    probe = Probe()
    downloads = _downloads(probe)
    downloads.apply([_target(MUSE, runtime="muse")])

    assert _run_once(downloads) is not None

    fetch, scripts, _clean = docker.ran("create")
    asset = runtime_release("muse", MUSE).asset("amd64")
    assert fetch[fetch.index("-c") + 1] == runtime_downloads._FETCH_RELEASE
    # Meta's file is the binary itself: no tarball member to take out of it.
    assert fetch[-6:] == [
        f"/opt/runtimes/muse/{MUSE}",
        asset.url,
        asset.sha256,
        "468724056",
        "muse",
        "",
    ]
    assert scripts[scripts.index("--network") + 1] == "none"
    assert scripts[scripts.index("-c") + 1] == '"$1/bin/$2" --version'
    assert scripts[-2:] == [f"/opt/runtimes/muse/{MUSE}", "muse"]
    (checked,) = probe.calls
    assert (checked["runtime_id"], checked["version"]) == ("muse", MUSE)
    assert _reported(downloads, MUSE, "muse")["state"] == "ready"


def test_a_tarball_release_names_the_one_member_that_is_the_binary(docker):
    """Google's file is a tarball: the fetch is told which of its members is ``agy``."""
    docker.scripts_output = "1.5.25\n"
    downloads = _downloads()
    downloads.apply([_target("1.5.25", runtime="antigravity")])

    _run_once(downloads)

    fetch, scripts, _clean = docker.ran("create")
    asset = runtime_release("antigravity", "1.5.25").asset("amd64")
    assert fetch[-6:] == [
        "/opt/runtimes/antigravity/1.5.25",
        asset.url,
        asset.sha256,
        "108905425",
        "agy",
        "antigravity",
    ]
    assert asset.url.endswith("/releases/download/1.5.25/agy_cli_linux_x64.tar.gz")
    assert scripts[-2:] == ["/opt/runtimes/antigravity/1.5.25", "agy"]
    assert _reported(downloads, "1.5.25", "antigravity")["state"] == "ready"


def test_the_arm64_image_gets_the_arm64_file(docker):
    docker.architecture = "arm64"
    docker.scripts_output = f"Muse Code 1.4.25 ({MUSE})\n"
    downloads = _downloads()
    downloads.apply([_target(MUSE, runtime="muse")])

    _run_once(downloads)

    fetch = docker.ran("create")[0]
    asset = runtime_release("muse", MUSE).asset("arm64")
    assert fetch[-5:-2] == [asset.url, asset.sha256, "415897832"]
    assert asset.url.endswith("file=muse-aarch64-linux")


@pytest.mark.parametrize(
    ("version", "architecture", "error"),
    [
        ("1.4.26-R1.1", "amd64", "muse 1.4.26-R1.1 is not a release the catalog pins"),
        (MUSE, "s390x", f"muse {MUSE} has no release for s390x"),
    ],
)
def test_a_release_the_catalog_has_no_file_for_is_never_fetched(
    docker, version, architecture, error
):
    docker.architecture = architecture
    downloads = _downloads()
    downloads.apply([_target(version, runtime="muse")])

    _run_once(downloads)

    report = _reported(downloads, version, "muse")
    assert (report["state"], report["error"]) == ("failed", error)
    assert docker.ran("create") == []


def test_a_failed_release_fetch_names_its_publisher(docker):
    docker.fetch_exit = 1
    docker.fetch_output = "sha256sum: WARNING: 1 computed checksum did NOT match"
    downloads = _downloads()
    downloads.apply([_target(MUSE, runtime="muse")])

    _run_once(downloads)

    error = _reported(downloads, MUSE, "muse")["error"]
    assert error.startswith(f"could not download muse {MUSE} from Meta: ")
    assert "did NOT match" in error


@pytest.mark.parametrize("matches", [True, False])
def test_the_release_becomes_the_binary_only_if_its_digest_matches(tmp_path, matches):
    """The fetch script itself, with ``curl`` standing in for the network."""
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "curl").write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
        'printf "the release" > "$out"\n'
    )
    (fake / "curl").chmod(0o755)
    digest = hashlib.sha256(b"the release" if matches else b"another file").hexdigest()
    prefix = tmp_path / "opt" / "muse" / MUSE

    arguments = [str(prefix), "https://example.test/muse", digest, "100", "muse", ""]
    ran = subprocess.run(
        ["sh", "-c", runtime_downloads._FETCH_RELEASE, "sh", *arguments],
        env={"PATH": f"{fake}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    binary = prefix / "bin" / "muse"
    if matches:
        assert ran.returncode == 0, ran.stderr
        assert binary.read_bytes() == b"the release"
        assert binary.stat().st_mode & 0o777 == 0o755
        assert sorted(path.name for path in binary.parent.iterdir()) == ["muse"]
    else:
        assert ran.returncode != 0
        assert not binary.exists()


def _tarball(path, members: dict[str, bytes]) -> str:
    with tarfile.open(path, "w:gz") as archive:
        for name, data in members.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o644
            archive.addfile(info, io.BytesIO(data))
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize(
    ("members", "kept"),
    [
        ({"antigravity": b"the binary", "README": b"not kept"}, b"the binary"),
        ({"bin/antigravity": b"elsewhere"}, None),
    ],
)
def test_a_tarball_gives_the_binary_its_named_member_and_nothing_else(tmp_path, members, kept):
    """Only the member the catalog names, streamed to a name the script chooses."""
    tarball = tmp_path / "release.tar.gz"
    digest = _tarball(tarball, members)
    fake = tmp_path / "fakebin"
    fake.mkdir()
    (fake / "curl").write_text(
        '#!/bin/sh\nwhile [ $# -gt 0 ]; do [ "$1" = --output ] && out=$2; shift; done\n'
        f'cp "{tarball}" "$out"\n'
    )
    (fake / "curl").chmod(0o755)
    prefix = tmp_path / "opt" / "antigravity" / "1.5.25"

    arguments = [str(prefix), "https://example.test/agy.tar.gz", digest, "100000", "agy"]
    ran = subprocess.run(
        ["sh", "-c", runtime_downloads._FETCH_RELEASE, "sh", *arguments, "antigravity"],
        env={"PATH": f"{fake}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )

    binary = prefix / "bin" / "agy"
    if kept is None:
        assert ran.returncode != 0
        assert not binary.exists()
        return
    assert ran.returncode == 0, ran.stderr
    assert binary.read_bytes() == kept
    assert binary.stat().st_mode & 0o777 == 0o755
    assert sorted(path.name for path in prefix.rglob("*")) == ["agy", "bin"]


# ── removing what nothing needs ───────────────────────────────────────────


class Clock:
    """``time.monotonic`` for the worker, moved by hand."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _held(docker: FakeDocker, version: str, base: str = BASE) -> str:
    """This host holds claude-code ``version``, built on sandbox image ``base``."""
    ref = image_ref(NAMESPACE, "claude-code", version, base)
    docker.images[ref] = "sha256:" + f"{len(docker.images):064x}"
    docker.labels[docker.images[ref]] = _kept_labels(version)
    return ref


def _chat_labels(version: str, namespace: str = NAMESPACE) -> dict[str, str]:
    """What a retained chat container on claude-code ``version`` is labelled."""
    return {
        CHAT_NAMESPACE_LABEL: namespace,
        CHAT_RUNTIME_LABEL: "claude-code",
        CHAT_RUNTIME_VERSION_LABEL: version,
    }


def _chat(docker: FakeDocker, version: str, namespace: str = NAMESPACE) -> str:
    """A chat container on ``version``; ``ps --all`` lists it in any state."""
    container = f"chat{len(docker.containers)}"
    docker.containers[container] = []
    docker.labels[container] = _chat_labels(version, namespace)
    return container


def _clean_up(downloads: RuntimeDownloads) -> None:
    downloads._clean_up(runtime_images.discover_or_none("docker", downloads._namespace))


def _cleaned_up(downloads: RuntimeDownloads, clock: Clock) -> None:
    """Two passes, the grace period apart: the first only notes what is unneeded."""
    _clean_up(downloads)
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    _clean_up(downloads)


def _held_versions() -> list[str]:
    return sorted(image.version for image in discover("docker", NAMESPACE))


def test_cleanup_keeps_targets_and_what_chats_run_and_removes_the_rest(docker):
    clock = Clock()
    downloads = _downloads(clock=clock)
    for version in ("2.1.200", "2.1.235", "2.1.240", "2.1.250", "2.1.300"):
        _held(docker, version)
    # A version a chat was using when a new sandbox image came: its build on
    # the old image stays after that chat is gone, and must go too.
    _held(docker, "2.1.210", OLD_BASE)
    _chat(docker, "2.1.235")
    # A checkpoint image carries its chat's labels (``docker commit`` keeps them).
    checkpoint = checkpoint_image_reference("asbx_moved", "c" * 32)
    docker.images[checkpoint] = "sha256:" + "c4" * 32
    docker.labels[docker.images[checkpoint]] = _chat_labels("2.1.240")
    # Another deployment sharing this Docker daemon never runs this one's downloads.
    _chat(docker, "2.1.250", namespace="another-deployment")
    downloads.apply([_target()])

    _cleaned_up(downloads, clock)

    assert _held_versions() == ["2.1.235", "2.1.240", "2.1.300"]
    # Never forced: Docker refuses, and so keeps, an image a container still uses.
    assert sorted(call[1].split("_")[1] for call in docker.ran("rmi")) == [
        "2.1.200",
        "2.1.210",
        "2.1.250",
    ]
    assert all(len(call) == 2 for call in docker.ran("rmi"))


def test_a_version_goes_only_after_nothing_has_needed_it_for_a_while(docker):
    """A switch can replace the version a new chat was just claimed on."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    previous = _held(docker, "2.1.235")
    _held(docker, "2.1.300")
    downloads.apply([_target("2.1.235", nonce="a" * 32), _target()])
    _clean_up(downloads)

    # The switch: the answer names only the update now.
    downloads.apply([_target()])
    _clean_up(downloads)
    clock.now += runtime_downloads.UNNEEDED_GRACE_S - 1
    _clean_up(downloads)
    assert previous in docker.images

    # The chat claimed just before the switch has made its container.
    chat = _chat(docker, "2.1.235")
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    _clean_up(downloads)
    assert previous in docker.images

    # Deleted, the chat takes nothing with it until a whole grace period passes.
    docker.removed.add(chat)
    _clean_up(downloads)
    clock.now += runtime_downloads.UNNEEDED_GRACE_S - 1
    _clean_up(downloads)
    assert previous in docker.images
    clock.now += 1
    _clean_up(downloads)
    assert previous not in docker.images
    assert _held_versions() == ["2.1.300"]


@pytest.mark.parametrize("named_during", ["a_cleanup", "a_download"])
def test_a_version_named_again_waits_a_whole_grace_period_once_dropped(
    docker, monkeypatch, named_during
):
    """A chat claimed on it while an answer named it may not run it yet."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    selected = _held(docker, "2.1.200")
    downloads.apply([_target()])
    _clean_up(downloads)
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    naming = [_target("2.1.200", nonce="b" * 32), _target()]
    if named_during == "a_cleanup":
        read_chats = runtime_downloads.chat_versions

        def answered_meanwhile(*args: Any, **kwargs: Any) -> Any:
            # The answer naming the selection lands after this pass read the list.
            downloads.apply(naming)
            return read_chats(*args, **kwargs)

        monkeypatch.setattr(runtime_downloads, "chat_versions", answered_meanwhile)
        _clean_up(downloads)
        monkeypatch.setattr(runtime_downloads, "chat_versions", read_chats)
        # That pass keeps it.
        assert selected in docker.images
        assert docker.ran("rmi") == []
    else:
        downloads.apply(naming)
    # A later answer drops it again before the next cleanup.
    downloads.apply([_target()])

    _clean_up(downloads)
    assert selected in docker.images
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    _clean_up(downloads)
    assert selected not in docker.images


def test_nothing_is_removed_until_an_answer_says_what_to_hold(docker):
    """A host that has not heard from the control plane yet keeps every version."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    stale = _held(docker, "2.1.200")

    _cleaned_up(downloads, clock)
    assert stale in docker.images

    downloads.apply([_target()])
    _clean_up(downloads)
    assert stale in docker.images
    clock.now += runtime_downloads.UNNEEDED_GRACE_S
    _clean_up(downloads)
    assert stale not in docker.images


def test_a_target_this_host_cannot_use_still_keeps_its_version(docker):
    """An answer may name more versions than this host holds, or a shape it cannot read."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    for version in ("2.1.200", "2.1.298", "2.1.299"):
        _held(docker, version)
    downloads.apply(
        [
            _target("2.1.235", nonce="a" * 32),
            _target(),
            # More than this release holds for one runtime…
            _target("2.1.299", nonce="b" * 32),
            # …and a shape it cannot read.
            {"runtime": "claude-code", "version": "2.1.298"},
        ]
    )

    _cleaned_up(downloads, clock)

    assert _held_versions() == ["2.1.298", "2.1.299"]


def test_a_menu_too_long_to_report_keeps_every_version_an_answer_names(docker):
    """The version stamp keeps these first (``ContainerBackend.version_stamp``)."""
    downloads = _downloads()
    downloads.apply([_target(), {"runtime": "claude-code", "version": "2.1.298"}])
    assert downloads.targets() == {("claude-code", "2.1.300"), ("claude-code", "2.1.298")}


def test_a_version_docker_will_not_remove_stays_and_the_rest_go(docker):
    """Docker refuses an image a container uses, such as a chat's copy source."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    copying = _held(docker, "2.1.200")
    stale = _held(docker, "2.1.210")
    docker.refuse_rmi = {copying}
    downloads.apply([])

    _cleaned_up(downloads, clock)

    assert _held_versions() == ["2.1.200"]
    assert stale not in docker.images


def test_nothing_is_removed_when_docker_cannot_say_what_chats_run(docker):
    clock = Clock()
    downloads = _downloads(clock=clock)
    stale = _held(docker, "2.1.200")
    docker.ps_exit = 1
    downloads.apply([])

    _cleaned_up(downloads, clock)

    assert stale in docker.images
    assert docker.ran("rmi") == []


def _wait_for(condition, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition() and time.monotonic() < deadline:
        time.sleep(0.01)


def test_the_worker_removes_what_nothing_needs_once_it_has_downloaded(docker, monkeypatch):
    monkeypatch.setattr(runtime_downloads, "UNNEEDED_GRACE_S", 0.0, raising=False)
    stale = _held(docker, "2.1.200")
    # Whether the stale version was still there each time the beat was nudged.
    nudged: list[bool] = []
    downloads = _downloads(on_change=lambda: nudged.append(stale in docker.images))
    downloads.apply([_target()])

    downloads.start()
    try:
        _wait_for(lambda: stale not in docker.images)
    finally:
        downloads.stop()

    assert _held_versions() == ["2.1.300"]
    assert _reported(downloads)["state"] == "ready"
    # Removing it nudges the beat too, so the menu is read again now.
    assert nudged[-1] is False


def test_a_failed_cleanup_never_stops_the_worker(docker, monkeypatch, caplog):
    monkeypatch.setattr(runtime_downloads, "UNNEEDED_GRACE_S", 0.0, raising=False)
    stale = _held(docker, "2.1.200")
    docker.hang_rmi = {stale}
    downloads = _downloads()
    downloads.apply([_target(), _target("0.162.1", runtime="codex")])

    with caplog.at_level(logging.ERROR):
        downloads.start()
        try:
            _wait_for(lambda: len(downloads.report()) == 2)
        finally:
            downloads.stop()

    # The cleanup after the first download hung on Docker; the next one still ran.
    assert ["rmi", stale] in docker.calls
    assert {report["runtime"] for report in downloads.report()} == {"claude-code", "codex"}
    assert "runtime download cleanup failed" in caplog.text


def test_a_version_a_chat_still_runs_goes_once_that_chat_is_deleted(docker, monkeypatch):
    """No answer comes when a chat is deleted, and the host may have nothing to download."""
    monkeypatch.setattr(runtime_downloads, "UNNEEDED_GRACE_S", 0.0, raising=False)
    monkeypatch.setattr(runtime_downloads, "_POLL_S", 0.01)
    withdrawn = _held(docker, "2.1.200")
    chat = _chat(docker, "2.1.200")
    downloads = _downloads()
    downloads.apply([])

    def passes() -> int:
        return sum(1 for call in docker.calls if call[:2] == ["container", "prune"])

    downloads.start()
    try:
        # It has looked twice, and kept the version the chat runs both times.
        _wait_for(lambda: passes() >= 2)
        assert withdrawn in docker.images
        docker.removed.add(chat)
        _wait_for(lambda: withdrawn not in docker.images)
    finally:
        downloads.stop()

    assert _held_versions() == []


def test_a_failed_listing_of_the_held_versions_is_tried_again(docker, monkeypatch):
    """A Docker that cannot list images has not said that this host holds none."""
    monkeypatch.setattr(runtime_downloads, "UNNEEDED_GRACE_S", 0.0, raising=False)
    monkeypatch.setattr(runtime_downloads, "_POLL_S", 0.01)
    withdrawn = _held(docker, "2.1.200")
    docker.held_ls_exit = 1
    downloads = _downloads()
    downloads.apply([])

    def passes() -> int:
        return sum(1 for call in docker.calls if call[:2] == ["container", "prune"])

    downloads.start()
    try:
        # It keeps looking while Docker cannot say, and removes nothing.
        _wait_for(lambda: passes() >= 3)
        assert passes() >= 3
        assert withdrawn in docker.images
        docker.held_ls_exit = 0
        _wait_for(lambda: withdrawn not in docker.images)
    finally:
        downloads.stop()

    assert _held_versions() == []


# ── naming the images ─────────────────────────────────────────────────────


def test_image_names_are_this_deployments_and_parse_back():
    assert repository("Free Inference/Staging") == (
        "free-inference-staging-agent-runtime-d1ad2a5251b3"
    )
    ref = image_ref(NAMESPACE, "claude-code", "2.1.300-beta.1", BASE)
    assert ref == f"{NAMESPACE}-agent-runtime-74d1c3b2b18b:claude-code_2.1.300-beta.1_{'ab12' * 3}"
    assert runtime_images._parse(ref, NAMESPACE) is not None
    assert runtime_images._parse(ref, "another-deployment") is None
    assert (
        runtime_images._parse(f"{repository(NAMESPACE)}:kilo_7.4.17_{'ab12' * 3}", NAMESPACE)
        is None
    )
    assert runtime_images._parse(f"{repository(NAMESPACE)}:<none>", NAMESPACE) is None
    # A candidate never parses back.
    tag = f"claude-code_2.1.300_{'ab12' * 3}"
    assert runtime_images._parse(f"{repository(NAMESPACE)}-candidate:{tag}", NAMESPACE) is None


def test_namespaces_that_read_the_same_get_repositories_of_their_own():
    """Folding keeps neither case nor punctuation, so ``foo_bar`` and ``foo-bar`` read the same."""
    assert repository("foo_bar") == "foo-bar-agent-runtime-4928cae8b37b"
    assert repository("foo-bar") == "foo-bar-agent-runtime-7d89c4f517e3"
    assert image_ref("foo_bar", "claude-code", "2.1.300", BASE) != image_ref(
        "foo-bar", "claude-code", "2.1.300", BASE
    )
    # Still valid Docker repository names, the candidate's included.
    for namespace in ("Free Inference/Staging", "foo_bar", "--", "Ünïcode", "x" * 128):
        for name in (repository(namespace), f"{repository(namespace)}-candidate"):
            assert len(name) <= 255 and DOCKER_REPOSITORY.fullmatch(name), name


def test_deployments_whose_namespaces_read_the_same_keep_their_downloads_apart(docker):
    """Two deployments on one Docker daemon download the same version on the same image."""
    for namespace in (NAMESPACE, NEIGHBOUR):
        downloads = _downloads(namespace=namespace)
        downloads.apply([_target()])
        assert _run_once(downloads) is not None

    for namespace in (NAMESPACE, NEIGHBOUR):
        assert runtime_images.DownloadedVersions("docker", namespace).versions() == {
            "claude-code": ["2.1.300"]
        }
    (ours,) = discover("docker", NAMESPACE)
    (theirs,) = discover("docker", NEIGHBOUR)
    assert docker.images[ours.ref] != docker.images[theirs.ref]


def test_downloaded_versions_are_listed_oldest_first():
    images = [
        runtime_images.RuntimeImage("codex", version, "ab12ab12ab12", "ref")
        for version in ("0.162.1", "0.150.0", "0.162.1", "0.162.0-alpha.1")
    ]
    assert by_runtime(images) == {"codex": ["0.150.0", "0.162.0-alpha.1", "0.162.1"]}


# ── copying a downloaded version into a chat ──────────────────────────────


class FakeManager:
    """The retained-sandbox manager's surface the copy uses, with no container proven yet."""

    #: What the image the chat was made from holds.
    labels: ClassVar = {
        f"{RUNTIME_VERSION_LABEL_PREFIX}claude-code.version": "2.1.220",
        f"{RUNTIME_VERSION_LABEL_PREFIX}claude-code.versions": "2.1.220",
    }
    proven = SimpleNamespace(get=lambda _spec: None)

    def __init__(self, *, marker_present: bool = False, activate_exit: int = 0) -> None:
        self.backend = SimpleNamespace(
            docker_binary="docker",
            image=IMAGE,
            sandbox_namespace=NAMESPACE,
            image_menu=lambda: {"claude-code": ["2.1.220"]},
        )
        self.marker_present = marker_present
        self.activate_exit = activate_exit
        self.execs: list[tuple[list[str], int | None]] = []
        self.runs: list[list[str]] = []
        self.copies: list[list[str]] = []

    def exec_capture(self, _spec, argv, *, user_uid=None, **_kwargs):
        self.execs.append((argv, user_uid))
        if argv[0] == "/bin/sh":
            return SimpleNamespace(returncode=0 if self.marker_present else 1, stderr=b"")
        if argv[0] == "/usr/bin/python3":
            return SimpleNamespace(returncode=self.activate_exit, stderr=b"file is not protected")
        return SimpleNamespace(returncode=0, stderr=b"")

    @property
    def exact(self):
        """The stand-in is its own identity gate."""
        return self

    def require(self, _spec):
        # The real one is a ``docker container inspect``: recorded with Docker's other calls.
        subprocess.run(["docker", "container", "inspect", "chat"], check=False)
        return SimpleNamespace(container_id="chat-container", labels=self.labels)

    def run(self, argv, *, timeout):
        self.runs.append(argv)
        return SimpleNamespace(returncode=0, stdout="source-container\n", stderr="")

    def run_bytes(self, argv, *, timeout, stdin=None, input_bytes=None):
        self.copies.append(argv)
        return SimpleNamespace(returncode=0, stdout=b"", stderr=b"")


@pytest.fixture
def downloaded(monkeypatch):
    """This host holds claude-code 2.1.300, and ``docker cp`` reads succeed."""
    images = {image_ref(NAMESPACE, "claude-code", "2.1.300", BASE): "x", IMAGE: BASE}
    fake = FakeDocker()
    fake.images = images
    fake.labels["x"] = _kept_labels("2.1.300")
    monkeypatch.setattr(subprocess, "run", fake)

    class Reader:
        returncode = 0

        def __init__(self, argv, **_kwargs):
            self.argv = argv
            self.stdout = SimpleNamespace(close=lambda: None)

        def communicate(self, timeout: float | None = None) -> tuple[None, bytes]:
            return None, b""

    monkeypatch.setattr(tree_copy.subprocess, "Popen", Reader)
    return fake


def test_a_version_the_image_holds_is_not_copied(downloaded):
    manager = FakeManager()
    runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.220")
    assert manager.execs == []


def test_a_version_only_todays_image_holds_is_copied_from_it_into_an_older_chat(downloaded):
    """No download is kept of what the host's own image holds."""
    manager = FakeManager()
    manager.backend.image_menu = lambda: {"claude-code": ["2.1.310"]}

    runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.310")

    assert manager.runs[0][-1] == IMAGE
    assert len(manager.copies) == 1


def test_a_copy_already_in_the_chat_is_not_made_again(downloaded):
    manager = FakeManager(marker_present=True)
    runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.300")
    assert manager.copies == []


def test_a_downloaded_version_is_copied_in_as_root_and_activated(downloaded):
    manager = FakeManager()

    runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.300")

    source = manager.runs[0]
    assert source[:4] == ["docker", "create", "--network", "none"]
    assert source[-1] == image_ref(NAMESPACE, "claude-code", "2.1.300", BASE)
    (copy,) = manager.copies
    assert copy[:3] == ["docker", "cp", "-"]
    assert copy[3].startswith("chat-container:/opt/runtimes/claude-code/.install-")
    activate = next(argv for argv, _uid in manager.execs if argv[0] == "/usr/bin/python3")
    assert activate[-3:] == ["/opt/runtimes/claude-code/2.1.300", "2.1.300", runtime_install.MARKER]
    # Every step inside the chat runs as root, never as a member.
    assert {uid for _argv, uid in manager.execs} == {0}
    # The stage and the source container go either way.
    assert manager.execs[-1][0][:2] == ["rm", "-rf"]
    assert manager.runs[-1] == ["docker", "rm", "source-container"]


def test_a_cleanup_that_fails_still_removes_the_source_and_hides_no_failure(downloaded):
    """Removing the stage times out, as in a chat stopped mid-copy, and so does the source."""

    class Stuck(FakeManager):
        def exec_capture(self, spec, argv, **kwargs):
            if argv[0] == "rm":
                raise SandboxError("chat sandbox exec failed: timed out")
            return super().exec_capture(spec, argv, **kwargs)

        def run(self, argv, *, timeout):
            ran = super().run(argv, timeout=timeout)
            if argv[1] == "rm":
                raise SandboxError("Docker lifecycle command failed: timed out")
            return ran

    # The activation refuses the tree, as it does one root does not own outright.
    manager = Stuck(activate_exit=1)
    # The caller hears why the copy failed, not why its cleanup did…
    with pytest.raises(SandboxError, match=r"could not activate claude-code 2\.1\.300"):
        runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.300")
    # …and the source is still removed after the stage could not be.
    assert manager.runs[-1] == ["docker", "rm", "source-container"]


def test_a_copy_that_cannot_start_fails_as_the_copy_and_still_cleans_up(downloaded, monkeypatch):
    """A ``docker cp`` that cannot even start fails the copy, as one that exits non-zero does."""

    def no_process(argv, **_kwargs):
        raise OSError(errno.EMFILE, "Too many open files")

    monkeypatch.setattr(tree_copy.subprocess, "Popen", no_process)
    manager = FakeManager()
    with pytest.raises(SandboxError, match=r"could not copy claude-code 2\.1\.300 into this chat"):
        runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.300")
    assert manager.copies == []
    assert manager.execs[-1][0][:2] == ["rm", "-rf"]
    assert manager.runs[-1] == ["docker", "rm", "source-container"]


def test_a_version_this_host_never_downloaded_says_how_to_fix_it(downloaded):
    with pytest.raises(SandboxError, match="update the agent again"):
        runtime_install.ensure_downloaded_runtime(FakeManager(), None, "claude-code", "2.1.301")


def test_a_listing_that_failed_does_not_say_the_version_is_missing(downloaded):
    downloaded.held_ls_exit = 1
    with pytest.raises(SandboxError, match="could not list") as failed:
        runtime_install.ensure_downloaded_runtime(FakeManager(), None, "claude-code", "2.1.300")
    assert type(failed.value) is SandboxError


def test_a_chat_gone_mid_call_says_so_before_any_image_is_looked_up(downloaded):
    """Even for a version this host never downloaded: the chat is what went missing."""

    class Gone(FakeManager):
        def require(self, spec):
            super().require(spec)
            raise SandboxError("chat sandbox is missing")

    with pytest.raises(SandboxError, match="chat sandbox is missing"):
        runtime_install.ensure_downloaded_runtime(Gone(), None, "claude-code", "2.1.301")
    assert downloaded.calls == [["container", "inspect", "chat"]]


def test_a_runner_restarting_mid_copy_leaves_the_copy_alone(downloaded):
    """A runner restarting while a chat copies the CLI removes its install work."""

    class Manager(FakeManager):
        """Creates the source container through Docker."""

        def run(self, argv, *, timeout):
            self.runs.append(argv)
            return subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, check=False
            )

        def run_bytes(self, argv, *, timeout, stdin=None, input_bytes=None):
            # The runner restarts while the files stream into the chat.
            _downloads()._remove_leftovers()
            return super().run_bytes(argv, timeout=timeout, stdin=stdin)

    manager = Manager()
    runtime_install.ensure_downloaded_runtime(manager, None, "claude-code", "2.1.300")

    (source,) = downloaded.containers
    assert ["rm", "-f", source] not in downloaded.calls
    assert len(manager.copies) == 1


def _leak_a_copy_source(docker: FakeDocker, version: str) -> str:
    """Copy ``version`` into a chat whose process dies before removing its source."""

    class Dying(FakeManager):
        def run(self, argv, *, timeout):
            self.runs.append(argv)
            if argv[1] == "rm":
                return SimpleNamespace(returncode=0, stdout="", stderr="")
            return subprocess.run(
                argv, capture_output=True, text=True, timeout=timeout, check=False
            )

    runtime_install.ensure_downloaded_runtime(Dying(), None, "claude-code", version)
    (source,) = (c for c in docker.containers if c not in docker.removed)
    return source


def test_a_copy_source_left_behind_goes_once_it_is_old_and_its_version_with_it(docker):
    """The leaked source pins its version's image: Docker refuses to remove it."""
    clock = Clock()
    downloads = _downloads(clock=clock)
    held = _held(docker, "2.1.200")
    source = _leak_a_copy_source(docker, "2.1.200")
    docker.now += 3599
    downloads.apply([])

    _cleaned_up(downloads, clock)

    assert source not in docker.removed
    assert held in docker.images
    # Still owed, so a host with nothing to download tries again.
    assert downloads._cleanup_due
    # Only this deployment's copy sources, and only those an hour old.
    pruned = {tuple(call) for call in docker.calls if call[:2] == ["container", "prune"]}
    assert pruned == {
        (
            "container",
            "prune",
            "--force",
            "--filter",
            f"label={runtime_images.SOURCE_LABEL}={NAMESPACE}",
            "--filter",
            "until=1h",
        )
    }

    # An hour on, no copy can still be reading it.
    docker.now += 2
    _clean_up(downloads)

    assert source in docker.removed
    assert held not in docker.images


def test_the_activation_refuses_a_tree_root_does_not_own_outright(tmp_path):
    """The script itself: a file a member could change is never activated."""
    stage = tmp_path / "stage"
    (stage / "2.1.300" / "bin").mkdir(parents=True)
    tool = stage / "2.1.300" / "bin" / "claude"
    tool.write_text("#!/bin/sh\n")
    tool.chmod(0o777)
    target = tmp_path / "runtimes" / "2.1.300"
    target.parent.mkdir()
    result = subprocess.run(
        [
            "python3",
            "-I",
            "-c",
            runtime_install._ACTIVATE,
            str(stage),
            str(target),
            "2.1.300",
            runtime_install.MARKER,
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    # Owned by the test runner's user and writable by anyone: both refuse it.
    assert "not protected" in result.stderr
    assert not target.exists()
