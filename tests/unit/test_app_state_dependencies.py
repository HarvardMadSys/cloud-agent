"""The dependencies that only read ``app.state`` resolve on the event loop.

FastAPI awaits an ``async def`` dependency in place and sends a plain ``def``
one through ``run_in_threadpool``: a hop to a worker thread and back, holding
one of anyio's 40 thread tokens, for each such provider on every request.
These providers do nothing but read an attribute, so the hop was most of what
resolving them cost. As plain ``def`` they cost nearly every route one to six
hops per request: an owner read two, ``POST /jobs`` and the worker's claim
four, every heartbeat and event upload one, all on the one event loop that
serves every host.

A caller outside ``Depends`` uses the plain ``def`` accessor beside a provider
(``app_storage``, ``app_owner_directory``, ``app_http_client``), because a
provider called directly returns a coroutine. The source-control providers are
deliberately absent: reading one can reload its provider under a lock, and
loading the GitHub App reads its key file and signs with it, which the
threadpool keeps off the loop.
"""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any

import pytest

from cloud_agent.api import deps

#: Each reads ``app.state`` and does nothing else.
APP_STATE_PROVIDERS = (
    deps.get_storage,
    deps.get_owner_directory,
    deps.get_http_client,
    deps.get_work_signal,
    deps.get_job_event_signal,
    deps.get_owner_change_signal,
    deps.get_source_control,
)


@pytest.mark.parametrize("provider", APP_STATE_PROVIDERS, ids=lambda provider: provider.__name__)
def test_an_app_state_provider_is_a_coroutine_function(provider: Any) -> None:
    assert inspect.iscoroutinefunction(provider), (
        f"{provider.__name__} is a plain def: FastAPI runs it on the threadpool, a thread "
        "hop on every request that depends on it, only to read app.state. Keep it "
        "async def; a caller outside Depends uses the plain def accessor beside it."
    )


async def test_a_direct_caller_reads_what_a_route_is_handed() -> None:
    """Each accessor is its provider without the coroutine, never a second reading."""
    state = SimpleNamespace(storage=object(), owners=object(), http=object())
    request = SimpleNamespace(app=SimpleNamespace(state=state))

    assert await deps.get_storage(request) is deps.app_storage(request) is state.storage
    assert (
        await deps.get_owner_directory(request) is deps.app_owner_directory(request) is state.owners
    )
    assert await deps.get_http_client(request) is deps.app_http_client(request) is state.http
