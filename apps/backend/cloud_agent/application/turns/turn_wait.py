"""Why a turn that has not begun waits, for an administrator, and one cause for its owner.

The cause is decided in one place, :func:`cloud_agent.domain.turn_wait.why_turn_waits`, from one
read of the turn, its owner and the hosts that could run it. What the claim route itself asks is
asked here with the same functions: whether the deployment can sign a turn's tokens, whether the
owner may still use agents, and whether a host's sandbox manager refuses the control plane.
"""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from cloud_agent.application.conversation_access import (
    AgentAccessUnavailable,
    account_access,
    require_allowed,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.execution import QUEUED, RUNNING
from cloud_agent.domain.turn_wait import UNKNOWN_WAIT, TurnWait, why_turn_waits
from cloud_agent.sandbox_manager.sandbox_manager_routing import lately_refused_our_credential
from cloud_agent.settings import integer_setting
from cloud_agent.tokens import signing_key_configured

if TYPE_CHECKING:
    from cloud_agent.domain.turn_wait import WaitingTurn, WaitServer
    from cloud_agent.storage.assembly import Storage

logger = logging.getLogger("cloud_agent.application.turn_wait")

#: How long the whole answer may take before the turn is shown without a cause.
READ_TIMEOUT_S = 5


def _as_it_answers(server: WaitServer) -> WaitServer:
    """``server``, outdated if its sandbox manager refuses the control plane until its update."""
    if server.removed or not server.heard_from:
        return server
    refuses = lately_refused_our_credential(
        {"host": server.host, "sandbox_manager_url": server.sandbox_manager_url}
    )
    return replace(server, current=server.current and not refuses)


async def _may_run_turns(owners: Any, user_id: str) -> bool:
    """Whether the owner may use agents; a directory that does not answer is no verdict."""
    try:
        require_allowed(await account_access(owners, user_id))
    except Refused:
        return False
    except AgentAccessUnavailable:
        pass
    return True


async def _decide(turn: WaitingTurn, owners: Any) -> TurnWait | None:
    if turn.state == QUEUED:
        if not signing_key_configured():
            return TurnWait("not_set_up")
        if not await _may_run_turns(owners, turn.user_id):
            return TurnWait("account_out_of_use")
        turn = replace(turn, servers=[_as_it_answers(server) for server in turn.servers])
    return why_turn_waits(turn)


async def _waiting_turn(store: Storage, job_id: str) -> WaitingTurn | None:
    return await store.host_pool.waiting_turn(
        job_id=job_id,
        expected_deployment_sha=os.environ.get("AGENT_DEPLOYMENT_SHA", ""),
        max_running_turns_per_user=integer_setting("turns.max_running_per_user"),
    )


async def its_server_is_full(store: Storage, *, job_id: str, user_id: str) -> bool:
    """Whether this owner's queued turn waits only for a free slot on the server of its sandbox."""
    turn = await _waiting_turn(store, job_id)
    if turn is None or turn.user_id != user_id or turn.sandbox_id is None:
        return False
    wait = why_turn_waits(turn)
    return wait is not None and (wait.cause, wait.said_of) == ("server_full", "only")


async def turn_wait(store: Storage, owners: Any, *, job_id: str, state: str) -> TurnWait | None:
    """What this turn, last seen in ``state``, waits for; ``None`` when it does not wait.

    Nothing is read of a turn that has ended. A read that fails or takes too long leaves the cause
    unknown, and never fails the page.
    """
    if state not in (QUEUED, RUNNING):
        return None
    try:
        async with asyncio.timeout(READ_TIMEOUT_S):
            turn = await _waiting_turn(store, job_id)
            return None if turn is None else await _decide(turn, owners)
    except Exception:
        logger.warning("turn_wait_read_failed", exc_info=True)
        return UNKNOWN_WAIT if state == QUEUED else None
