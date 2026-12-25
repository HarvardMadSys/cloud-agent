"""What a turn that waits for its owner's sign-in asks the sandbox manager.

A member's CLI that holds no login refuses to start. The turn then waits for the sign-in terminal
to end well, and starts the CLI again. Each member counts the sign-ins its terminals finished, and
the refusal carries the count from before that start, so a sign-in that ends while the CLI is being
refused is never missed. The counts are kept in memory only: a restarted sandbox manager knows no
lease either, which ends the wait.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING, Any

from cloud_agent_host.session_lifecycle import SessionLeaseLost
from cloud_agent_host.subscription_sign_in import SubscriptionSignInRequired

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

    from cloud_agent_host.supervisor.shared_session_state import SharedSessionState, _Member

#: How long a CLI's start waits for a sign-in being copied out, which takes two short steps.
_TAKE_WAIT_S = 45.0


@contextlib.contextmanager
def starting_cli(state: SharedSessionState, member: _Member) -> Iterator[None]:
    """Start a member's CLI; its refusal for want of a sign-in says how many were finished before.

    A start ends every other process of the member, so it waits for one that copies a new sign-in
    out (:func:`~cloud_agent_host.kept_logins.take_new_sign_in`).
    """
    with state.lock:
        finished = member.sign_ins
    held = member.login_lock.acquire(timeout=_TAKE_WAIT_S)
    try:
        yield
    except SubscriptionSignInRequired as exc:
        exc.sign_ins = finished
        raise
    finally:
        if held:
            member.login_lock.release()


def on_sign_in_end(state: SharedSessionState, thread_id: str) -> Callable[[dict[str, Any]], None]:
    """What a member's sign-in terminal calls with its result: a login that exited 0 counts once.

    A terminal reports its end when its program exits and again when it is closed.
    """
    counted = False

    def ended(result: dict[str, Any]) -> None:
        nonlocal counted
        with state.lock:
            group = state.members.get(thread_id)
            member = group.members.get(thread_id) if group is not None else None
            if counted or result.get("exit_code") != 0 or member is None:
                return
            counted = True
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
        if thread_id not in state.members:
            raise SessionLeaseLost("shared member activation lease is stale")
        _group, member = state.leased_member(thread_id, token)
        return {
            "sign_ins": member.sign_ins,
            "stopped": member.stopped_owner is not None
            and member.stopped_owner == member.lease_owner,
        }
