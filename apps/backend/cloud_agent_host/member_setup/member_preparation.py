"""One exec for the commands a member's own UID runs before its CLI starts.

Each exec costs about 100 ms on runc and 100-300 ms through kata-agent, so
:class:`MemberPreparation` queues them and runs the queue in one exec of
:data:`RUNNER`. Each command keeps its own argv, input, timeout and error, and a
failure stops the queue unless its step is soft.

The queue reaches the runner in :data:`REQUEST_ENV`, never on stdin: Kata's exec
transport can close an exec's output when its stdin closes, which loses the reports
after the first command's.

The owner's inference credentials never join a queue: a process an earlier launch
left running as this UID lives until the reap kills it, and could read the runner's
environment through ``/proc`` meanwhile.
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import sys
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.guest_json import load_guest_json

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Sequence

    from cloud_agent_host.container.chat_sandbox import ChatSandboxSpec
    from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin

logger = logging.getLogger(__name__)

#: Carries the queue to :data:`RUNNER`, which keeps it from the steps themselves.
REQUEST_ENV = "CLOUD_AGENT_MEMBER_STEPS"
#: Linux refuses an exec whose environment holds one string over 128 KiB, its name
#: included. A longer queue runs one step at a time.
REQUEST_LIMIT_BYTES = 120 * 1024

#: Reads its steps as JSON from :data:`REQUEST_ENV` and writes each one's exit status
#: (``null`` for a timeout) and stderr as a line of JSON when it ends. What stopped the queue
#: is said once more, should its report be lost: that report goes to the runner's stderr too, with
#: the step's place in the queue, and the runner exits with the step's status when that one asks
#: for a retry.
RUNNER = r"""
import base64
import json
import os
import subprocess
import sys

# What docker exec gave this process: Python's start may have added to
# os.environ (PEP 538's LC_CTYPE, in an image that sets no locale).
with open("/proc/self/environ", "rb") as handle:
    environment = dict(
        entry.split(b"=", 1) for entry in handle.read().split(b"\0") if b"=" in entry
    )
steps = json.loads(environment.pop(b"CLOUD_AGENT_MEMBER_STEPS"))
# As the reaper names a process, so that a reap run from here spares this one.
with open("/proc/self/stat", encoding="ascii") as handle:
    started = handle.read().rsplit(") ", 1)[1].split()[19]
runner = f"{os.getpid()} {started}\n".encode("ascii")

for index, step in enumerate(steps):
    data = None if step["input"] is None else base64.b64decode(step["input"])
    if step["reaps"]:
        data = (data or b"") + runner
    try:
        done = subprocess.run(
            step["argv"],
            input=data,
            stdin=subprocess.DEVNULL if data is None else None,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env=environment,
            timeout=step["timeout"],
            check=False,
        )
        status, stderr = done.returncode, done.stderr
    except subprocess.TimeoutExpired as exc:
        status, stderr = None, exc.stderr or b""
    except OSError as exc:
        status, stderr = 127, str(exc).encode()
    if len(stderr) > 8192:
        stderr = stderr[:4096] + stderr[-4096:]
    report = {"status": status, "stderr": base64.b64encode(stderr).decode("ascii")}
    print(json.dumps(report), flush=True)
    if status != 0 and not step["soft"]:
        print(json.dumps({"step": index, **report}), file=sys.stderr)
        sys.exit(1 if status is None or status != step["retry"] else status)
