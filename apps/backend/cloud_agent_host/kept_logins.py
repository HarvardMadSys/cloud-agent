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

from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.subscription_sign_in import member_login_dir
from cloud_agent_shared.kept_logins import (
    KEPT_LOGIN_MARKER,
    KEPT_LOGIN_MAX_BYTES,
    KEPT_LOGIN_NEW,
    KeptLogin,
    KeptLoginAction,
    given_as,
    is_login_document,
    is_new_sign_in,
    keepable_vendor,
    kept_login_action,
    login_digest,
)

if TYPE_CHECKING:
    import subprocess

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager, ChatSandboxSpec
    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState

KEPT_STEP_TIMEOUT_S = 20.0
#: How long a message waits for its chat's login to be compared with the kept one.
COMPARE_TIMEOUT_S = 5.0
#: How long the copy of a new sign-in waits for the CLI's start.
TAKE_WAIT_S = 15.0
_DIGEST = re.compile(rb"[0-9a-f]{64}")

# The SHA-256 of the login file, or "-", then the marker, or "-", then the marker's time. Only the
# digest leaves the sandbox.
_STATE = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; max="$4"; '
    "digest=-; mark=; at=0; "
    'if test -f "$file" && test ! -L "$file" && test "$(stat -c %s -- "$file")" -le "$max"; '
    'then digest=$(sha256sum < "$file"); digest=${digest%% *}; fi; '
    'if test -f "$marker" && test ! -L "$marker"; '
    'then mark=$(head -c 96 -- "$marker" | tr -cd 0-9a-z); at=$(stat -c %Y -- "$marker"); fi; '
    'printf "%s %s %s\\n" "$digest" "${mark:--}" "$at"'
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
# The same, only over the marker the caller last read: the owner may have signed in since.
_MARK_OVER = (
    'set -eu; marker="$1/$2"; mark=; if test -f "$marker" && test ! -L "$marker"; '
    'then mark=$(head -c 96 -- "$marker" | tr -cd 0-9a-z); fi; test "$mark" = "$4" || exit 0; '
) + _MARK.removeprefix("set -eu; ")
_FORGET = 'set -eu; login="$1"; rm -f -- "$login/$2" "$login/$3"'
# The marker and its time on the first line, then the login file itself. Exit 4, before the file is
# opened, when the marker shows the chat's own login (or, with "new" as the fifth argument, anything
# but a sign-in not sent yet); exit 3 when there is no regular file no larger than a login can be.
_READ = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; max="$4"; only="$5"; '
    'test -f "$marker" && test ! -L "$marker" || exit 4; '
    'mark=$(head -c 96 -- "$marker" | tr -cd 0-9a-z); '
    'case "$mark" in new) ;; *) test -z "$only" || exit 4; base="${mark#new}"; '
    'case "$base" in *[!0-9a-f]*) exit 4 ;; esac; test "${#base}" -eq 64 || exit 4 ;; esac; '
    'test -f "$file" && test ! -L "$file" || exit 3; '
    'test "$(stat -c %s -- "$file")" -le "$max" || exit 3; '
    'printf "%s %s\\n" "$mark" "$(stat -c %Y -- "$marker")"; exec cat -- "$file"'
)
# A new sign-in, marked with the SHA-256 it is sent as before it is sent. The marker keeps its time.
# Exit 5, changing nothing, when the chat no longer holds exactly that sign-in, marked new.
_TAKE_NEW = (
    'set -eu; login="$1"; file="$login/$2"; marker="$login/$3"; digest="$4"; max="$5"; '
    "umask 077; "
    'test -d "$login" && test ! -L "$login" || exit 5; '
    'test -f "$marker" && test ! -L "$marker" || exit 5; '
    'test "$(head -c 96 -- "$marker" | tr -cd 0-9a-z)" = new || exit 5; '
    'test -f "$file" && test ! -L "$file" || exit 5; '
    'test "$(stat -c %s -- "$file")" -le "$max" || exit 5; '
    'current=$(sha256sum < "$file"); test "${current%% *}" = "$digest" || exit 5; '
    'new=$(mktemp "$login/.kept.XXXXXX"); trap \'rm -f -- "$new"\' EXIT; '
    'printf "new%s" "$digest" > "$new"; touch -r "$marker" -- "$new"; '
    'mv -fT -- "$new" "$marker"; trap - EXIT'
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
    #: The kept file it descends from, or the one a new sign-in was first sent as.
    base: str | None
    #: When its owner signed in, in whole seconds since 1970; ``None`` for a refresh.
    signed_in_at: int | None = None

    @property
    def marker(self) -> str:
        """The chat's marker once this copy was taken."""
        if self.signed_in_at is None:
            return self.base or ""
        return KEPT_LOGIN_NEW + (self.base or self.digest)


def _digest(value: bytes) -> str | None:
    value = value.strip()
    return value.decode("ascii") if _DIGEST.fullmatch(value) else None


def _marker(value: bytes) -> str | None:
    """A marker as the protocol reads it: a kept file's SHA-256, a new sign-in, or none."""
    value = value.strip()
    new = KEPT_LOGIN_NEW.encode("ascii")
    given = _digest(value.removeprefix(new))
    if value == new:
        return KEPT_LOGIN_NEW
    if given is None:
        return None
    return KEPT_LOGIN_NEW + given if value.startswith(new) else given


def _seconds(value: bytes) -> int:
    value = value.strip()
    return int(value) if value.isdigit() else 0


def _step(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    script: str,
    args: list[str],
    *,
    user_uid: int,
    user_gid: int,
    input_bytes: bytes | None = None,
    timeout_s: float = KEPT_STEP_TIMEOUT_S,
) -> subprocess.CompletedProcess[bytes]:
    return manager.exec_capture(
        spec,
        ["/bin/sh", "-c", script, "sh", *args],
        workdir="/",
        timeout_s=timeout_s,
        input_bytes=input_bytes,
        user_uid=user_uid,
        user_gid=user_gid,
    )


def _login_file(runtime_id: str) -> str:
    vendor = keepable_vendor(runtime_id)
    if vendor is None or vendor.kept_login_file is None:
        raise SandboxError(f"{runtime_id}'s sign-in is never kept")
    return vendor.kept_login_file


def replaces_login(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    kept: KeptLogin,
    *,
    slot_id: int,
    thread_id: str,
    user_uid: int,
    user_gid: int,
) -> bool:
    """Whether the chat's CLI would take in ``kept`` if it started now. The login stays as it is.

    A chat that holds ``kept`` and was not marked with it, because the answer to its copy was lost,
    is marked: its next refresh then names the right base.
    """
    state = _step(
        manager,
        spec,
        _STATE,
        [
            member_login_dir(slot_id, thread_id),
            _login_file(kept.runtime),
            KEPT_LOGIN_MARKER,
            str(KEPT_LOGIN_MAX_BYTES),
        ],
        user_uid=user_uid,
        user_gid=user_gid,
        timeout_s=COMPARE_TIMEOUT_S,
    )
    action = _action(kept, state)
    if action == "mark":
        mark_kept_login(
            manager,
            spec,
            slot_id=slot_id,
            thread_id=thread_id,
            digest=kept.digest,
            over=state.stdout.split()[1].decode("ascii").removeprefix("-"),
            user_uid=user_uid,
            user_gid=user_gid,
        )
    return action == "restore"


def _action(kept: KeptLogin, state: subprocess.CompletedProcess[bytes]) -> KeptLoginAction | None:
    """What to do to a chat's login, from the answer of :data:`_STATE`."""
    if state.returncode != 0:
        raise SandboxError("the chat's sign-in could not be compared with the kept one")
    current, _, rest = state.stdout.partition(b" ")
    marker, _, marked_at = rest.partition(b" ")
    return kept_login_action(kept, _digest(current), _marker(marker), _seconds(marked_at))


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
    action = _action(kept, state)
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
    ``new_only``: only a sign-in that was not sent yet.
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
    head, newline, data = result.stdout.partition(b"\n")
    marker, _, marked_at = head.partition(b" ")
    mark = _marker(marker)
    if mark is None or not newline or not data or len(data) > KEPT_LOGIN_MAX_BYTES:
        return None
    if not is_login_document(data):
        return None
    digest = login_digest(data)
    if is_new_sign_in(mark):
        return KeptLoginCopy(
            data=data, digest=digest, base=given_as(mark), signed_in_at=_seconds(marked_at)
        )
    return None if digest == mark else KeptLoginCopy(data=data, digest=digest, base=mark)


def mark_kept_login(
    manager: ChatSandboxManager,
    spec: ChatSandboxSpec,
    *,
    slot_id: int,
    thread_id: str,
    digest: str,
    over: str,
    user_uid: int,
    user_gid: int,
) -> None:
    """Record ``digest`` as the login the control plane last took from the chat.

    ``over`` is the marker it takes the place of. Another one stays: the owner has signed in, in
    the chat's Terminal, since that was read.
    """
    if _DIGEST.fullmatch(digest.encode("ascii")) is None:
        raise ValueError("a kept sign-in's marker is its SHA-256")
    result = _step(
        manager,
        spec,
        _MARK_OVER,
        [member_login_dir(slot_id, thread_id), KEPT_LOGIN_MARKER, digest, over],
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
) -> KeptLoginCopy | None:
    """Take the sign-in the owner just made in a chat's Terminal, to keep it.

    This holds no lease and may run during a turn. ``None`` when the chat holds no sign-in that was
    not sent yet.
    """
    from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE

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
        return take_kept_login(
            manager,
            spec,
            runtime_id=runtime_id,
            slot_id=slot_id,
            thread_id=thread_id,
            user_uid=MEMBER_UID_BASE + slot_id,
            user_gid=manager.backend.gid,
            new_only=True,
        )
    finally:
        member.login_lock.release()


def leased_kept_login(
    state: SharedSessionState,
    manager: ChatSandboxManager,
    thread_id: str,
    token: str,
    *,
    mark: str | None = None,
    over: str = "",
) -> KeptLoginCopy | None:
    """A leased member's login when it changed since its marker; or put ``mark`` over ``over``.

    The file is read and the marker written outside the lock: the lease keeps every other turn off
    the member meanwhile.
    """
    from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE

    with state.lock:
        group, member = state.leased_member(thread_id, token)
        if member.current_turn is not None:
            raise SessionBusy("cannot copy a member's login while its turn is running")
        transport = member.transport
        if transport is None or not transport.launch.inference_subscription:
            raise SandboxError("no process of this member runs on its owner's sign-in")
        launch = transport.launch
        spec = group.spec
    uid, gid = MEMBER_UID_BASE + launch.slot_id, manager.backend.gid
    if mark is not None:
        mark_kept_login(
            manager,
            spec,
            slot_id=launch.slot_id,
            thread_id=thread_id,
            digest=mark,
            over=over,
            user_uid=uid,
            user_gid=gid,
        )
        return None
    return take_kept_login(
        manager,
        spec,
        runtime_id=launch.runtime_id,
        slot_id=launch.slot_id,
        thread_id=thread_id,
        user_uid=uid,
        user_gid=gid,
    )


def take_kept_login(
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
    """The chat's login to send to the control plane; a new sign-in is marked as sent first.

    So a refresh of it made before the answer is known names the file it came from, and never lands
    over a Forget made meanwhile.
    """
    copy = read_kept_login(
        manager,
        spec,
        runtime_id=runtime_id,
        slot_id=slot_id,
        thread_id=thread_id,
        user_uid=user_uid,
        user_gid=user_gid,
        new_only=new_only,
    )
    if copy is None or copy.base is not None:
        return copy
    result = _step(
        manager,
        spec,
        _TAKE_NEW,
        [
            member_login_dir(slot_id, thread_id),
            _login_file(runtime_id),
            KEPT_LOGIN_MARKER,
            copy.digest,
            str(KEPT_LOGIN_MAX_BYTES),
        ],
        user_uid=user_uid,
        user_gid=user_gid,
    )
    if result.returncode == _CHANGED:
        return None
    if result.returncode != 0:
        raise SandboxError("the chat's new sign-in could not be marked")
    return copy
