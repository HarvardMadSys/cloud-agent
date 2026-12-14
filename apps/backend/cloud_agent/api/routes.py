"""The agent API's single mount point: surface routers behind one prefix.

The handlers live in the surface modules this mounts — ``worker_events``,
``worker``, ``kept_logins``, ``native_memories``, ``threads``, ``changes``,
``config``, ``source_control``, ``jobs``, ``prompt_rewrite``, ``catalog``,
``turns`` and ``workspace`` — each owns its own prefix, its own dependencies
and the capabilities it reaches the store for.
This module exists so that ``app.py`` mounts one router, and so that the
surfaces have a fixed order, busiest first. FastAPI 0.141.1 compares a request
with each route in that order until one matches, and does it twice: once to
find the route and again to dispatch to it, so a host's event batch, sent
about five times a second per streaming turn, is mounted ahead of every other
route. The order changes nothing else: no request is fully matched by routes
of two routers, which ``tests/unit/test_route_order_independence.py`` proves
for the whole app.

The prefix is composed by FastAPI rather than by string concatenation: this
router carries none and each surface carries ``/v1/agent``, so the effective
path is ``/v1/agent/...`` exactly once — two prefixes would compose into
``/v1/agent/v1/agent/...``.
``SURFACE_ROUTERS`` is the tuple to walk; ``router.routes`` holds lazy include
wrappers rather than routes and is the wrong thing to introspect.

The only names here are the router, the tuple, and the modules the tuple
mounts: a helper is imported from the surface module that defines it.
"""

from __future__ import annotations

from fastapi import APIRouter

from cloud_agent.api import (
    catalog,
    changes,
    config,
    jobs,
    kept_logins,
    native_memories,
    prompt_rewrite,
    source_control,
    threads,
    turns,
    worker,
    worker_events,
    workspace,
)

router = APIRouter()

#: The leaf routers this aggregator mounts, busiest first: the hosts' event
#: batches, then the rest of their worker calls, then the browser's streams,
#: then the others in the order their concerns first appear. Each carries
#: ``/v1/agent`` and this router carries none, so FastAPI composes one prefix
#: and not two. Tests walk these rather than ``router.routes``, which holds
#: lazy include wrappers rather than routes.
SURFACE_ROUTERS = (
    worker_events.router,
    worker.router,
    kept_logins.worker_router,
    native_memories.worker_router,
    threads.router,
    changes.router,
    config.router,
    source_control.router,
    jobs.router,
    prompt_rewrite.router,
    catalog.router,
    turns.router,
    workspace.router,
)

for _surface in SURFACE_ROUTERS:
    router.include_router(_surface)
