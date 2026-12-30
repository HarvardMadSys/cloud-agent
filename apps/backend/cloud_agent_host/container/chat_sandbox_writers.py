"""Stop a sandbox's shared-workspace writers for one capture, then resume exactly them.

A workspace snapshot is consistent only if nothing writes to it meanwhile. Members, terminals and
setup, environment operations, and each slot's sandbox MCP servers run under their own UIDs, so the
freeze stops the complete census of every such identity, as that identity, recording each process by
PID and start time. The thaw resumes exactly those and reports a census that changed in between.

Two services go on running, as neither writes to the workspace. The sandbox MCP gateway
(``MCP_SERVICE_UID``) runs no server and writes only its own state. The browser
(``BROWSER_SERVICE_UID``) stages downloads in its own directory, and a courier with its client's own
UID, which the freeze stops, copies them from there.
"""

from __future__ import annotations

import contextlib
import functools
import re
import threading
import time
from typing import TYPE_CHECKING, Any, TypedDict, TypeVar, Unpack

from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    MCP_RUNNER_UID_BASE,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
    SHARED_TMPFS,
    RetainedChatLost,
)
from cloud_agent_host.container.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_shared.log_context import carry

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Sequence

    from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec

Result = TypeVar("Result")

#: Seconds a census may hold writers stopped before it resumes them itself, well inside its exec's
#: 20.
CENSUS_BUDGET_S = 10

#: How often an identity's resume is tried, and the seconds after which none is begun any more: the
#: workspace waits for it.
RESUME_ATTEMPTS = 2
RESUME_BUDGET_S = 60.0
#: What the resume script exits with once it resumed all it could but found an unknown writer.
_CENSUS_CHANGED = 44

#: Classify a complete thread group, failing closed on census races. A zombie leader may still have
#: live workers, so check every task and match both surrounding thread counts. An exited nonleader
#: makes the census ambiguous: another task may replace it without changing the count.
#:
#: A task that starts a program with ``vfork`` waits in the kernel, as ``D``, until the child runs
#: that program or ends. A stopped child does neither, so the task never shows ``T``. It counts as
#: stopped if its process has a stop pending, or another thread that has taken one: it then stops
#: as ``vfork`` returns, before it runs any code of its own. The stop is read first and the wait
#: after it, so the task cannot have left ``vfork`` before the stop came. Any other ``D`` can be a
#: write that is still to end.
TASK_STATE_SCRIPT = (
    "writer_state() { proc=$1; seen=0; live=0; stopped=1; halted=0; waiting=''; "
    'threads=$(sed -n "s/^Threads:[[:space:]]*//p" "$proc/status" 2>/dev/null || :); '
    'case "$threads" in ""|0|*[!0-9]*) printf "%s" unknown; return;; esac; '
    'for task in "$proc"/task/[0-9]*; do '
    'raw=$(cat "$task/stat" 2>/dev/null || :); fields=${raw##*) }; '
    'state=$(set -- $fields; printf "%s" "${1:-}"); '
    'case "$state" in Z|X|x) '
    'if [ "${task##*/}" != "${proc##*/}" ]; then '
    'printf "%s" unknown; return; fi;; T) live=1; halted=1;; t) live=1;; '
    'D) live=1; waiting="$waiting $task";; '
    '"") printf "%s" unknown; return;; *) live=1; stopped=0;; esac; '
    "seen=$((seen + 1)); done; "
    'if [ -n "$waiting" ] && [ "$halted" = 0 ]; then '
    'case $(sed -n "s/^ShdPnd:[[:space:]]*//p" "$proc/status" 2>/dev/null || :) in '
    # SIGSTOP is bit 18 of the mask, in its fifth hexadecimal digit from the right.
    "*[4-7c-f]????) ;; *) stopped=0;; esac; fi; "
    'for task in $waiting; do case $(cat "$task/wchan" 2>/dev/null || :) in '
    "kernel_clone|wait_for_vfork_done) ;; *) stopped=0;; esac; done; "
    'current_threads=$(sed -n "s/^Threads:[[:space:]]*//p" '
    '"$proc/status" 2>/dev/null || :); '
    'if [ "$threads" != "$seen" ] || [ "$current_threads" != "$seen" ]; then '
    'printf "%s" unknown; elif [ "$live" = 0 ]; then '
    'if [ "$seen" = 1 ]; then printf "%s" exited; else printf "%s" unknown; fi; '
    'elif [ "$stopped" = 1 ]; then printf "%s" stopped; '
    'else printf "%s" running; fi; }; '
)

