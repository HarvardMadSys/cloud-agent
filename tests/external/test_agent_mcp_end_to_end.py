"""The whole MCP chain, run against a real CLI, a real listener and a real database.

    pi -> the shipped bridge -> the relay listener on a real socket
      -> the fence, read from Postgres -> the protocol host
      -> the user's MCP server

Only the two ends, the user's MCP server and the model, are stubs. It checks the
era probe against a server that predates the per-request revision, that the
upstream is called by its own tool name, and that neither the sandbox's nor the
connection's credential reaches the other side.

It needs Postgres, npm and the network to fetch the CLI, and skips without them.
Set ``AGENT_PI_TEST_VERSION`` to check a release other than the image's pi.
"""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import asyncpg
import pytest
import uvicorn
from tests.support.db import db_config
from tests.support.migrations import apply_migrations

from cloud_agent.mcp.registry import mcp_cipher
from cloud_agent.memory import memory_tool
from cloud_agent.settings import initialize_settings
from cloud_agent.storage.assembly import Storage
from cloud_agent.tokens import mint_residency_mcp_token, parse_residency_mcp_token
from cloud_agent_shared.runtime_catalog import PI
from cloud_agent_shared.shared_protocol import SHARED_SANDBOX_CAPABILITY

pytestmark = [pytest.mark.external, pytest.mark.asyncio]

_REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
_OWNER = "e2e-owner"
#: The enrolled host the seeded attempt and its chat's sandbox run on.
_HOST = "e2e-host"
_ALIAS = "github"
_TOOL = "get_issue"
_TOOL_TEXT = "issue 7: a bug"
_RESOURCE_TEXT = "embedded issue context"
_UPSTREAM_SECRET = "upstream-secret-token"
_MCP_TOKEN_SECRET = "e2e-signing-secret-32-bytes-long"
_ENCRYPTION_KEY = "e2e-encryption-key-at-least-32-bytes"
#: The relay refuses to start without an account secret of its own.
_LOCAL_SESSION_SECRET = "e2e-local-session-secret-32-bytes-long"
_MODEL_TOOL_CALL = f"session__{_ALIAS}__{_TOOL}"
#: The platform's memory tools, as the bridge presents them to the model.
_MEMORY_TOOL_CALLS = [f"session__{name}" for name in sorted(memory_tool.TOOL_NAMES)]


def _pi_under_test() -> tuple[str, str]:
    """The npm package and version to run."""
    chosen = os.getenv("AGENT_PI_TEST_VERSION")
    if chosen:
        return PI.npm_package, chosen
    dockerfile = (_REPO_ROOT / "deploy" / "sandbox" / "Dockerfile.agent-sandbox").read_text()
    version = re.search(r"^ARG PI_VERSION=(\S+)$", dockerfile, re.MULTILINE)
    assert version, "the sandbox Dockerfile no longer pins PI_VERSION"
    package = re.search(r"install-runtimes\.sh pi (\S+) pi ", dockerfile)
    assert package, "the sandbox Dockerfile no longer installs pi"
    return package.group(1), version.group(1)


def _free_port() -> int:
    """One port nothing is listening on, for a server this test starts."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


async def _serve(app: Any, port: int, *, lifespan: str = "auto") -> uvicorn.Server:
    """Run one ASGI app on a real socket, in this test's event loop."""
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan=lifespan)
    )
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            raise RuntimeError("the test server exited before it started")
        await asyncio.sleep(0.02)
    return server


