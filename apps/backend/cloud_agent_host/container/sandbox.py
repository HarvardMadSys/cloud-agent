"""The sandbox boundary: the processes, terminals and backends the runner and sandbox manager use.

In production a turn runs inside its chat group's retained container
(:class:`~cloud_agent_host.container.retained_backend.RetainedChatBackend`), and
:class:`ContainerBackend` configures and attests those containers; :class:`ProcessBackend` is a test
seam that cannot claim a job. A backend takes an argv and hands back a line stream; it does not know
what an agent is.
"""

from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

from cloud_agent_host.bounded_output import (
    ReadyThread,
    TextTail,
    byte_chunks,
    protocol_lines,
    text_chunks,
)
from cloud_agent_host.container.docker_engine import DockerEngine, engine_from_env
from cloud_agent_host.logging_utils import get_logger
from cloud_agent_host.request_prefixes import PrefixRecords
from cloud_agent_host.runtime_images import DownloadedVersions
from cloud_agent_shared.egress import SandboxNetwork, network_from_env
from cloud_agent_shared.errors import SandboxError
from cloud_agent_shared.shared_protocol import HOST_VERSION_MENU_MAX_ITEMS

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator, Mapping
    from typing import IO

    from cloud_agent_host.network.network_guard import HostNetworkGuard
    from cloud_agent_host.shortened_record import ShortenedRecord

logger = get_logger(__name__)

#: containerd's Kata shim, selected with Docker's ``--runtime`` like any other runtime.
KATA_RUNTIME = "io.containerd.kata.v2"

#: Docker 28 (API 1.48) gave a network endpoint its gateway priority, which keeps a group bridge
#: from becoming a relay's default route. The client has to send it and the daemon honour it.
DOCKER_MIN_CLIENT_MAJOR = 28
DOCKER_MIN_API = (1, 48)

#: Image labels the image build writes, such as
#: ``org.freeinference.runtime.claude-code.version=1.2.3`` (the default version) and ``.versions``
#: (the whole menu). An unlabelled image reports no versions rather than a guess.
RUNTIME_VERSION_LABEL_PREFIX = "org.freeinference.runtime."
RUNTIME_VERSION_LABEL_SUFFIX = ".version"
RUNTIME_VERSION_MENU_LABEL_SUFFIX = ".versions"
#: Image-resident helpers, such as the Claude Agent SDK, that take part in a protocol capability but
#: are not selectable Agent CLIs.
HELPER_VERSION_LABEL_PREFIX = "org.freeinference.helper."
#: Where ``deploy/sandbox/install-runtimes.sh`` puts every version. Every CLI resolves its binary
#: through ``PATH``, so selecting a version is a PATH prepend and nothing more.
RUNTIME_BIN_ROOT = "/opt/runtimes"
#: How long a failed read of the sandbox image stands before the image is read again. A read can
#: wait 30 s for Docker.
IMAGE_INSPECT_RETRY_S = 10.0

#: How a version stamp reads the versions downloaded since the image was built: ``"recent"``, the
#: menu last read, seldom waiting for Docker; ``"fresh"``, Docker read now; ``"skip"``, only the
#: image's own menu.
DownloadsRead = Literal["recent", "fresh", "skip"]

# Must match ``useradd --uid`` in deploy/sandbox/Dockerfile.agent-sandbox, or the Agent CLI cannot
# write its own workspace.
SANDBOX_UID = 10001
SANDBOX_GID = 10001
SANDBOX_HOME = "/home/agent"
SANDBOX_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


def runtime_bin_dir(runtime_id: str, version: str) -> str:
    """Where this runtime's ``version`` keeps its binaries inside the image."""
    return f"{RUNTIME_BIN_ROOT}/{runtime_id}/{version}/bin"


def _log_failed_inspect(image: str, detail: str) -> None:
    logger.warning(
        "agent_sandbox_image_inspect_failed",
        extra={
            "event": "agent_sandbox_image_inspect_failed",
            "image": image,
            "detail": detail[:300],
        },
    )


def _labelled(labels: dict[str, Any], prefix: str, suffix: str) -> dict[str, str]:
    """The labels named ``prefix``, an id, then ``suffix``, keyed by that id."""
    return {
        key[len(prefix) : -len(suffix)]: value
        for key, value in labels.items()
        if isinstance(value, str)
        and key.startswith(prefix)
        and key.endswith(suffix)
        and len(key) > len(prefix) + len(suffix)
    }


