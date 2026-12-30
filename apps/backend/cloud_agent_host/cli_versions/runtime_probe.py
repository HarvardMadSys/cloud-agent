"""Check that a downloaded agent CLI works with this release's driver.

``--version`` proves only that a binary exists, so the probe holds one real turn: a
container from the candidate image with no network, whose main process is
:mod:`cloud_agent_host.cli_versions.runtime_probe_model` on loopback, with the CLI started as a
retained chat starts a member. The version passes when the turn completes with the
model's answer and nothing it printed was a shape the driver gave up on.

An agent that runs only on its owner's own vendor sign-in is started the same way with an
empty login dir: it passes when it refuses the session for want of a sign-in.
"""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from cloud_agent_host.bounded_output import ReadyThread
from cloud_agent_host.cli_connection import ExactBaseUrl, SubscriptionBaseUrl, connection_base_url
from cloud_agent_host.cli_events.normalized_event import MESSAGE, RAW
from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import (
    SANDBOX_GID,
    SANDBOX_PATH,
    _PopenProcess,
    runtime_bin_dir,
)
from cloud_agent_host.drivers import DriverError, LaunchContext, TurnInput
from cloud_agent_host.runtimes.live import get_driver
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired, login_env
from cloud_agent_shared.model_connections import runtime_protocol
from cloud_agent_shared.runtime_catalog import downloadable_runtimes
from cloud_agent_shared.runtime_downloads import reports_version
from cloud_agent_shared.subscriptions import SUBSCRIPTION_VENDORS

logger = logging.getLogger("cloud_agent_host.runtime_probe")

PROBE_MODEL_PORT = 18765
PROBE_TIMEOUT_S = 240.0
_MODEL_READY_S = 20.0

_MEMBER_UID = MEMBER_UID_BASE
_MEMBER_HOME = "/home/agent-member-0"
_WORKDIR = "/workspace"
_STATE_DIR = "/agent-state/runtime-probe"
_ACTIVATION_DIR = f"{_MEMBER_HOME}/activation"
_PROMPT = "Reply with one word."

#: Raw-row reasons that mean the driver could not read a line at all, as prefixes. A line
#: of an unknown type is ordinary: every live dialect passes some through as raw rows.
_STRUCTURAL = ("not json", "not an object")


@dataclass(frozen=True)
class ProbeResult:
    """Whether the version passed, and in a sentence why not."""

    ok: bool
    detail: str = ""


@dataclass(frozen=True)
class ContainerBounds:
    """What a container running a registry package's own code may use: a sandbox's limits."""

    memory: str
    cpus: str


def sandbox_bounds(memory_mib: int, millicores: int) -> ContainerBounds:
    """A sandbox's memory and CPU, written as its own container's are."""
    return ContainerBounds(memory=f"{memory_mib}m", cpus=f"{millicores / 1000:g}")


def _model_source() -> str:
    return (Path(__file__).with_name("runtime_probe_model.py")).read_text(encoding="utf-8")


