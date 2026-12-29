"""What administrators can configure: every setting with its place, rules and words."""

from __future__ import annotations

from cloud_agent.api._admin_router import admin_router
from cloud_agent.schemas.configuration import ConfigurationResponse, settings_pages

router = admin_router("/admin/agent/configuration")


@router.get("", response_model=ConfigurationResponse, response_model_exclude_none=True)
async def read_configuration() -> ConfigurationResponse:
    """Return the Settings pages with their groups and settings, without any saved value."""
    return ConfigurationResponse(pages=settings_pages())
