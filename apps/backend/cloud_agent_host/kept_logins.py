"""The host's half of keeping an owner's sign-in across their chats.

The protocol is :mod:`cloud_agent_shared.kept_logins`. Every step runs as the chat's member, in
its own login dir on its tmpfs, with the login file on stdin or stdout, never in an argument,
the environment or a log.

Only the vendor's one login file is read or written, and only as a regular file no larger than
a login can be. A write replaces a link at that file or its directory instead of following it,
so it never leaves the login dir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MARKER,
    KEPT_LOGIN_MAX_BYTES,
    KEPT_LOGIN_NEW,
    KeptLogin,
    KeptLoginAction,
    is_login_document,
    keepable_vendor,
    kept_login_action,
    login_digest,
)

if TYPE_CHECKING:
    import subprocess

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState

KEPT_STEP_TIMEOUT_S = 20.0
#: How long the copy of a new sign-in waits for the CLI's start.
TAKE_WAIT_S = 15.0
_DIGEST = re.compile(rb"[0-9a-f]{64}")

# The SHA-256 of the login file, or "-", then the marker, or "-". Only the digest leaves the
# sandbox.
_STATE = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; max="$4"; '
    "digest=-; mark=; "
    'if test -f "$file" && test ! -L "$file" && test "$(stat -c %s -- "$file")" -le "$max"; '
    'then digest=$(sha256sum < "$file"); digest=${digest%% *}; fi; '
    'if test -f "$marker" && test ! -L "$marker"; '
    'then mark=$(head -c 64 -- "$marker" | tr -cd 0-9a-z); fi; '
    'printf "%s %s\\n" "$digest" "${mark:--}"'
)
# The kept file from stdin, then its marker, each by rename. A link at the login dir or at the
# file's own directory is removed first, so the write stays on the tmpfs.
_RESTORE = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; digest="$4"; umask 077; '
    'if test -L "$login"; then rm -f -- "$login"; fi; mkdir -p -- "$login"; '
    'dir="${file%/*}"; if test "$dir" != "$login"; then '
    'if test -L "$dir"; then rm -f -- "$dir"; fi; mkdir -p -- "$dir"; fi; '
    'new=$(mktemp "$dir/.kept.XXXXXX"); trap \'rm -f -- "$new"\' EXIT; '
    'cat > "$new"; mv -fT -- "$new" "$file"; '
    'new=$(mktemp "$login/.kept.XXXXXX"); printf "%s" "$digest" > "$new"; '
    'mv -fT -- "$new" "$marker"; trap - EXIT'
)
# The marker alone, for a chat whose login is already the one it names.
_MARK = (
    'set -eu; login="$1"; marker="$login/$2"; digest="$3"; umask 077; '
    'test -d "$login" && test ! -L "$login" || exit 0; '
    'new=$(mktemp "$login/.kept.XXXXXX"); trap \'rm -f -- "$new"\' EXIT; '
    'printf "%s" "$digest" > "$new"; mv -fT -- "$new" "$marker"; trap - EXIT'
)
_FORGET = 'set -eu; login="$1"; rm -f -- "$login/$2" "$login/$3"'
# The marker on the first line, then the login file itself. Exit 4, before the file is opened,
# when the marker shows the chat's own login (or, with "new" as the fifth argument, anything
# but a new sign-in); exit 3 when there is no regular file no larger than a login can be.
_READ = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; max="$4"; only="$5"; '
    'test -f "$marker" && test ! -L "$marker" || exit 4; '
    'mark=$(head -c 64 -- "$marker" | tr -cd 0-9a-z); '
    'case "$mark" in new) ;; "" | *[!0-9a-f]*) exit 4 ;; '
    '*) test -z "$only" && test "${#mark}" -eq 64 || exit 4 ;; esac; '
    'test -f "$file" && test ! -L "$file" || exit 3; '
    'test "$(stat -c %s -- "$file")" -le "$max" || exit 3; '
    'printf "%s\\n" "$mark"; exec cat -- "$file"'
)
# A new sign-in, marked with its SHA-256 before the control plane stores it. Exit 5, changing
# nothing, when the chat no longer holds exactly that sign-in, marked new.
_TAKE_NEW = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; digest="$4"; max="$5"; '
    "umask 077; "
    'test -d "$login" && test ! -L "$login" || exit 5; '
    'test -f "$marker" && test ! -L "$marker" || exit 5; '
    'test "$(head -c 64 -- "$marker" | tr -cd 0-9a-z)" = new || exit 5; '
    'test -f "$file" && test ! -L "$file" || exit 5; '
    'test "$(stat -c %s -- "$file")" -le "$max" || exit 5; '
    'current=$(sha256sum < "$file"); test "${current%% *}" = "$digest" || exit 5; '
    'new=$(mktemp "$login/.kept.XXXXXX"); trap \'rm -f -- "$new"\' EXIT; '
    'printf "%s" "$digest" > "$new"; mv -fT -- "$new" "$marker"; trap - EXIT'
)
# A taken sign-in the control plane certainly did not store: marked new again, only while the
# marker is still the SHA-256 it was taken with.
_GIVE_BACK = (
    'set -eu; login="$1"; marker="$login/$2"; digest="$3"; umask 077; '
    'test -d "$login" && test ! -L "$login" || exit 0; '
    'test -f "$marker" && test ! -L "$marker" || exit 0; '
    'test "$(head -c 64 -- "$marker" | tr -cd 0-9a-f)" = "$digest" || exit 0; '
    'new=$(mktemp "$login/.kept.XXXXXX"); trap \'rm -f -- "$new"\' EXIT; '
    'printf new > "$new"; mv -fT -- "$new" "$marker"; trap - EXIT'
)
_CHANGED = 5
_NO_LOGIN = 3
_OWN_LOGIN = 4


@dataclass(frozen=True)
class KeptLoginCopy:
    """A chat's login, copied out to be kept: a new sign-in, or a refresh of a kept one."""

    #: The login file: the owner's credential, never in a repr.
    data: bytes = field(repr=False)
    digest: str
    #: The kept file it descends from; ``None`` for a new sign-in.
    base: str | None


