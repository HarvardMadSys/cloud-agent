"""What a member's UID does before its CLI starts runs in one exec, unchanged."""

from __future__ import annotations

import base64
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from tests.support.owners import launch_connection

from cloud_agent_host import resident_transport
from cloud_agent_host.container.chat_sandbox import (
    MEMBER_UID_BASE,
    ChatSandboxManager,
    ChatSandboxSpec,
)
from cloud_agent_host.container.chat_sandbox_inspect import container_inspection
from cloud_agent_host.container.chat_sandbox_members import (
    MEMBER_REAPER_TARGET,
    left_commands_reaper_source,
)
from cloud_agent_host.container.chat_sandbox_models import (
    BROWSER_SERVICE_UID,
    MCP_RUNNER_UID_BASE,
    MCP_SERVICE_UID,
    SIGN_IN_ENV,
    RetainedChatLost,
    claude_member_config_dir,
)
from cloud_agent_host.container.sandbox import KATA_RUNTIME, ContainerBackend, SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.launch import inference as inference_facet
from cloud_agent_host.member_setup import mcp_helpers
from cloud_agent_host.member_setup.compat_helper import helper_key
from cloud_agent_host.member_setup.member_homes import PRIVATE_MEMBER_HOME_PROLOGUE
from cloud_agent_host.member_setup.member_preparation import (
    REQUEST_ENV,
    REQUEST_LIMIT_BYTES,
    RUNNER,
    TOOL_HOOKS_SCRIPT,
    MemberPreparation,
    MemberStep,
    _request,
)
from cloud_agent_host.resident_transport import ResidentLaunch, ResidentTransportFactory
from cloud_agent_host.runtimes.base import MERGED_MCP_SERVER_NAME, AgentRuntime
from cloud_agent_host.runtimes.claude import member as claude_member
from cloud_agent_host.runtimes.codex import member as codex_member
from cloud_agent_host.runtimes.pi import member as pi_member
from cloud_agent_host.sandbox_browser import LAUNCHER
from cloud_agent_host.sandbox_mcp import GATEWAY
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_shared.environment import BoundEnvironment, EnvironmentVariable
from cloud_agent_shared.sandbox_mcp import (
    SANDBOX_MCP_SERVER_NAME,
    SANDBOX_MCP_URL,
    SandboxMcpServer,
)

#: This host's programs that a launch puts in the container as root.
_INSTALLED_PROGRAMS = (
    *mcp_helpers._helpers("pi"),
    *mcp_helpers._helpers("opencode"),
    *mcp_helpers._shipped((Path(GATEWAY).name,)),
)

_SPEC = ChatSandboxSpec(
    thread_id="athr_member",
    sandbox_id="asbx_group",
    generation=1,
    runtime_id="claude-code",
    resident_slot_capacity=4,
)


class _LocalExec:
    """Runs each exec on this host, as the guest would: the runner, or one command."""

    def __init__(self, environment: dict[str, str] | None = None) -> None:
        self.environment = environment
        self.calls: list[tuple[list[str], dict[str, Any]]] = []
        self.reaper_ensured = 0
        self.backend = SimpleNamespace(runtime=None)

    def exec_capture(self, _spec, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        environment = dict(os.environ) if self.environment is None else self.environment
        return subprocess.run(
            argv,
            input=kwargs.get("input_bytes"),
            capture_output=True,
            cwd=kwargs["workdir"],
            env={**environment, **(kwargs.get("env") or {})},
            timeout=kwargs["timeout_s"],
            check=False,
        )

    def ensure_member_process_reaper(self, _spec) -> None:
        self.reaper_ensured += 1


def _preparation(manager: Any) -> MemberPreparation:
    return MemberPreparation(manager, _SPEC, user_uid=os.getuid(), user_gid=os.getgid())


def _step(
    script: str, *, failure: str = "step failed", timeout_s: float = 10, **changes: Any
) -> MemberStep:
    return MemberStep(
        ("/bin/sh", "-c", script),
        timeout_s=timeout_s,
        failure=lambda stderr: SandboxError(f"{failure}: " + stderr.decode()[-300:]),
        **changes,
    )


def _queue(preparation: MemberPreparation, *steps: MemberStep) -> None:
    preparation.add(*steps, user_uid=os.getuid(), user_gid=os.getgid())


def test_a_second_retryable_failure_is_raised():
    manager = _LocalExec()
    preparation = _preparation(manager)
    secured: list[str] = []
    _queue(
        preparation,
        _step("true"),
        _step(
            "echo still squatted >&2; exit 75",
            failure="home",
            retry_status=75,
            before_retry=lambda: secured.append("collections"),
        ),
    )

    with pytest.raises(SandboxError, match="home: still squatted"):
        preparation.run()
    assert secured == ["collections"]


def test_a_step_that_outlives_its_timeout_fails_as_its_exec_did(tmp_path):
    manager = _LocalExec()
    preparation = _preparation(manager)
    after = tmp_path / "after"
    _queue(preparation, _step("exec sleep 30", timeout_s=0.1), _step(f"touch {after}"))

    with pytest.raises(SandboxError, match=r"chat sandbox exec failed: /bin/sh timed out"):
        preparation.run()
    assert not after.exists()


def test_each_step_sees_the_environment_its_own_exec_gave_it(tmp_path):
    """The sandbox image sets no locale, so Python's start adds one to ``os.environ``."""
    exec_environment = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "LANG": ""}
    manager = _LocalExec(exec_environment)
    preparation = _preparation(manager)
    seen = tmp_path / "seen"
    _queue(preparation, _step("true"), _step(f"env > {seen}"))

    preparation.run()

    # Run the same redirected command: bash can exec-optimize a bare `env`,
    # changing SHLVL even without the preparation runner.
    alone = tmp_path / "seen-alone"
    subprocess.run(["/bin/sh", "-c", f"env > {alone}"], env=exec_environment, cwd="/", check=True)
    assert sorted(seen.read_bytes().splitlines()) == sorted(alone.read_bytes().splitlines())
    assert b"LC_CTYPE" not in seen.read_bytes()


