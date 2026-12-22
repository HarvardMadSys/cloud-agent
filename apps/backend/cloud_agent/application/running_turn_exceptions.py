"""Whether any account has a cap on running turns of its own, remembered per process.

A claim that finds neither a deployment cap nor an exception must cost no extra
statement, so it reads this answer, which a background loop refreshes every few
seconds. Only the deployment's first exception can be missed, by another process,
until its next successful read. Before the first read the answer is "maybe".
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