#: Whether the directory of the receipt at ``$1`` is the caller's alone. The private tmpfs mounts
#: are. In the shared tmpfs it is made here, or was by an earlier script: ``mkdir`` never takes over
#: what another user put at that name, and neither a link nor another user's directory passes.
_OWN_DIRECTORY_SCRIPT = (
    f'own_directory() {{ case "$1" in {SHARED_TMPFS}/*) directory=${{1%/*}}; '
    'mkdir -m 700 -- "$directory" 2>/dev/null || :; '
    '[ -d "$directory" ] && [ ! -L "$directory" ] && [ -O "$directory" ];; esac; }; '
)

#: The owner of every process, a line each. ``stat`` exits 1 when one ended meanwhile, having listed
#: the others; any other failure, such as being killed part-way, may have cut the list short.
_PROCESS_OWNERS = "stat -c %u /proc/[0-9]* 2>/dev/null; [ $? -le 1 ]"

#: How many of a sandbox's identities are frozen or resumed at once: each is a ``docker exec``.
IDENTITIES_AT_ONCE = 4


class WritersStillStopped(SandboxError):
    """A freeze or a thaw failed, and some of what the freeze stopped may still be stopped.

    A later :func:`thaw` of ``manifest`` resumes it, also when that file was never written.
    """

    def __init__(self, detail: str, *, manifest: str) -> None:
        super().__init__(f"{detail}; some of the sandbox's processes may still be stopped")
        self.manifest = manifest


def side_by_side(calls: Sequence[Callable[[], Result]]) -> list[Result | BaseException]:
    """What each of ``calls`` returned or raised, in order, once every one of them has ended.

    A host with no thread to spare runs them one after another.
    """
    outcomes: dict[int, Result | BaseException] = {}
    waiting = iter(enumerate(calls))
    guard = threading.Lock()

    def work() -> None:
        while True:
            with guard:
                index, call = next(waiting, (None, None))
            if index is None or call is None:
                return
            try:
                outcomes[index] = call()
            except BaseException as exc:
                outcomes[index] = exc

    helpers = []
    for _ in range(min(len(calls), IDENTITIES_AT_ONCE) - 1):
        helper = threading.Thread(target=carry(work), name="writer-freeze", daemon=True)
        try:
            helper.start()
        except RuntimeError:
            break
        helpers.append(helper)
    work()
    for helper in helpers:
        helper.join()
    return [outcomes[index] for index in range(len(calls))]


def _slotless_uids(spec: ChatSandboxSpec) -> list[int]:
    """Every identity beside the sandbox user and the members that may write to the workspace.

    A slot's MCP servers outlive its turns and its member, so they are found by what runs and not by
    which slots the caller names.
    """
    runners = range(MCP_RUNNER_UID_BASE, MCP_RUNNER_UID_BASE + spec.resident_slot_capacity)
    return [*ENVIRONMENT_UIDS, *ACTION_UIDS, *runners]


def operation_writer_uids(manager: MemberExecMixin, spec: ChatSandboxSpec) -> list[int]:
    """Enumerate active operation and MCP runner identities without reading their environments."""
    result = manager.exec_capture(
        spec, ["/bin/sh", "-c", _PROCESS_OWNERS], workdir="/", timeout_s=10
    )
    try:
        owners = {int(value) for value in result.stdout.decode().split()}
    except ValueError:
        raise SandboxError("Invalid environment writer census") from None
    # The sandbox's own first process is always there: a list without it is not one.
    if result.returncode or manager.backend.uid not in owners:
        raise SandboxError("Environment writer census could not be verified")
    return sorted(owners.intersection(_slotless_uids(spec)))


