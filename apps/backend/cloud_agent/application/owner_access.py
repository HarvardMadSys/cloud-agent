"""Asking again whether a turn's owner may still use Agent.

Some turns start with no request behind them to admit them: a goal's round, a
waiting message, and every turn when a host claims it. Failure is closed. A *no*
ends or holds the work; a directory that does not answer raises
:class:`AgentAccessUnavailable`, and the caller waits and asks again. There is no
cache: a withdrawal must reach the background at once.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.accounts.directory import OwnerDirectoryError

#: The sentence the request path gives for the same decision.
AGENT_ACCESS_WITHDRAWN = "Agent access has not been granted for this account."


class AgentAccessUnavailable(Exception):
    """The account directory could not confirm the owner's Agent access just now."""


async def owner_may_use_agent(owners: Any, *, user_id: str) -> bool:
    """Whether the account's current permissions grant this owner ``agent.use``.

    ``False`` too for an account that is unknown or cannot sign in.

    Raises:
        AgentAccessUnavailable: There is no directory to ask, or it could not
            answer. The caller must not proceed on it.
    """
    if owners is None:
        raise AgentAccessUnavailable("no account directory is available to ask")
    try:
        return (await owners.agent_access(user_id)).permits("agent.use")
    except OwnerDirectoryError as exc:
        raise AgentAccessUnavailable(str(exc)) from exc