def test_a_reap_spares_exactly_the_runner_running_it():
    """The reaper kills every process of its UID not in its baseline, save itself."""
    manager = _LocalExec()
    preparation = _preparation(manager)
    # Stands in for the reaper: its baseline must name its parent, the runner,
    # by (pid, start time) as the reaper reads them, after what the host sent.
    check = (
        "import os, sys\n"
        "baseline = sys.stdin.buffer.read().decode('ascii')\n"
        "parent = os.getppid()\n"
        "with open(f'/proc/{parent}/stat', encoding='ascii') as handle:\n"
        "    started = handle.read().rsplit(') ', 1)[1].split()[19]\n"
        "sys.exit(0 if baseline == f'41 400\\n{parent} {started}\\n' else 3)\n"
    )
    reap = MemberStep(
        ("python3", "-c", check),
        timeout_s=10,
        failure=lambda stderr: SandboxError("reap failed: " + stderr.decode()),
        input_bytes=b"41 400\n",
        reaps=True,
    )
    _queue(preparation, reap, _step("true"))

    preparation.run()

    assert manager.reaper_ensured == 1, "the reaper is in place before the exec"


def test_a_runner_that_ends_early_fails_the_step_it_was_in(tmp_path, capsys):
    """Killed mid-queue: the step it was in failed as the exec did; a soft one goes on."""
    reports = b'{"status": 0, "stderr": ""}\n'
    manager = _LocalExec()
    calls: list[list[str]] = []

    def killed(_spec, argv, **kwargs):
        calls.append(list(argv))
        if argv[:2] == ["python3", "-I"]:
            return subprocess.CompletedProcess(argv, 137, reports, b"killed")
        return manager.exec_capture(_spec, argv, **kwargs)

    hard = _preparation(SimpleNamespace(exec_capture=killed, backend=manager.backend))
    _queue(hard, _step("true"), _step("true", failure="state"), _step("true"))
    with pytest.raises(SandboxError, match=r"^state: killed$"):
        hard.run()

    after = tmp_path / "after"
    soft = _preparation(SimpleNamespace(exec_capture=killed, backend=manager.backend))
    _queue(soft, _step("true"), _step("true", soft="hooks not merged"), _step(f"touch {after}"))
    soft.run()
    assert "hooks not merged: step failed: killed" in capsys.readouterr().err
    assert after.exists(), "what the killed runner never reached runs in an exec of its own"
    assert calls[-1] == ["/bin/sh", "-c", f"touch {after}"]


def _kata(manager: _LocalExec) -> _LocalExec:
    manager.backend = SimpleNamespace(runtime=KATA_RUNTIME)
    return manager


def test_kata_runs_the_queue_in_one_exec_without_stdin(tmp_path):
    """Kata can close an exec's output with its stdin, which would lose the later reports."""
    manager = _kata(_LocalExec())
    preparation = _preparation(manager)
    log = tmp_path / "log"
    _queue(
        preparation,
        _step(f"cat >> {log}", input_bytes=b"first\n"),
        _step(f"echo second >> {log}"),
    )

    preparation.run()

    assert log.read_text() == "first\nsecond\n"
    ((argv, kwargs),) = manager.calls
    assert argv == ["python3", "-I", "-c", RUNNER]
    assert kwargs["input_bytes"] is None
    assert set(kwargs["env"]) == {REQUEST_ENV}


def test_kata_reap_failure_stops_all_following_steps(tmp_path):
    manager = _kata(_LocalExec())
    preparation = _preparation(manager)
    after = tmp_path / "after"
    reap = _step(
        'read line; test "$line" = baseline || exit 12; exit 9',
        failure="reap",
        input_bytes=b"baseline\n",
        reaps=True,
    )
    _queue(preparation, reap, _step(f"touch {after}"))

    with pytest.raises(SandboxError, match=r"^reap:"):
        preparation.run()

    assert manager.reaper_ensured == 1
    assert len(manager.calls) == 1
    assert not after.exists()