"""

#: What :data:`RUNNER` exits with after a step that stopped the queue and asks for no retry.
_RUNNER_STOPPED = 1

#: What the runner may take beyond its steps' own timeouts: its own start.
_RUNNER_SLACK_S = 10.0

#: In an exec of its own, a soft step runs under coreutils' ``timeout``: the end of the exec's
#: client would leave it running beside the CLI. That ends its process group, first with TERM.
_KILL_AFTER_S = 2
_TIMED_OUT = 124
#: How much longer than the guest the host waits for such a step.
_GUEST_TIMEOUT_SLACK_S = 5.0


@dataclass(frozen=True)
class MemberStep:
    """One command the member's own UID runs before its CLI starts."""

    argv: tuple[str, ...]
    timeout_s: float
    #: The error its failure raises, built from its stderr.
    failure: Callable[[bytes], Exception]
    input_bytes: bytes | None = None
    #: It runs the member-process reaper, which is installed before the exec.
    reaps: bool = False
    #: How a failure that must not cost the launch is reported; empty for one
    #: that stops the queue. Only a step queued behind others is soft.
    soft: str = ""
    #: An exit status after which ``before_retry`` runs, and the queue runs
    #: again from this step, once.
    retry_status: int | None = None
    before_retry: Callable[[], object] | None = None


@dataclass(frozen=True)
class _Outcome:
    #: ``None`` for a step that outlived its timeout, or whose exec failed with ``error``.
    status: int | None
    stderr: bytes
    error: Exception | None = None


class MemberPreparation:
    """The steps queued for one member before its CLI starts, run in one exec."""

    def __init__(
        self,
        manager: MemberExecMixin,
        spec: ChatSandboxSpec,
        *,
        user_uid: int,
        user_gid: int,
    ) -> None:
        self._manager = manager
        self._spec = spec
        self._uid = user_uid
        self._gid = user_gid
        self._steps: list[MemberStep] = []
        #: Cleared once a runner lost reports; the rest then runs one step at a time.
        self._batches = True

    @property
    def pending(self) -> bool:
        """Whether steps wait for :meth:`run`."""
        return bool(self._steps)

    def add(self, *steps: MemberStep, user_uid: int, user_gid: int) -> None:
        """Queue ``steps``, which must run as this preparation's member."""
        if (user_uid, user_gid) != (self._uid, self._gid):
            raise ValueError("a member step must run as the member it is queued for")
        self._steps.extend(steps)

    def run(self) -> None:
        """Run the queue in order, in one exec, and raise what its first failure raises."""
        steps, self._steps = self._steps, []
        retried = False
        while steps:
            outcomes = self._execute(steps)
            rest = steps[len(outcomes) :]
            for index, (step, outcome) in enumerate(zip(steps, outcomes, strict=False)):
                if outcome.status == 0:
                    continue
                if step.soft:
                    print(f"{step.soft}: {_failure(step, outcome)}", file=sys.stderr)
                    continue
                if (
                    not retried
                    and step.before_retry is not None
                    and outcome.status == step.retry_status
                ):
                    step.before_retry()
                    retried = True
                    rest = steps[index:]
                    break
                raise _failure(step, outcome)
            steps = rest

    def _execute(self, steps: Sequence[MemberStep]) -> list[_Outcome]:
        """Each step's outcome, up to the one that stopped the exec."""
        if any(step.reaps for step in steps):
            self._manager.ensure_member_process_reaper(self._spec)
        request = _request(steps)
        if len(steps) == 1 or not self._batches or len(request) > REQUEST_LIMIT_BYTES:
            return [self._execute_alone(steps[0])]
        result = self._exec(
            ["python3", "-I", "-c", RUNNER],
            sum(step.timeout_s for step in steps) + _RUNNER_SLACK_S,
            env={REQUEST_ENV: request},
        )
        outcomes = _outcomes(result.stdout, len(steps))
        stopped = bool(outcomes) and outcomes[-1].status != 0 and not steps[len(outcomes) - 1].soft
        if len(outcomes) < len(steps) and not stopped:
            if result.returncode == 0:
                # Every step ran, and the reports of the last ones were lost. Each launch runs
                # the same steps over what the last one left, so they can run again.
                self._warn_of_lost_reports(len(outcomes), len(steps), "running the rest one by one")
                self._batches = False
                outcomes.append(self._execute_alone(steps[len(outcomes)]))
            else:
                # A step that failed does not run again for its report: one that found a home
                # untrusted has moved it away, and would now find nothing wrong.
                stop = _lost_stop(steps, len(outcomes), result)
                if stop is None:
                    # Killed inside the next step; attribute the failure there.
                    outcomes.append(_Outcome(result.returncode, result.stderr))
                else:
                    index, outcome = stop
                    self._warn_of_lost_reports(len(outcomes), index + 1, "a step failed")
                    outcomes.extend([_Outcome(0, b"")] * (index - len(outcomes)))
                    outcomes.append(outcome)
        return outcomes

    def _warn_of_lost_reports(self, received: int, written: int, then: str) -> None:
        logger.warning(
            "member preparation returned %s of %s reports; %s",
            received,
            written,
            then,
            extra={
                "event": "member_preparation_reports_lost",
                "sandbox_id": self._spec.sandbox_id,
            },
        )

    def _execute_alone(self, step: MemberStep) -> _Outcome:
        if not step.soft:
            result = self._exec(list(step.argv), step.timeout_s, input_bytes=step.input_bytes)
            return _Outcome(result.returncode, result.stderr)
        try:
            result = self._exec(
                ["timeout", f"--kill-after={_KILL_AFTER_S}", f"{step.timeout_s:g}", *step.argv],
                step.timeout_s + _KILL_AFTER_S + _GUEST_TIMEOUT_SLACK_S,
                input_bytes=step.input_bytes,
            )
        except RetainedChatLost:
            raise
        except SandboxError as exc:
            return _Outcome(None, b"", exc)
        status = None if result.returncode == _TIMED_OUT else result.returncode
        return _Outcome(status, result.stderr)

    def _exec(
        self,
        argv: list[str],
        timeout_s: float,
        *,
        input_bytes: bytes | None = None,
        env: dict[str, str] | None = None,
    ) -> subprocess.CompletedProcess[bytes]:
        return self._manager.exec_capture(
            self._spec,
            argv,
            env=env,
            workdir="/",
            timeout_s=timeout_s,
            input_bytes=input_bytes,
            user_uid=self._uid,
            user_gid=self._gid,
        )