class _Container:
    """One networkless probe container, removed on close."""

    def __init__(
        self,
        docker: str,
        image: str,
        label: str,
        runtime: str | None,
        bounds: ContainerBounds,
    ) -> None:
        self.docker = docker
        created = subprocess.run(
            [
                docker,
                "create",
                *(["--runtime", runtime] if runtime else []),
                "--network",
                "none",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--pids-limit",
                "1024",
                # No swap beyond the memory limit.
                "--memory",
                bounds.memory,
                "--memory-swap",
                bounds.memory,
                "--cpus",
                bounds.cpus,
                "--label",
                label,
                "--entrypoint",
                "python3",
                image,
                "-I",
                "-c",
                _model_source(),
                str(PROBE_MODEL_PORT),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if created.returncode != 0:
            raise RuntimeError(f"could not create the probe container: {created.stderr.strip()}")
        self.id = created.stdout.strip()

    def run(self, *args: str, user: str, timeout: float = 60) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [self.docker, "exec", "--user", user, self.id, *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def close(self) -> None:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                [self.docker, "rm", "-f", self.id], capture_output=True, timeout=60, check=False
            )


def _prepare(box: _Container, runtime_id: str, version: str) -> str | None:
    """Start the model, lay out a member, and find the binary; an error, or None."""
    started = subprocess.run(
        [box.docker, "start", box.id], capture_output=True, text=True, timeout=60, check=False
    )
    if started.returncode != 0:
        return f"the probe container did not start: {started.stderr.strip()}"
    # As the member: root with every capability dropped could not enter these roots.
    member = f"{_MEMBER_UID}:{SANDBOX_GID}"
    made = box.run("install", "-d", "-m", "0700", _STATE_DIR, _ACTIVATION_DIR, user=member)
    if made.returncode != 0:
        return f"could not prepare the probe member: {made.stderr.strip()}"
    git = box.run(
        "/bin/sh",
        "-c",
        f"git init -q {_WORKDIR} && git -C {_WORKDIR} -c safe.directory={_WORKDIR} "
        "-c user.name=probe -c user.email=probe@localhost commit -q --allow-empty -m probe",
        user=member,
    )
    if git.returncode != 0:
        return f"could not prepare the probe workspace: {git.stderr.strip()}"
    # The whole path: through PATH, the image's default could answer for a missing version.
    binary = f"{runtime_bin_dir(runtime_id, version)}/{downloadable_runtimes()[runtime_id].binary}"
    reported = box.run(binary, "--version", user=member)
    # Either stream: some CLIs print a warning beside the version.
    if reported.returncode != 0 or not (
        reports_version(reported.stdout, version) or reports_version(reported.stderr, version)
    ):
        output = (reported.stdout + reported.stderr).strip()[-200:]
        return f"{binary} does not report version {version} ({output or 'no output'})"
    deadline = time.monotonic() + _MODEL_READY_S
    check = (
        f"import socket,sys;socket.create_connection(('127.0.0.1',{PROBE_MODEL_PORT}),1).close()"
    )
    while time.monotonic() < deadline:
        if box.run("python3", "-I", "-c", check, user=member, timeout=10).returncode == 0:
            return None
        time.sleep(0.25)
    return "the probe model did not start"


def _context(
    box: _Container,
    runtime_id: str,
    version: str,
    *,
    model_base_url: ExactBaseUrl,
    credential: str = "runtime-probe",
    member_config_dir: str | None = None,
    base_env: dict[str, str] | None = None,
    member_login_dir: str | None = None,
) -> LaunchContext:
    path = f"{runtime_bin_dir(runtime_id, version)}:{SANDBOX_PATH}"

    def spawn(argv: list[str], env: dict[str, str]) -> _PopenProcess:
        values = {
            **env,
            "HOME": _MEMBER_HOME,
            "PATH": path,
            "GIT_CONFIG_COUNT": "1",
            "GIT_CONFIG_KEY_0": "safe.directory",
            "GIT_CONFIG_VALUE_0": _WORKDIR,
        }
        command = [
            box.docker,
            "exec",
            "--interactive",
            "--user",
            f"{_MEMBER_UID}:{SANDBOX_GID}",
            "--workdir",
            _WORKDIR,
        ]
        # Named here, valued only in the client's environment: no value is an argument.
        for key in sorted(values):
            command += ["--env", key]
        with ReadyThread("sandbox-stderr") as stderr_thread:
            process = subprocess.Popen(
                [*command, box.id, *argv],
                env={**os.environ, **values},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
            return _PopenProcess(process, stderr_thread=stderr_thread)

    return LaunchContext(
        workdir=_WORKDIR,
        model_base_url=model_base_url,
        credential=credential,
        base_env=dict(base_env or {}),
        state_dir=_STATE_DIR,
        session_state_dir=_STATE_DIR,
        activation_dir=_ACTIVATION_DIR,
        spawn_live=spawn,
        member_config_dir=member_config_dir,
        member_login_dir=member_login_dir,
        runtime_version=version,
    )


def _sign_in_refused(box: _Container, runtime_id: str, version: str) -> ProbeResult:
    """Open a session with an empty login dir: a working CLI refuses it for want of a sign-in."""
    vendor = SUBSCRIPTION_VENDORS[runtime_id]
    member = f"{_MEMBER_UID}:{SANDBOX_GID}"
    home, login = f"{_STATE_DIR}/home", f"{_STATE_DIR}/login"
    made = box.run("install", "-d", "-m", "0700", home, login, user=member)
    if made.returncode != 0:
        return ProbeResult(False, f"could not prepare the probe member: {made.stderr.strip()}")
    session = get_driver(runtime_id).launch_live(
        _context(
            box,
            runtime_id,
            version,
            model_base_url=SubscriptionBaseUrl(vendor.origin),
            credential="",
            member_config_dir=home,
            base_env={**dict(vendor.cli_env), **login_env(vendor, login)},
            member_login_dir=login,
        )
    )
    try:
        session.ensure_started(model=vendor.default_models[0], reasoning_effort=None)
    except SubscriptionSignInRequired:
        return ProbeResult(True)
    except DriverError as exc:
        detail = (session.stderr_text() or "").strip()[-300:]
        return ProbeResult(
            False, f"{runtime_id} {version} did not start: {exc}{f' ({detail})' if detail else ''}"
        )
    finally:
        with contextlib.suppress(Exception):
            session.close()
    return ProbeResult(False, f"{runtime_id} {version} opened a session with nobody signed in")


def _turn(box: _Container, runtime_id: str, version: str) -> ProbeResult:
    from cloud_agent_host.cli_versions.runtime_probe_model import MODEL, REPLY

    # Opened and started as the sandbox manager opens and starts a member
    # (``ResidentTransportFactory``), then given one turn.
    url = f"http://127.0.0.1:{PROBE_MODEL_PORT}/v1"
    model_base_url = connection_base_url(url, runtime_protocol(runtime_id) or "")
    session = get_driver(runtime_id).launch_live(
        _context(box, runtime_id, version, model_base_url=model_base_url)
    )
    try:
        session.ensure_started(model=MODEL, reasoning_effort=None)
        if not session.process_alive():
            detail = (session.stderr_text() or "").strip()[-300:]
            return ProbeResult(
                False, f"{runtime_id} {version} did not start: {detail or 'process exited'}"
            )
        turn = session.start_turn(TurnInput(prompt=_PROMPT, model=MODEL))
        unreadable: list[str] = []
        answered = False
        for event in turn.iter_events():
            if event.event_type == MESSAGE and REPLY in str(event.payload.get("text", "")):
                answered = True
            elif event.event_type == RAW:
                reason = str(event.payload.get("reason", ""))
                if reason.startswith(_STRUCTURAL):
                    unreadable.append(reason)
        result = turn.wait()
    finally:
        with contextlib.suppress(Exception):
            session.close()
    if unreadable:
        return ProbeResult(
            False,
            f"{runtime_id} {version} prints output this release cannot read "
            f"({'; '.join(unreadable[:3])})",
        )
    if result.status != "completed":
        detail = (result.final_output or session.stderr_text() or "").strip()[-300:]
        return ProbeResult(
            False, f"{runtime_id} {version} did not complete a turn: {detail or result.status}"
        )
    if not answered or REPLY not in result.final_output:
        return ProbeResult(
            False,
            f"{runtime_id} {version} completed a turn without the model's answer",
        )
    return ProbeResult(True)


def probe_runtime(
    *,
    docker: str,
    image: str,
    runtime_id: str,
    version: str,
    label: str,
    timeout_s: float = PROBE_TIMEOUT_S,
    container_runtime: str | None,
    bounds: ContainerBounds,
) -> ProbeResult:
    """Check ``runtime_id`` ``version`` from ``image``; never raises.

    ``label`` (``key=value``) marks the probe container, so a runner restarted mid-probe
    can remove what it left behind.
    """
    try:
        box = _Container(docker, image, label, container_runtime, bounds)
    except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
        return ProbeResult(False, str(exc))
    outcome: list[ProbeResult] = []

    def run() -> None:
        try:
            problem = _prepare(box, runtime_id, version)
            if problem:
                outcome.append(ProbeResult(False, problem))
            elif runtime_protocol(runtime_id) is None:
                outcome.append(_sign_in_refused(box, runtime_id, version))
            else:
                outcome.append(_turn(box, runtime_id, version))
        except Exception as exc:  # the probe reports; it does not crash the runner
            logger.warning(
                "runtime probe failed",
                extra={"event": "runtime_probe_error", "runtime": runtime_id, "version": version},
                exc_info=True,
            )
            outcome.append(ProbeResult(False, f"{runtime_id} {version} probe error: {exc}"))

    worker = threading.Thread(target=run, daemon=True, name=f"runtime-probe-{runtime_id}")
    try:
        worker.start()
        worker.join(timeout_s)
    finally:
        # Also ends every exec in it, which unblocks a turn waiting on a hung CLI.
        box.close()
        worker.join(30)
    if not outcome:
        return ProbeResult(False, f"{runtime_id} {version} did not finish a turn in time")
    return outcome[0]
