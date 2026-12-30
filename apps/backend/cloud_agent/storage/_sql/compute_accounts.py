"""Whether an account's token may be sent to the address that is set now."""

from __future__ import annotations

from typing import Any

from cloud_agent.domain.compute import CONNECTION_NEEDS_TOKEN
from cloud_agent.domain.provider_address import provider_address
from cloud_agent.settings import text_setting

CLOUDLAB_ADDRESS = "compute.cloudlab_api_url"


def present_status(
    provider: str, status: str | None, entered_for: str | None, *, address: str | None = None
) -> str | None:
    """The status of an account, whose stored one is what the provider last said.

    ``address`` is the API address of a save that changes it with the account's use. Otherwise the
    one in effect counts, which is also where the token would be sent.
    """
    if provider != "cloudlab" or status is None:
        return status
    now = provider_address(text_setting(CLOUDLAB_ADDRESS) if address is None else address)
    return CONNECTION_NEEDS_TOKEN if now and now != provider_address(entered_for) else status


def account_of(row: dict[str, Any], *, address: str | None = None) -> dict[str, Any]:
    """``row`` of ``agent_compute_connections`` with the status of now."""
    status = present_status(row["provider_id"], row["status"], row["entered_for"], address=address)
    return {**row, "status": status}


def with_account_status(allocation: dict[str, Any]) -> dict[str, Any]:
    """``allocation`` with the present status of the account it was added with."""
    status = present_status(
        allocation["provider_id"],
        allocation["connection_status"],
        allocation["connection_entered_for"],
    )
    return {**allocation, "connection_status": status}