def run_member_steps(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *steps: MemberStep,
    user_uid: int,
    user_gid: int,
    batch: MemberPreparation | None = None,
) -> None:
    """Queue ``steps`` on ``batch``, or run them now, in one exec, when there is none."""
    if batch is None:
        batch = MemberPreparation(manager, spec, user_uid=user_uid, user_gid=user_gid)
        batch.add(*steps, user_uid=user_uid, user_gid=user_gid)
        batch.run()
    else:
        batch.add(*steps, user_uid=user_uid, user_gid=user_gid)


def _lost_stop(
    steps: Sequence[MemberStep], reported: int, result: subprocess.CompletedProcess[bytes]
) -> tuple[int, _Outcome] | None:
    """The step that stopped the runner and its outcome, when only the runner's stderr tells.

    Without that too, it is the first step past the ``reported`` ones that could have ended the
    runner so. ``None`` when none could: the runner was killed.
    """
    could = [
        index
        for index in range(reported, len(steps))
        if not steps[index].soft
        and result.returncode in (_RUNNER_STOPPED, steps[index].retry_status)
    ]
    if not could:
        return None
    return _named_stop(steps, reported, result.stderr) or (
        could[0],
        _Outcome(result.returncode, result.stderr),
    )


def _named_stop(
    steps: Sequence[MemberStep], reported: int, stderr: bytes
) -> tuple[int, _Outcome] | None:
    """The step and the outcome that the last line of the runner's ``stderr`` names."""
    line = stderr.splitlines()[-1:]
    outcomes = _outcomes(b"".join(line), 1)
    if not outcomes or outcomes[0].status == 0:
        return None
    index = load_guest_json(line[0]).get("step")
    if type(index) is not int or not reported <= index < len(steps) or steps[index].soft:
        return None
    return index, outcomes[0]