def _writer_uids(manager: MemberExecMixin, spec: ChatSandboxSpec, slot_ids: list[int]) -> list[int]:
    """Every identity that may write to the shared workspace now."""
    members = _member_uids(spec, slot_ids)
    return [manager.backend.uid, *manager.operation_writer_uids(spec), *members]


def _member_uids(spec: ChatSandboxSpec, slot_ids: list[int]) -> list[int]:
    slots = sorted(set(slot_ids))
    if any(slot < 0 or slot >= spec.resident_slot_capacity for slot in slots):
        raise ValueError("snapshot member slot is outside sandbox capacity")
    return [MEMBER_UID_BASE + slot for slot in slots]


def freeze(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *,
    slot_ids: list[int],
    token: str,
    expected_container_id: str | None = None,
) -> str:
    """Stop every existing shared-workspace writer for one short capture.

    The capture's exec starts after this census and is the sole new writer; the supervisor blocks
    admissions until the thaw completes. A freeze that fails resumes what it stopped, and raises
    :class:`WritersStillStopped` when it could not.
    """
    if not re.fullmatch(r"[0-9a-f]{32}", token):
        raise ValueError("snapshot freeze token is invalid")
    if expected_container_id is not None:
        manager.exact.require_exact(spec, expected_container_id)
    manifest = f"{ACTIVATION_TMPFS}/snapshot-{token}.pids"
    target_uids = _writer_uids(manager, spec, slot_ids)
    # The container drops every capability, so not even UID 0 can signal a member's process; the
    # census runs as each identity instead. It repeats until every observed process is stopped,
    # since an idle CLI may fork while /proc is being scanned.
    # A process already stopped when first seen, such as a suspended owner terminal, was stopped on
    # purpose: it is never resumed, and the manifest marks it so the exact thaw census knows it. It
    # costs another round, since it may have forked during the scan.
    # The host can lose a reply after its census stopped writers. Once it has stopped anything, the
    # census therefore gives up at its own deadline and resumes through its trap. Its receipt, in
    # a directory only the identity can write, names itself first and records each writer before
    # stopping it, so recovery resumes exactly those. Recovery leaves a receipt itself for a census
    # that had not begun by then: that one finds its receipt taken, and ends before it stops
    # anything.
    script = (TASK_STATE_SCRIPT + _OWN_DIRECTORY_SCRIPT) + (
        'set -eu; expected_uid="$1"; committed=0; receipt=""; already=""; receipt_file="$2"; '
        "resume_receipt() { "
        '[ "$committed" = 0 ] || return 0; '
        "for item in $receipt; do pid=${item%%:*}; started=${item#*:}; "
        'uid=$(stat -c %u "/proc/$pid" 2>/dev/null || :); '
        'raw=$(cat "/proc/$pid/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'current=$(set -- $fields; printf "%s" "${20:-}"); '
        '[ "$uid" = "$expected_uid" ] && [ "$current" = "$started" ] '
        '&& kill -CONT "$pid" 2>/dev/null || :; done; }; '
        "trap resume_receipt EXIT; trap 'exit 46' HUP INT TERM; round=0; "
        "read -r now _ < /proc/uptime; deadline=$((${now%%.*} + $3)); "
        'in_time() { read -r now _ < /proc/uptime; [ "${now%%.*}" -lt "$deadline" ]; }; '
        'raw=$(cat "/proc/$$/stat"); fields=${raw##*) }; '
        'started=$(set -- $fields; printf "%s" "${20:-}"); '
        'own_directory "$receipt_file" || { echo "the receipt has no directory" >&2; exit 48; }; '
        'set -C; printf "%s:%s\\n" "$$" "$started" > "$receipt_file"; set +C; '
        "while :; do round=$((round + 1)); stable=1; "
        'for proc in /proc/[0-9]*; do [ -z "$receipt" ] || in_time || exit 47; '
        "pid=${proc##*/}; "
        '[ "$pid" != 1 ] && [ "$pid" != "$$" ] || continue; '
        'uid=$(stat -c %u "$proc" 2>/dev/null || :); '
        '[ "$uid" = "$expected_uid" ] || continue; '
        'raw=$(cat "$proc/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'state=$(writer_state "$proc"); [ "$state" != exited ] || continue; '
        'started=$(set -- $fields; printf "%s" "${20:-}"); '
        'case "$started" in ""|*[!0-9]*) continue;; esac; item="$pid:$started"; '
        'case " $receipt " in *" $item "*) '
        'case "$state" in stopped) ;; *) kill -STOP "$pid" 2>/dev/null || continue; '
        'stable=0;; esac;; *) case "$state" in stopped) case " $already " in '
        '*" $item "*) ;; *) already="$already $item"; stable=0;; esac;; '
        '*) printf "%s\\n" "$item" >> "$receipt_file"; '
        'kill -STOP "$pid" 2>/dev/null || continue; '
        'receipt="$receipt $item"; stable=0;; esac;; esac; done; '
        '[ "$stable" = 1 ] && break; [ "$round" -lt 64 ] || exit 45; done; '
        '[ -z "$receipt" ] || in_time || exit 47; '
        "for item in $receipt; do pid=${item%%:*}; started=${item#*:}; "
        'printf "%s %s %s\\n" "$pid" "$expected_uid" "$started"; done; '
        'for item in $already; do case " $receipt " in *" $item "*) continue;; esac; '
        "pid=${item%%:*}; started=${item#*:}; "
        'printf "%s %s %s stopped\\n" "$pid" "$expected_uid" "$started"; done; '
        "committed=1"
    )
    frozen: list[tuple[int, int, int]] = []
    already_stopped: list[tuple[int, int, int]] = []

    def census_of(uid: int) -> tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]:
        result = manager.exec_capture(
            spec,
            [
                "/bin/sh",
                "-c",
                script,
                "sh",
                str(uid),
                receipt_path(manager, spec, uid, token),
                str(CENSUS_BUDGET_S),
            ],
            workdir="/",
            timeout_s=20,
            user_uid=uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )
        if result.returncode != 0:
            raise SandboxError(
                "shared snapshot writer freeze failed: "
                + result.stderr.decode("utf-8", "replace")[:300]
            )
        return parse_frozen_processes(result.stdout, allowed_uids={uid})

    try:
        # Each census sees and stops only its own identity's processes, so none waits for another.
        # All have ended before a failed one is raised: the resume below then meets none running.
        failure: BaseException | None = None
        for outcome in side_by_side([functools.partial(census_of, uid) for uid in target_uids]):
            if isinstance(outcome, BaseException):
                failure = outcome if failure is None else failure
            else:
                frozen.extend(outcome[0])
                already_stopped.extend(outcome[1])
        if failure is not None:
            raise failure
        census = [*frozen, *already_stopped]
        if len({pid for pid, _uid, _started in census}) != len(census):
            raise SandboxError("shared snapshot writer census returned a duplicate pid")
        payload = encode_frozen_processes(frozen, already_stopped)
        write_script = (
            'set -eu; manifest="$1"; temporary="$manifest.tmp.$$"; umask 077; '
            "trap 'rm -f -- \"$temporary\"' EXIT HUP INT TERM; "
            'cat > "$temporary"; chmod 600 "$temporary"; mv "$temporary" "$manifest"; '
            "trap - EXIT HUP INT TERM"
        )
        written = manager.exec_capture(
            spec,
            ["/bin/sh", "-c", write_script, "sh", manifest],
            workdir="/",
            timeout_s=20,
            input_bytes=payload,
            user_uid=manager.backend.uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )
        if written.returncode != 0:
            raise SandboxError(
                "shared snapshot writer manifest failed: "
                + written.stderr.decode("utf-8", "replace")[:300]
            )
        if expected_container_id is not None:
            manager.exact.require_exact(spec, expected_container_id)
    except BaseException as exc:
        unresumed = _resume_failed_freeze(
            manager,
            spec,
            target_uids=target_uids,
            frozen=frozen,
            already_stopped=already_stopped,
            manifest=manifest,
            expected_container_id=expected_container_id,
        )
        if (
            unresumed is not None
            and isinstance(exc, Exception)
            and not isinstance(exc, RetainedChatLost)
        ):
            raise _still_stopped(exc, unresumed) from exc
        raise
    return manifest


