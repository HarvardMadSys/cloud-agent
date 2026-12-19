"""The host's half of keeping an owner's sign-in across their chats.

The protocol is :mod:`cloud_agent_shared.kept_logins`. Every step here runs
as the chat's member, in the member's own login dir on its tmpfs
(:func:`cloud_agent_host.subscription_sign_in.member_login_dir`), with the
login file on stdin or stdout, never in an argument, the environment or a
log:

- :func:`sync_kept_login`, before the CLI starts, after the slot's reap:
  takes the kept sign-in in, drops a forgotten one, or makes a login whose
  kept sign-in is gone a new sign-in
  (:func:`~cloud_agent_shared.kept_logins.kept_login_action`).
- :func:`read_kept_login`, at the end of a turn: copies the chat's login out
  when it is a new sign-in, or a refresh of the kept file it descends from.
  The chat's own login, with no marker, is never read.
- :func:`mark_kept_login`, before a new sign-in is given and once the control
  plane has answered a copy: records it as what the chat last gave.
- :func:`take_new_sign_in`, the moment the owner's sign-in in the chat's
  Terminal succeeds, with no turn and no lease: the control plane takes the
  new sign-in, and only a new one, so the owner's other chats start with it
  at once. The chat is marked with it as it is taken, and marked new again
  where the control plane certainly did not store it.

Only the vendor's one login file is read or written
(``SubscriptionVendor.kept_login_file``), and only as a regular file no larger
than a login can be. A link where that file or its directory should be is
never followed by a write: the write replaces the link, so it never leaves
the login dir.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx

from cloud_agent_host.claimed_job import LeaseLost
from cloud_agent_host.container.sandbox import SandboxError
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

#: How long one step may take: each reads or writes one small file on a tmpfs.
KEPT_STEP_TIMEOUT_S = 20.0
_DIGEST = re.compile(rb"[0-9a-f]{64}")

# The SHA-256 of the login file, or "-" when there is no regular file at its
# name or one larger than a login can be, then the marker's letters and
# digits, or "-". Only the digest leaves the sandbox.
_STATE = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; max="$4"; '
    "digest=-; mark=; "
    'if test -f "$file" && test ! -L "$file" && test "$(stat -c %s -- "$file")" -le "$max"; '
    'then digest=$(sha256sum < "$file"); digest=${digest%% *}; fi; '
    'if test -f "$marker" && test ! -L "$marker"; '
    'then mark=$(head -c 64 -- "$marker" | tr -cd 0-9a-z); fi; '
    'printf "%s %s\\n" "$digest" "${mark:--}"'
)
# The kept file from stdin, at its name through a new file beside it and a
# rename, then the marker the same way. A link at the login dir or at the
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
# A forgotten sign-in: the login file and the marker.
_FORGET = 'set -eu; login="$1"; rm -f -- "$login/$2" "$login/$3"'
# The marker on the first line, then the login file itself. Exit 4, before
# the file is opened, when the marker is neither a kept file's SHA-256 nor a
# new sign-in's, or, with "new" as the fifth argument, anything but a new
# sign-in's: the chat's own login is never read. Exit 3 when there is no
# regular file at its name no larger than a login can be.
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
# A new sign-in taken to be kept, marked with its SHA-256 before the control
# plane stores it: only while the chat still holds it, marked new, as a
# regular file no larger than a login can be. Exit 5, leaving everything as
# it is, when it is not that sign-in any more: made again, refreshed, or
# given by a turn's end meanwhile.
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
# A taken sign-in the control plane certainly did not store: marked new
# again, only while the chat's marker is still the SHA-256 it was taken with.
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
    """Before a chat's CLI starts: take the kept sign-in in, or drop a forgotten one.

    Returns what was done; ``None`` when the chat's own login stays as it is.
    Raises :class:`SandboxError` when a step fails: the caller goes on with
    the chat's own login, which the CLI's own check then judges.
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

    ``None`` when the chat holds no login, the kept file it last took or gave,
    or its own login, made where nothing was kept, which is never read; and
    for a file that is not a whole login, cut short as its CLI rewrites it,
    which the next turn's end reads again. ``new_only``: only a new sign-in,
    never a refresh of a kept one.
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

    True when the request never reached it (no connection was made) or when
    it answered and refused the copy with a 4xx status, a lost lease's 409
    included. False for a failure after the request was sent, such as a read
    timeout or a connection dropped mid-answer, and for a 5xx: a proxy's 502
    or 504, or a 500 raised after the keep committed, may come after the copy
    was stored, and its answer lost.
    """
    if isinstance(exc, httpx.HTTPStatusError):
        return 400 <= exc.response.status_code < 500
    return isinstance(
        exc,
        (
            httpx.ConnectError,
            httpx.ConnectTimeout,
            httpx.PoolTimeout,
            LeaseLost,
        ),
    )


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

    Or :data:`KEPT_LOGIN_NEW` again: a new sign-in, marked before it was given,
    that the control plane did not take.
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

    No lease: like the sign-in terminal, this runs between turns or during
    one, as the chat's member, in the login dir the terminal wrote. Only a
    new sign-in is taken, never a refresh of a kept one, which only a turn's
    end gives, nor the chat's own. Taking it marks the chat with its SHA-256
    before the control plane stores it, as a turn's end marks a new sign-in
    before it gives it: a refresh of it is then always sent with that copy
    as its base, so it never lands over a Forget made meanwhile. ``None``
    when the chat holds no new sign-in, or no longer the one read.
    ``give_back`` (the taken copy's SHA-256): the control plane certainly
    did not store it, so the chat is marked new again, only while its marker
    is still that SHA-256. Raises :class:`SandboxError` when the chat is no
    member here, or no longer at ``slot_id``.
    """
    from cloud_agent_host.container.chat_sandbox import MEMBER_UID_BASE

    with state.lock:
        group, member = state.member(thread_id)
        if member.resident_slot_id != slot_id:
            raise SandboxError("the chat's agent is no longer where its sign-in was made")
        spec = group.spec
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


__all__ = [
    "KEPT_STEP_TIMEOUT_S",
    "KeptLoginCopy",
    "mark_kept_login",
    "nothing_was_kept",
    "read_kept_login",
    "sync_kept_login",
    "take_new_sign_in",
]