def test_kata_soft_failure_continues_and_retry_preserves_order(tmp_path, capsys):
    manager = _kata(_LocalExec())
    preparation = _preparation(manager)
    secured = tmp_path / "secured"
    after = tmp_path / "after"
    _queue(
        preparation,
        _step("echo hooks-error >&2; exit 2", soft="hooks not installed"),
        _step(
            f"test -f {secured} || exit 75",
            retry_status=75,
            before_retry=lambda: secured.touch(),
        ),
        _step(f"touch {after}"),
    )

    preparation.run()

    assert "hooks not installed: step failed: hooks-error" in capsys.readouterr().err
    assert secured.exists() and after.exists()
    assert len(manager.calls) == 2, "the queue, then its rest once the home was secured"


def test_a_queue_too_long_for_one_variable_runs_one_step_at_a_time(tmp_path):
    manager = _LocalExec()
    preparation = _preparation(manager)
    copy = tmp_path / "copy"
    large = b"x" * REQUEST_LIMIT_BYTES
    _queue(preparation, _step(f"cat > {copy}", input_bytes=large), _step(f"echo end >> {copy}"))

    preparation.run()

    assert copy.read_bytes() == large + b"end\n"
    assert [argv[0] for argv, _kwargs in manager.calls] == ["/bin/sh", "/bin/sh"]


def test_the_longest_batched_queue_fits_one_environment_string(tmp_path):
    """Linux refuses a longer one with E2BIG, before the runner starts."""
    manager = _LocalExec()
    preparation = _preparation(manager)
    copy = tmp_path / "copy"

    def steps(size: int) -> list[MemberStep]:
        return [_step(f"cat > {copy}", input_bytes=b"x" * size), _step("true")]

    size = 3 * ((REQUEST_LIMIT_BYTES - len(_request(steps(0)))) // 4)
    assert REQUEST_LIMIT_BYTES - 4 < len(_request(steps(size))) <= REQUEST_LIMIT_BYTES
    _queue(preparation, *steps(size))

    preparation.run()

    assert len(manager.calls) == 1
    assert copy.stat().st_size == size


def test_steps_whose_reports_were_lost_run_again_one_by_one(tmp_path, caplog):
    """The runner ended well, so nothing failed; the launch goes on without its reports."""
    manager = _LocalExec()
    log = tmp_path / "log"

    def truncated(spec, argv, **kwargs):
        result = manager.exec_capture(spec, argv, **kwargs)
        if argv[-1] == RUNNER:
            result.stdout = result.stdout.splitlines(keepends=True)[0]
        return result

    preparation = _preparation(SimpleNamespace(exec_capture=truncated, backend=manager.backend))
    _queue(preparation, *(_step(f"echo {name} >> {log}") for name in ("a", "b", "c")))

    preparation.run()

    assert log.read_text().split() == ["a", "b", "c", "b", "c"]
    assert [argv[0] for argv, _kwargs in manager.calls] == ["python3", "/bin/sh", "/bin/sh"]
    assert [record.event for record in caplog.records] == ["member_preparation_reports_lost"]


def _failing_alone(manager: _LocalExec, error: Exception) -> SimpleNamespace:
    """``manager``, whose steps named ``fails`` raise ``error`` in an exec of their own."""

    def capture(spec, argv, **kwargs):
        if argv[-1] == "fails":
            raise error
        return manager.exec_capture(spec, argv, **kwargs)

    return SimpleNamespace(exec_capture=capture, backend=manager.backend)


_TIMED_OUT = SandboxError("chat sandbox exec failed: timed out after 10 seconds")


def test_a_soft_step_whose_own_exec_fails_costs_no_launch(tmp_path, capsys):
    after = tmp_path / "after"
    preparation = _preparation(_failing_alone(_LocalExec(), _TIMED_OUT))
    _queue(
        preparation,
        _step("true"),
        _step("fails", soft="hooks not installed"),
        _step(f"cat > {after}", input_bytes=b"x" * REQUEST_LIMIT_BYTES),
    )

    preparation.run()

    assert f"hooks not installed: {_TIMED_OUT}" in capsys.readouterr().err
    assert after.exists()


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        pytest.param({}, _TIMED_OUT, id="a-step-the-launch-needs"),
        pytest.param({"soft": "hooks"}, RetainedChatLost("replaced"), id="a-lost-container"),
    ],
)
def test_any_other_exec_failure_stops_the_launch(tmp_path, changes, error):
    after = tmp_path / "after"
    preparation = _preparation(_failing_alone(_LocalExec(), error))
    _queue(
        preparation,
        _step("true"),
        _step("fails", **changes),
        _step(f"cat > {after}", input_bytes=b"x" * REQUEST_LIMIT_BYTES),
    )

    with pytest.raises(type(error), match=str(error)):
        preparation.run()
    assert not after.exists()


def test_a_soft_step_that_times_out_in_its_own_exec_leaves_no_process(tmp_path, capsys):
    """Its late write would go over what the CLI has written since."""
    manager = _LocalExec()
    preparation = _preparation(manager)
    late = tmp_path / "late"
    _queue(
        preparation,
        _step("true"),
        _step(
            f"(sleep 1.5; touch {late}) & wait",
            timeout_s=0.5,
            soft="hooks not installed",
        ),
        _step("cat > /dev/null", input_bytes=b"x" * REQUEST_LIMIT_BYTES),
    )

    preparation.run()

    assert "hooks not installed: chat sandbox exec failed" in (err := capsys.readouterr().err)
    assert "timed out after 0.5 seconds" in err
    time.sleep(1.5)
    assert not late.exists()
    assert manager.calls[1][1]["timeout_s"] > 0.5, "the host would give up before the guest"