class _Recorder:
    """The two ends of the chain, as ordinary threaded HTTP servers."""

    def __init__(
        self,
        *,
        tool_name: str = _TOOL,
        model_call: str = _MODEL_TOOL_CALL,
        model_arguments: dict[str, Any] | None = None,
    ) -> None:
        """Start with empty transcripts; the model will ask for ``model_call``."""
        self.tool_name = tool_name
        self.model_call = model_call
        self.model_arguments = model_arguments if model_arguments is not None else {"number": 7}
        self.mcp_calls: list[dict[str, Any]] = []
        self.model_requests: list[dict[str, Any]] = []
        self.tool_results: list[str] = []
        self._servers: list[ThreadingHTTPServer] = []

    def start(self) -> tuple[int, int]:
        """Serve both ends on free ports and return ``(mcp, model)``."""
        self._servers = [
            ThreadingHTTPServer(("127.0.0.1", 0), _handler(self._on_mcp)),
            ThreadingHTTPServer(("127.0.0.1", 0), _handler(self._on_model)),
        ]
        for server in self._servers:
            threading.Thread(target=server.serve_forever, daemon=True).start()
        return self._servers[0].server_port, self._servers[1].server_port

    def stop(self) -> None:
        """Stop both servers."""
        for server in self._servers:
            server.shutdown()
            server.server_close()
        self._servers = []

    def _on_mcp(self, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        """Answer one JSON-RPC request the way a 2025-era server would."""
        request = _decode(body)
        self.mcp_calls.append({"method": request.get("method"), "params": request.get("params")})
        method = request.get("method")
        if method == "initialize":
            result: Any = {
                "protocolVersion": "2025-11-25",
                "capabilities": {"tools": {}, "resources": {}},
                "serverInfo": {"name": "e2e-fake", "version": "1"},
            }
        elif method == "tools/list":
            result = {
                "tools": [
                    {
                        "name": self.tool_name,
                        "description": "Fetch one issue",
                        "inputSchema": {
                            "type": "object",
                            "properties": {"number": {"type": "integer"}},
                        },
                    }
                ]
            }
        elif method == "resources/read":
            result = {
                "contents": [
                    {
                        "uri": request["params"]["uri"],
                        "text": "template resource body",
                        "mimeType": "text/plain",
                    }
                ]
            }
        elif method == "tools/call":
            result = {
                "content": [
                    {"type": "text", "text": _TOOL_TEXT},
                    {
                        "type": "resource",
                        "resource": {
                            "uri": "issue://7",
                            "text": _RESOURCE_TEXT,
                            "mimeType": "text/plain",
                        },
                    },
                    {"type": "resource_link", "uri": "issue://7", "name": "Issue 7"},
                ]
            }
        else:
            # What a server that predates the stateless revision answers.
            _reply_json(
                handler,
                200,
                {
                    "jsonrpc": "2.0",
                    "id": request.get("id"),
                    "error": {"code": -32601, "message": "method not found"},
                },
            )
            return
        _reply_json(handler, 200, {"jsonrpc": "2.0", "id": request.get("id"), "result": result})

    def _on_model(self, handler: BaseHTTPRequestHandler, body: bytes) -> None:
        """Ask for the MCP tool once, then answer in text, over SSE.

        The client reads a single JSON body as an empty turn.
        """
        request = _decode(body)
        messages = request.get("messages") or []
        self.model_requests.append(
            {
                "tools": [
                    (tool.get("function") or {}).get("name") for tool in request.get("tools") or []
                ],
                "roles": [message.get("role") for message in messages],
            }
        )
        self.tool_results.extend(
            str(message.get("content")) for message in messages if message.get("role") == "tool"
        )
        answered = any(message.get("role") == "tool" for message in messages)
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()

        def chunk(delta: dict[str, Any], finish: str | None = None) -> None:
            payload = json.dumps(
                {
                    "id": "c1",
                    "object": "chat.completion.chunk",
                    "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
                }
            ).encode()
            handler.wfile.write(b"data: " + payload + b"\n\n")
            handler.wfile.flush()

        if answered:
            chunk({"role": "assistant", "content": "done"})
            chunk({}, "stop")
        else:
            chunk(
                {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "index": 0,
                            "id": "call_1",
                            "type": "function",
                            "function": {
                                "name": self.model_call,
                                "arguments": json.dumps(self.model_arguments),
                            },
                        }
                    ],
                }
            )
            chunk({}, "tool_calls")
        handler.wfile.write(b"data: [DONE]\n\n")
        handler.wfile.flush()


