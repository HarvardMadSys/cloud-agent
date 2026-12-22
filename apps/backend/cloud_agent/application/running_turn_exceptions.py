"""Whether any account has a cap on running turns of its own.

A claim looks at accounts' caps only when the deployment has a cap or some
account has an exception. A claim that finds neither must run no statement
more than it did without the feature, so it cannot ask the database. This
process therefore remembers the answer, and a background pass reads it again
every few seconds (:mod:`cloud_agent.workers.running_turn_exceptions`).

Only *whether* an exception exists is remembered. The caps themselves are read
by the statements that use them, so a changed or removed exception applies to
the next claim. Only the deployment's first exception can be missed, by another
process, until a pass there that began after the save has read the answer. That
is about five seconds while passes succeed. A pass that fails or runs out of
time (30 seconds) leaves the last answer as it was, so the exception goes on
being missed until a later pass succeeds. Before the first successful read the
answer is "maybe", which costs a claim the reading of the caps and is never
wrong.
"""

from __future__ import annotations

from typing import Protocol


class _Accounts(Protocol):
    async def running_turn_exceptions_exist(self) -> bool: ...


_may_exist = True
#: Counts the exceptions this process saved, so a read that began before one
#: does not answer over it.
_saved = 0


def running_turn_exceptions_may_exist() -> bool:
    """Whether a claim, or a count of demand, has to look at accounts' own caps."""
    return _may_exist


def running_turn_exception_saved() -> None:
    """Remember that this process just gave an account a cap of its own."""
    global _may_exist, _saved
    _saved += 1
    _may_exist = True


async def refresh_running_turn_exceptions(accounts: _Accounts) -> None:
    """Read the answer again; a failed read raises and keeps the last one."""
    global _may_exist
    saved = _saved
    exist = await accounts.running_turn_exceptions_exist()
    if saved == _saved:
        _may_exist = exist


def forget_running_turn_exceptions() -> None:
    """Back to "maybe", when nothing keeps the answer fresh any more."""
    global _may_exist
    _may_exist = True


__all__ = [
    "forget_running_turn_exceptions",
    "refresh_running_turn_exceptions",
    "running_turn_exception_saved",
    "running_turn_exceptions_may_exist",
]
