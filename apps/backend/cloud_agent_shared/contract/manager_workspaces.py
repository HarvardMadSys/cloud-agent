"""How a host's Sandbox Manager declines a request about a chat's workspace.

The control plane sends these requests for the chat's owner, who reads the sentence of most
refusals. It acts on three itself: :data:`WORKSPACE_MISSING`, :data:`REPOSITORY_CLOSED` and
:data:`RUNS_NOT_ENDED`.
"""

from __future__ import annotations

from typing import Final

from cloud_agent_shared.contract.call import CONFLICT, INVALID, NOT_FOUND, UNAVAILABLE, Refusal
from cloud_agent_shared.contract.manager_members import CONFLICTS, GONE, WORKSPACE_MISSING

#: The workspace, or the commit that was asked for, has nothing at the path.
PATH_MISSING: Final = Refusal("path_missing", 404)
#: The terminal was closed, or the host does not know it.
TERMINAL_MISSING: Final = Refusal("terminal_missing", 404)
#: The path leads into a repository that is closed to the owner now. No other refusal has the
#: status, by which the control plane tells it.
REPOSITORY_CLOSED: Final = Refusal("repository_closed", 423)
#: A restore of the files waits for a run that may write to them and has not ended on the host.
RUNS_NOT_ENDED: Final = Refusal("runs_not_ended", 409)
#: A path, a commit, a list of repositories or a terminal's input has no form the host takes.
MALFORMED: Final = Refusal("malformed", 400)
TIMED_OUT: Final = Refusal("timed_out", 408)
#: The answer, or what the request brings, is over one of the host's limits.
TOO_LARGE: Final = Refusal("too_large", 413)
#: The workspace has as many such requests running as it may.
TOO_MANY: Final = Refusal("too_many", 429)
#: A program in the sandbox failed, or gave an answer that the host does not take.
FAILED: Final = Refusal("failed", 502)
NO_ROOM: Final = Refusal("no_room", 507)

#: The places that the requests of a chat's owner share. A command, such as Git's, takes none: the
#: host refuses it when too many run.
OWNER_PLACES: Final = "{workspace_id}"

#: Of every request that works in the chat's container, and so may have to wait for it or start it.
WORKSPACE_REFUSALS: Final = (WORKSPACE_MISSING, *CONFLICTS, GONE, INVALID, UNAVAILABLE)
FILE_REFUSALS: Final = (
    *WORKSPACE_REFUSALS,
    MALFORMED,
    PATH_MISSING,
    REPOSITORY_CLOSED,
    CONFLICT,
    TOO_LARGE,
    FAILED,
    NO_ROOM,
)
#: Of Git's views, and of the download of the whole workspace.
COMMAND_REFUSALS: Final = (
    *WORKSPACE_REFUSALS,
    MALFORMED,
    PATH_MISSING,
    REPOSITORY_CLOSED,
    TIMED_OUT,
    TOO_LARGE,
    TOO_MANY,
    FAILED,
)
#: Of a restore of the files, and of the comparison before it.
RESTORE_REFUSALS: Final = (*WORKSPACE_REFUSALS, RUNS_NOT_ENDED, TOO_MANY)
#: ``NOT_FOUND`` is an action that the environment does not have.
TERMINAL_REFUSALS: Final = (
    *WORKSPACE_REFUSALS,
    NOT_FOUND,
    TERMINAL_MISSING,
    MALFORMED,
    CONFLICT,
    TOO_LARGE,
    TOO_MANY,
    FAILED,
)
