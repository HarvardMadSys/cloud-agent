"""One acceptance chain: real auth, real HTTP, real Postgres, real Admin reads.

The tests beside this one each prove a piece; this module joins them over one
test database: a real uvicorn listener, a minted session cookie, jobs, attempts
and sandboxes made through the repositories, the real collector, ingest, bounded
writer and Admin API.

Only the workspace's content is simulated: the sandbox manager stand-in answers
the real fragment protocol (:mod:`cloud_agent_host.manager_api.operation_call`). Every row
is read back through SQL and through the Admin routes a reader uses.
"""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import httpx
import pytest
import pytest_asyncio
from tests.support.db import db_config
from tests.support.host_calls import AnswersCalls, Asked, answers
from tests.support.local_accounts import LOCAL_SECRET, PASSWORD, make_account
from tests.support.process_state import (
    forget_measured_interactions,
    forget_profiling,
)
from tests.support.session_requests import REGISTERED
from tests.support.start_fences import fenced

from cloud_agent.accounts.config import ENV_LOCAL_SESSION_SECRET
from cloud_agent.accounts.session_cookie import LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE
from cloud_agent.api.deps import get_agent_app_credentials
from cloud_agent.app import create_app
from cloud_agent.measurement import measurement_writer
from cloud_agent.measurement.operation_measurement import INTERACTION_HEADER
from cloud_agent.sandbox_manager import sandbox_manager_routing
from cloud_agent.sandbox_manager.sandbox_manager_client import (
    SandboxManagerError,
    SandboxManagerStream,
)
from cloud_agent.storage.assembly import Storage
from cloud_agent_host.manager_api import operation_call
from cloud_agent_shared import operation_profiling
from cloud_agent_shared.contract.manager_files import OPEN_PATH
from cloud_agent_shared.contract.manager_sessions import REGISTER_GROUP
from cloud_agent_shared.contract.manager_terminals import (
    FOLLOW_TERMINAL,
    LIST_TERMINALS,
    OPEN_TERMINAL,
)
from cloud_agent_shared.profiling.schema import ENV_PROFILING_RUN, ENV_PROFILING_SINK
from cloud_agent_shared.shared_protocol import (
    SHARED_SANDBOX_CAPABILITY,
    SHARED_SANDBOX_HELPER_PINS,
    SHARED_SANDBOX_RUNTIME_PINS,
    shared_deployment_capability,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable, Mapping


pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]

#: The owner: a real account, signed in through the real sign-in route.
USER_ID = "01JACCEPTANCE0000000000000"
OWNER_EMAIL = "owner@acceptance.example"
ADMIN = {"Authorization": "Bearer acceptance-admin-token"}
REPO = "acceptance/repo"
HOST = "acceptance-host"
CREDENTIAL_HASH = "acceptance-credential-hash"
RUNTIME = "claude-code"
MODEL = "glm-5.1"
SANDBOX_ID = "asbx_acceptance"
TERMINAL_ID = "term_acceptance"
RUN_ID = "acceptance-run-1"
#: The two owner surfaces, and the startup that a deployment's configuration can still name.
OPERATIONS = frozenset({"attempt.startup", "files.list", "files.open", "terminal.open"})
SINK_NAME = "records.jsonl"
#: Long, so the reaper the application starts cannot take the attempt mid-test.
LEASE_TTL_S = 600.0
#: Frozen, because the descriptor is the experiment's identity. A day ahead,
#: because a serial run of the database tier reaches this module long after import.
RUN_EXPIRES_AT = (datetime.now(UTC) + timedelta(days=1)).replace(microsecond=0)

_SHARED_HOST_CAPABILITIES = [
    SHARED_SANDBOX_CAPABILITY,
    shared_deployment_capability("acceptance-deployment"),
]


def _dsn(config: Mapping[str, object]) -> str:
    """The asyncpg DSN the application's own pool is built from."""
    return "postgresql://{user}:{password}@{host}:{port}/{database}".format(**config)