def _losing_reports(
    manager: _LocalExec, kept: int, returncode: int, *, stderr: bytes | None = None
) -> SimpleNamespace:
    """``manager``, whose runner exits with ``returncode`` and loses all but ``kept`` reports.

    ``stderr`` stands for what the runner wrote there, when that is lost too.
    """

    def capture(spec, argv, **kwargs):
        result = manager.exec_capture(spec, argv, **kwargs)
        if argv[-1] == RUNNER and result.returncode:
            assert result.returncode == returncode
            result.stdout = b"".join(result.stdout.splitlines(keepends=True)[:kept])
            if stderr is not None:
                result.stderr = stderr
        return result

    return SimpleNamespace(exec_capture=capture, backend=manager.backend)


@pytest.mark.parametrize("kept", [0, 1, 2])
@pytest.mark.parametrize("repaired", [True, False])
def test_an_untrusted_home_whose_report_was_lost_is_still_secured(tmp_path, kept, repaired):
    secured, log = tmp_path / "secured", tmp_path / "log"
    secures: list[bool] = []

    def secure() -> None:
        secures.append(True)
        if repaired:
            secured.touch()

    preparation = _preparation(_losing_reports(_LocalExec(), kept, returncode=75))
    _queue(
        preparation,
        _step(f"echo first >> {log}"),
        _step(f"echo soft >> {log}; exit 1", soft="hooks"),
        _step(
            f"test -f {secured} || {{ echo squatted >&2; exit 75; }}",
            failure="home",
            retry_status=75,
            before_retry=secure,
        ),
        _step(f"echo after >> {log}"),
    )

    if repaired:
        preparation.run()
    else:
        with pytest.raises(SandboxError, match="home: squatted"):
            preparation.run()
    assert secures == [True]
    assert log.read_text().split() == ["first", "soft", *(["after"] if repaired else [])]


@pytest.mark.parametrize("kept", [0, 1, 2, 3])
def test_the_error_names_the_step_that_failed_when_several_reports_were_lost(
    tmp_path, caplog, kept
):
    after = tmp_path / "after"
    preparation = _preparation(_losing_reports(_LocalExec(), kept, returncode=1))
    _queue(
        preparation,
        _step("true", failure="cleanup"),
        _step("true", failure="stale"),
        _step("exit 1", soft="hooks"),
        _step("echo not closed >&2; exit 1", failure="home"),
        _step(f"touch {after}"),
    )

    with pytest.raises(SandboxError, match=r"^home: not closed\n$"):
        preparation.run()

    assert not after.exists()
    assert [record.event for record in caplog.records] == ["member_preparation_reports_lost"]
    assert f"{kept} of 4 reports" in caplog.text


def test_a_timeout_whose_report_was_lost_is_still_called_one():
    preparation = _preparation(_losing_reports(_LocalExec(), 0, returncode=1))
    _queue(preparation, _step("true"), _step("sleep 30", timeout_s=0.2))

    with pytest.raises(SandboxError, match=r"/bin/sh timed out after 0\.2 seconds"):
        preparation.run()


@pytest.mark.parametrize(
    "stderr",
    [
        b"",
        b"home: not closed",
        b'{"step": 9, "status": 1, "stderr": ""}',
        b'{"step": 1, "status": 1, "stderr": ""}',
        b'{"step": true, "status": 1, "stderr": ""}',
        b'{"step": 2, "status": 0, "stderr": ""}',
    ],
)
def test_a_failure_that_nothing_names_goes_to_the_first_step_that_can_stop_the_queue(stderr):
    preparation = _preparation(_losing_reports(_LocalExec(), 1, returncode=1, stderr=stderr))
    _queue(
        preparation,
        _step("true"),
        _step("true", soft="hooks"),
        _step("true", failure="first"),
        _step("exit 1", failure="second"),
    )

    with pytest.raises(SandboxError, match=r"^first: "):
        preparation.run()


@pytest.mark.parametrize("kept", [0, 1])
def test_a_home_with_another_uids_files_is_refused_though_its_report_was_lost(tmp_path, kept):
    """The refusal moves the home away, so a second run of the step would accept an empty one."""
    tools = tmp_path / "bin"
    tools.mkdir()
    # Only root could give a file another owner, so this ``find`` takes one name for such a file.
    fake = tools / "find"
    fake.write_text(
        "#!/bin/sh\n"
        'case "$*" in *-xdev*) test ! -e "$1/foreign" || echo "$1/foreign";; '
        f'*) exec {shutil.which("find")} "$@";; esac\n'
    )
    fake.chmod(0o755)
    root = tmp_path / "root"
    home = root / "codex" / "member"
    home.mkdir(parents=True)
    root.chmod(0o1700)
    home.parent.chmod(0o3770)
    (home / "foreign").touch()
    after = tmp_path / "after"
    prologue = f"set -eu; target={home}; trusted={os.getuid()}; {PRIVATE_MEMBER_HOME_PROLOGUE}"
    manager = _LocalExec({"PATH": f"{tools}:{os.environ['PATH']}"})
    preparation = _preparation(_losing_reports(manager, kept, returncode=1))
    _queue(
        preparation,
        _step("true", soft="hooks"),
        _step(prologue, failure="home", retry_status=75, before_retry=lambda: None),
        _step(f"touch {after}"),
    )

    with pytest.raises(SandboxError, match="home: member provider home holds another UID files"):
        preparation.run()

    assert not after.exists()
    assert not home.exists(), "the step ran again and made an empty home"
    assert [path.name.partition("-")[0] for path in home.parent.iterdir()] == ["member.refused"]


