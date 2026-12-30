"""What a turn that waits for its owner's sign-in asks the sandbox manager.

A member's CLI that holds no login refuses to start. The turn then waits for the sign-in terminal
to end well, and starts the CLI again. Each member counts the sign-ins its terminals finished, and
the refusal carries the count from before that start, so a sign-in that ends while the CLI is being
refused is never missed. The counts are kept in memory only: a restarted sandbox manager knows no
lease either, which ends the wait.

A login is also copied out from here to be kept, since that reads the member under the supervisor's
lock. ``kept_logins`` holds the steps that run in the sandbox.
"""

from __future__ import annotations

import contextlib
import logging
import time
from typing import TYPE_CHECKING, Any

from cloud_agent_host.container.chat_sandbox_models import MEMBER_UID_BASE
from cloud_agent_host.container.sandbox import SandboxError
from cloud_agent_host.drivers import DriverError
from cloud_agent_host.kept_logins import mark_kept_login, replaces_login, take_kept_login
from cloud_agent_host.session_lifecycle import SessionBusy
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired, required_vendor

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.container.chat_sandbox import ChatSandboxManager
    from cloud_agent_host.kept_logins import KeptLoginCopy
    from cloud_agent_host.launch.facets import ResidentLaunch
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionState,
        _Group,
        _Member,
    )
    from cloud_agent_shared.kept_logins import KeptLogin

logger = logging.getLogger("cloud_agent_host.shared_session_supervisor")

#: How long the copy of a new sign-in waits for the CLI's start.
COPY_WAIT_S = 15.0
#: How long a CLI's start waits for a sign-in being copied out, which takes two short steps.
_TAKE_WAIT_S = 45.0
#: How long after a comparison with the kept sign-in, or its copy into the chat, failed the next one
#: is tried. In a slow sandbox each takes seconds of a message's start.
_COMPARE_AGAIN_S = 60.0


@contextlib.contextmanager
def starting_cli(
    state: SharedSessionState,
    group: _Group,
    member: _Member,
    launch: ResidentLaunch,
    *,
    borrow_only: bool,
) -> Iterator[None]:
    """Start a member's CLI; its refusal for want of a sign-in says how many were finished before.

    A start ends the member's other processes but an open sign-in, so it waits for one that copies a
    new sign-in out (:func:`take_new_sign_in`). With ``borrow_only``, refuses a live CLI that runs
    on an older sign-in (:func:`_refuse_outdated_sign_in`).
    """
    with state.lock:
        finished, process = member.sign_ins, member.process_generation
    held = member.login_lock.acquire(timeout=_TAKE_WAIT_S)
    try:
        if borrow_only and launch.inference_subscription:
            _refuse_outdated_sign_in(state, group, member, launch)
        yield
        with state.lock:
            if member.process_generation != process:
                member.cli_sign_ins = finished
                if member.transport is not None and member.transport.kept_login_failed:
                    member.cli_compared = ""
                    member.cli_compare_after = time.monotonic() + _COMPARE_AGAIN_S
                else:
                    member.cli_compared = launch.kept_login.digest if launch.kept_login else ""
    except SubscriptionSignInRequired as exc:
        exc.sign_ins = finished
        raise
    finally:
        if held:
            member.login_lock.release()