async def _signed_in_owner(store: Storage, base_url: str) -> dict[str, str]:
    """Create the owner's approved account and sign it in: the cookie its sign-in set."""
    await make_account(store, OWNER_EMAIL, admission="approved", account_id=USER_ID)
    async with httpx.AsyncClient(base_url=base_url) as client:
        response = await client.post(
            "/v1/auth/login", json={"identifier": OWNER_EMAIL, "password": PASSWORD}
        )
    assert response.status_code == 200, response.text
    for header in response.headers.get_list("set-cookie"):
        name, _, rest = header.partition("=")
        if name in {LOCAL_SESSION_COOKIE, LOCAL_SESSION_COOKIE_INSECURE}:
            return {name: rest.split(";", 1)[0]}
    raise AssertionError("sign-in set no account session cookie")


class _UnusedClient:
    """A client the streaming stand-in never opens; the stream owns no socket."""

    async def aclose(self) -> None:
        """Close nothing."""
        return None


class _SandboxManager(AnswersCalls):
    """A sandbox manager that answers the fragment protocol as the real one does.

    It uses :class:`operation_call.SandboxManagerCall`, so a real selection is
    validated and a real answer recorded. Only the read's ``kind`` is supplied.
    """

    def __init__(self) -> None:
        #: When set, the next call raises it, as an unreachable workspace does.
        self.fail: SandboxManagerError | None = None
        self.calls: list[dict[str, Any]] = []
        self.registered: list[Any] = []
        self._descriptor = {
            "id": TERMINAL_ID,
            "shell": "/bin/bash",
            "state": "running",
            "cwd": "/workspace",
            "rows": 24,
            "cols": 80,
            "last_seq": 0,
        }

    def _open(self, context: Any, *operations: str) -> operation_call.SandboxManagerCall:
        """Validate the inherited selection the way the sandbox manager's route does."""
        call = operation_call.open_call(context, operations=operations)
        with call.stage("admission"):
            pass
        return call

    def with_start_fence(self, count_start: Any):
        return fenced(self, count_start)

    @answers(REGISTER_GROUP)
    async def registers(self, asked: Asked) -> dict[str, Any]:
        """Accept the manifest re-registration a workspace request performs."""
        self.registered.append(asked.request)
        return REGISTERED

    @staticmethod
    def _file_operation(path: str) -> str:
        """Return the operation a read's own kind implies."""
        return "files.open" if path else "files.list"

    def _check(self) -> None:
        """Raise the failure this sandbox manager was told to report, if any."""
        if self.fail is not None:
            raise self.fail

    @answers(OPEN_PATH)
    async def files(self, asked: Asked) -> dict[str, Any]:
        """Answer one file or directory read."""
        path = asked.request.path
        self.calls.append({"op": "files", "workspace_id": asked.workspace_id, "path": path})
        candidates = ["files.list", "files.open"] if path else ["files.list"]
        call = self._open(asked.profiling, *candidates)
        self._check()
        with call.stage("exec"):
            pass
        kind = "directory" if not path else "file"
        body: dict[str, Any] = (
            {"path": path, "kind": "directory", "entries": [], "writable": True}
            if kind == "directory"
            else {"path": path, "kind": "file", "content": "hello", "size": 5}
        )
        call.set_operation(self._file_operation(path))
        return call.answer(body)

    @answers(OPEN_TERMINAL)
    async def create_terminal(self, asked: Asked) -> dict[str, Any]:
        """Answer one PTY create."""
        self.calls.append({"op": "create_terminal", "workspace_id": asked.workspace_id})
        call = self._open(asked.profiling, "terminal.open")
        self._check()
        call.set_operation("terminal.open")
        with call.stage("pty_spawn"):
            pass
        return call.answer(dict(self._descriptor))

    @answers(LIST_TERMINALS)
    async def list_terminals(self, asked: Asked) -> dict[str, Any]:
        """Answer one terminal list."""
        self.calls.append({"op": "list_terminals", "workspace_id": asked.workspace_id})
        call = self._open(asked.profiling, "terminal.open")
        self._check()
        call.set_operation("terminal.open")
        with call.stage("list"):
            pass
        return call.answer(
            {"terminals": [dict(self._descriptor)], "max_sessions": 4, "max_input_bytes": 65536}
        )

    @answers(FOLLOW_TERMINAL)
    async def stream_terminal(self, asked: Asked) -> Any:
        """Answer a stream in headers, as the SSE route does; the caller never reads the body."""
        self.calls.append({"op": "stream_terminal", "workspace_id": asked.workspace_id})
        call = self._open(asked.profiling, "terminal.open")
        self._check()
        call.set_operation("terminal.open")
        with call.stage("stream_attach"):
            pass
        response = httpx.Response(
            200,
            headers=call.headers(),
            stream=httpx.ByteStream(b"data: hello\n\n"),
        )
        return SandboxManagerStream(
            _UnusedClient(),
            response,
            profiling_answer=operation_profiling.answer_from_headers(response.headers),
        )


