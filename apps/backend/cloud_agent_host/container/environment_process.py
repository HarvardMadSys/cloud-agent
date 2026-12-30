"""Scoped identities and completion receipts for environment script processes."""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import RetainedChatLost, SandboxNotRunning
from cloud_agent_host.container.sandbox import SandboxError, SandboxProcess
from cloud_agent_host.logging_utils import get_logger

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Iterator

    from cloud_agent_host.container.retained_backend import RetainedChatBackend

logger = get_logger(__name__)

ENVIRONMENT_UIDS = (30000, 30001, 30002)
#: The identity each script phase runs as; an update script amends the installation.
PHASE_UIDS = {"setup": 30000, "update": 30000, "start": 30001, "verify": 30002}
ACTION_UIDS = tuple(range(31000, 31064))

# The attached helper outlives the foreground script while any service still owns its pipe.
# Its completion receipt lets the caller go on without waiting for service EOF: the exit
# status, and how many bytes of the stream the script itself wrote, all forwarded before
# the receipt is. The reader counts what it takes under the lock that measuring the pipe
# holds, and waits for input outside it.
_HELPER = r"""
import array, fcntl, os, select, subprocess, sys, termios, threading
path=os.environ.pop("AGENT_SCRIPT_STATUS")
script=os.environ.pop("AGENT_ENVIRONMENT_SCRIPT")
os.umask(0o002)
p=subprocess.Popen(["/bin/sh","-c",script],stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
fd=p.stdout.fileno()
moved=threading.Condition()
taken=sent=0
ended=False
def drain():
 global taken,sent,ended
 try:
  while True:
   select.select([fd],[],[])
   with moved:
    chunk=os.read(fd,4096)
    taken+=len(chunk)
   if not chunk: break
   rest=chunk
   while rest:
    try: rest=rest[os.write(1,rest):]
    except BrokenPipeError: rest=b""
   with moved:
    sent+=len(chunk)
    moved.notify_all()
 finally:
  with moved:
   ended=True
   moved.notify_all()
reader=threading.Thread(target=drain)
reader.start()
code=p.wait()
waiting=array.array("i",[0])
with moved:
 fcntl.ioctl(fd,termios.FIONREAD,waiting)
 count=taken+waiting[0]
 moved.wait_for(lambda: sent>=count or ended)
with open(path+".tmp","w") as f: f.write(f"{code} {count}")
os.replace(path+".tmp",path)
reader.join()
sys.exit(code)
"""

# Waits in the guest for that receipt, so the host pays one exec per wait. One that runs
# out exits 3; a limit of zero reads once. It reads at most 64 bytes and follows no link: a
# replaced receipt cannot make the host capture more.
_WAIT = """import os,sys,time
path=sys.argv[1]
end=time.monotonic()+float(sys.argv[2])
while True:
 try: fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
 except FileNotFoundError:
  if time.monotonic()>=end: sys.exit(3)
  time.sleep(.05)
  continue
 os.write(1,os.read(fd,64))
 sys.exit(0)
"""
_WAIT_S = 30
#: The least time between the starts of two guest waits, which may keep ending at once.
_RETRY_S = 1.0
#: How many guest waits in a row may fail before the script is given up. Docker can be too busy to
#: start one in its time while the script, whose exec runs already, goes on.
_WAIT_FAILURES = 10
#: A failed read of an ended script's receipt is made again for this long and this often, whichever
#: is more: a read Docker is too slow for fails only after 10 s.
_END_READ_S = 5.0
_END_READS = 3
#: After this long no further read is made. The caller looks for a stop only after the last one.
_END_READ_MAX_S = 30.0
#: How often an abandoned phase is reaped, and how long its exec may take to end after each.
_ABANDON_TRIES = 3
_ABANDON_WAIT_S = 2.0
#: A receipt: the exit status, then the count of bytes the script wrote.
_RECEIPT = re.compile(rb"(-?[0-9]{1,10}) ([0-9]{1,19})")

# Reaps every process of the identity but its own, detached ones included.
# The state in stat is the main thread's, which other threads can outlive: the process has
# ended only when the thread count, field 20, is at most one as well.
_REAP = """import os,signal,sys,time
uid=int(sys.argv[1])
def live():
 found=[]
 for name in os.listdir('/proc'):
  if not name.isdigit() or int(name)==os.getpid(): continue
  try:
   if os.stat('/proc/'+name).st_uid!=uid: continue
   fields=open('/proc/'+name+'/stat','rb').read().rsplit(b')',1)[1].split()
  except (FileNotFoundError,ProcessLookupError): continue
  if fields[0] not in (b'Z',b'X') or int(fields[17])>1: found.append(int(name))
 return found
for sig in (signal.SIGTERM,signal.SIGKILL):
 for pid in live():
  try: os.kill(pid,sig)
  except ProcessLookupError: pass
 for _ in range(20):
  if not live(): sys.exit(0)
  time.sleep(.05)
sys.exit(1 if live() else 0)
"""

