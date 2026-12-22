"""Asking again whether a turn's owner may still use Agent.

Some turns start with no request behind them to admit them: a goal's round, a
waiting message, and every turn when a host claims it. Failure is closed. A *no*
ends or holds the work; a directory that does not answer raises
:class:`AgentAccessUnavailable`, and the caller waits and asks again. There is no
cache: a withdrawal must reach the background at once.
"""

from __future__ import annotations

from typing import Any

from cloud_agent.accounts.agent_access import AgentAccessDecision
from cloud_agent.accounts.directory import OwnerDirectoryError

#: The sentence the request path gives for the same decision.
AGENT_ACCESS_WITHDRAWN = "Agent access has not been granted for this account."


class AgentAccessUnavailable(Exception):
    """The account directory could not confirm the owner's Agent access just now."""


async def owner_may_use_agent(owners: Any, *, user_id: str) -> bool:
    """Whether the account's current permissions grant this owner ``agent.use``.

    ``False`` too for an account that is unknown or cannot sign in.

    Raises:
        AgentAccessUnavailable: There is no directory to ask, or it gave no
            usable answer. The caller must not proceed on it.
    """
    if owners is None:
        raise AgentAccessUnavailable("no account directory is available to ask")
    try:
        decision = AgentAccessDecision.model_validate(await owners.agent_access(user_id))
    except OwnerDirectoryError as exc:
        if exc.status_code == 403 and exc.error_type == "subject_unavailable":
            return False
        raise AgentAccessUnavailable(str(exc)) from exc
    except ValueError as exc:
        raise AgentAccessUnavailable("the Agent access decision is invalid") from exc
    if decision.user_id != user_id:
        raise AgentAccessUnavailable("the directory answered for a different account")
    return decision.permits("agent.use")