def _resume_failed_freeze(
    manager: MemberExecMixin, spec: ChatSandboxSpec, **census: Unpack[_Census]
) -> WritersStillStopped | None:
    """Resume what a failed freeze stopped; the error, when some of it may still be stopped."""
    try:
        _resume(manager, spec, require_exact_census=False, abandoned=True, until=None, **census)
    except WritersStillStopped as exc:
        return exc
    except Exception:
        # The container was replaced, and its processes went with it.
        return None
    return None


def _still_stopped(first: BaseException, unresumed: WritersStillStopped) -> WritersStillStopped:
    """The ``first`` error of a freeze or thaw, saying that the resume after it failed as well."""
    error = WritersStillStopped(str(first), manifest=unresumed.manifest)
    error.add_note(f"the resume after it failed too: {unresumed}")
    return error


def thaw(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *,
    slot_ids: list[int],
    manifest: str,
    require_exact_census: bool = True,
    expected_container_id: str | None = None,
    until: float | None = None,
) -> None:
    """Resume exactly the frozen PID/start pairs and detect new writers.

    What the thaw reads first only narrows and checks it: without the manifest, each identity's
    receipt in the guest still names what was stopped as it. So a failed read is raised once the
    processes run again. The manifest stays only when :class:`WritersStillStopped` is raised.

    ``until``, on the monotonic clock, is when a caller that cannot wait longer has it give up.
    """
    named = re.fullmatch(
        rf"{re.escape(ACTIVATION_TMPFS)}/snapshot-([0-9a-f]{{32}})\.pids", manifest
    )
    if named is None:
        raise ValueError("snapshot writer manifest path is invalid")
    members = _member_uids(spec, slot_ids)

    def require_exact() -> None:
        if expected_container_id is not None:
            manager.exact.require_exact(spec, expected_container_id)

    def on_manifest(script: str) -> subprocess.CompletedProcess[bytes]:
        return manager.exec_capture(
            spec,
            ["/bin/sh", "-c", script, "sh", manifest],
            workdir="/",
            timeout_s=_exec_timeout_s(until),
            user_uid=manager.backend.uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )

    def read_manifest() -> tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]:
        read = on_manifest('cat -- "$1"')
        if read.returncode != 0:
            raise SandboxError(
                "shared snapshot writer manifest is unavailable: "
                + read.stderr.decode("utf-8", "replace")[:300]
            )
        return parse_frozen_processes(
            read.stdout,
            allowed_uids={manager.backend.uid, *members, *_slotless_uids(spec)},
        )

    # All only read, and all end before the exact census of the identity they run as.
    calls: list[Callable[[], Any]] = [
        require_exact,
        functools.partial(manager.operation_writer_uids, spec),
        read_manifest,
    ]
    outcomes: list[Any] = side_by_side(calls)
    failure = next((item for item in outcomes if isinstance(item, BaseException)), None)
    if isinstance(failure, RetainedChatLost):
        raise failure
    _, operations, receipt = outcomes
    receipt_lost = isinstance(receipt, BaseException)
    frozen, already_stopped = ([], []) if receipt_lost else receipt
    if isinstance(operations, BaseException):
        # The manifest names every identity a process was stopped as.
        operations = _possible_operations(manager, spec) if receipt_lost else []
    named_uids = {uid for _, uid, _ in [*frozen, *already_stopped]}
    known = [manager.backend.uid, *members, *operations]
    try:
        _resume(
            manager,
            spec,
            target_uids=[*known, *sorted(named_uids.difference(known))],
            frozen=frozen,
            already_stopped=already_stopped,
            manifest=manifest,
            require_exact_census=require_exact_census and failure is None,
            abandoned=receipt_lost,
            until=until,
            expected_container_id=expected_container_id,
        )
    except WritersStillStopped as exc:
        if failure is None:
            raise
        raise _still_stopped(failure, exc) from failure
    except Exception as exc:
        failure = failure or exc
    if failure is not None:
        with contextlib.suppress(Exception):
            on_manifest('rm -f -- "$1"')
        raise failure
    removed = on_manifest('rm -f -- "$1"')
    if removed.returncode != 0:
        raise SandboxError(
            "shared snapshot writer manifest cleanup failed: "
            + removed.stderr.decode("utf-8", "replace")[:300]
        )
    require_exact()


