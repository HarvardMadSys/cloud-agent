"""The router every administrator route goes on."""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends
from fastapi.routing import APIRoute

from cloud_agent.api._sensitive_routes import never_cached
from cloud_agent.api.deps import verify_admin_access

if TYPE_CHECKING:
    from enum import Enum


def admin_router(
    prefix: str,
    *,
    tags: list[str | Enum] | None = None,
    route_class: type[APIRoute] = APIRoute,
) -> APIRouter:
    """A router that admits administrators only and whose answers no cache keeps.

    Both are on the router, so a route added to it cannot ship without them. A handler that
    returns its own ``Response`` sets ``no-store`` itself: FastAPI adds nothing to one.
    """
    return APIRouter(
        prefix=prefix,
        tags=tags,
        route_class=route_class,
        dependencies=[Depends(never_cached), Depends(verify_admin_access)],
    )
