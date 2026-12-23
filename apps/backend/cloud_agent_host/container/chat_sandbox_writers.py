"""Stop a sandbox's shared-workspace writers for one capture, then resume exactly them.

A workspace snapshot is consistent only if nothing writes to it meanwhile. Members, terminals and
setup, and environment operations each run under their own UIDs, so the freeze stops the complete
census of every such identity, as that identity, recording each process by PID and start time. The
thaw resumes exactly those and reports a census that changed in between.
"""

from __future__ import annotations

import contextlib
import functools
import re
import threading
from typing import TYPE_CHECKING, Any, TypeVar

from cloud_agent_host.container.chat_sandbox_models import (
    ACTIVATION_TMPFS,
    MEMBER_TMPFS_ROOT,
    MEMBER_UID_BASE,
)
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.environment_process import ACTION_UIDS, ENVIRONMENT_UIDS

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Callable, Sequence

    from cloud_agent_host.container.chat_sandbox_members import MemberExecMixin
    from cloud_agent_host.container.chat_sandbox_models import ChatSandboxSpec

Result = TypeVar("Result")

#: Seconds a census may hold writers stopped before it resumes them itself, well inside its exec's
#: 20.
CENSUS_BUDGET_S = 10

#: Classify a complete thread group, failing closed on census races. A zombie leader may still have
#: live workers, so check every task and match both surrounding thread counts. An exited nonleader
#: makes the census ambiguous: another task may replace it without changing the count.
TASK_STATE_SCRIPT = (
    "writer_state() { proc=$1; seen=0; live=0; stopped=1; "
    'threads=$(sed -n "s/^Threads:[[:space:]]*//p" "$proc/status" 2>/dev/null || :); '
    'case "$threads" in ""|0|*[!0-9]*) printf "%s" unknown; return;; esac; '
    'for task in "$proc"/task/[0-9]*; do '
    'raw=$(cat "$task/stat" 2>/dev/null || :); fields=${raw##*) }; '
    'state=$(set -- $fields; printf "%s" "${1:-}"); '
    'case "$state" in Z|X|x) '
    'if [ "${task##*/}" != "${proc##*/}" ]; then '
    'printf "%s" unknown; return; fi;; T|t) live=1;; '
    '"") printf "%s" unknown; return;; *) live=1; stopped=0;; esac; '
    "seen=$((seen + 1)); done; "
    'current_threads=$(sed -n "s/^Threads:[[:space:]]*//p" '
    '"$proc/status" 2>/dev/null || :); '
    'if [ "$threads" != "$seen" ] || [ "$current_threads" != "$seen" ]; then '
    'printf "%s" unknown; elif [ "$live" = 0 ]; then '
    'if [ "$seen" = 1 ]; then printf "%s" exited; else printf "%s" unknown; fi; '
    'elif [ "$stopped" = 1 ]; then printf "%s" stopped; '
    'else printf "%s" running; fi; }; '
)


#: The owner of every process, a line each. ``stat`` exits 1 when one ended meanwhile, having listed
#: the others; any other failure, such as being killed part-way, may have cut the list short.
_PROCESS_OWNERS = "stat -c %u /proc/[0-9]* 2>/dev/null; [ $? -le 1 ]"

#: How many of a sandbox's identities are frozen or resumed at once: each is a ``docker exec``.
IDENTITIES_AT_ONCE = 4


def _side_by_side(calls: Sequence[Callable[[], Result]]) -> list[Result | BaseException]:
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
        helper = threading.Thread(target=work, name="writer-freeze", daemon=True)
        try:
            helper.start()
        except RuntimeError:
            break
        helpers.append(helper)
    work()
    for helper in helpers:
        helper.join()
    return [outcomes[index] for index in range(len(calls))]


def operation_writer_uids(manager: MemberExecMixin, spec: ChatSandboxSpec) -> list[int]:
    """Enumerate active operation identities without reading their environments."""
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
    return sorted(owners.intersection((*ENVIRONMENT_UIDS, *ACTION_UIDS)))