def _possible_operations(manager: MemberExecMixin, spec: ChatSandboxSpec) -> list[int]:
    """The operation and MCP runner identities that may have stopped processes, listed once more.

    Every one of them, an exec each, only when the list fails again.
    """
    try:
        return manager.operation_writer_uids(spec)
    except SandboxError:
        return _slotless_uids(spec)


def _exec_timeout_s(until: float | None) -> float:
    """An exec's 20 seconds, or what is left of them before ``until``, but time to answer."""
    return 20 if until is None else min(20.0, max(1.0, until - time.monotonic()))


def parse_frozen_processes(
    payload: bytes,
    *,
    allowed_uids: set[int],
) -> tuple[list[tuple[int, int, int]], list[tuple[int, int, int]]]:
    """Validate the PID/start-time receipt before any signal.

    Returns the processes the census stopped, then those it found already stopped.
    """
    try:
        text = payload.decode("ascii")
    except UnicodeDecodeError as exc:
        raise SandboxError("shared snapshot writer census is not ASCII") from exc
    frozen: list[tuple[int, int, int]] = []
    already_stopped: list[tuple[int, int, int]] = []
    seen: set[int] = set()
    for line in text.splitlines():
        fields = line.split()
        found_stopped = fields[3:] == ["stopped"]
        if found_stopped:
            fields.pop()
        if len(fields) != 3 or any(not field.isascii() or not field.isdigit() for field in fields):
            raise SandboxError("shared snapshot writer census is malformed")
        pid, uid, started = (int(field) for field in fields)
        if pid <= 1 or started <= 0 or uid not in allowed_uids or pid in seen:
            raise SandboxError("shared snapshot writer census is outside its identity fence")
        seen.add(pid)
        (already_stopped if found_stopped else frozen).append((pid, uid, started))
    return frozen, already_stopped