def test_a_step_for_another_uid_is_refused():
    preparation = _preparation(_LocalExec())
    with pytest.raises(ValueError, match="as the member it is queued for"):
        preparation.add(_step("true"), user_uid=os.getuid() + 1, user_gid=os.getgid())


# ── a member's launch ─────────────────────────────────────────────────────


def _name(argv: list[str]) -> str:
    """Which member command ``argv`` is."""
    script = argv[argv.index("-c") + 1] if "-c" in argv else ""
    if MEMBER_REAPER_TARGET in argv:
        return "reap"
    if script == left_commands_reaper_source():
        return "reap-but-sign-in"
    if script == TOOL_HOOKS_SCRIPT:
        return "hooks"
    for marker, name in (
        ("resident-*.pid", "stale"),
        ("member home is not this member", "closed"),
        ("Claude history path is not a directory", "claude-home"),
        (".freeinference-member-state-v1", "home"),
        (".cloud-agent-model-connection", "history"),
        ("mkdir -m 3770", "collections"),
        ('cat > "$temporary"', "inference-env"),
    ):
        if marker in script:
            return name
    return argv[0]


#: The sandbox's shared browser service, started as its own user before each CLI,
#: and the first launch's revoke of any sandbox MCP admission the slot held. Both
#: run beside the member's own queue and end before any code of the member's runs.
_BROWSER = ("exec", LAUNCHER, BROWSER_SERVICE_UID)
_MCP_REVOKE = ("exec", GATEWAY, 0)


class _Guest:
    """Records each exec of a launch, and the queue each runner exec carries."""

    def __init__(self, statuses: dict[str, list[int]] | None = None) -> None:
        self.events: list[tuple[str, Any, int | None]] = []
        #: What each step of a runner's queue reads.
        self.inputs: list[bytes] = []
        self.statuses = statuses or {}

    def exec_capture(self, _spec, argv, **kwargs):
        if argv == ["python3", "-I", "-c", RUNNER]:
            steps = json.loads(kwargs["env"][REQUEST_ENV])
            names = [_name(step["argv"]) for step in steps]
            self.inputs += [base64.b64decode(step["input"] or "") for step in steps]
            self.events.append(("runner", names, kwargs["user_uid"]))
            reports = []
            for name in names:
                status = self.statuses.get(name, [0]).pop(0) if self.statuses.get(name) else 0
                reports.append(json.dumps({"status": status, "stderr": ""}) + "\n")
                if status != 0:
                    break
            stdout = "".join(reports).encode()
            return subprocess.CompletedProcess(argv, 0, stdout, b"")
        name = _name(argv)
        self.events.append(("exec", name, kwargs.get("user_uid")))
        status = self.statuses.get(name, [0]).pop(0) if self.statuses.get(name) else 0
        return subprocess.CompletedProcess(argv, status, b"", b"")


def _launched(guest: _Guest, *beside: tuple[str, Any, int | None]) -> list[tuple[str, Any, Any]]:
    """The launch's own steps in order, once each of ``beside`` is known to have run with them.

    ``beside`` (the browser and the revoke by default) ran once, before the first of the
    member's code: a plugin installer or the CLI.
    """
    beside = beside or (_BROWSER, _MCP_REVOKE)
    own = [event for event in guest.events if event not in beside]
    code = next((event for event in own if event[0] in ("install", "spawn")), None)
    before = guest.events if code is None else guest.events[: guest.events.index(code)]
    assert sorted(event for event in before if event in beside) == sorted(beside)
    assert len(guest.events) == len(own) + len(beside)
    return own


def _manager(guest: _Guest) -> ChatSandboxManager:
    manager = ChatSandboxManager(ContainerBackend(image="img", sandbox_namespace="ns"))
    # The reaper was found in this container at an earlier census.
    proven = manager.exact.proven.record(
        _SPEC,
        container_inspection(
            {"Id": "container", "Name": "/chat", "State": {"Status": "running", "Running": True}}
        ),
    )
    manager.exact.proven.note_helper(proven, MEMBER_REAPER_TARGET)
    # So was this host's member loopback service, which a direct plan's CLI
    # starts behind: once found, a launch spends no exec on it.
    manager.exact.proven.note_helper(proven, helper_key())
    manager.exec_capture = manager.commands.exec_capture = guest.exec_capture
    manager.spawn = lambda *_a, **_kw: guest.events.append(("spawn", None, None))
    manager.await_member_launch = lambda *_a, **_kw: None
    # And each program of this host that a launch installs as root.
    for program in _INSTALLED_PROGRAMS:
        manager.exact.proven.note_helper(proven, program.key)
    return manager