def _digest(value: bytes) -> str | None:
    value = value.strip()
    return value.decode("ascii") if _DIGEST.fullmatch(value) else None


def _marker(value: bytes) -> str | None:
    """A marker as the protocol reads it: a kept file's SHA-256, a new sign-in, or none."""
    if value.strip() == KEPT_LOGIN_NEW.encode("ascii"):
        return KEPT_LOGIN_NEW
    return _digest(value)


def _step(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    script: str,
    args: list[str],
    *,
    user_uid: int,
    user_gid: int,
    input_bytes: bytes | None = None,
) -> subprocess.CompletedProcess[bytes]:
    return manager.exec_capture(
        spec,
        ["/bin/sh", "-c", script, "sh", *args],
        workdir="/",
        timeout_s=KEPT_STEP_TIMEOUT_S,
        input_bytes=input_bytes,
        user_uid=user_uid,
        user_gid=user_gid,
    )


def _login_file(runtime_id: str) -> str:
    vendor = keepable_vendor(runtime_id)
    if vendor is None or vendor.kept_login_file is None:
        raise SandboxError(f"{runtime_id}'s sign-in is never kept")
    return vendor.kept_login_file


def sync_kept_login(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    kept: KeptLogin,
    *,
    slot_id: int,
    thread_id: str,
    user_uid: int,
    user_gid: int,
) -> KeptLoginAction | None:
    """Before a chat's CLI starts: bring its login in line with the kept one.

    Returns what was done, ``None`` when the chat's own login stays. On a
    :class:`SandboxError` the caller goes on with the chat's own login.
    """
    login_file = _login_file(kept.runtime)
    login_dir = member_login_dir(slot_id, thread_id)

    def step(
        script: str, args: list[str], data: bytes | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        return _step(
            manager, spec, script, args, user_uid=user_uid, user_gid=user_gid, input_bytes=data
        )

    state = step(_STATE, [login_dir, login_file, KEPT_LOGIN_MARKER, str(KEPT_LOGIN_MAX_BYTES)])
    if state.returncode != 0:
        raise SandboxError("the chat's sign-in could not be compared with the kept one")
    current, _, marker = state.stdout.partition(b" ")
    action = kept_login_action(kept, _digest(current), _marker(marker))
    if action == "restore":
        result = step(_RESTORE, [login_dir, login_file, KEPT_LOGIN_MARKER, kept.digest], kept.data)
    elif action == "mark":
        result = step(_MARK, [login_dir, KEPT_LOGIN_MARKER, kept.digest])
    elif action == "forget":
        result = step(_FORGET, [login_dir, login_file, KEPT_LOGIN_MARKER])
    elif action == "renew":
        result = step(_MARK, [login_dir, KEPT_LOGIN_MARKER, KEPT_LOGIN_NEW])
    else:
        return None
    if result.returncode != 0:
        raise SandboxError("the kept sign-in could not be put in place in the chat")
    return action


def read_kept_login(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    runtime_id: str,
    slot_id: int,
    thread_id: str,
    user_uid: int,
    user_gid: int,
    new_only: bool = False,
) -> KeptLoginCopy | None:
    """At the end of a turn: the chat's login, when it is a new sign-in or a refresh.

    ``None`` too for a file its CLI is still rewriting, which the next turn's end reads again.
    ``new_only``: never a refresh of a kept one.
    """
    result = _step(
        manager,
        spec,
        _READ,
        [
            member_login_dir(slot_id, thread_id),
            _login_file(runtime_id),
            KEPT_LOGIN_MARKER,
            str(KEPT_LOGIN_MAX_BYTES),
            KEPT_LOGIN_NEW if new_only else "",
        ],
        user_uid=user_uid,
        user_gid=user_gid,
    )
    if result.returncode in (_NO_LOGIN, _OWN_LOGIN):
        return None
    if result.returncode != 0:
        raise SandboxError("the chat's sign-in could not be read")
    marker, newline, data = result.stdout.partition(b"\n")
    mark = _marker(marker)
    if mark is None or not newline or not data or len(data) > KEPT_LOGIN_MAX_BYTES:
        return None
    if not is_login_document(data):
        return None
    base = None if mark == KEPT_LOGIN_NEW else mark
    digest = login_digest(data)
    if digest == base:
        return None
    return KeptLoginCopy(data=data, digest=digest, base=base)


def nothing_was_kept(exc: Exception) -> bool:
    """Whether a failed upload proves the control plane stored nothing.

    A 5xx, a read timeout or a dropped connection may come after the copy was stored.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return 400 <= exc.response.status_code < 500
    return isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout, LeaseLost))


def mark_kept_login(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    slot_id: int,
    thread_id: str,
    digest: str,
    user_uid: int,
    user_gid: int,
) -> None:
    """Record ``digest`` as the login the chat last gave the control plane.

    :data:`KEPT_LOGIN_NEW` marks a new sign-in that the control plane did not take.
    """
    if digest != KEPT_LOGIN_NEW and _DIGEST.fullmatch(digest.encode("ascii")) is None:
        raise ValueError("a kept sign-in's marker is its SHA-256")
    result = _step(
        manager,
        spec,
        _MARK,
        [member_login_dir(slot_id, thread_id), KEPT_LOGIN_MARKER, digest],
        user_uid=user_uid,
        user_gid=user_gid,
    )
    if result.returncode != 0:
        raise SandboxError("the chat's kept sign-in could not be marked")


def take_new_sign_in(
    state: SharedSessionState,
    manager: ChatSandboxManager,
    thread_id: str,
    *,
    runtime_id: str,
    slot_id: int,
    give_back: str | None = None,
) -> KeptLoginCopy | None:
    """Take the sign-in the owner just made in a chat's Terminal, to keep it; or give it back.

    This holds no lease and may run during a turn. The chat is marked with the SHA-256 before
    the control plane stores the copy, so a refresh is always sent with that copy as its base
    and never lands over a Forget made meanwhile. ``None`` when the chat holds no new sign-in.
    ``give_back`` is the SHA-256 of a copy the control plane certainly did not store.
    """
    with state.lock:
        group, member = state.member(thread_id)
        if member.resident_slot_id != slot_id:
            raise SandboxError("the chat's agent is no longer where its sign-in was made")
        spec = group.spec
    # The CLI's start ends the member's other processes, these steps included. After a start that
    # takes longer than this, the turn's end gives the sign-in instead.
    if not member.login_lock.acquire(timeout=TAKE_WAIT_S):
        raise SessionBusy("the chat's agent is starting; its sign-in is kept when the turn ends")
    try:
        return _take_or_give_back(
            manager, spec, thread_id, runtime_id=runtime_id, slot_id=slot_id, give_back=give_back
        )
    finally:
        member.login_lock.release()


def _take_or_give_back(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    thread_id: str,
    *,
    runtime_id: str,
    slot_id: int,
    give_back: str | None,
) -> KeptLoginCopy | None:
    from cloud_agent_host.container.chat_sandbox import MEMBER_UID_BASE

    uid, gid = MEMBER_UID_BASE + slot_id, manager.backend.gid
    login_dir = member_login_dir(slot_id, thread_id)
    if give_back is not None:
        if _DIGEST.fullmatch(give_back.encode("ascii")) is None:
            raise ValueError("a kept sign-in's marker is its SHA-256")
        result = _step(
            manager,
            spec,
            _GIVE_BACK,
            [login_dir, KEPT_LOGIN_MARKER, give_back],
            user_uid=uid,
            user_gid=gid,
        )
        if result.returncode != 0:
            raise SandboxError("the chat's new sign-in could not be marked new again")
        return None
    copy = read_kept_login(
        manager,
        spec,
        runtime_id=runtime_id,
        slot_id=slot_id,
        thread_id=thread_id,
        user_uid=uid,
        user_gid=gid,
        new_only=True,
    )
    if copy is None:
        return None
    result = _step(
        manager,
        spec,
        _TAKE_NEW,
        [
            login_dir,
            _login_file(runtime_id),
            KEPT_LOGIN_MARKER,
            copy.digest,
            str(KEPT_LOGIN_MAX_BYTES),
        ],
        user_uid=uid,
        user_gid=gid,
    )
    if result.returncode == _CHANGED:
        return None
    if result.returncode != 0:
        raise SandboxError("the chat's new sign-in could not be marked")
    return copy
