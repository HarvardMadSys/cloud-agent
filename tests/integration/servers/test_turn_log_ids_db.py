"""One turn through the control plane, its own process and the sandbox manager, and its log lines.

The control plane is the whole application over PostgreSQL, the turn's process is a real one
that the host's own code claims and starts, and all requests are real. The container and the
agent process in it are stand-ins.
"""

from __future__ import annotations

import json
import logging
from dataclasses import replace
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.db import db_config
from tests.support.local_accounts import LOCAL_SECRET, make_account
from tests.support.model_connections import use_test_cipher, verified_connection
from tests.support.sandbox_manager_stand_ins import manager_app, session_descriptor
from tests.support.served_logs import ids_in, process_logs, serving
from tests.unit.test_log_context_host import _Chats, logger as chats_logger

from cloud_agent.accounts.config import ENV_LOCAL_SESSION_SECRET
from cloud_agent.app import create_app
from cloud_agent.domain.host_pool import hash_secret
from cloud_agent.logging_utils import configure_process_logging
from cloud_agent.mcp.catalog import McpCatalog
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.tokens import mint_host_token
from cloud_agent_host.launch.side_steps import SideSteps
from cloud_agent_host.resident_transport import ResidentTransportFactory
from cloud_agent_host.service import turn_launch
from cloud_agent_host.service.host_control import claim_payload
from cloud_agent_host.supervisor.turn_arming import arm_turn
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.storage.assembly import Storage
    from cloud_agent_host.supervisor.shared_session_state import (
        SharedSessionDescriptor,
        SharedSessionLease,
    )

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

logger = logging.getLogger("test_turn_log_ids")

_HOST = "a-host"
_MANAGER_TOKEN = "sandbox-manager-secret"
_IMAGE = "sha256:shared-image"
_CAPABILITIES = [SHARED_SANDBOX_CAPABILITY, shared_deployment_capability("a-deployment")]


class _NewChat(_Chats):
    """A conversation whose first turn makes its sandbox and starts its agent.

    What the agent's start and the turn do on threads of their own is the host's own code. The
    steps that it runs there only log.
    """

    def acquire(self, spec: Any, **asked: Any) -> SharedSessionLease:
        lease = super().acquire(spec, **asked)
        return replace(lease, context_status="new", resident_state="stopped")

    def ensure_resident(self, thread_id: str, *asked: Any, **more: Any) -> SharedSessionDescriptor:
        facet = SimpleNamespace(prepare=lambda _context: logger.info("prepared a launch"))
        launch: Any = SimpleNamespace(slot_id=0, facet=lambda _kind: facet)
        manager: Any = SimpleNamespace(commands=None)
        with SideSteps() as side:
            ResidentTransportFactory(manager)._prepare_before_launch(manager, launch, side)
        return super().ensure_resident(thread_id, *asked, **more)

    def start_turn(self, thread_id: str, token: str, **asked: Any) -> Any:
        manager: Any = SimpleNamespace(
            backend=SimpleNamespace(runtime="runc", gid=0),
            capture_member_processes=lambda *_asked, **_more: logger.info("took a census"),
            tool_mark_reader=lambda _spec: None,
        )
        arm_turn(manager, manager, slot_id=0, runtime_id="claude-code", sample_interval_s=1.0)
        return super().start_turn(thread_id, token, **asked)

    def settle(self, thread_id: str, _token: str, **_turn: Any) -> SharedSessionDescriptor:
        logger.info("settled a turn")
        return session_descriptor(thread_id)


async def _enrolled_host(storage: Storage, manager_url: str) -> str:
    """The credential of a host that is ready for turns."""
    credential = mint_host_token(host=_HOST)
    await storage.host_pool.register_host(
        host=_HOST,
        credential_hash=hash_secret(credential),
        capabilities=_CAPABILITIES,
        slots_total=4,
        sandbox_manager_url=manager_url,
    )
    await storage.host_pool.record_host_heartbeat(
        host=_HOST, capabilities=_CAPABILITIES, sandbox_image_digest=_IMAGE
    )
    return credential


def _configure(monkeypatch: pytest.MonkeyPatch) -> None:
    """A deployment that logs JSON, and starts :mod:`tests.support.turn_process` for a turn."""
    dsn = "postgresql://{user}:{password}@{host}:{port}/{database}".format(**db_config())
    for name, value in {
        "AGENT_LOG_FORMAT": "json",
        "AGENT_DATABASE_URL": dsn,
        "AGENT_CONTROL_TOKEN_SECRET": "a-control-secret-of-at-least-32-bytes",
        "AGENT_SETTINGS_ENCRYPTION_KEY": "a-settings-key-of-at-least-32-bytes",
        "AGENT_SANDBOX_MANAGER_TOKEN": _MANAGER_TOKEN,
        "ADMIN_TOKEN": "an-admin-token-of-at-least-32-bytes",
        ENV_LOCAL_SESSION_SECRET: LOCAL_SECRET,
    }.items():
        monkeypatch.setenv(name, value)
    use_test_cipher(monkeypatch)
    # Its first refresh reads a public directory.
    monkeypatch.setattr(McpCatalog, "refresh", AsyncMock())
    monkeypatch.setattr(
        sandbox_manager_routing, "sandbox_manager_token", lambda *, host: _MANAGER_TOKEN
    )
    turn_argv = turn_launch.turn_argv

    def argv(handover_fd: int, **turn: Any) -> list[str]:
        started = turn_argv(handover_fd, **turn)
        started[started.index("cloud_agent_host.runner")] = "tests.support.turn_process"
        return started

    monkeypatch.setattr(turn_launch, "turn_argv", argv)


