"""One prefix, ``/v1/host/``, for all that hosts call.

A host and the control plane can be one release apart, so the new paths are accepted a release
before hosts call them. Until then the routes keep the paths that hosts do call.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.types import ASGIApp, Receive, Scope, Send

HOST_PREFIX = "/v1/host/"

#: The first segment after a former prefix, for the prefixes other than ``/v1/agent/worker/``.
_FORMER_PREFIXES = {
    "archive-requests": "/v1/agent/host/",
    "heartbeat": "/v1/agent/host/",
    "register": "/v1/agent/host/",
    "profiling-policy": "/v1/agent/hosts/",
}


def served_path(path: str) -> str:
    """The path at which the routes serve what ``path`` asks for."""
    if not path.startswith(HOST_PREFIX):
        return path
    rest = path.removeprefix(HOST_PREFIX)
    return _FORMER_PREFIXES.get(rest.split("/", 1)[0], "/v1/agent/worker/") + rest


# COMPAT(remove-after=2027-03-31): the routes take ``/v1/host/`` themselves once no host calls
# the former prefixes.
class HostPaths:
    """Serve ``/v1/host/...`` by the routes under the former prefixes."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap the application whose routes these are."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass the request on, at the path its route has."""
        if scope["type"] == "http" and scope["path"].startswith(HOST_PREFIX):
            path = served_path(scope["path"])
            raw = path.encode("utf-8")
            if scope.get("raw_path"):
                raw = served_path(scope["raw_path"].decode("latin-1")).encode("latin-1")
            # In place: the request metrics, outside this, read the route that is set on the scope.
            scope.update(path=path, raw_path=raw)
        await self.app(scope, receive, send)