def _split_menu(menu: str, default: str) -> list[str]:
    """The versions a runtime offers, in the label's order, with ``default`` always among them."""
    offered = [version for part in menu.split(",") if (version := part.strip())]
    if default and default not in offered:
        offered.insert(0, default)
    return offered


def runtime_menus(labels: dict[str, Any]) -> dict[str, list[str]]:
    """The CLI versions a sandbox image's labels say it holds, by runtime, default first.

    A container has the labels of the image it was made from. A runtime with no list of versions
    has its default alone.
    """
    menus = _labelled(labels, RUNTIME_VERSION_LABEL_PREFIX, RUNTIME_VERSION_MENU_LABEL_SUFFIX)
    defaults = _labelled(labels, RUNTIME_VERSION_LABEL_PREFIX, RUNTIME_VERSION_LABEL_SUFFIX)
    return {
        runtime_id: _split_menu(menus.get(runtime_id, ""), default)
        for runtime_id, default in defaults.items()
    }


def _bounded_menu(menu: list[str], own: int, needed: Collection[str]) -> list[str]:
    """``menu`` cut to what a heartbeat or a claim may carry.

    ``menu`` is the image's ``own`` versions, default first, then the ones downloaded since, oldest
    first. Left off first: downloaded versions, oldest first, then the image's own from its tail. A
    ``needed`` version (a target, or what a chat runs) goes only when nothing else is left. The
    default always stays.
    """
    excess = len(menu) - HOST_VERSION_MENU_MAX_ITEMS
    if excess <= 0:
        return menu
    order = [*range(own, len(menu)), *range(own - 1, 0, -1)]
    order.sort(key=lambda at: menu[at] in needed)
    left_off = set(order[:excess])
    return [version for at, version in enumerate(menu) if at not in left_off]


class TerminalNotSupportedError(SandboxError):
    """Raised when a backend cannot safely provide persistent terminals."""


#: Where a chat's durable harness state lives in its writable layer. Constant on purpose: Claude
#: Code derives its session-file path from its config dir, so a path that moved between turns would
#: strand native state.
STATE_MOUNT_TARGET = "/agent-state"


@dataclass
class SandboxSpec:
    """Everything a backend needs to run one job's agent."""

    argv: list[str]
    workdir: str
    env: dict[str, str] = field(default_factory=dict)
    #: Keep stdin open for a resident session.
    live_input: bool = False
    #: A terminal that runs ``argv`` as this member slot: a member's own sign-in.
    member_slot: int | None = None
    #: ``argv`` opens no connection, so it starts without the GitHub relay's trust installed.
    offline: bool = False


class SandboxProcess(ABC):
    """A running agent, exposing a line stream and a kill switch."""

    #: What stands in for a line of ``lines`` past the byte limit, given its start; ``None``
    #: refuses the line, which ends the process.
    shorten_line: Callable[[str], str | ShortenedRecord | None] | None = None

    @abstractmethod
    def lines(self) -> Iterator[str]:
        """Yield the agent's stdout, line by line, as it is produced."""

    def chunks(self) -> Iterator[str]:
        """Yield bounded stdout chunks."""
        yield from self.lines()

    def byte_chunks(self) -> Iterator[bytes]:
        """Yield bounded stdout chunks as read, before decoding, so they can be counted."""
        for chunk in self.chunks():
            yield chunk.encode()

    @staticmethod
    def _pipe_bytes(pipe: IO[str] | None) -> Iterator[bytes]:
        """Read an adapter's pipe in bounded chunks of raw bytes."""
        assert pipe is not None
        yield from byte_chunks(pipe)

    @abstractmethod
    def kill(self) -> None:
        """Terminate the agent immediately."""

    @abstractmethod
    def wait(self) -> int:
        """Wait for exit and return the status code."""

    def abandon(self) -> None:
        """Stop a process its caller is giving up on because of an error.

        A failure is logged, not raised. A failed kill is tried once more: a command only just asked
        for may have had nothing to kill yet.
        """
        for _ in range(2):
            try:
                self.kill()
            except Exception:
                logger.warning("sandbox_process_abandon_failed", exc_info=True)
            else:
                break
        with contextlib.suppress(Exception):
            self.wait()

    @abstractmethod
    def stderr_text(self) -> str:
        """Return whatever the agent wrote to stderr."""

    #: The member request meter's records, split from stderr by ``sieve_stderr``.
    _prefix_records: PrefixRecords | None = None

    def sieve_stderr(self, chunk: str) -> str:
        """Take the member request meter's records out of one stderr chunk, returning the rest."""
        if self._prefix_records is None:
            self._prefix_records = PrefixRecords()
        return self._prefix_records.feed(chunk)

    def request_prefixes(self) -> list[dict[str, Any]]:
        """The request-meter records read from stderr since the last call."""
        records = self._prefix_records
        return records.take() if records is not None else []

    def write_line(self, text: str) -> None:
        """Write one line to the agent's stdin; refused unless spawned with ``live_input``."""
        raise SandboxError("this sandbox process was not spawned with live input")

    def close_stdin(self) -> None:
        """Signal end-of-input to a live process. No-op without live input."""
        return

    def poll(self) -> int | None:
        """Reap-if-exited: the exit code, or ``None`` while still running."""
        return None