def _launch(runtime_id: str, *, slot: int = 1, **changes: Any) -> ResidentLaunch:
    return replace(
        ResidentLaunch(
            thread_id="athr_member",
            runtime_id=runtime_id,
            runtime_version=None,
            native_session_id="native-member",
            model="model",
            reasoning_effort=None,
            credential="residency-grant",
            slot_id=slot,
            **launch_connection(runtime_id),
        ),
        **changes,
    )


_OWNER_SECRET = BoundEnvironment(
    binding_id="binding",
    variables=[EnvironmentVariable(name="ANTHROPIC_API_KEY", value="owner-" + "7" * 20)],
)


@pytest.fixture
def driver(monkeypatch):
    """A driver that, like Claude's, merges its hooks before it spawns."""
    seen: list[Any] = []

    def session(context, runtime_id):
        if runtime_id == "claude-code" and context.install_tool_hooks is not None:
            try:
                context.install_tool_hooks({"hooks": {"PreToolUse": []}})
            except Exception as exc:  # what ClaudeCodeLiveSession does
                print(f"tool hooks not installed: {exc}", file=sys.stderr)
        seen.append(context)
        return SimpleNamespace(
            ensure_started=lambda **_kw: context.spawn_live(
                ["agent", "app-server"], dict(context.base_env)
            ),
            process_alive=lambda: True,
            close=lambda: None,
            # A model connection's CLI lists no models for its owner.
            listed_models=(),
        )

    monkeypatch.setattr(
        resident_transport,
        "get_driver",
        lambda runtime_id: SimpleNamespace(
            launch_live=lambda context: session(context, runtime_id),
            launch_resident_live=lambda context, session_id: session(context, runtime_id),
        ),
    )
    return seen


@pytest.mark.parametrize(
    ("runtime_id", "queue"),
    [
        # Claude reaps before its home, as it always has; the hook merge follows.
        ("claude-code", ["reap", "stale", "closed", "claude-home", "hooks"]),
        # The others prepared their home at open, and reaped at the spawn.
        ("codex", ["closed", "home", "reap", "stale", "history"]),
        ("pi", ["closed", "reap", "stale"]),
    ],
)
def test_a_launch_runs_its_member_steps_in_one_exec_in_their_order(driver, runtime_id, queue):
    guest = _Guest()
    factory = ResidentTransportFactory(_manager(guest))

    factory.open(_SPEC, _launch(runtime_id))

    assert _launched(guest) == [
        ("runner", queue, MEMBER_UID_BASE + 1),
        ("spawn", None, None),
    ]


@pytest.mark.parametrize("runtime_id", ["claude-code", "codex"])
def test_a_launch_beside_an_open_sign_in_leaves_it_open(driver, runtime_id):
    """Its owner is signing in in the Terminal: the start ends the slot's other processes."""
    guest = _Guest()

    ResidentTransportFactory(_manager(guest)).open(_SPEC, _launch(runtime_id), sign_in_open=True)

    runner, spawn = _launched(guest)
    login = member_login_dir(1, "athr_member")
    assert {"cli_closed": False, "cli_starts": True, "sign_in": f"{SIGN_IN_ENV}={login}"} in [
        json.loads(sent) for sent in guest.inputs if sent.startswith(b"{")
    ]
    assert "reap" not in runner[1]
    assert runner[1].count("reap-but-sign-in") == 1
    assert runner[1].index("stale") == runner[1].index("reap-but-sign-in") + 1
    assert spawn[0] == "spawn"


@pytest.mark.parametrize("runtime_id", ["codex", "pi"])
def test_owner_credentials_are_written_by_their_own_exec_after_the_reap(driver, runtime_id):
    """Until the reap ends, a process an earlier launch left could read the runner's input."""
    guest = _Guest()
    factory = ResidentTransportFactory(_manager(guest))

    factory.open(_SPEC, _launch(runtime_id, environment=_OWNER_SECRET))

    (runner, write, spawn) = _launched(guest)
    assert runner[0] == "runner" and "reap" in runner[1]
    assert write == ("exec", "inference-env", MEMBER_UID_BASE + 1)
    assert spawn[0] == "spawn"


