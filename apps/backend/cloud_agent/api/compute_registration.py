"""The one endpoint a newly allocated compute node calls: register its SSH host keys.

Unauthenticated except for a one-time, expiring token the node received through the provider,
stored only as a hash. It records one set of public keys for one allocation and opens nothing
else.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from cloud_agent.api._compute_route_policy import ComputeSensitiveRoute
from cloud_agent.api.admin_compute import get_compute_commands

if TYPE_CHECKING:
    from cloud_agent.application.compute.compute_resources import ComputeCommands

router = APIRouter(prefix="/v1/compute", route_class=ComputeSensitiveRoute)


class NodeRegistrationRequest(BaseModel):
    """A node's SSH host public keys and the token it was created with."""

    model_config = ConfigDict(extra="forbid")

    token: SecretStr = Field(min_length=1, max_length=256)
    host_keys: list[str] = Field(min_length=1, max_length=8)


@router.post("/node-registrations")
async def register_node(
    body: NodeRegistrationRequest,
    commands: ComputeCommands = Depends(get_compute_commands),
) -> dict[str, bool]:
    """Record the node's host keys once; repeating the same keys is harmless."""
    await commands.register_node(body.token.get_secret_value(), body.host_keys)
    return {"registered": True}