class TerminalProcess(ABC):
    """A byte-oriented interactive terminal inside one sandbox: a PTY stream, stdin and resizing."""

    #: The shell this terminal runs, as its owner sees it named.
    shell: str = "sh"

    @abstractmethod
    def chunks(self) -> Iterator[bytes]:
        """Yield terminal output bytes until the terminal reaches EOF."""

    @abstractmethod
    def write(self, data: bytes) -> None:
        """Write bytes to the terminal's stdin."""

    def hurry_input(self, by: float | None) -> None:
        """Have input that is being written end by ``by`` (monotonic); ``None`` lifts that."""
        return

    @abstractmethod
    def resize(self, rows: int, cols: int) -> None:
        """Resize the terminal window."""

    def suspend(self) -> None:
        """Pause the terminal's complete process hierarchy."""
        raise TerminalNotSupportedError("this terminal backend cannot suspend process trees")

    def resume(self) -> None:
        """Resume a terminal process hierarchy paused by :meth:`suspend`."""
        raise TerminalNotSupportedError("this terminal backend cannot resume process trees")

    @abstractmethod
    def kill(self) -> None:
        """Terminate the terminal and its complete process hierarchy."""

    @abstractmethod
    def wait(self) -> int:
        """Wait for exit and return the status code."""


class SandboxBackend(ABC):
    """Creates isolated execution environments for agent jobs."""

    name: str = "abstract"

    def sandbox_metadata(self) -> dict[str, str]:
        """Return trusted, owner-visible metadata for this execution backend."""
        return {"sandbox_backend": self.name}

    def version_stamp(
        self, *, downloads: DownloadsRead = "recent", inspect: bool = True
    ) -> dict[str, Any]:
        """What actually runs here, for the host heartbeat to report."""
        return {}

    @abstractmethod
    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        """Start the agent and return a handle to it."""

    def spawn_terminal(self, spec: SandboxSpec, *, rows: int, cols: int) -> TerminalProcess:
        """Start an interactive terminal and return its byte-stream handle."""
        raise TerminalNotSupportedError(
            "interactive terminals require the container or kata sandbox backend; "
            f"the {self.name!r} backend cannot guarantee whole-session cleanup"
        )

    def preflight(self) -> None:
        """Raise :class:`SandboxError` if this backend cannot run here, before a job is claimed."""
        return

    def adopt_rules_verification(self, payload: Mapping[str, Any]) -> None:
        """Take the host's verification of its network rules from the turn it handed over."""
        return

    def base_env(self) -> dict[str, str]:
        """The environment a process starts with inside this sandbox."""
        return {}


# ── process: no isolation ──────────────────────────────────────────────