@pytest.mark.parametrize("runtime_id", ["claude-code", "codex", "pi"])
def test_plugin_installers_find_their_slot_reaped_and_home_prepared(
    monkeypatch, driver, runtime_id
):
    guest = _Guest()
    factory = ResidentTransportFactory(_manager(guest))

    def install(*_args, **_kwargs):
        guest.events.append(("install", None, None))
        return {}

    for module, installer in (
        (claude_member, "install_claude_plugins"),
        (codex_member, "install_codex_plugins"),
        (pi_member, "install_other_runtime_plugins"),
    ):
        monkeypatch.setattr(module, installer, install)
    plugins = (
        ({"plugin": "@owner/plugin@1.2.3"},)
        if runtime_id == "pi"
        else ({"plugin": "review@fixture", "marketplace": "owner/marketplace"},)
    )
    launch = _launch(runtime_id, plugins=plugins, environment=_OWNER_SECRET)

    factory.open(_SPEC, launch)

    home = {"claude-code": ["claude-home"], "codex": ["home"], "pi": []}[runtime_id]
    after = {"claude-code": ["hooks"], "codex": ["history"], "pi": []}[runtime_id]
    assert _launched(guest) == [
        ("runner", ["reap", "stale", "closed", *home], MEMBER_UID_BASE + 1),
        ("install", None, None),
        # After the installers, alone, as before: its failure is the driver's to report.
        *(("exec", name, MEMBER_UID_BASE + 1) for name in after),
        ("exec", "inference-env", MEMBER_UID_BASE + 1),
        ("spawn", None, None),
    ]


def test_the_browser_and_the_revoke_run_beside_the_members_queue(driver):
    """Each waits here for the other two to have begun, which one after another never ends."""
    guest = _Guest()
    manager = _manager(guest)
    together = threading.Barrier(3, timeout=10)
    recorded = manager.exec_capture

    def meet(spec, argv, **kwargs):
        together.wait()
        return recorded(spec, argv, **kwargs)

    manager.exec_capture = manager.commands.exec_capture = meet

    ResidentTransportFactory(manager).open(_SPEC, _launch("claude-code"))

    assert [event[0] for event in _launched(guest)] == ["runner", "spawn"]


def test_a_launch_that_fails_leaves_no_step_running(driver):
    """A revoke still running then could undo the admission of the slot's next launch."""
    guest = _Guest({"home": [1]})
    manager = _manager(guest)
    failed = threading.Event()
    recorded = manager.exec_capture

    def late_revoke(spec, argv, **kwargs):
        if argv[0] == GATEWAY:
            assert failed.wait(10)
            time.sleep(0.05)
        result = recorded(spec, argv, **kwargs)
        if argv == ["python3", "-I", "-c", RUNNER]:
            failed.set()
        return result

    manager.exec_capture = manager.commands.exec_capture = late_revoke

    with pytest.raises(DriverError, match="codex member state could not be prepared"):
        ResidentTransportFactory(manager).open(_SPEC, _launch("codex"))

    assert guest.events[-1] == _MCP_REVOKE


def test_a_failed_hook_merge_in_the_queue_still_starts_the_cli(driver, capsys):
    guest = _Guest({"hooks": [1]})
    factory = ResidentTransportFactory(_manager(guest))

    factory.open(_SPEC, _launch("claude-code"))

    assert guest.events[-1] == ("spawn", None, None)
    assert "tool hooks not installed: tool hooks could not be installed" in capsys.readouterr().err


def test_a_home_that_cannot_be_prepared_stops_the_launch_before_its_reap(driver):
    guest = _Guest({"home": [1]})
    factory = ResidentTransportFactory(_manager(guest))

    with pytest.raises(DriverError, match="codex member state could not be prepared"):
        factory.open(_SPEC, _launch("codex"))

    assert _launched(guest) == [
        ("runner", ["closed", "home", "reap", "stale", "history"], MEMBER_UID_BASE + 1),
    ]


@pytest.mark.parametrize("runtime_id", ["claude-code", "codex", "pi"])
def test_a_home_that_cannot_be_closed_stops_the_launch(driver, runtime_id):
    """The CLI's own files are open to the group: only the closed home keeps them private."""
    guest = _Guest({"closed": [1]})

    with pytest.raises(DriverError, match="member home could not be closed"):
        ResidentTransportFactory(_manager(guest)).open(_SPEC, _launch(runtime_id))

    assert not [event for event in guest.events if event[0] == "spawn"]


def test_an_untrusted_collection_is_secured_and_the_queue_resumed_from_the_home(driver):
    guest = _Guest({"home": [75, 0]})
    factory = ResidentTransportFactory(_manager(guest))

    factory.open(_SPEC, _launch("opencode"))

    assert _launched(guest) == [
        ("runner", ["closed", "home", "reap", "stale"], MEMBER_UID_BASE + 1),
        ("exec", "collections", None),  # as the sandbox user, never a member
        ("runner", ["home", "reap", "stale"], MEMBER_UID_BASE + 1),
        ("spawn", None, None),
    ]


#: A launch with a sandbox MCP server, and the three steps that serve it: the
#: admission as root, the gateway as its own user, then the slot's runner.
_SANDBOX_SERVER = SandboxMcpServer(
    alias="playwright",
    command="npx",
    args=("-y", "@playwright/mcp@0.0.83", "--cdp-endpoint", "${CLOUD_AGENT_BROWSER_CDP}"),
)
_ADMIT = ("exec", GATEWAY, 0)
_GATEWAY_START = ("exec", GATEWAY, MCP_SERVICE_UID)
_RUNNER_START = ("exec", GATEWAY, MCP_RUNNER_UID_BASE + 1)


def _with_sandbox_server() -> ResidentLaunch:
    return _launch(
        "claude-code",
        mcp_server_ids=("memory",),
        mcp_base_url="http://relay:18093",
        mcp_credential="member-mcp-" + "5" * 24,
        sandbox_mcp_servers=(_SANDBOX_SERVER,),
    )


