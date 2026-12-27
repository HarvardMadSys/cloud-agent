"""Whether a call that waited may still use its connection, against a real database."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from tests.support.credential_queries import OWNER as _OWNER, live as _live

from cloud_agent.api._mcp_relay_callers import recheck_authorized, recheck_fence, resolve_binding
from cloud_agent.mcp.host import ConnectionChanged

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _change(store: Storage, row: dict[str, Any], change: str) -> None:
    owned = {"connection_id": row["id"], "user_id": _OWNER}
    if change == "address":
        url = "https://moved.example.com/mcp"
        revision = row["config_revision"]
        await store.mcp.update_mcp_connection(**owned, expected_config_revision=revision, url=url)
    elif change == "label":
        revision = row["config_revision"]
        await store.mcp.update_mcp_connection(**owned, expected_config_revision=revision, label="b")
    elif change == "credential":
        assert await store.mcp.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext="new",
        )
    elif change == "disabled":
        await store.mcp.set_mcp_connection_enabled(**owned, enabled=False)
    elif change == "deleted":
        await store.mcp.disconnect_mcp_connection(**owned)


@pytest.mark.parametrize(
    ("change", "refused"),
    [
        (None, False),
        ("label", False),
        ("address", True),
        ("credential", True),
        ("disabled", True),
        ("deleted", True),
    ],
)
async def test_a_changed_connection_is_found_by_the_recheck(
    credential_store: Storage, change: str | None, refused: bool
) -> None:
    store = credential_store
    job, claim = await _live(store)
    created = await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label="docs",
        transport="streamable-http",
        location="remote",
        url="https://docs.example.com/mcp",
        launch_spec=None,
        auth_kind="none",
        auth_config={},
    )
    await store.mcp.set_mcp_connection_status(connection_id=created["id"], status="active")
    [bound] = await store.mcp.list_mcp_bindings(thread_id=job["thread_id"])
    captured = {
        "job_id": job["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    authorized = await resolve_binding(
        await recheck_fence(captured, store), bound["alias"], store, load_snapshot=False
    )
    row = await store.mcp.get_mcp_connection(connection_id=created["id"])
    assert row is not None

    if change is not None:
        await _change(store, row, change)

    if refused:
        with pytest.raises(ConnectionChanged):
            await recheck_authorized(authorized, store)
    else:
        await recheck_authorized(authorized, store)
