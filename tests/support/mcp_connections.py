"""MCP connections, jobs and held calls set up directly, for the MCP storage tests.

:func:`connect` stores a connection and its credential the way the flows will,
:func:`create_job` a queued job for bindings and invocations to belong to,
:func:`invocation` one held call, and :func:`permission_binding` a selection
that holds a tool for approval.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

OWNER = "user-owner"
URL = "https://mcp.example.com/mcp"


async def connect(
    store: Storage,
    user_id: str,
    *,
    label: str = "GitHub",
    template: str | None = "github",
    auth_kind: str = "static",
    access_token: str | None = "ciphertext-token",
    refresh_token: str | None = None,
    client_secret: str | None = None,
    expires_at: datetime | None = None,
) -> dict[str, Any]:
    """Store one connection and its credential, the way the flows will."""
    row = await store.mcp.create_mcp_connection(
        user_id=user_id,
        label=label,
        template=template,
        transport="streamable-http",
        location="remote",
        url=URL,
        launch_spec=None,
        auth_kind=auth_kind,
        auth_config=(
            {"header_name": "Authorization", "scheme": "Bearer"}
            if auth_kind == "static"
            else {"client_id": "client-1"}
        ),
        account_label="octocat",
    )
    if access_token is not None or refresh_token is not None or client_secret is not None:
        written = await store.mcp.set_mcp_credential(
            connection_id=row["id"],
            expected_authorization_epoch=row["authorization_epoch"],
            access_token_ciphertext=access_token,
            refresh_token_ciphertext=refresh_token,
            client_secret_ciphertext=client_secret,
            expires_at=expires_at,
            issuer="https://issuer.example.com" if auth_kind == "oauth" else None,
            resource=URL,
        )
        assert written, "the fixture could not store the credential it just created"
    stored = await store.mcp.get_mcp_connection(connection_id=row["id"])
    assert stored is not None
    return stored


async def create_job(store: Storage, *, user_id: str = OWNER) -> dict[str, Any]:
    """One queued job, so bindings and invocations have a real parent row."""
    return await store.conversation_commands.create_job(
        user_id=user_id,
        repo="example-org/example-repo",
        task_prompt="fix the flaky test",
        runtime="claude-code",
        model="glm-5.1",
        environment_selection={},
    )


async def invocation(
    store: Storage,
    job: dict[str, Any],
    connection: dict[str, Any],
    *,
    expires_in: timedelta = timedelta(minutes=10),
    policy_revision: int = 1,
    arguments_ciphertext: str | None = None,
    capability_name: str = "get_issue",
    capability_kind: str = "tool",
) -> dict[str, Any]:
    """One held call, pending and undecided."""
    return await store.mcp.create_mcp_invocation(
        job_id=str(job["id"]),
        attempt_id=None,
        lease_generation=0,
        thread_id=str(job["thread_id"]),
        connection_id=int(connection["id"]),
        capability_name=capability_name,
        capability_kind=capability_kind,
        arguments_digest="digest-1",
        arguments_ciphertext=arguments_ciphertext,
        config_revision=int(connection["config_revision"]),
        authorization_epoch=int(connection["authorization_epoch"]),
        capability_revision=int(connection["capability_revision"]),
        policy_revision=policy_revision,
        expires_at=datetime.now(UTC) + expires_in,
    )


def permission_binding(connection, alias):
    """A selection with a tool held for approval."""
    return {
        "connection_id": connection["id"],
        "alias": alias,
        "enabled": True,
        "config_revision": connection["config_revision"],
        "authorization_epoch": connection["authorization_epoch"],
        "capability_revision": connection["capability_revision"],
        "rules": {"get_issue": {"policy": "confirm", "fingerprint": "abc"}},
        "resource_rules": {},
        "prompt_rules": {},
    }
