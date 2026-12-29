"""What the GitHub relay answers a request it does not forward, as the request's client shows it.

``gh`` and ``git lfs`` print the ``message`` of a JSON answer, and git prints plain text.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi.responses import JSONResponse, Response
from starlette.datastructures import Headers

from cloud_agent.api._database_unavailable import RETRY_AFTER_SECONDS
from cloud_agent.api._held_answers import RelayedAnswer
from cloud_agent.relays.github.limits import RETRY_AFTER_S
from cloud_agent.settings import application_name
from cloud_agent.source_control.github_relay_policy import API_HOST, LFS_MEDIA_TYPE

if TYPE_CHECKING:
    from starlette.types import Scope

    from cloud_agent.relays.github.limits import RelayBusy
    from cloud_agent.source_control.github_relay_policy import Decision


def refusal(host: str, status: int, message: str) -> Response:
    """A refusal git or ``gh`` will show the agent as it is."""
    if host == API_HOST:
        return JSONResponse({"message": message}, status_code=status)
    return Response(message + "\n", status_code=status, media_type="text/plain")


def database_unavailable_response(scope: Scope) -> Response:
    """The relay's answer while its database is out of reach: a refusal to retry."""
    return briefly_unavailable((Headers(scope=scope).get("host") or "").split(":", 1)[0].lower())


def briefly_unavailable(host: str) -> Response:
    """A refusal that is this deployment's doing and not the credential's: try again."""
    return try_again(host, "GitHub is briefly unavailable here. Try again shortly.")


def try_again(host: str, message: str) -> Response:
    """A refusal that passes by itself, with when to try again."""
    response = refusal(host, 503, message)
    response.headers["Retry-After"] = str(RETRY_AFTER_SECONDS)
    return response


def lfs_refusal(status: int, message: str) -> Response:
    """Refuse a Git LFS request the way ``git lfs`` shows: it prints only a JSON ``message``."""
    return JSONResponse({"message": message}, status_code=status, media_type=LFS_MEDIA_TYPE)


def refused_by_policy(host: str, decision: Decision) -> Response:
    """The policy's refusal, as the client that sent the request shows one."""
    if decision.lfs:
        return lfs_refusal(403, decision.reason)
    return refusal(host, 403, decision.reason)


async def lfs_moved(response: Response, repo: str) -> Response:
    """GitHub's redirect of the conversation's repository, as a 403 that says what it means.

    ``git lfs`` would follow it to the new name, where the session has no credential.
    """
    if isinstance(response, RelayedAnswer):
        await response.close()
    return lfs_refusal(
        403,
        f"{repo!r} was renamed or moved on GitHub, and this session has access under the old name "
        "only. Start a new chat with the repository's present name.",
    )


async def lfs_without_401(response: Response) -> Response:
    """The 401 that a credential met, as a 403.

    ``git lfs`` answers a 401 with the credential it holds, again and without end.
    """
    said = (
        "GitHub asks for a credential it accepts for this Git LFS request. A session has one only "
        "for its own repository, at the address that ends in .git/info/lfs. If this is that "
        f"address, the chat's owner must reconnect GitHub in {application_name()}. If the "
        "repository was renamed or moved, start a new chat with its present name."
    )
    if isinstance(response, RelayedAnswer):
        await response.close()
    elif response.media_type == "text/plain":
        said = bytes(response.body).decode().strip()  # the relay's own refusal
    return lfs_refusal(403, said)


def busy(host: str, past: RelayBusy) -> Response:
    """A request past the relay's bounds: refused at once, with when to try again."""
    response = refusal(host, 429, str(past))
    response.headers["Retry-After"] = str(RETRY_AFTER_S)
    return response