def _writer_uids(manager: MemberExecMixin, spec: ChatSandboxSpec, slot_ids: list[int]) -> list[int]:
    """Every identity that may write to the shared workspace now."""
    slots = sorted(set(slot_ids))
    if any(slot < 0 or slot >= spec.resident_slot_capacity for slot in slots):
        raise ValueError("snapshot member slot is outside sandbox capacity")
    return [
        manager.backend.uid,
        *manager.operation_writer_uids(spec),
        *(MEMBER_UID_BASE + slot for slot in slots),
    ]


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
    admissions until the thaw completes.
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
    # the identity's private tmpfs, names itself first and records each writer before stopping it,
    # so recovery resumes exactly those.
    script = TASK_STATE_SCRIPT + (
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
        'printf "%s:%s\\n" "$$" "$started" > "$receipt_file"; '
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
        for outcome in _side_by_side([functools.partial(census_of, uid) for uid in target_uids]):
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
    except BaseException:
        with contextlib.suppress(Exception):
            _resume(
                manager,
                spec,
                target_uids=target_uids,
                frozen=frozen,
                already_stopped=already_stopped,
                token=token,
                require_exact_census=False,
                expected_container_id=expected_container_id,
            )
        raise
    return manifest


def thaw(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *,
    slot_ids: list[int],
    manifest: str,
    require_exact_census: bool = True,
    expected_container_id: str | None = None,
) -> None:
    """Resume exactly the frozen PID/start pairs and detect new writers."""
    named = re.fullmatch(
        rf"{re.escape(ACTIVATION_TMPFS)}/snapshot-([0-9a-f]{{32}})\.pids", manifest
    )
    if named is None:
        raise ValueError("snapshot writer manifest path is invalid")
    if expected_container_id is not None:
        manager.exact.require_exact(spec, expected_container_id)

    def read_manifest() -> subprocess.CompletedProcess[bytes]:
        return manager.exec_capture(
            spec,
            ["/bin/sh", "-c", 'cat -- "$1"', "sh", manifest],
            workdir="/",
            timeout_s=20,
            user_uid=manager.backend.uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )

    # Both only read, and both end before the exact census of the identity they run as.
    calls: list[Callable[[], Any]] = [
        functools.partial(_writer_uids, manager, spec, slot_ids),
        read_manifest,
    ]
    outcomes: list[Any] = _side_by_side(calls)
    for outcome in outcomes:
        if isinstance(outcome, BaseException):
            raise outcome
    target_uids, read = outcomes
    if read.returncode != 0:
        raise SandboxError(
            "shared snapshot writer manifest is unavailable: "
            + read.stderr.decode("utf-8", "replace")[:300]
        )
    frozen, already_stopped = parse_frozen_processes(
        read.stdout, allowed_uids={*target_uids, *ENVIRONMENT_UIDS, *ACTION_UIDS}
    )
    target_uids = sorted({*target_uids, *(uid for _, uid, _ in [*frozen, *already_stopped])})
    resume_error: BaseException | None = None
    try:
        _resume(
            manager,
            spec,
            target_uids=target_uids,
            frozen=frozen,
            already_stopped=already_stopped,
            token=named.group(1),
            require_exact_census=require_exact_census,
            expected_container_id=expected_container_id,
        )
    except BaseException as exc:
        resume_error = exc
    removed = manager.exec_capture(
        spec,
        ["/bin/sh", "-c", 'rm -f -- "$1"', "sh", manifest],
        workdir="/",
        timeout_s=20,
        user_uid=manager.backend.uid,
        user_gid=manager.backend.gid,
        expected_container_id=expected_container_id,
    )
    if resume_error is not None:
        raise resume_error
    if removed.returncode != 0:
        raise SandboxError(
            "shared snapshot writer manifest cleanup failed: "
            + removed.stderr.decode("utf-8", "replace")[:300]
        )
    if expected_container_id is not None:
        manager.exact.require_exact(spec, expected_container_id)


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
    """Name one identity's census receipt in the tmpfs only it can write."""
    if uid == manager.backend.uid:
        directory = ACTIVATION_TMPFS
    elif uid in (*ENVIRONMENT_UIDS, *ACTION_UIDS):
        directory = f"/run/agent-environments/{uid}"
    elif 0 <= uid - MEMBER_UID_BASE < spec.resident_slot_capacity:
        directory = f"{MEMBER_TMPFS_ROOT}/{uid - MEMBER_UID_BASE}"
    else:
        raise ValueError("snapshot writer identity has no private tmpfs")
    return f"{directory}/snapshot-{token}.receipt"


def _resume(
    manager: MemberExecMixin,
    spec: ChatSandboxSpec,
    *,
    target_uids: list[int],
    frozen: list[tuple[int, int, int]],
    already_stopped: list[tuple[int, int, int]],
    token: str,
    require_exact_census: bool,
    expected_container_id: str | None = None,
) -> None:
    """Resume each receipt as its owner and report any changed census.

    Each identity's guest-side census receipt is resumed too, then removed: it is the only record of
    a census whose reply never reached the host. The census it names first may still be running and
    would stop again what this resumes, so it is killed, and its exit awaited, first.
    """
    by_uid = {
        uid: [(pid, started) for pid, owner, started in frozen if owner == uid]
        for uid in target_uids
    }
    script = TASK_STATE_SCRIPT + (
        'set -u; exact="$1"; expected_uid="$2"; receipt_file="$3"; already="$4"; shift 4; '
        'unknown=0; if [ "$exact" = 1 ]; then for proc in /proc/[0-9]*; do '
        'pid=${proc##*/}; [ "$pid" != 1 ] && [ "$pid" != "$$" ] || continue; '
        'uid=$(stat -c %u "$proc" 2>/dev/null || :); '
        '[ "$uid" = "$expected_uid" ] || continue; '
        'raw=$(cat "$proc/stat" 2>/dev/null || :); fields=${raw##*) }; '
        'state=$(writer_state "$proc"); [ "$state" != exited ] || continue; '
        'started=$(set -- $fields; printf "%s" "${20:-}"); found=0; '
        'for item in "$@" $already; do [ "$item" = "$pid:$started" ] && found=1; done; '
        '[ "$found" = 1 ] || unknown=1; done; fi; '
        'census=""; [ ! -f "$receipt_file" ] || read -r census < "$receipt_file" || :; '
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
        'rm -f -- "$receipt_file"; [ "$unknown" = 0 ]'
    )

    def resume(uid: int) -> str | None:
        """What went wrong resuming ``uid``'s processes, empty when it said nothing."""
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
                *expected,
            ],
            workdir="/",
            timeout_s=20,
            user_uid=uid,
            user_gid=manager.backend.gid,
            expected_container_id=expected_container_id,
        )
        if result.returncode == 0:
            return None
        return result.stderr.decode("utf-8", "replace")[:300]

    outcomes = _side_by_side([functools.partial(resume, uid) for uid in target_uids])
    errors = [str(outcome) for outcome in outcomes if outcome is not None]
    if errors:
        detail = next((error for error in errors if error), "writer census changed")
        raise SandboxError("shared snapshot writer census changed during capture: " + detail)