def encode_frozen_processes(
    frozen: list[tuple[int, int, int]],
    already_stopped: list[tuple[int, int, int]],
) -> bytes:
    """Encode the manifest for the later thaw."""
    lines = [f"{pid} {uid} {started}\n" for pid, uid, started in sorted(frozen)]
    lines += [f"{pid} {uid} {started} stopped\n" for pid, uid, started in sorted(already_stopped)]
    return "".join(lines).encode("ascii")


def receipt_path(manager: MemberExecMixin, spec: ChatSandboxSpec, uid: int, token: str) -> str:
    """Name one identity's census receipt in the directory only it can write.

    The identity itself could forge its receipt, wherever that is. That gains it nothing: only the
    freeze's scripts read a receipt, as that same identity and without any capability, and they
    signal only processes it owns, which it can signal anyway.

    Every directory is on a tmpfs, so that a freeze also works on a full disk, such as for a restore
    that frees space. An MCP runner has no tmpfs of its own: its private directory in the shared one
    is made by the freeze's scripts (:data:`_OWN_DIRECTORY_SCRIPT`). Whoever reads the token in a
    script's arguments can take that name first, which fails the freeze and stops nothing.
    """
    if uid == manager.backend.uid:
        directory = ACTIVATION_TMPFS
    elif uid in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
        directory = f"/run/agent-environments/{uid}"
    elif 0 <= uid - MEMBER_UID_BASE < spec.resident_slot_capacity:
        directory = f"{MEMBER_TMPFS_ROOT}/{uid - MEMBER_UID_BASE}"
    elif 0 <= uid - MCP_RUNNER_UID_BASE < spec.resident_slot_capacity:
        directory = f"{SHARED_TMPFS}/snapshot-{token}-{uid}"
    else:
        raise ValueError("snapshot writer identity has no private directory")
    return f"{directory}/snapshot-{token}.receipt"