@pytest.mark.parametrize(
    ("statuses", "steps"),
    [
        ([1], [_ADMIT]),
        # Among others, a gateway whose address another user holds.
        ([0, 1], [_ADMIT, _GATEWAY_START]),
        ([0, 0, 1], [_ADMIT, _GATEWAY_START, _RUNNER_START]),
    ],
    ids=["admission", "gateway", "runner"],
)
def test_a_cli_is_not_told_of_sandbox_servers_its_launch_could_not_serve(driver, statuses, steps):
    """Told of them, the CLI would send its MCP credential to whatever holds the address."""
    guest = _Guest({GATEWAY: statuses})

    ResidentTransportFactory(_manager(guest)).open(_SPEC, _with_sandbox_server())

    assert _launched(guest, _BROWSER)[: len(steps)] == steps
    (context,) = driver
    assert context.mcp_config.sandbox is False
    endpoints = AgentRuntime.relay_urls(context.mcp_config)
    assert SANDBOX_MCP_SERVER_NAME not in endpoints
    # The chat keeps its relay's servers, and its turn.
    assert MERGED_MCP_SERVER_NAME in endpoints
    assert guest.events[-1] == ("spawn", None, None)


def test_a_cli_is_told_of_its_sandbox_servers_once_they_are_served(driver):
    guest = _Guest()

    ResidentTransportFactory(_manager(guest)).open(_SPEC, _with_sandbox_server())

    # All before the member's own queue, which the CLI's configuration follows.
    assert _launched(guest, _BROWSER)[:4] == [
        _ADMIT,
        _GATEWAY_START,
        _RUNNER_START,
        ("runner", ["reap", "stale", "closed", "claude-home", "hooks"], MEMBER_UID_BASE + 1),
    ]
    (context,) = driver
    assert context.mcp_config.sandbox is True
    assert AgentRuntime.relay_urls(context.mcp_config)[SANDBOX_MCP_SERVER_NAME] == SANDBOX_MCP_URL


def test_the_hooks_reach_the_members_own_settings_through_the_queue(driver):
    guest = _Guest()
    captured: list[dict[str, Any]] = []
    manager = _manager(guest)
    recorded = manager.exec_capture

    def capture(spec, argv, **kwargs):
        if argv == ["python3", "-I", "-c", RUNNER]:
            captured.extend(json.loads(kwargs["env"][REQUEST_ENV]))
        return recorded(spec, argv, **kwargs)

    manager.exec_capture = capture

    ResidentTransportFactory(manager).open(_SPEC, _launch("claude-code"))

    hooks = captured[-1]
    assert hooks["argv"][4:] == [
        claude_member_config_dir(1, "athr_member"),
        "/agent-state/tool-marks.log",
    ]
    assert json.loads(base64.b64decode(hooks["input"])) == {"hooks": {"PreToolUse": []}}
    assert hooks["soft"] is True and hooks["timeout"] == 10
    assert all(not step["soft"] for step in captured[:-1])


def test_claude_slot_is_reaped_before_new_member_launch_state(monkeypatch):
    """Moved from test_shared_session_supervisor; the side steps end before the CLI starts."""
    events: list[str] = []
    contexts: list[Any] = []
    manager = SimpleNamespace(
        backend=SimpleNamespace(gid=10001, base_env=lambda: {}),
        reap_member_processes=lambda *_args, **_kwargs: events.append("reap"),
        exec_capture=lambda _spec, argv, **_kwargs: (
            events.append(
                {LAUNCHER: "browser", GATEWAY: "mcp", "/bin/sh": "home closed"}.get(
                    argv[0], argv[0]
                )
            )
            or subprocess.CompletedProcess(argv, 0, b"", b"")
        ),
        spawn=lambda *_args, **_kwargs: events.append("spawn"),
        await_member_launch=lambda *_args, **_kwargs: None,
    )
    manager.commands = manager
    factory = ResidentTransportFactory(manager)  # type: ignore[arg-type]
    monkeypatch.setattr(
        claude_member, "prepare_member_state", lambda *_args: events.append("prepare")
    )
    # A direct plan's CLI starts behind its request meter, installed last.
    monkeypatch.setattr(
        inference_facet, "install_compat_helper", lambda *_args: events.append("helper")
    )

    def launch_live(context):
        contexts.append(context)
        return SimpleNamespace(
            ensure_started=lambda **_kwargs: context.spawn_live(["claude"], {}),
            process_alive=lambda: True,
        )

    monkeypatch.setattr(
        resident_transport, "get_driver", lambda _runtime: SimpleNamespace(launch_live=launch_live)
    )

    factory.open(_SPEC, _launch("claude-code", native_session_id=None, thread_id="athr_new"))

    assert [event for event in events if event not in ("browser", "mcp")] == [
        "reap",
        "prepare",
        "home closed",
        "helper",
        "spawn",
    ]
    assert {"browser", "mcp"} < set(events[: events.index("spawn")])
    assert contexts[0].member_config_dir == claude_member_config_dir(1, "athr_new")
