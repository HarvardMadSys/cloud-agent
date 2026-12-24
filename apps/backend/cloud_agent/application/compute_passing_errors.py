"""Errors that usually pass: a lost SSH connection, or an answer to a read that cannot be read.

An acquisition, a release, an update or the release of an abandoned replacement node meets one now
and then. It tries again after the usual back-off, and stops for an administrator at the
``PASSING_TRIES``-th run in a row that ends in one. Only work that may be done twice is repeated:
see :func:`passes` for each step.
"""

from __future__ import annotations

from typing import Any, Final

from cloud_agent.application.release_inventory import RUNNERS_STOPPING

#: So many runs in a row that end in such an error: about 15 minutes of tries.
PASSING_TRIES: Final = 6
#: The operation result that counts them. Any other end of a run starts the count again.
PASSING_ERRORS: Final = "passing_errors"

#: The SSH transport's codes for a connection that ended or timed out. It cannot tell how far the
#: remote script came, so it never calls either of them retryable.
_LOST_CONNECTION = frozenset({"ssh_connection_failed", "result_unknown"})
#: An answer nobody can read. A provider adapter calls it retryable only for a read.
_UNREADABLE = "invalid_response"

_KINDS = frozenset({"acquire", "retire", "upgrade", "discard"})
#: Steps of an acquisition in which a lost connection is no reason to run the step again.
_ACQUIRE_ELSEWHERE = frozenset(
    {
        # The provider is asked to create or delete something: no SSH.
        "advancing",
        "releasing_failed",
        "releasing_unplaced",
        # A replacement's copy may still run on the old server, and the move has its own answer.
        "copying",
    }
)


def passes(operation: dict[str, Any], code: str, *, retryable: bool) -> bool:
    """Whether this error may pass and the operation's step may be run again after it.

    An unreadable answer passes only when its adapter says that it answered a read. The answer to
    a request that creates, extends or deletes something is never repeated because of it.

    A lost connection passes in the steps that use SSH:

    - ``acquire`` once its resource is known. Deploying and staging hold a lock on the node, and
      a second run installs the same recipe for the same Host. The readiness check only reads.
      Before the resource is known, the first contact with a server is refused at once, so that a
      wrong address is reported while the administrator is still there.
    - ``retire`` while it empties the node, before the release is committed. Stopping a stopped
      runner and removing removed self-test sandboxes change nothing, and the inventory only
      reads.
    - ``upgrade`` like the deployment of ``acquire``, until it restores the previous release.
    """
    if operation.get("kind") not in _KINDS:
        return False
    if code == _UNREADABLE:
        return retryable
    return code in _LOST_CONNECTION and _repeats_over_ssh(operation)


def _repeats_over_ssh(operation: dict[str, Any]) -> bool:
    kind, step = operation["kind"], operation.get("step")
    result = operation.get("result") or {}
    if kind == "acquire":
        known = result.get("resource_ref") or result.get("resolved_external_id")
        return bool(known) and step not in _ACQUIRE_ELSEWHERE
    if kind == "retire":
        return step == "checking_retention" and bool(result.get(RUNNERS_STOPPING))
    return kind == "upgrade" and step != "restoring"


def request_outstanding(operation: dict[str, Any], allocation: dict[str, Any] | None) -> bool:
    """Whether a create is unresolved or a deletion has begun, so that the operation must go on.

    Stopped, it would leave a server at the provider that is paid for and that nothing watches.
    """
    result = operation.get("result") or {}
    return bool(
        operation.get("kind") == "discard"
        or result.get("unresolved_creates")
        or result.get("release_requested")
        or operation.get("step") in {"releasing_failed", "releasing_unplaced"}
        or (allocation or {}).get("release_committed_at")
    )