@dataclass
class _Chain:
    """One live chain: the real app over the real rows, and one sandbox manager."""

    pool: Any
    store: Storage
    base_url: str
    sandbox_manager: _SandboxManager
    job: dict[str, Any]
    sandbox: dict[str, Any]
    sink: Any
    owner_cookies: dict[str, str]

    @property
    def job_id(self) -> str:
        """The job the owner routes address."""
        return str(self.job["id"])

    def session_cookie(self) -> dict[str, str]:
        """The owner's real account session, as the browser would present it."""
        return dict(self.owner_cookies)


def _shared_claim_attestation() -> dict[str, object]:
    """Return the exact process-local fence a shared claim requires."""
    return {
        "sandbox_image_digest": "sha256:acceptance-image",
        "runner_capabilities": _SHARED_HOST_CAPABILITIES,
        "runtime_versions": dict(SHARED_SANDBOX_RUNTIME_PINS),
        "helper_versions": dict(SHARED_SANDBOX_HELPER_PINS),
    }


async def _arrange_chain(store: Storage) -> tuple[dict[str, Any], dict[str, Any]]:
    """Create one real host, job, attempt and retained sandbox whose workspace is ready."""
    await store.host_pool.register_host(
        host=HOST,
        credential_hash=CREDENTIAL_HASH,
        capabilities=_SHARED_HOST_CAPABILITIES,
        slots_total=4,
    )
    online = await store.host_pool.record_host_heartbeat(
        host=HOST,
        capabilities=_SHARED_HOST_CAPABILITIES,
        sandbox_image_digest="sha256:acceptance-image",
    )
    assert online is not None and online["status"] == "online"
    job = await store.conversation_commands.create_job(
        user_id=USER_ID,
        repo=REPO,
        task_prompt="measure the acceptance chain",
        runtime=RUNTIME,
        model=MODEL,
        base_sha="a" * 40,
        environment_selection={},
    )
    claim = await store.attempt_commands.claim_job(
        worker_id="acceptance-worker",
        lease_ttl_seconds=LEASE_TTL_S,
        host=HOST,
        host_credential_hash=CREDENTIAL_HASH,
        claim_attestation=_shared_claim_attestation(),
        writes_records=True,
    )
    assert claim is not None
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=str(job["thread_id"]),
        attempt_id=int(claim["attempt_id"]),
        lease_generation=int(claim["lease_generation"]),
        host=HOST,
        sandbox_id=SANDBOX_ID,
        container_name="freeinference-acceptance",
        runtime_id=RUNTIME,
        runtime_version=claim.get("runtime_version"),
        sandbox_image_digest=claim.get("sandbox_image_digest"),
        execution_profile=str(job["execution_profile"]),
    )
    assert sandbox is not None
    sandbox = await store.sandbox.mark_thread_sandbox_running(
        thread_id=str(job["thread_id"]),
        attempt_id=int(claim["attempt_id"]),
        lease_generation=int(claim["lease_generation"]),
        sandbox_generation=int(sandbox["generation"]),
        activation_generation=int(sandbox["activation_generation"]),
        container_id="container-acceptance",
        context_status="new",
    )
    assert sandbox is not None
    assert await store.attempt_commands.set_workspace_ready(
        attempt_id=int(claim["attempt_id"]),
        lease_generation=int(claim["lease_generation"]),
        ready=True,
    )
    refreshed = await store.conversation_queries.get_job(str(job["id"]))
    assert refreshed is not None
    return refreshed, sandbox