class _PopenProcess(SandboxProcess):
    """Wraps a plain ``subprocess.Popen``.

    stderr is drained on a background thread from the start: left unread, a chatty agent fills the
    pipe and blocks forever.
    """

    def __init__(
        self, process: subprocess.Popen[str], *, stderr_thread: ReadyThread | None = None
    ) -> None:
        self._process = process
        self._stderr_tail = TextTail()
        self._stderr_thread: threading.Thread | None = None
        if process.stderr is not None:
            self._stderr_thread = (stderr_thread or ReadyThread("sandbox-stderr")).give(
                self._drain_stderr
            )

    def _drain_stderr(self) -> None:
        assert self._process.stderr is not None
        for chunk in text_chunks(self._process.stderr):
            self._stderr_tail.append(chunk)

    def write_line(self, text: str) -> None:
        stdin = self._process.stdin
        if stdin is None:
            raise SandboxError("this sandbox process was not spawned with live input")
        stdin.write(text.rstrip("\n") + "\n")
        stdin.flush()

    def close_stdin(self) -> None:
        stdin = self._process.stdin
        if stdin is not None:
            with contextlib.suppress(OSError):
                stdin.close()

    def poll(self) -> int | None:
        return self._process.poll()

    def lines(self) -> Iterator[str]:
        try:
            yield from protocol_lines(self.chunks(), shorten=self.shorten_line)
        except SandboxError:
            self.kill()
            raise

    def chunks(self) -> Iterator[str]:
        assert self._process.stdout is not None
        yield from text_chunks(self._process.stdout)

    def byte_chunks(self) -> Iterator[bytes]:
        yield from self._pipe_bytes(self._process.stdout)

    def kill(self) -> None:
        self._process.kill()

    def wait(self) -> int:
        return self._process.wait()

    def stderr_text(self) -> str:
        # Only an exited child is waited for: a live one keeps its stderr open, so its drain cannot
        # finish.
        if self._stderr_thread is not None and self._process.poll() is not None:
            self._stderr_thread.join(timeout=5)
        return self._stderr_tail.text()