def _handler(callback: Any) -> Any:
    """Build a request handler that hands each POST body to ``callback``."""

    class _Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            length = int(self.headers.get("content-length") or 0)
            callback(self, self.rfile.read(length))

        def log_message(self, *args: Any) -> None:
            """Silence the default per-request line; the transcripts are the record."""

    return _Handler


def _reply_json(handler: BaseHTTPRequestHandler, status: int, payload: Any) -> None:
    """Answer one request with JSON."""
    body = json.dumps(payload).encode()
    handler.send_response(status)
    handler.send_header("content-type", "application/json")
    handler.send_header("content-length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _decode(raw: bytes) -> dict[str, Any]:
    """Parse a JSON-RPC body, treating anything unreadable as an empty request."""
    try:
        document = json.loads(raw or b"{}")
    except ValueError:
        return {}
    return document if isinstance(document, dict) else {}


@pytest.fixture(scope="module")
def pi_install(tmp_path_factory: pytest.TempPathFactory) -> pathlib.Path:
    """The pi under test, installed once for this module."""
    if shutil.which("npm") is None:
        pytest.skip("npm is not on PATH, so pi cannot be installed")
    root = tmp_path_factory.mktemp("pi-install")
    package, version = _pi_under_test()
    result = subprocess.run(
        [
            "npm",
            "install",
            "--no-audit",
            "--no-fund",
            f"{package}@{version}",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=900,
    )
    binary = root / "node_modules" / ".bin" / "pi"
    if result.returncode != 0 or not binary.exists():
        pytest.skip(f"could not install {package}@{version}: {result.stderr[-400:]}")
    return binary


async def test_a_tool_call_travels_the_whole_chain(pi_install: pathlib.Path) -> None:
    """One call from a real CLI, out to a user's server and back to the model."""
    db = db_config()
    try:
        pool = await asyncpg.create_pool(**db, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
        return  # unreachable

    # The listener reads its configuration from the environment.
    os.environ.update(
        {
            "AGENT_DATABASE_URL": (
                f"postgresql://{db['user']}:{db['password']}@{db['host']}:{db['port']}/{db['database']}"
            ),
            "AGENT_CONTROL_TOKEN_SECRET": _MCP_TOKEN_SECRET,
            "AGENT_LOCAL_SESSION_SECRET": _LOCAL_SESSION_SECRET,
            "AGENT_SETTINGS_ENCRYPTION_KEY": "e2e-admin-settings-secret-32-bytes-long",
            "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY": _ENCRYPTION_KEY,
            "AGENT_MCP_ALLOW_PRIVATE_TARGETS": "1",
            "AGENT_MCP_ALLOW_PLAIN_HTTP": "1",
        }
    )

    upstream = _Recorder()
    upstream_port, model_port = upstream.start()
    relay_port = _free_port()
    servers: list[uvicorn.Server] = []
    try:
        apply_migrations(db)
        # Deployments initialize settings through the main listener first.
        await initialize_settings(Storage(pool).settings)

        from cloud_agent.app import create_mcp_app

        # Before the seed: startup binds the empty database to accounts, and
        # refuses one that already holds owner rows without that binding.
        servers.append(await _serve(create_mcp_app(), relay_port))
        token = await _seed(pool, upstream_url=f"http://127.0.0.1:{upstream_port}/mcp")

        # Off the event loop, where the three servers it waits on run.
        result = await asyncio.to_thread(
            _run_pi,
            pi_install,
            upstream,
            model_port=model_port,
            relay_port=relay_port,
            token=token,
        )
    finally:
        for server in servers:
            server.should_exit = True
        upstream.stop()
        await asyncio.sleep(0.2)
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM agent_mcp_connections")
        await pool.close()

    # Exactly the merged catalogue, under the bridge's own namespace.
    assert result["advertised"] == sorted([_MODEL_TOOL_CALL, *_MEMORY_TOOL_CALLS]), result
    # As the server's own tool, with the connection's credential.
    methods = [call["method"] for call in upstream.mcp_calls]
    assert "server/discover" in methods, (upstream.mcp_calls, result, upstream.tool_results)
    assert methods.index("initialize") < methods.index("tools/call"), upstream.mcp_calls
    call = next(entry for entry in upstream.mcp_calls if entry["method"] == "tools/call")
    assert call["params"] == {"name": _TOOL, "arguments": {"number": 7}}
    # And the answer came back to the model as the tool result.
    assert _TOOL_TEXT in " ".join(upstream.tool_results), upstream.tool_results


async def test_an_agent_saves_a_memory_through_the_whole_chain(pi_install: pathlib.Path) -> None:
    """A real CLI calls memory_save; the row lands for the task the token names."""
    db = db_config()
    try:
        pool = await asyncpg.create_pool(**db, min_size=1, max_size=4)
    except Exception as exc:
        pytest.skip(f"PostgreSQL not available: {exc}")
        return  # unreachable
    os.environ.update(
        {
            "AGENT_DATABASE_URL": (
                f"postgresql://{db['user']}:{db['password']}@{db['host']}:{db['port']}/{db['database']}"
            ),
            "AGENT_CONTROL_TOKEN_SECRET": _MCP_TOKEN_SECRET,
            "AGENT_LOCAL_SESSION_SECRET": _LOCAL_SESSION_SECRET,
            "AGENT_SETTINGS_ENCRYPTION_KEY": "e2e-admin-settings-secret-32-bytes-long",
            "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY": _ENCRYPTION_KEY,
            "AGENT_MCP_ALLOW_PRIVATE_TARGETS": "1",
            "AGENT_MCP_ALLOW_PLAIN_HTTP": "1",
        }
    )
    upstream = _Recorder(
        model_call=f"session__{memory_tool.SAVE}",
        # The CLI validates against the closed schema; the relay tests cover an
        # extra owner field.
        model_arguments={"content": "Use pnpm, not npm."},
    )
    upstream_port, model_port = upstream.start()
    relay_port = _free_port()
    servers: list[uvicorn.Server] = []
    try:
        apply_migrations(db)
        await initialize_settings(Storage(pool).settings)

        from cloud_agent.app import create_mcp_app

        # Before the seed, as in the test above.
        servers.append(await _serve(create_mcp_app(), relay_port))
        token = await _seed(pool, upstream_url=f"http://127.0.0.1:{upstream_port}/mcp")
        result = await asyncio.to_thread(
            _run_pi,
            pi_install,
            upstream,
            model_port=model_port,
            relay_port=relay_port,
            token=token,
        )
        async with pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT m.user_id, m.repo, m.content, m.origin, m.source_job_ids, j.id AS job_id "
                "FROM agent_memories m JOIN agent_jobs j ON j.id = m.source_job_ids[1]"
            )
    finally:
        for server in servers:
            server.should_exit = True
        upstream.stop()
        await asyncio.sleep(0.2)
        async with pool.acquire() as conn:
            await conn.execute("DELETE FROM agent_memories")
            await conn.execute("DELETE FROM agent_mcp_connections")
        await pool.close()

    assert upstream.mcp_calls == [] or all(
        call["method"] != "tools/call" for call in upstream.mcp_calls
    ), "the memory tool must not reach a user's server"
    assert len(rows) == 1, (rows, upstream.tool_results, result["requests"])
    [row] = rows
    assert (row["user_id"], row["repo"], row["content"], row["origin"]) == (
        _OWNER,
        "example-org/example-repo",
        "Use pnpm, not npm.",
        "agent",
    )
    assert list(row["source_job_ids"]) == [row["job_id"]]
    saved = json.loads(" ".join(upstream.tool_results).split("\n")[0])
    assert saved["saved"]["content"] == "Use pnpm, not npm.", result


async def _seed(
    pool: Any,
    *,
    upstream_url: str,
    runtime: str = "pi",
    policy: str = "allow",
    tool_name: str = _TOOL,
) -> str:
    """One connection, one bound session, one live attempt, and its residency's MCP credential."""
    store = Storage(pool)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO agent_runner_policy (id, active_host, runtime_versions) "
            "VALUES (TRUE, NULL, NULL) ON CONFLICT (id) DO UPDATE "
            "SET active_host = NULL, runtime_versions = NULL"
        )
    connection = await store.mcp.create_mcp_connection(
        user_id=_OWNER,
        label="GitHub",
        transport="streamable-http",
        location="remote",
        url=upstream_url,
        launch_spec=None,
        auth_kind="static",
        auth_config={"header_name": "Authorization", "scheme": "Bearer"},
        template="github",
    )
    await store.mcp.set_mcp_credential(
        connection_id=int(connection["id"]),
        expected_authorization_epoch=1,
        access_token_ciphertext=mcp_cipher().encrypt(_UPSTREAM_SECRET),
    )
    await store.mcp.save_mcp_capabilities(
        connection_id=int(connection["id"]),
        config_revision=1,
        protocol_version="2025-11-25",
        server_name="e2e-fake",
        server_version="1",
        tools=[
            {
                "name": tool_name,
                "description": "Fetch one issue",
                "input_schema": {"type": "object", "properties": {}},
                "annotations": {},
            }
        ],
        resources=[],
        resource_templates=[
            {
                "name": "repo://files/{path}",
                "description": "Repository files",
                "input_schema": {"mimeType": "text/plain"},
            },
            {
                "name": "repo://mirrors/{+path}/again/{+path}",
                "description": "Repeated repository paths",
                "input_schema": {"mimeType": "text/plain"},
            },
        ],
        prompts=[],
        support={},
    )
    job = await store.conversation_commands.create_job(
        user_id=_OWNER,
        repo="example-org/example-repo",
        task_prompt="show me issue 7",
        runtime=runtime,
        model="test-model",
        base_sha="deadbeef",
        environment_selection={},
    )
    await store.mcp.replace_mcp_bindings(
        thread_id=str(job["thread_id"]),
        bindings=[
            {
                "connection_id": int(connection["id"]),
                "alias": _ALIAS,
                "enabled": True,
                "config_revision": 1,
                "authorization_epoch": 1,
                "capability_revision": 2,
                "policy_revision": 1,
                "rules": {tool_name: {"policy": policy, "fingerprint": ""}},
                "resource_rules": {
                    "repo://files/{path}": policy,
                    "repo://mirrors/{+path}/again/{+path}": policy,
                },
                "prompt_rules": {},
            }
        ],
    )
    async with pool.acquire() as conn:
        # The relay fence asks that the machine holding the worker token still
        # has a credential, and the chat's sandbox group needs a host that runs
        # shared sandboxes.
        await conn.execute(
            "INSERT INTO agent_runner_hosts (host, status, credential_hash, capabilities) "
            "VALUES ('e2e-host', 'online', 'e2e-credential-hash', $1::jsonb) "
            "ON CONFLICT (host) DO UPDATE SET status = 'online', "
            "credential_hash = EXCLUDED.credential_hash, capabilities = EXCLUDED.capabilities",
            json.dumps([SHARED_SANDBOX_CAPABILITY]),
        )
        attempt_id = await conn.fetchval(
            """
            INSERT INTO agent_attempts
                (job_id, thread_id, attempt_no, lease_owner, lease_generation,
                 lease_expires_at, status, host_id)
            VALUES ($1, $2, 1, 'e2e-worker', 3, NOW() + INTERVAL '1 hour', 'running', 'e2e-host')
            RETURNING id
            """,
            str(job["id"]),
            str(job["thread_id"]),
        )
        await conn.execute(
            "UPDATE agent_jobs SET state = 'running', current_attempt_id = $2 WHERE id = $1",
            str(job["id"]),
            attempt_id,
        )
    # The relay accepts only a residency's credential, so the attempt reserves
    # the chat's sandbox and earns one. One group per seed, since tests share
    # the database.
    group = "asbx_" + str(job["id"]).removeprefix("ajob_")
    sandbox = await store.sandbox.reserve_thread_sandbox(
        thread_id=str(job["thread_id"]),
        attempt_id=int(attempt_id),
        lease_generation=3,
        host=_HOST,
        sandbox_id=group,
        container_name=f"cloud-agent-{group}",
        runtime_id=runtime,
        runtime_version=None,
        sandbox_image_digest=None,
        execution_profile=str(job["execution_profile"]),
    )
    assert sandbox is not None, "the seeded attempt could not reserve its chat's sandbox"
    residency = await store.residency.establish_residency(
        thread_id=str(job["thread_id"]),
        attempt_id=int(attempt_id),
        lease_generation=3,
        host=_HOST,
        sandbox_id=str(sandbox["sandbox_id"]),
        runtime_id=runtime,
        runtime_version=None,
        ttl_seconds=3600,
    )
    assert residency is not None, "the seeded attempt earned no residency"
    return mint_residency_mcp_token(
        thread_id=str(job["thread_id"]), residency_generation=int(residency["generation"])
    )


async def _rotate_residency(pool: Any, credential: str) -> str:
    """Rotate the seeded chat's residency, as a relaunched process's; return the new credential."""
    store = Storage(pool)
    residency = parse_residency_mcp_token(credential)
    attempt = await store.credential_queries.resolve_residency_attempt(**residency)
    assert attempt is not None, "the seeded residency is serving no attempt"
    rotated = await store.residency.establish_residency(
        thread_id=residency["thread_id"],
        attempt_id=int(attempt["attempt_id"]),
        lease_generation=int(attempt["lease_generation"]),
        host=_HOST,
        runtime_id="",
        runtime_version=None,
        ttl_seconds=3600,
    )
    assert rotated is not None, "the seeded attempt could not rotate its residency"
    assert int(rotated["generation"]) > residency["residency_generation"]
    return mint_residency_mcp_token(
        thread_id=residency["thread_id"], residency_generation=int(rotated["generation"])
    )


def _run_pi(
    pi: pathlib.Path,
    upstream: _Recorder,
    *,
    model_port: int,
    relay_port: int,
    token: str,
) -> dict[str, Any]:
    """Drive the CLI under test at the merged endpoint and report what it saw."""
    home = pi.parent.parent / "home"
    home.mkdir(parents=True, exist_ok=True)
    (home / "models.json").write_text(
        json.dumps(
            {
                "providers": {
                    "freeinference": {
                        "baseUrl": f"http://127.0.0.1:{model_port}/v1",
                        "api": "openai-completions",
                        "apiKey": "test-key",
                        "models": [{"id": "test-model", "name": "test-model"}],
                    }
                }
            }
        )
    )
    env = {
        **os.environ,
        "PI_CODING_AGENT_DIR": str(home),
        "AGENT_MCP_SERVERS": json.dumps({"session": f"http://127.0.0.1:{relay_port}/v1/agent/mcp"}),
        "AGENT_MCP_TOKEN": token,
    }
    completed = subprocess.run(
        [
            str(pi),
            "--provider",
            "freeinference",
            "--model",
            "test-model",
            "--mode",
            "text",
            "--no-extensions",
            "-e",
            str(_REPO_ROOT / "deploy" / "sandbox" / "pi-mcp-bridge.ts"),
            "--no-builtin-tools",
            "-p",
            "show me issue 7",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert completed.returncode == 0, completed.stderr[-800:]
    # The catalogue is sent again on the turn after a tool result.
    advertised = sorted(
        {name for request in upstream.model_requests for name in request["tools"] if name}
    )
    return {
        "advertised": advertised,
        "stdout": completed.stdout,
        "requests": upstream.model_requests,
    }