async def _serve(app: Any) -> tuple[Any, Any, str]:
    """Serve the real application on an ephemeral port, on the caller's loop."""
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    deadline = datetime.now(UTC) + timedelta(seconds=20)
    while not server.started:
        if datetime.now(UTC) > deadline:  # pragma: no cover - startup failure
            raise RuntimeError("the test server did not start")
        await asyncio.sleep(0.02)
    return server, task, _base_url(server)


def _base_url(server: Any) -> str:
    """The address the test server actually bound."""
    for socket_info in server.servers[0].sockets:
        host, port = socket_info.getsockname()[:2]
        return f"http://{host}:{port}"
    raise RuntimeError("the test server has no socket")  # pragma: no cover


@asynccontextmanager
async def _running_chain(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Any, pool: Any, *, profiling: bool
) -> AsyncIterator[_Chain]:
    """Build the whole chain, with the switch on or off, and tear it down."""
    # The application builds its own pool from this variable.
    monkeypatch.setenv("AGENT_DATABASE_URL", _dsn(db_config()))
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "acceptance-control-secret-of-32-bytes")
    monkeypatch.setenv("ADMIN_TOKEN", "acceptance-admin-token")
    monkeypatch.setenv(ENV_LOCAL_SESSION_SECRET, LOCAL_SECRET)
    monkeypatch.setenv("AGENT_SETTINGS_ENCRYPTION_KEY", "acceptance-settings-key-of-32-bytes!")
    monkeypatch.setenv(
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "acceptance-credential-key-of-32-bytes"
    )
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", REPO)
    sink = tmp_path / SINK_NAME
    monkeypatch.setenv(ENV_PROFILING_SINK, str(sink))
    if profiling:
        monkeypatch.setenv(
            operation_profiling.ENV_PROFILING_MODE, operation_profiling.MODE_ENVIRONMENT
        )
        monkeypatch.setenv(
            ENV_PROFILING_RUN,
            json.dumps(
                {
                    "run_id": RUN_ID,
                    "operations": sorted(OPERATIONS),
                    "expires_at": RUN_EXPIRES_AT.isoformat(),
                    "max_operations": 64,
                    "target": {"sandbox_id": SANDBOX_ID},
                }
            ),
        )
    else:
        monkeypatch.delenv(operation_profiling.ENV_PROFILING_MODE, raising=False)
        monkeypatch.delenv(ENV_PROFILING_RUN, raising=False)
    forget_profiling()
    forget_measured_interactions()

    sandbox_manager = _SandboxManager()
    monkeypatch.setattr(sandbox_manager_routing, "_client_for", lambda _host: sandbox_manager)
    app = create_app()
    # Storage and the account directory are deliberately not overridden.
    app.dependency_overrides[get_agent_app_credentials] = lambda: None
    server, task, base_url = await _serve(app)
    store = Storage(pool)
    owner_cookies = await _signed_in_owner(store, base_url)
    job, sandbox = await _arrange_chain(store)
    chain = _Chain(
        pool=pool,
        store=store,
        base_url=base_url,
        sandbox_manager=sandbox_manager,
        job=job,
        sandbox=sandbox,
        sink=sink,
        owner_cookies=owner_cookies,
    )
    try:
        yield chain
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=10)
        measurement_writer.reset_writer(None)
        forget_profiling()
        forget_measured_interactions()