# Opens root-owned parents and private leaves without following symlinks.
_HOME = """import os,sys
uid=int(sys.argv[1])
path='/run/agent-environments/'+str(uid)
fd=os.open(path,os.O_DIRECTORY|os.O_NOFOLLOW)
if os.fstat(fd).st_uid!=uid: sys.exit(2)
os.fchmod(fd,0o700)
try: os.mkdir('home',0o700,dir_fd=fd)
except FileExistsError: pass
home=os.open('home',os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
if os.fstat(home).st_uid!=uid: sys.exit(3)
os.fchmod(home,0o700)
for name in ('status','status.tmp'):
 try: os.unlink(name,dir_fd=fd)
 except FileNotFoundError: pass
"""

# Makes the shared tool home, executable only where the identity owns it.
_TOOL_HOME = (
    "set -eu; umask 002; mkdir -p .cloud-agent-tools/home; "
    "for directory in .cloud-agent-tools .cloud-agent-tools/home; do "
    'if [ "$(stat -c %u -- "$directory")" = "$(id -u)" ]; then '
    'chmod g+rwx,g+s "$directory"; fi; done; '
    "if [ -d .git ]; then mkdir -p .git/info; touch .git/info/exclude; "
    "grep -qxF '/.cloud-agent-tools/' .git/info/exclude || "
    "printf '\\n/.cloud-agent-tools/\\n' >> .git/info/exclude; fi"
)

# The three in order, in one exec, each within a limit of its own. The reap spares only its
# own process, so the tool home is a child started after it, with the environment the exec
# gave this process, not what Python's start added to it. A failing step stops the rest,
# its number in the exit status, even when its limit runs out as it returns.
_PREPARE = """import signal,subprocess,sys
class Late(BaseException): pass
def late(*_): raise Late
signal.signal(signal.SIGALRM,late)
uid,limit,reap,home,tools,workspace=sys.argv[1:7]
limit=float(limit)
for number,source in ((1,reap),(2,home)):
 sys.argv=['-c',uid]
 try:
  signal.setitimer(signal.ITIMER_REAL,limit)
  try:
   exec(compile(source,'<step>','exec'),{'__name__':'__main__'})
  finally:
   signal.setitimer(signal.ITIMER_REAL,0)
 except SystemExit as stop:
  if stop.code: sys.exit(10+number)
 except (Exception,Late):
  sys.exit(10+number)
with open('/proc/self/environ','rb') as handle:
 environment=dict(entry.split(b'=',1) for entry in handle.read().split(b'\\0') if b'=' in entry)
try:
 done=subprocess.run(['/bin/sh','-c',tools],cwd=workspace,env=environment,stdin=subprocess.DEVNULL,timeout=limit)
except (OSError,subprocess.SubprocessError):
 sys.exit(13)
sys.exit(13 if done.returncode else 0)
"""
#: Each step's limit, and what the exec may take: its steps and its own start.
_STEP_S = 10
_PREPARE_S = 3 * _STEP_S + 10
_PREPARE_ERRORS = {
    11: "Environment operation cleanup could not be confirmed",
    12: "Environment operation home could not be prepared",
    13: "Environment tool directories could not be prepared",
}


def kill_identity(backend: RetainedChatBackend, uid: int) -> None:
    """Reap all descendants of a reserved operation, including detached ones."""
    if uid not in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
        raise SandboxError("Invalid environment operation identity")
    result = backend.manager.exec_capture(
        backend.spec,
        ["python3", "-I", "-c", _REAP, str(uid)],
        user_uid=uid,
        user_gid=backend.manager.backend.gid,
        workdir="/",
        timeout_s=10,
    )
    if result.returncode:
        raise SandboxError("Environment operation cleanup could not be confirmed")


def prepare_home(manager: Any, spec: Any, uid: int) -> str:
    """Open root-owned parents and private leaves without following symlinks."""
    if uid not in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
        raise SandboxError("Invalid environment identity")
    prepared = manager.exec_capture(
        spec,
        ["python3", "-I", "-c", _HOME, str(uid)],
        user_uid=uid,
        user_gid=manager.backend.gid,
        workdir="/",
        timeout_s=10,
    )
    if prepared.returncode:
        raise SandboxError("Environment operation home could not be prepared")
    return f"/run/agent-environments/{uid}"


TOOLS_ROOT = "/workspace/.cloud-agent-tools"