def _refuse_outdated_sign_in(
    state: SharedSessionState, group: _Group, member: _Member, launch: ResidentLaunch
) -> None:
    """Refuse to lend a live CLI whose member signed in, or was given a newer sign-in, since.

    Most CLIs read their login when they start, and a start is what takes a kept one in. A restart
    costs seconds, so it is asked for only after a sign-in in the chat's Terminal, or for a kept one
    that would replace the chat's. The second is read in the sandbox, once for each kept sign-in a
    claim brings, and again after a while when it could not be read.

    While a sign-in is open in the chat's Terminal the live CLI is lent all the same: its end is what
    decides whether the CLI has to start again.
    """
    if required_vendor(launch.runtime_id).rereads_login:
        return
    kept = launch.kept_login
    with state.lock:
        if member.transport is None or not member.transport.alive:
            return
        if member.open_sign_ins:
            return
        signed_in = member.sign_ins != member.cli_sign_ins
        compared, compare_after = member.cli_compared, member.cli_compare_after
    if not signed_in:
        if kept is None or kept.state != "kept" or kept.digest == compared:
            return
        if time.monotonic() < compare_after:
            return
        newer = _is_newer(state, group, member, kept)
        if not newer:
            with state.lock:
                if newer is None:
                    member.cli_compare_after = time.monotonic() + _COMPARE_AGAIN_S
                else:
                    member.cli_compared = kept.digest
            return
    logger.info(
        "a chat's agent restarts to use its owner's newer sign-in",
        extra={
            "event": "shared_member_sign_in_outdated",
            "thread_id": member.thread_id,
            "resident_slot_id": member.resident_slot_id,
            "source": "terminal" if signed_in else "kept",
        },
    )
    raise SandboxError("resident process runs on an older sign-in (differs: sign_in)")


def _is_newer(
    state: SharedSessionState, group: _Group, member: _Member, kept: KeptLogin
) -> bool | None:
    """Whether ``kept`` replaces the member's login; ``None`` when the two were not compared."""
    try:
        return replaces_login(
            state.manager,
            group.spec,
            kept,
            slot_id=member.resident_slot_id,
            thread_id=member.thread_id,
            user_uid=MEMBER_UID_BASE + member.resident_slot_id,
            user_gid=state.manager.backend.gid,
        )
    except (SandboxError, DriverError) as exc:
        logger.warning(
            "a kept sign-in was not compared with a live chat's",
            extra={
                "event": "shared_member_kept_login_failed",
                "thread_id": member.thread_id,
                "resident_slot_id": member.resident_slot_id,
                "error_type": type(exc).__name__,
            },
        )
        return None


def on_sign_in_end(state: SharedSessionState, thread_id: str) -> Callable[[dict[str, Any]], None]:
    """What a member's sign-in terminal calls with its result: a login that exited 0 counts once.

    Until then the sign-in counts as open. A terminal reports its end when its program exits and
    again when it is closed, and one that never opened is reported with no exit code.
    """
    reported = False

    def current() -> _Member | None:
        group = state.members.get(thread_id)
        return group.members.get(thread_id) if group is not None else None

    with state.lock:
        opened_on = current()
        if opened_on is not None:
            opened_on.open_sign_ins += 1

    def ended(result: dict[str, Any]) -> None:
        nonlocal reported
        with state.lock:
            if reported:
                return
            reported = True
            if opened_on is not None:
                opened_on.open_sign_ins -= 1
            member = current()
            if member is not None and result.get("exit_code") == 0:
                member.sign_ins += 1

    return ended


def remember_stop(state: SharedSessionState, thread_id: str, owner: str) -> None:
    """Keep the owner's Stop of an attempt that runs no turn yet, for its wait to find."""
    with state.lock:
        group = state.members.get(thread_id)
        member = group.members.get(thread_id) if group is not None else None
        if member is not None and member.lease_owner == owner:
            member.stopped_owner = owner


def sign_in_wait(state: SharedSessionState, thread_id: str, token: str) -> dict[str, Any]:
    """How many sign-ins a leased member's terminals finished, and whether its owner said Stop."""
    with state.lock:
        _group, member = state.leased_member(thread_id, token)
        return {
            "sign_ins": member.sign_ins,
            "stopped": member.stopped_owner is not None
            and member.stopped_owner == member.lease_owner,
        }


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
    with state.lock:
        group, member = state.member(thread_id)
        if member.resident_slot_id != slot_id:
            raise SandboxError("the chat's agent is no longer where its sign-in was made")
        spec = group.spec
    # The CLI's start ends the member's other processes, these steps included. After a start that
    # takes longer than this, the turn's end gives the sign-in instead.
    if not member.login_lock.acquire(timeout=COPY_WAIT_S):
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