def _run_turn(base_url: str, credential: str) -> int:
    """Claim the waiting turn and run it in a process of its own, as a host does."""
    with httpx.Client() as client:
        claim = claim_payload(
            base_url=base_url,
            host_credential=credential,
            worker_id="a-worker",
            lease_ttl=600,
            attestation={
                "sandbox_image_digest": _IMAGE,
                "runner_capabilities": _CAPABILITIES,
                "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
                "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
            },
            client=client,
        )
    assert claim is not None
    launched = turn_launch.spawn_turn(claim, base_url=base_url, worker_id="a-worker", host=_HOST)
    assert launched.handle is not None, launched.detail
    try:
        return launched.handle.wait(60)
    finally:
        launched.handle.kill()


async def test_each_line_a_turn_causes_names_its_attempt(
    monkeypatch, tmp_path, pool: asyncpg.Pool, storage: Storage, capfd
) -> None:
    _configure(monkeypatch)
    owner = await make_account(storage, "owner@example.com", admission="approved")
    connection = await verified_connection(storage, owner)
    job = await storage.conversation_commands.create_job(
        user_id=owner,
        repo=None,
        task_prompt="the prompt",
        runtime="claude-code",
        model="provider-model",
        model_connection_id=str(connection["id"]),
        environment_selection={},
    )
    thread_id = str(job["thread_id"])
    chat = _NewChat(tmp_path, thread_id, turns_at_once=1)
    with process_logs(monkeypatch) as written:
        configure_process_logging()
        with (
            serving(lambda: manager_app(chat), log_config=None) as manager,
            serving(create_app, log_config=None) as control_plane,
        ):
            manager_url = "http://{}:{}".format(*manager)
            monkeypatch.setenv("AGENT_SANDBOX_MANAGER_URL", manager_url)
            credential = await _enrolled_host(storage, manager_url)
            assert _run_turn("http://{}:{}".format(*control_plane), credential) == 0
        chat.close_sessions()

    ran = await storage.conversation_queries.get_job(str(job["id"]))
    assert ran is not None
    assert ran["state"] == "succeeded"
    attempt_id = await pool.fetchval("SELECT id FROM agent_attempts")
    turn = {"job_id": job["id"], "attempt_id": attempt_id, "thread_id": thread_id}
    turns_process = [
        json.loads(line) for line in capfd.readouterr().err.splitlines() if line.startswith("{")
    ]
    [placed] = [line for line in turns_process if line["message"] == "agent_attempt_placed"]
    placed_turn = {**turn, "sandbox_id": placed["sandbox_id"]}
    assert placed["host"] == _HOST
    assert ids_in(turns_process[0]) == turn
    # A heartbeat can come between the reservation and the line about it.
    named = [ids_in(line) for line in turns_process]
    assert all(ids in (turn, placed_turn) for ids in named)
    assert all(ids == placed_turn for ids in named[turns_process.index(placed) :])

    servers = [json.loads(line) for line in written.getvalue().splitlines()]
    # The control plane also asks whether the host is there, for no turn.
    requests = [
        line
        for line in servers
        if line["logger"] == "uvicorn.access" and "GET /health " not in line["message"]
    ]
    assert {line["message"].split('"')[1].split("/")[1] for line in requests} == {
        "v1",
        "shared-sandboxes",
        "workspaces",
    }
    steps = [line for line in servers if line["logger"] in (logger.name, chats_logger.name)]
    # The agent's process outlives the turn, so its output is not the turn's.
    output = [line for line in steps if line["message"] == "read a line of the process"]
    assert output
    assert all("attempt_id" not in line for line in output)
    assert {line["message"] for line in steps if line not in output} == {
        "prepared a launch",
        "took a census",
        "started a turn",
        "read an event of the turn",
        "completed a turn",
        "settled a turn",
    }
    # A line that lost its ids can still name the turn in its message.
    caused = [
        line
        for line in servers
        if line in requests
        or line in steps
        or thread_id in json.dumps(line)
        or job["id"] in json.dumps(line)
    ]
    for line in caused:
        if line not in output:
            assert ids_in(line).items() <= placed_turn.items(), line
            assert {"job_id", "attempt_id"} <= ids_in(line).keys(), line