@pytest_asyncio.fixture
async def chain(monkeypatch, tmp_path, db) -> AsyncIterator[_Chain]:
    """The whole chain with profiling on, as a deployment runs it."""
    async with _running_chain(monkeypatch, tmp_path, db, profiling=True) as live:
        yield live


@pytest_asyncio.fixture
async def chain_off(monkeypatch, tmp_path, db) -> AsyncIterator[_Chain]:
    """The same chain with the switch off, which must change nothing visible."""
    async with _running_chain(monkeypatch, tmp_path, db, profiling=False) as live:
        yield live


async def _row(pool: Any, measurement_id: str) -> Any:
    """One stored measurement row, or ``None``."""
    async with pool.acquire() as conn:
        return await conn.fetchrow(
            "SELECT * FROM agent_operation_measurements WHERE measurement_id = $1",
            measurement_id,
        )


async def _await_row(pool: Any, measurement_id: str, *, timeout_s: float = 10.0) -> Any:
    """Wait, briefly, for the writer's queue to land one row in Postgres."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        row = await _row(pool, measurement_id)
        if row is not None:
            return row
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"measurement {measurement_id} was never stored")
        await asyncio.sleep(0.02)


async def _await_writer(
    writer: measurement_writer.MeasurementWriter,
    ready: Callable[[measurement_writer.MeasurementWriter], bool],
    *,
    timeout_s: float = 5.0,
) -> None:
    """Wait for the writer to reach the state the next assertion is about."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while not ready(writer):
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(
                "the measurement writer did not reach "
                f"pending={writer.pending} in_flight={writer.in_flight} in time"
            )
        await asyncio.sleep(0.01)


async def _measurement_count(pool: Any) -> int:
    """How many measurements are stored, whatever they are."""
    async with pool.acquire() as conn:
        return int(await conn.fetchval("SELECT COUNT(*) FROM agent_operation_measurements"))


async def _measurement_rows(pool: Any) -> list[Any]:
    """Every stored measurement row, which is what the assertions join over."""
    async with pool.acquire() as conn:
        return list(await conn.fetch("SELECT * FROM agent_operation_measurements"))