class ProcessBackend(SandboxBackend):
    """Unisolated subprocess backend, a unit-test seam that cannot claim a runnable job."""

    name = "process"

    def __init__(self, *, acknowledged_unsafe: bool = False) -> None:
        self._acknowledged = acknowledged_unsafe

    def preflight(self) -> None:
        """Refuse to run unisolated unless explicitly acknowledged."""
        if not self._acknowledged:
            raise SandboxError(
                "the 'process' sandbox backend provides no isolation: the agent "
                "runs as the runner's own user, which means it can read the "
                "host and clone credentials out of /proc and act as the trusted "
                "runner. Set AGENT_SANDBOX_ALLOW_UNISOLATED=1 to accept that "
                "(only valid single-tenant, where an ephemeral VM is the real "
                "boundary), or use AGENT_SANDBOX_BACKEND=container."
            )

    def base_env(self) -> dict[str, str]:
        """The host's essentials: the agent runs on this host."""
        return {
            key: os.environ[key]
            for key in ("PATH", "HOME", "LANG", "LC_ALL", "TERM", "TMPDIR")
            if key in os.environ
        }

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        """Start the agent directly on this host."""
        with ReadyThread("sandbox-stderr") as stderr_thread:
            process = subprocess.Popen(
                spec.argv,
                cwd=spec.workdir,
                env=spec.env,
                stdin=subprocess.PIPE if spec.live_input else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            return _PopenProcess(process, stderr_thread=stderr_thread)


# ── container: docker / kata ───────────────────────────────────────────


class ContainerBackend(SandboxBackend):
    """Configure and attest retained chat containers, optionally VM-isolated.

    ``runtime=None`` gives a shared-kernel container, reasonable only for repositories you already
    trust; untrusted multi-tenant code needs a VM-backed runtime such as :data:`KATA_RUNTIME`. Every
    chat group gets its own bridge, guarded on the host by one rule set
    (:mod:`cloud_agent_shared.egress`).
    """

    name = "container"

    def __init__(
        self,
        *,
        image: str,
        runtime: str | None = None,
        docker_binary: str = "docker",
        sandbox_network: SandboxNetwork | None = None,
        sandbox_namespace: str = "default",
        network_helper_image: str | None = None,
        keep_network_helper: bool = False,
        uid: int = SANDBOX_UID,
        gid: int = SANDBOX_GID,
        engine: DockerEngine | None = None,
    ) -> None:
        self.image = image
        self.runtime = runtime
        self.docker_binary = docker_binary
        # Answers plain inspects from the daemon's socket, where the CLI reaches that same socket.
        self.engine = engine
        # None only for a backend that builds no group network: the candidate check, and tests.
        self.sandbox_network = sandbox_network
        # The image the host-rule helper runs from; None, which every deployment uses, means this
        # process's own container image.
        self.network_helper_image = network_helper_image
        # Whether the guard keeps a long-lived host-rule helper between steps: only for a process
        # that outlives its steps, the runner's host service and the sandbox manager.
        self.keep_network_helper = keep_network_helper
        self._network_guard: HostNetworkGuard | None = None
        # Whether this turn's child holds its host service's verification of the rules.
        self._rules_handed_over = False
        if not sandbox_namespace or "\x00" in sandbox_namespace or len(sandbox_namespace) > 128:
            raise ValueError("sandbox_namespace must be a non-empty value of at most 128 bytes")
        if sandbox_network is not None and sandbox_network.namespace != sandbox_namespace:
            raise ValueError("sandbox_network belongs to a different sandbox namespace")
        # A Docker daemon may host sibling stacks with their own control planes; lifecycle discovery
        # must never adopt another stack's containers.
        self.sandbox_namespace = sandbox_namespace
        self.uid = uid
        self.gid = gid
        # The image is pinned for this backend's lifetime, so one inspect answers every heartbeat.
        self._version_stamp: dict[str, Any] | None = None
        # When an inspect that failed may be made again, by the monotonic clock.
        self._stamp_retry_at = 0.0
        # One inspect at a time: who asks meanwhile waits for its answer.
        self._stamp_lock = threading.Lock()
        # Versions downloaded since the image was built, which change while the process runs.
        self.downloaded_versions = DownloadedVersions(docker_binary, sandbox_namespace)
        # What the last stamp too long to report left off, per runtime.
        self._left_off: dict[str, list[str]] = {}
        # Filled by preflight, and kept out of the cached image stamp.
        self._kernel_probe: dict[str, str | None] = {
            "host_kernel": os.uname().release,
            "guest_kernel": None,
        }

    def sandbox_metadata(self) -> dict[str, str]:
        """Describe the concrete container image and optional VM runtime."""
        metadata = {
            "sandbox_backend": self.name,
            "sandbox_image": self.image,
        }
        if self.runtime:
            metadata["sandbox_runtime"] = self.runtime
        return metadata

    def version_stamp(
        self, *, downloads: DownloadsRead = "recent", inspect: bool = True
    ) -> dict[str, Any]:
        """Report runtime, image, CLI versions and the preflight kernel probe.

        ``sandbox_runtime`` is always present: ``""`` attests runc on the shared kernel, where
        absent would read as "not reported". Digest and versions degrade to empty when the inspect
        fails, so liveness reporting never depends on the local image store. The inspect is then
        made again after some seconds. Without ``inspect`` it is left to another caller: an image
        nobody has read yet is reported as a failed read.
        """
        image = self._image_stamp() if inspect else self._version_stamp
        if image is None or not (inspect or image["sandbox_image_digest"]):
            return {**self._unread_stamp(), **self._kernel_probe}
        stamp = {**image, **self._kernel_probe}
        own = stamp.get("runtime_versions_available") or {}
        menus = {runtime: list(versions) for runtime, versions in own.items()}
        downloaded = (
            {}
            if downloads == "skip"
            else self.downloaded_versions.versions(fresh=downloads == "fresh")
        )
        for runtime, versions in downloaded.items():
            # After the image's own menu, whose head is the default a job with no selection runs.
            menu = menus.setdefault(runtime, [])
            menu.extend(version for version in versions if version not in menu)
        stamp["runtime_versions_available"] = self._bounded(menus, own, report=downloads != "skip")
        return stamp

    def _bounded(
        self, menus: dict[str, list[str]], own: dict[str, list[str]], *, report: bool = True
    ) -> dict[str, list[str]]:
        """Each runtime's menu, no longer than the control plane accepts.

        It refuses a longer one with the whole beat or claim, which takes this host out of the pool.
        ``report`` logs what was left off.
        """
        if all(len(menu) <= HOST_VERSION_MENU_MAX_ITEMS for menu in menus.values()):
            if report:
                self._left_off = {}
            return menus
        needed = self.downloaded_versions.needed()
        bounded = {
            runtime: _bounded_menu(
                menu,
                len(own.get(runtime) or []),
                {version for held, version in needed if held == runtime},
            )
            for runtime, menu in menus.items()
        }
        left_off = {
            runtime: [version for version in menu if version not in bounded[runtime]]
            for runtime, menu in menus.items()
            if len(menu) != len(bounded[runtime])
        }
        if report and left_off != self._left_off:
            # Once per change, not on every beat and claim that asks.
            self._left_off = left_off
            logger.warning(
                "agent_runtime_versions_left_off",
                extra={
                    "event": "agent_runtime_versions_left_off",
                    "left_off": left_off,
                    "detail": (
                        f"a runtime's version menu lists at most {HOST_VERSION_MENU_MAX_ITEMS} "
                        "versions; this host does not offer the ones left off"
                    ),
                },
            )
        return bounded

    def image_menu(self) -> dict[str, list[str]]:
        """The versions the image itself holds, default first, without the downloaded ones."""
        menus = self._image_stamp().get("runtime_versions_available") or {}
        return {runtime: list(versions) for runtime, versions in menus.items()}

    def _image_stamp(self) -> dict[str, Any]:
        """What the image says of itself: kept once read, and a failed read for some seconds."""
        with self._stamp_lock:
            held = self._version_stamp
            if held is not None and (
                held["sandbox_image_digest"] or time.monotonic() < self._stamp_retry_at
            ):
                return held
            stamp = self._collect_version_stamp()
            if not stamp["sandbox_image_digest"]:
                self._stamp_retry_at = time.monotonic() + IMAGE_INSPECT_RETRY_S
            self._version_stamp = stamp
            return stamp

    def _unread_stamp(self) -> dict[str, Any]:
        return {
            "sandbox_runtime": self.runtime or "",
            "sandbox_image_digest": "",
            "runtime_versions": {},
            "runtime_versions_available": {},
            "helper_versions": {},
        }

    def _collect_version_stamp(self) -> dict[str, Any]:
        stamp = self._unread_stamp()
        try:
            proc = subprocess.run(
                [self.docker_binary, "image", "inspect", self.image, "--format", "{{json .}}"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            _log_failed_inspect(self.image, str(exc))
            return stamp
        if proc.returncode != 0:
            _log_failed_inspect(self.image, proc.stderr.strip())
            return stamp
        try:
            info = json.loads(proc.stdout.strip() or "{}")
        except json.JSONDecodeError as exc:
            _log_failed_inspect(self.image, str(exc))
            return stamp
        if not isinstance(info, dict):
            return stamp
        # RepoDigests is stable across hosts pulling the image; a locally built image has only its
        # Id.
        digests = info.get("RepoDigests")
        if isinstance(digests, list) and digests and isinstance(digests[0], str):
            stamp["sandbox_image_digest"] = digests[0]
        elif isinstance(info.get("Id"), str):
            stamp["sandbox_image_digest"] = info["Id"]
        labels = (info.get("Config") or {}).get("Labels") or {}
        if isinstance(labels, dict):
            stamp["runtime_versions"] = _labelled(
                labels, RUNTIME_VERSION_LABEL_PREFIX, RUNTIME_VERSION_LABEL_SUFFIX
            )
            stamp["runtime_versions_available"] = runtime_menus(labels)
            stamp["helper_versions"] = _labelled(
                labels, HELPER_VERSION_LABEL_PREFIX, RUNTIME_VERSION_LABEL_SUFFIX
            )
        return stamp

    def require_sandbox_network(self) -> SandboxNetwork:
        """This deployment's network, or a refusal naming what is missing."""
        if self.sandbox_network is None:
            raise SandboxError(
                "no sandbox network is configured for this backend; set "
                "AGENT_EGRESS_CHAT_NETWORK_POOL, AGENT_EGRESS_DNS_SERVER and "
                "AGENT_RELAY_NETWORK"
            )
        return self.sandbox_network

    def network_guard(self) -> HostNetworkGuard:
        """The one guard of this process, shared by every manager it builds."""
        if self._network_guard is None:
            from cloud_agent_host.network import network_guard_helper
            from cloud_agent_host.network.network_guard import HostNetworkGuard

            self._network_guard = HostNetworkGuard(
                self.require_sandbox_network(),
                docker_binary=self.docker_binary,
                helper_image=self.network_helper_image,
                spawn=network_guard_helper.spawn_helper if self.keep_network_helper else None,
            )
        return self._network_guard

    def adopt_rules_verification(self, payload: Mapping[str, Any]) -> None:
        """Take the host service's verification of the rules for this turn's child.

        ``payload`` is the turn handed over, carrying it under ``network_guard.VERIFICATION_KEY``. A
        missing, failed or malformed one raises, and the child declines the turn. One already older
        than an activation would trust is not taken, and the network check installs and reads back
        the rules itself.
        """
        from cloud_agent_host.network.network_guard import VERIFICATION_KEY

        self._rules_handed_over = self.network_guard().adopt(payload.get(VERIFICATION_KEY))

    def base_env(self) -> dict[str, str]:
        """The image's own environment, not the runner's.

        ``HOME`` must exist in the image and be writable by the sandbox user: every agent CLI writes
        state there.
        """
        return {"HOME": SANDBOX_HOME, "PATH": SANDBOX_PATH, "LANG": "C.UTF-8"}

    def preflight(self, *, check_network: bool = True) -> None:
        """Verify the container runtime is usable before accepting jobs.

        ``check_network=False`` validates only the runtime: candidate checks have no deployment
        network, and host qualification leaves the network, which can change between turns, to each
        child.
        """
        if self.runtime == KATA_RUNTIME:
            from cloud_agent_host.runtime_qualification import check_runtime_state

            check_runtime_state()
        # One Docker process answers whether the daemon answers and which versions it has.
        try:
            versions = self._docker_versions()
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"{self.docker_binary} is not usable: {exc}") from exc
        if versions.returncode != 0:
            raise SandboxError(
                f"{self.docker_binary} is not usable: {versions.stderr.strip()[:200]}"
            )
        if self.runtime == KATA_RUNTIME:
            # Import here: retained operations depend on these base primitives.
            from cloud_agent_host.container.chat_sandbox import ChatSandboxManager

            # The observer probe boots a container with the production runtime and image, so its
            # kernel is the evidence.
            self._kernel_probe = {"host_kernel": os.uname().release, "guest_kernel": None}
            guest_kernel = ChatSandboxManager(self).probe_guest_observer()
            self._kernel_probe["guest_kernel"] = self.validate_guest_kernel(guest_kernel)
        else:
            self._probe_kernel_boundary()
        if check_network:
            self.check_network(versions)
        if self.runtime is None:
            logger.warning(
                "agent_sandbox_shared_kernel",
                extra={
                    "event": "agent_sandbox_shared_kernel",
                    "detail": (
                        "container backend without a VM-isolated runtime: fine for "
                        "trusted repositories, not for untrusted multi-tenant code"
                    ),
                },
            )

    def _probe_kernel_boundary(self) -> None:
        self._kernel_probe = {"host_kernel": os.uname().release, "guest_kernel": None}
        # Docker's implicit default and explicit runc are the same shared-kernel boundary.
        if not self.runtime or self.runtime == "runc":
            return
        argv = [
            self.docker_binary,
            "run",
            "--rm",
            "--network",
            "none",
            "--runtime",
            self.runtime,
            "--entrypoint",
            "/bin/sh",
            self.image,
            "-c",
            "uname -r",
        ]
        try:
            probe = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                timeout=120,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SandboxError(f"could not probe sandbox runtime {self.runtime!r}: {exc}") from exc
        if probe.returncode != 0:
            raise SandboxError(
                f"could not start sandbox image {self.image!r} under runtime "
                f"{self.runtime!r}: {probe.stderr.strip()[:200]}"
            )
        lines = [line.strip() for line in probe.stdout.splitlines() if line.strip()]
        if not lines:
            raise SandboxError(
                f"sandbox runtime {self.runtime!r} returned no guest kernel from uname -r"
            )
        self._kernel_probe["guest_kernel"] = self.validate_guest_kernel(lines[-1])

    def validate_guest_kernel(self, guest_kernel: object) -> str | None:
        """Return the observed kernel, refusing a missing one or, under Kata, a shared one."""
        if not isinstance(guest_kernel, str) or not guest_kernel.strip():
            raise SandboxError(
                f"sandbox runtime {self.runtime!r} returned no guest kernel from uname -r"
            )
        guest_kernel = guest_kernel.strip()
        host_kernel = os.uname().release
        if guest_kernel == host_kernel:
            if self.runtime == KATA_RUNTIME:
                raise SandboxError(
                    f"sandbox runtime {self.runtime!r} reported the host kernel "
                    f"{host_kernel!r}; refusing to claim VM isolation"
                )
            return None
        return guest_kernel

    def check_network(self, versions: subprocess.CompletedProcess[str] | None = None) -> None:
        """Refuse to accept work until this host enforces the sandbox network.

        The relay network must be ``internal``: relays are found there, and it is never a route a
        sandbox could use. Then the guard installs the rules and reads them back from the kernel; a
        turn's child holding its host service's verification uses that while an activation would
        still trust it. ``versions`` is an answer :meth:`_docker_versions` has just given.
        """
        network = self.require_sandbox_network()
        self._require_gateway_priority(versions)
        probe = subprocess.run(
            [
                self.docker_binary,
                "network",
                "inspect",
                network.relay_network,
                "--format",
                "{{.Internal}}",
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if probe.returncode != 0:
            raise SandboxError(
                f"the relay network {network.relay_network!r} does not exist: "
                f"{probe.stderr.strip()[:200]}. No group could reach its relays."
            )
        if probe.stdout.strip().lower() != "true":
            raise SandboxError(
                f"the relay network {network.relay_network!r} is not `internal`. It is "
                "where the MCP relay is discovered, and must not route anywhere."
            )
        if self._rules_handed_over:
            self.network_guard().ensure()
        else:
            self.network_guard().ensure(max_age_s=0)

    def _docker_versions(self) -> subprocess.CompletedProcess[str]:
        """Ask Docker for its client's version and its daemon's API version."""
        return subprocess.run(
            [
                self.docker_binary,
                "version",
                "--format",
                "{{.Client.Version}} {{.Server.APIVersion}}",
            ],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def _require_gateway_priority(self, versions: subprocess.CompletedProcess[str] | None) -> None:
        """Refuse a Docker too old to keep group bridges off the relays' routes."""
        probe = versions if versions is not None else self._docker_versions()
        client, _, api = probe.stdout.strip().partition(" ")
        try:
            client_major = int(client.split(".")[0])
            server_api = tuple(int(part) for part in api.split(".")[:2])
        except ValueError:
            client_major, server_api = 0, (0, 0)
        if (
            probe.returncode != 0
            or client_major < DOCKER_MIN_CLIENT_MAJOR
            or server_api < DOCKER_MIN_API
        ):
            raise SandboxError(
                "the sandbox network needs Docker 28 or newer, client and daemon: relays "
                "join each group bridge with a gateway priority, so that bridge never "
                f"becomes their default route (client {client or 'unknown'}, daemon API "
                f"{api or 'unknown'})"
            )

    def spawn(self, spec: SandboxSpec) -> SandboxProcess:
        """Refuse: commands run through a ``RetainedChatBackend``, inside the group's container."""
        raise SandboxError("a container backend runs nothing itself; use a RetainedChatBackend")


# ── selection ──────────────────────────────────────────────────────────


def build_backend_from_env(
    env: dict[str, str] | None = None,
    *,
    with_network: bool = True,
    keep_network_helper: bool = False,
) -> SandboxBackend:
    """Construct the backend the ``AGENT_SANDBOX_*`` settings describe (ENVIRONMENT.md).

    ``AGENT_SANDBOX_BACKEND`` is ``kata`` by default, ``container`` for a shared kernel, or
    ``process``, a non-claimable test seam. Only the candidate check, which runs no group, passes
    ``with_network=False``.
    """
    source = env if env is not None else dict(os.environ)
    choice = (source.get("AGENT_SANDBOX_BACKEND") or "kata").strip().lower()

    if choice == "process":
        return ProcessBackend(
            acknowledged_unsafe=source.get("AGENT_SANDBOX_ALLOW_UNISOLATED", "") not in ("", "0")
        )
    if choice in ("container", "docker", "kata"):
        image = (source.get("AGENT_SANDBOX_IMAGE") or "").strip()
        if not image:
            raise ValueError(
                "AGENT_SANDBOX_BACKEND=" + choice + " needs AGENT_SANDBOX_IMAGE. "
                "There is no default: an unqualified name would be resolved "
                "through Docker Hub, and this image is what an untrusted agent "
                "runs inside."
            )
        namespace = source.get("AGENT_SANDBOX_NAMESPACE") or "default"
        return ContainerBackend(
            image=image,
            runtime=KATA_RUNTIME if choice == "kata" else None,
            engine=engine_from_env(source),
            # No fallback: a missing namespace, pool, resolver or relay network refuses here.
            sandbox_network=network_from_env(source) if with_network else None,
            sandbox_namespace=namespace,
            keep_network_helper=keep_network_helper,
        )
    raise SandboxError(
        f"unknown AGENT_SANDBOX_BACKEND {choice!r}; expected process, container or kata"
    )