class _Census(TypedDict):
    """What a freeze knows of the processes it stopped, for :func:`_resume`."""

    target_uids: list[int]
    frozen: list[tuple[int, int, int]]
    already_stopped: list[tuple[int, int, int]]
    manifest: str
    expected_container_id: str | None


def _resume(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *,
    target_uids: list[int],
    frozen: list[tuple[int, int, int]],
    already_stopped: list[tuple[int, int, int]],
    manifest: str,
    require_exact_census: bool,
    abandoned: bool,
    until: float | None,
    expected_container_id: str | None,
) -> None:
    """Resume each receipt as its owner and report any changed census.

    Each identity's guest-side census receipt is resumed too, then removed: it is the only record of
    a census whose reply never reached the host. The census it names first may still be running and
    would stop again what this resumes, so it is killed, and its exit awaited, first. With
    ``abandoned``, the host does not know that every census began: an identity without a receipt
    gets one that says so, which keeps a census that begins later from stopping anything.

    Raises :class:`WritersStillStopped` when an identity's resume did not finish, which is tried
    :data:`RESUME_ATTEMPTS` times, and a plain :class:`SandboxError` for a changed census.
    """
    token = manifest.removeprefix(f"{ACTIVATION_TMPFS}/snapshot-").removesuffix(".pids")
    by_uid = {
        uid: [(pid, started) for pid, owner, started in frozen if owner == uid]
        for uid in target_uids
    }
    script = (TASK_STATE_SCRIPT + _OWN_DIRECTORY_SCRIPT) + (
        'set -u; exact="$1"; expected_uid="$2"; receipt_file="$3"; already="$4"; abandoned="$5"; '
        "shift 5; "
        'unknown=0; if [ "$exact" = 1 ]; then for proc in /proc/[0-9]*; do '
        'pid=${proc##*/}; [ "$pid" != 1 ] && [ "$pid" != "$$" ] || continue; '
        'uid=$(stat -c %u "$proc" 2>/dev/null || :); '
        '[ "$uid" = "$expected_uid" ] || continue; '
        'raw=$(cat "$proc/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'state=$(writer_state "$proc"); [ "$state" != exited ] || continue; '
        'started=$(set -- $fields; printf "%s" "${20:-}"); found=0; '
        'for item in "$@" $already; do [ "$item" = "$pid:$started" ] && found=1; done; '
        '[ "$found" = 1 ] || unknown=1; done; fi; '
        # Another user's directory holds no receipt of this identity, and no census begins with it.
        'own_directory "$receipt_file" || receipt_file=""; '
        '[ "$abandoned" = 0 ] || (set -C; echo abandoned > "$receipt_file") 2>/dev/null || :; '
        # A census that has just begun has made its receipt and is about to name itself in it.
        'attempt=0; while [ -f "$receipt_file" ] && [ ! -s "$receipt_file" ] '
        '&& [ "$attempt" -lt 40 ]; do attempt=$((attempt + 1)); sleep 0.05; done; '
        'census=""; [ ! -f "$receipt_file" ] || read -r census < "$receipt_file" || :; '
        '[ "$census" != abandoned ] || { census=""; receipt_file=""; }; '
        "pid=${census%%:*}; started=${census#*:}; attempt=0; "
        'while [ -n "$census" ]; do '
        'uid=$(stat -c %u "/proc/$pid" 2>/dev/null || :); '
        'raw=$(cat "/proc/$pid/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'current=$(set -- $fields; printf "%s" "${20:-}"); '
        '[ "$uid" = "$expected_uid" ] && [ "$current" = "$started" ] || break; '
        '[ "$(writer_state "/proc/$pid")" != exited ] || break; '
        'kill -KILL "$pid" 2>/dev/null || :; attempt=$((attempt + 1)); '
        '[ "$attempt" -lt 100 ] || break; sleep 0.05; done; '
        'if [ -f "$receipt_file" ]; then { read -r _ || :; while read -r item; do '
        'case " $* " in *" $item "*) ;; *) set -- "$@" "$item";; esac; '
        'done; } < "$receipt_file"; fi; '
        'for item in "$@"; do pid=${item%%:*}; started=${item#*:}; '
        'uid=$(stat -c %u "/proc/$pid" 2>/dev/null || :); '
        'raw=$(cat "/proc/$pid/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'current=$(set -- $fields; printf "%s" "${20:-}"); '
        '[ "$uid" = "$expected_uid" ] && [ "$current" = "$started" ] '
        '&& kill -CONT "$pid" 2>/dev/null || :; done; '
        '[ -z "$receipt_file" ] || rm -f -- "$receipt_file"; '
        f'case "$receipt_file" in {SHARED_TMPFS}/*) rmdir -- "${{receipt_file%/*}}" 2>/dev/null;; esac; '
        f'[ "$unknown" = 0 ] || exit {_CENSUS_CHANGED}'
    )

    deadline = time.monotonic() + RESUME_BUDGET_S
    if until is not None:
        deadline = min(deadline, until)

    def resume(uid: int) -> bool:
        """Resume ``uid``'s processes; whether the census still holds."""
        if time.monotonic() >= deadline:
            raise SandboxError("the other identities took too long")
        expected = [f"{pid}:{started}" for pid, started in by_uid[uid]]
        already = " ".join(
            f"{pid}:{started}" for pid, owner, started in already_stopped if owner == uid
        )
        result = manager.exec_capture(
            spec,
            [
                "/bin/sh",
                "-c",
                script,
                "sh",
                "1" if require_exact_census else "0",
                str(uid),
                receipt_path(manager, spec, uid, token),
                already,
                "1" if abandoned else "0",
                *expected,
            ],
            workdir="/",
            timeout_s=_exec_timeout_s(until),
            user_uid=uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )
        if result.returncode not in (0, _CENSUS_CHANGED):
            raise SandboxError(result.stderr.decode("utf-8", "replace")[:300] or "resume failed")
        return result.returncode == 0

    changed = False
    pending = target_uids
    failures: list[BaseException] = []
    for _ in range(RESUME_ATTEMPTS):
        outcomes = side_by_side([functools.partial(resume, uid) for uid in pending])
        changed = changed or False in outcomes
        failures = [outcome for outcome in outcomes if isinstance(outcome, BaseException)]
        pending = [
            uid
            for uid, outcome in zip(pending, outcomes, strict=True)
            if isinstance(outcome, BaseException)
        ]
        if not pending:
            break
    for failure in failures:
        if isinstance(failure, RetainedChatLost):
            raise failure
    if failures:
        raise WritersStillStopped(
            f"shared snapshot writers could not be resumed: {failures[0]}", manifest=manifest
        )
    if changed:
        raise SandboxError("shared snapshot writer census changed during capture")
