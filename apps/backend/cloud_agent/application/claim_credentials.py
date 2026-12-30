"""The GitHub credential a claim asks for: the runner's read-only clone token."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, NoReturn

from cloud_agent.domain.errors import Unavailable
from cloud_agent.logging_utils import get_logger
from cloud_agent.source_control.github_app import AppNotInstalled, InstallationRefused

if TYPE_CHECKING:
    from cloud_agent.domain.execution import ClaimRow
    from cloud_agent.ports import AttemptCommands

logger = get_logger("cloud_agent.api.routes")

# An installation token inherits every permission the App has unless asked for less.
_CLONE_SCOPE = {"contents": "read"}
#: Tokens one claim asks GitHub for at once.
_MINT_CONCURRENCY = 5


async def mint_clone_token(
    attempt_commands: AttemptCommands,
    claim: ClaimRow,
    *,
    app_credentials: Any | None,
) -> str | None:
    """The runner's clone token, or ``None`` when the turn clones without one.

    Read-only, this repository only, and never in the sandbox. An App that does not
    cover the repository settles it: a public one clones anonymously, and a private
    one fails with a message its owner can act on.

    Raises:
        InstallationRefused: GitHub refuses the App a token, which waiting does not end.
        Unavailable: GitHub could not mint a token; the claim was handed back.
    """
    repo = claim["repo"]
    if app_credentials is None or repo is None:
        return None
    try:
        return await app_credentials.token_for(repo, permissions=_CLONE_SCOPE)
    except AppNotInstalled:
        logger.info(
            "agent_job_clone_token_unavailable",
            extra={"event": "agent_job_clone_token_unavailable", "job_id": claim["id"]},
        )
        return None
    except InstallationRefused:
        raise
    except Exception as exc:
        await _hand_back(attempt_commands, claim, exc)


async def mint_repository_clone_tokens(
    attempt_commands: AttemptCommands,
    claim: ClaimRow,
    *,
    app_credentials: Any | None,
) -> dict[str, str | None]:
    """Mint per-repository read-only clone tokens for a Named Project conversation.

    Raises as :func:`mint_clone_token` does.
    """
    entries = claim.get("thread_repositories") or []
    if not entries:
        return {}
    if app_credentials is None:
        return {str(entry["repo"]): None for entry in entries}
    slots = asyncio.Semaphore(_MINT_CONCURRENCY)
    failures: list[Exception] = []

    async def mint(repo: str) -> str | None:
        async with slots:
            if failures:
                return None
            try:
                return await app_credentials.token_for(repo, permissions=_CLONE_SCOPE)
            except AppNotInstalled:
                logger.info(
                    "agent_job_clone_token_unavailable",
                    extra={"event": "agent_job_clone_token_unavailable", "job_id": claim["id"]},
                )
            except Exception as exc:
                # Kept, not raised: Python 3.12's group loses the caller's deadline if that passes
                # while the group cancels its other tasks for a failure.
                failures.append(exc)
            return None

    async with asyncio.TaskGroup() as group:
        mints = {
            repo: group.create_task(mint(repo))
            for repo in (str(entry["repo"]) for entry in entries)
        }
    # Settled once, after every mint has ended. A refusal comes first: a retry would only
    # meet it again.
    for failure in failures:
        if isinstance(failure, InstallationRefused):
            raise failure
    if failures:
        await _hand_back(attempt_commands, claim, failures[0])
    return {repo: task.result() for repo, task in mints.items()}


async def _hand_back(
    attempt_commands: AttemptCommands, claim: ClaimRow, exc: Exception
) -> NoReturn:
    """Return the claim to the queue: a GitHub outage must spend no attempt."""
    await attempt_commands.release_claim(
        job_id=claim["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
    )
    logger.warning(
        "agent_job_clone_token_error",
        extra={"event": "agent_job_clone_token_error", "job_id": claim["id"]},
    )
    raise Unavailable(
        "credential_unavailable",
        "Could not mint a repository credential for this job; it has "
        "been returned to the queue and no attempt was spent.",
    ) from exc