async def _await_stored(
    pool: Any, query: str, *args: Any, expected: int, timeout_s: float = 10.0
) -> None:
    """Wait, briefly, for the writer's queue to land ``expected`` matching rows."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        async with pool.acquire() as conn:
            stored = int(await conn.fetchval(query, *args))
        if stored >= expected:
            return
        if asyncio.get_running_loop().time() > deadline:
            pytest.fail(f"{stored} rows matched; expected {expected}")
        await asyncio.sleep(0.02)


async def test_failed_file_and_terminal_requests_follow_the_classification_rules(chain: _Chain):
    """Two failures, two rules, and neither is a made-up operation.

    A non-root read that fails before the ``kind`` is known could be a listing
    or an open, so it is refused and counted. A terminal request that fails
    *after* its operation was selected is stored as a failed sample.
    """
    writer = measurement_writer.writer()
    async with httpx.AsyncClient(base_url=chain.base_url, cookies=chain.session_cookie()) as client:
        chain.sandbox_manager.fail = SandboxManagerError(503, "workspace unavailable")

        ambiguous = await client.get(
            f"/v1/agent/jobs/{chain.job_id}/files", params={"path": "README.md"}
        )

        assert ambiguous.status_code == 503
        assert "profiling" not in ambiguous.json()
        assert await _measurement_count(chain.pool) == 0
        assert writer.counts.rejected == 1
        assert writer.counts.reasons.get("ambiguous_file_kind") == 1
        assert writer.counts.stored == 0
        assert writer.pending == 0

        failed_terminal = await client.get(f"/v1/agent/jobs/{chain.job_id}/terminals")

        assert failed_terminal.status_code == 503

    await _await_stored(chain.pool, "SELECT COUNT(*) FROM agent_operation_measurements", expected=1)
    rows = await _measurement_rows(chain.pool)
    assert len(rows) == 1
    assert rows[0]["operation"] == "terminal.open"
    assert rows[0]["request_kind"] == "terminal.list"
    assert rows[0]["outcome"] == "failed"
    assert rows[0]["collection_complete"] is False
    assert writer.counts.stored == 1


async def test_congestion_keeps_answering_and_the_queue_counts_are_correct(chain: _Chain):
    """A locked table must not become a locked control plane.

    Each response still arrives promptly; the bounded writer reports one
    in-flight write, a full queue and the drops that follow from it; and once
    the lock is released the accepted records land.
    """
    # The bound is on ``pending + in_flight``: two wait while one is written.
    max_count = 3
    writer = measurement_writer.MeasurementWriter(
        max_count=max_count, max_concurrent=1, timeout_s=15.0
    )
    measurement_writer.reset_writer(writer)
    lock = await chain.pool.acquire()
    transaction = lock.transaction()
    await transaction.start()
    await lock.execute("LOCK TABLE agent_operation_measurements IN ACCESS EXCLUSIVE MODE")
    try:
        async with httpx.AsyncClient(
            base_url=chain.base_url, cookies=chain.session_cookie()
        ) as client:
            slowest = 0.0
            for index in range(5):
                started = asyncio.get_running_loop().time()
                response = await client.get(f"/v1/agent/jobs/{chain.job_id}/files")
                slowest = max(slowest, asyncio.get_running_loop().time() - started)
                assert response.status_code == 200
                assert response.json()["kind"] == "directory"
                if index == 0:
                    # The first record must block in the database before the rest are offered.
                    await _await_writer(writer, lambda item: item.in_flight == 1)

            assert slowest < 1.0, "a locked diagnostics table slowed the business response"

            async with httpx.AsyncClient(base_url=chain.base_url, headers=ADMIN) as admin_client:
                status = await admin_client.get("/admin/agent/measurement-writer")

            assert status.status_code == 200
            body = status.json()
            assert body["scope"] == "this_control_plane_process"
            assert body["running"] is True
            assert body["pending"] == 2
            assert body["in_flight"] == 1
            assert body["counts"]["stored"] == 0
            assert body["counts"]["dropped_full"] == 2
            assert body["counts"]["dropped_timeout"] == 0
            assert body["counts"]["failed"] == 0
            assert body["counts"]["reasons"].get("queue_count") == 2
            assert body["pending"] <= max_count
            assert body["in_flight"] <= 1
    finally:
        await transaction.rollback()
        await chain.pool.release(lock)

    await _await_writer(writer, lambda item: item.counts.stored == 3, timeout_s=15)
    assert writer.pending == 0
    assert writer.in_flight == 0
    assert writer.counts.dropped_full == 2
    assert await _measurement_count(chain.pool) == 3
    await writer.shutdown(timeout_s=2)


async def test_profiling_off_collects_nothing_and_writes_nothing(chain_off: _Chain):
    """The switch is the promise: no selection, no task, no row."""
    chain = chain_off
    assert (
        operation_profiling.start_operation(
            operation="files.open",
            producer="control-plane",
            host=HOST,
            coverage_scope=operation_profiling.COVERAGE_SERVER_REQUEST,
        )
        is None
    )
    writer = measurement_writer.writer()
    assert writer.running is False, "off must not leave a writer pool running"

    async with httpx.AsyncClient(base_url=chain.base_url, cookies=chain.session_cookie()) as client:
        listing = await client.get(f"/v1/agent/jobs/{chain.job_id}/files")
        opened = await client.get(
            f"/v1/agent/jobs/{chain.job_id}/files", params={"path": "README.md"}
        )
        terminals = await client.get(f"/v1/agent/jobs/{chain.job_id}/terminals")
        created = await client.post(
            f"/v1/agent/jobs/{chain.job_id}/terminals", json={"rows": 24, "cols": 80}
        )
        async with client.stream(
            "GET",
            f"/v1/agent/jobs/{chain.job_id}/terminals/{TERMINAL_ID}/stream",
        ) as streamed:
            assert streamed.status_code == 200
            assert [chunk async for chunk in streamed.aiter_bytes()], (
                "the terminal bytes must still be relayed with profiling off"
            )

    for response in (listing, opened, terminals, created):
        assert response.status_code == 200
        assert "profiling" not in response.json()
    assert "x-agent-profiling-measurement-id" not in streamed.headers

    assert writer.counts.as_dict() == {
        "stored": 0,
        "duplicate": 0,
        "rejected": 0,
        "conflict": 0,
        "dropped_full": 0,
        "dropped_timeout": 0,
        "dropped_shutdown": 0,
        "failed": 0,
        "reasons": {},
    }
    assert await _measurement_count(chain.pool) == 0
    assert not chain.sink.exists(), "off must not open a sink"


async def test_the_admin_reads_back_the_whole_interaction(chain: _Chain):
    """``interaction_id`` names every request of one terminal open, and nothing else.

    The attach's row exists while the SSE body is still unread: the measurement is the
    handshake, not the stream.
    """
    async with httpx.AsyncClient(base_url=chain.base_url, cookies=chain.session_cookie()) as client:
        listing = await client.get(f"/v1/agent/jobs/{chain.job_id}/terminals")
        assert listing.status_code == 200
        interaction_id = listing.json()["profiling"]["interaction_id"]
        created = await client.post(
            f"/v1/agent/jobs/{chain.job_id}/terminals",
            json={"rows": 24, "cols": 80},
            headers={INTERACTION_HEADER: interaction_id},
        )
        assert created.status_code == 200

        async with client.stream(
            "GET",
            f"/v1/agent/jobs/{chain.job_id}/terminals/{TERMINAL_ID}/stream",
            headers={INTERACTION_HEADER: interaction_id},
        ) as response:
            assert response.status_code == 200
            assert response.headers["x-agent-profiling-interaction-id"] == interaction_id
            attach_id = response.headers["x-agent-profiling-measurement-id"]
            assert response.is_stream_consumed is False
            assert response.is_closed is False

            attach = await _await_row(chain.pool, attach_id)

            assert response.is_stream_consumed is False, (
                "the attach must be stored before the SSE body is consumed"
            )
            await response.aread()

    assert attach["request_kind"] == "terminal.stream_attach"
    assert attach["operation"] == "terminal.open"
    assert attach["interaction_id"] == interaction_id
    assert attach["job_id"] == chain.job_id
    assert attach["owner_id"] == USER_ID
    assert attach["sandbox_id"] == SANDBOX_ID
    assert attach["outcome"] == "completed"
    assert attach["coverage_scope"] == "server_request"
    assert attach["attempt_id"] is None

    # The writes happen off the request path.
    await _await_stored(
        chain.pool,
        "SELECT COUNT(*) FROM agent_operation_measurements WHERE interaction_id = $1",
        interaction_id,
        expected=3,
    )

    async with httpx.AsyncClient(base_url=chain.base_url, headers=ADMIN) as admin:
        by_interaction = await admin.get(
            "/admin/agent/measurements",
            params={"run_id": RUN_ID, "interaction_id": interaction_id},
        )

    assert by_interaction.status_code == 200
    interaction_page = by_interaction.json()
    kinds = sorted(item["request_kind"] for item in interaction_page["measurements"])
    assert kinds == ["terminal.create", "terminal.list", "terminal.stream_attach"]
    assert {item["interaction_id"] for item in interaction_page["measurements"]} == {interaction_id}
    assert {item["operation"] for item in interaction_page["measurements"]} == {"terminal.open"}
    assert all(item["attempt_id"] is None for item in interaction_page["measurements"])