def tool_environment() -> dict[str, str]:
    """Share persistent package data without sharing member credential homes."""
    return {
        "UV_PYTHON_INSTALL_DIR": TOOLS_ROOT + "/uv/python",
        "UV_CACHE_DIR": TOOLS_ROOT + "/uv/cache",
        "UV_TOOL_DIR": TOOLS_ROOT + "/uv/tools",
        "UV_TOOL_BIN_DIR": TOOLS_ROOT + "/bin",
        "CARGO_HOME": TOOLS_ROOT + "/cargo",
        "GOPATH": TOOLS_ROOT + "/go",
        "POETRY_VIRTUALENVS_IN_PROJECT": "true",
        "POETRY_CACHE_DIR": TOOLS_ROOT + "/poetry",
        "PYTHONUSERBASE": TOOLS_ROOT + "/python-user",
        "PIP_CACHE_DIR": TOOLS_ROOT + "/pip",
        "NPM_CONFIG_CACHE": TOOLS_ROOT + "/npm",
    }


def prepare_tool_home(manager: Any, spec: Any, uid: int) -> str:
    """Create an executable shared home only with the operation's own identity."""
    result = manager.exec_capture(
        spec,
        ["/bin/sh", "-c", _TOOL_HOME],
        user_uid=uid,
        user_gid=manager.backend.gid,
        workdir="/workspace",
        timeout_s=10,
    )
    if result.returncode:
        raise SandboxError("Environment tool directories could not be prepared")
    return TOOLS_ROOT + "/home"


def prepare_operation(backend: RetainedChatBackend, uid: int) -> tuple[str, str]:
    """Reap ``uid``, prepare its private home and the shared tool home, in one exec.

    Returns the private directory and the tool home.
    """
    if uid not in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
        raise SandboxError("Invalid environment operation identity")
    steps = [str(_STEP_S), _REAP, _HOME, _TOOL_HOME, "/workspace"]
    result = backend.manager.exec_capture(
        backend.spec,
        ["python3", "-I", "-c", _PREPARE, str(uid), *steps],
        user_uid=uid,
        user_gid=backend.manager.backend.gid,
        workdir="/",
        timeout_s=_PREPARE_S,
    )
    if result.returncode:
        raise SandboxError(
            _PREPARE_ERRORS.get(result.returncode, "Environment operation could not be prepared")
        )
    return f"/run/agent-environments/{uid}", TOOLS_ROOT + "/home"


@dataclass(frozen=True)
class ActionUser:
    """The user of one environment action, whose terminal runs the action's command."""

    backend: RetainedChatBackend
    uid: int

    def prepare(self, env: dict[str, str]) -> tuple[str, dict[str, str]]:
        """Make its private home and the shared tool home; return the former and its environment."""
        manager, spec = self.backend.manager, self.backend.spec
        directory = prepare_home(manager, spec, self.uid)
        home = prepare_tool_home(manager, spec, self.uid)
        return directory, {**tool_environment(), **env, "HOME": home}

    def reap(self) -> None:
        """End every process of the action, detached ones included."""
        kill_identity(self.backend, self.uid)