def _failure(step: MemberStep, outcome: _Outcome) -> Exception:
    if outcome.error is not None:
        return outcome.error
    if outcome.status is None:
        return SandboxError(
            f"chat sandbox exec failed: {step.argv[0]} timed out after {step.timeout_s:g} seconds"
        )
    return step.failure(outcome.stderr)


def _request(steps: Sequence[MemberStep]) -> str:
    return json.dumps(
        [
            {
                "argv": list(step.argv),
                "input": (
                    None
                    if step.input_bytes is None
                    else base64.b64encode(step.input_bytes).decode("ascii")
                ),
                "timeout": step.timeout_s,
                "reaps": step.reaps,
                "soft": bool(step.soft),
                "retry": step.retry_status,
            }
            for step in steps
        ]
    )


def _outcomes(stdout: bytes, limit: int) -> list[_Outcome]:
    """The runner's reports, up to the first line that is not one."""
    outcomes: list[_Outcome] = []
    for line in stdout.splitlines()[:limit]:
        try:
            report = load_guest_json(line)
            status = report["status"]
            stderr = base64.b64decode(report["stderr"], validate=True)
        except (ValueError, KeyError, TypeError, binascii.Error):
            break
        if status is not None and type(status) is not int:
            break
        outcomes.append(_Outcome(status, stderr))
    return outcomes


#: Merges the platform's hooks into the member's private Claude settings.
TOOL_HOOKS_SCRIPT = (
    "import contextlib, fcntl, json, os, pathlib, stat, sys, tempfile\n"
    "config = pathlib.Path(sys.argv[1])\n"
    "marks = pathlib.Path(sys.argv[2])\n"
    "raw = sys.stdin.buffer.read(65537)\n"
    "if len(raw) > 65536:\n"
    "    raise RuntimeError('tool hook settings are too large')\n"
    "update = json.loads(raw)\n"
    "if not isinstance(update, dict):\n"
    "    raise RuntimeError('tool hook settings are not an object')\n"
    "os.umask(0o077)\n"
    "info = config.lstat()\n"
    "if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():\n"
    "    raise RuntimeError('Claude config is not member-owned')\n"
    "config.chmod(0o700)\n"
    "mark_fd = os.open(marks, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o660)\n"
    "with contextlib.suppress(PermissionError):\n"
    "    os.fchmod(mark_fd, 0o660)\n"
    "os.close(mark_fd)\n"
    "lock_path = config / '.freeinference-hooks.lock'\n"
    "lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)\n"
    "os.fchmod(lock_fd, 0o600)\n"
    "with os.fdopen(lock_fd, 'r+') as lock:\n"
    "    fcntl.flock(lock, fcntl.LOCK_EX)\n"
    "    settings_path = config / 'settings.json'\n"
    "    settings = {}\n"
    "    try:\n"
    "        fd = os.open(settings_path, os.O_RDONLY | os.O_NOFOLLOW)\n"
    "        with os.fdopen(fd, 'r') as handle:\n"
    "            candidate = json.load(handle)\n"
    "        if isinstance(candidate, dict):\n"
    "            settings = candidate\n"
    "    except (OSError, ValueError, TypeError, RecursionError):\n"
    "        pass\n"
    "    settings.update(update)\n"
    "    try:\n"
    "        text = json.dumps(settings, indent=2)\n"
    "    except RecursionError:\n"
    # Settings that json reads can be too deep for its indenting writer.
    "        text = json.dumps(settings)\n"
    "    fd, filename = tempfile.mkstemp(prefix='.settings.', suffix='.tmp', dir=config)\n"
    "    temporary = pathlib.Path(filename)\n"
    "    try:\n"
    "        with os.fdopen(fd, 'w') as handle:\n"
    "            handle.write(text)\n"
    "        os.replace(temporary, settings_path)\n"
    "    finally:\n"
    "        with contextlib.suppress(FileNotFoundError):\n"
    "            temporary.unlink()\n"
)