class EnvironmentProcess(SandboxProcess):
    """An exec with a foreground result and a separately owned service stream."""

    def __init__(
        self, backend: RetainedChatBackend, *, phase: str, script: str, env: dict[str, str]
    ) -> None:
        self.backend = backend
        self.uid = PHASE_UIDS[phase]
        directory, tool_home = prepare_operation(backend, self.uid)
        self.status_path = directory + "/status"
        values = {
            **backend.base_env(),
            **tool_environment(),
            **env,
            "HOME": tool_home,
            "AGENT_ENVIRONMENT_SCRIPT": script,
            "AGENT_SCRIPT_STATUS": self.status_path,
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        # Isolated Python never imports the workspace's modules or reads the owner's
        # PYTHON* variables; the script it runs still has all of them.
        self.process = backend.manager.spawn(
            backend.spec,
            ["python3", "-I", "-u", "-c", _HELPER],
            env=values,
            workdir="/workspace",
            user_uid=self.uid,
            user_gid=backend.manager.backend.gid,
        )
        self._code: int | None = None
        #: How many bytes of the stream the script wrote, from its receipt.
        self.script_bytes: int | None = None
        self._guest_wait: Future[subprocess.CompletedProcess[bytes]] | None = None
        self._next_wait = 0.0
        self._killed = False
        self._failed_waits = 0
        self._lock = threading.Lock()

    def lines(self) -> Iterator[str]:
        """Yield line-oriented attached script output."""
        yield from self.process.lines()

    def chunks(self) -> Iterator[str]:
        """Yield bounded chunks while background services own their pipe."""
        yield from self.process.chunks()

    def byte_chunks(self) -> Iterator[bytes]:
        """Yield the attached output as read, so it can be split at ``script_bytes``."""
        yield from self.process.byte_chunks()

    def poll(self) -> int | None:
        """Read the foreground completion receipt without waiting for service EOF.

        Never blocks: the guest wait runs on a thread of its own. One that fails says nothing about
        the script, so the next follows, until several in a row failed or the container is gone.
        """
        with self._lock:
            if self._code is not None:
                return self._code
            wait = self._guest_wait
            if wait is not None and wait.done():
                self._guest_wait = None
                result = self._ended_wait(wait)
                if result is not None and result.returncode == 0:
                    self._take(result.stdout)
                    return self._code
            if self._guest_wait is None and time.monotonic() >= self._next_wait:
                self._next_wait = time.monotonic() + _RETRY_S
                self._guest_wait = self._start_wait()
            return None

    def _ended_wait(
        self, wait: Future[subprocess.CompletedProcess[bytes]]
    ) -> subprocess.CompletedProcess[bytes] | None:
        """What an ended guest wait answered, or ``None`` for a failure the next may make good."""
        try:
            result = wait.result()
        except (RetainedChatLost, SandboxNotRunning):
            raise
        except Exception as exc:
            self._failed_waits += 1
            if self._failed_waits >= _WAIT_FAILURES:
                raise
            logger.warning(
                "environment_receipt_wait_failed",
                extra={
                    "event": "environment_receipt_wait_failed",
                    "failures": self._failed_waits,
                    "error_type": type(exc).__name__,
                    "detail": str(exc)[:300],
                },
            )
            return None
        self._failed_waits = 0
        return result

    def _take(self, stdout: bytes) -> None:
        """Record what a receipt says: the exit status and the script's byte count."""
        found = _RECEIPT.fullmatch(stdout)
        if found is None:
            raise SandboxError("Invalid environment completion receipt")
        self._code, self.script_bytes = int(found[1]), int(found[2])

    def _start_wait(self) -> Future[subprocess.CompletedProcess[bytes]]:
        """Wait for the receipt in the guest, on a thread, for up to ``_WAIT_S``."""
        wait: Future[subprocess.CompletedProcess[bytes]] = Future()

        def run() -> None:
            try:
                wait.set_result(self._read(_WAIT_S))
            except Exception as exc:
                wait.set_exception(exc)

        threading.Thread(target=run, daemon=True, name="environment-receipt-wait").start()
        return wait

    def _read(self, limit: float) -> subprocess.CompletedProcess[bytes]:
        return self.backend.manager.exec_capture(
            self.backend.spec,
            ["python3", "-I", "-c", _WAIT, self.status_path, str(limit)],
            user_uid=self.uid,
            user_gid=self.backend.manager.backend.gid,
            workdir="/",
            timeout_s=limit + 10,
        )

    def _read_end(self) -> subprocess.CompletedProcess[bytes]:
        """Read the receipt at once, and again for a while when the read itself fails.

        Of a script that was killed nobody needs the receipt, so that read is made once.
        """
        began = time.monotonic()
        reads = 0
        while True:
            try:
                return self._read(0)
            except (RetainedChatLost, SandboxNotRunning):
                raise
            except SandboxError:
                reads += 1
                waited = time.monotonic() - began
                enough = reads >= _END_READS and waited >= _END_READ_S
                if enough or self._killed or waited >= _END_READ_MAX_S:
                    raise
            time.sleep(_RETRY_S)

    def _read_now(self) -> int | None:
        with self._lock:
            if self._code is not None:
                return self._code
            result = self._read_end()
            if result.returncode == 0:
                self._take(result.stdout)
            else:
                helper_code = self.process.poll()
                if helper_code == 0:
                    raise SandboxError("Environment completion receipt is missing")
                self._code = helper_code
            return self._code

    def wait(self) -> int:
        """Return the foreground result independently of background services."""
        code = self._read_now()
        if code is not None:
            return code
        self.process.wait()
        code = self._read_now()
        if code is None:
            raise SandboxError("Environment completion receipt is missing")
        return code

    def kill(self) -> None:
        """Reap only this phase identity, including detached children."""
        self._killed = True
        kill_identity(self.backend, self.uid)

    def abandon(self) -> None:
        """Stop this phase for a caller that is raising an error; never raises one itself.

        The attached exec's exit says the reap found everything. A reap made before Docker
        started the helper finds nothing, so it is made again, and the client stopped last.
        """
        for _ in range(_ABANDON_TRIES):
            try:
                self.kill()
            except Exception:
                logger.warning("environment_process_abandon_failed", exc_info=True)
            waited_to = time.monotonic() + _ABANDON_WAIT_S
            while time.monotonic() < waited_to:
                if self.process.poll() is not None:
                    return
                time.sleep(0.05)
        self.process.abandon()

    def stderr_text(self) -> str:
        """Return helper errors after foreground failure."""
        return "" if self._code == 0 else self.process.stderr_text()
