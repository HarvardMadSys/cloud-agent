"""Unit tests for disposable pre-task subscription sign-in (host + control plane)."""

from __future__ import annotations

import base64
import json
import queue
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from tests.support.host_calls import AnswersCalls, Asked, answers, terminal
from tests.support.process_backend import ProcessBackend

from cloud_agent import settings
from cloud_agent.api import kept_logins as kept_logins_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._pre_task_sign_in import PRE_TASK_SIGN_INS
from cloud_agent.api.deps import get_storage
from cloud_agent.application.models.kept_logins import sign_in_host_candidates
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent_host.container.sandbox import TerminalProcess
from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
from cloud_agent_host.kept_logins import KeptLoginCopy
from cloud_agent_host.sandbox_manager import create_app as create_sandbox_manager_app
from cloud_agent_shared.contract.manager_terminals import (
    CANCEL_SIGN_IN,
    HARVEST_SIGN_IN,
    START_SIGN_IN,
    TYPE_INTO_SIGN_IN,
)
from cloud_agent_shared.kept_logins import SIGN_IN_SANDBOX_MAX_S, login_digest

if TYPE_CHECKING:
    from collections.abc import Iterator


class _FakePty(TerminalProcess):
    """Deterministic in-memory PTY for host ephemeral sign-in tests."""

    shell = "grok"

    def __init__(self, chunks: list[bytes], *, exit_code: int = 0, wait_for_input: bool = False):
        self._queue: queue.Queue[bytes | None] = queue.Queue()
        for chunk in chunks:
            self._queue.put(chunk)
        self._exit_code = exit_code
        self._wait_for_input = wait_for_input
        self.written: list[bytes] = []
        self.killed = False
        if not wait_for_input:
            self._queue.put(None)

    def chunks(self) -> Iterator[bytes]:
        while True:
            item = self._queue.get()
            if item is None:
                return
            yield item

    def write(self, data: bytes) -> None:
        self.written.append(data)
        if self._wait_for_input:
            self._queue.put(None)

    def hurry_input(self, by: float | None) -> None:
        return None

    def resize(self, rows: int, cols: int) -> None:
        return None

    def suspend(self) -> None:
        return None

    def resume(self) -> None:
        return None

    def kill(self) -> None:
        self.killed = True
        self._queue.put(None)

    def wait(self) -> int:
        return self._exit_code


@dataclass
class _FakePrepared:
    process: _FakePty
    login_bytes: bytes | None
    cleaned: bool = False

    def harvest(self) -> KeptLoginCopy | None:
        if self.login_bytes is None:
            return None
        return KeptLoginCopy(
            data=self.login_bytes,
            digest=login_digest(self.login_bytes),
            base=None,
        )

    def cleanup(self) -> None:
        self.cleaned = True


class _FakeRunner:
    def __init__(self, *, wait_for_input: bool = False, exit_code: int = 0) -> None:
        self.wait_for_input = wait_for_input
        self.exit_code = exit_code
        self.created: list[tuple[str, _FakePrepared]] = []

    def start(
        self,
        *,
        session_id: str,
        runtime_id: str,
        runtime_version: str | None,
        rows: int,
        cols: int,
    ) -> _FakePrepared:
        pty = _FakePty(
            [b"Open https://grok.com/device and enter code ABCD-1234\r\n"],
            exit_code=self.exit_code,
            wait_for_input=self.wait_for_input,
        )
        prepared = _FakePrepared(
            process=pty,
            login_bytes=b'{"access_token":"tok_123"}',
        )
        self.created.append((session_id, prepared))
        return prepared

    def containers(self) -> dict[str, str]:
        return {}

    def remove_leftover(self, container_id: str) -> None:
        raise AssertionError(f"nothing is left over: {container_id}")


class _StubSupervisor:
    def start(self) -> None:
        return None

    def close(self) -> None:
        return None

    def refuse_deleted(self, _predicate: Any) -> None:
        return None

    def refuse_waiting_stops(self) -> None:
        return None

    def stop_running_for_shutdown(self) -> None:
        return None

    def quiesce(self) -> None:
        return None

    def stop_all_for_shutdown(self) -> None:
        return None


def _host_app(runner: _FakeRunner) -> FastAPI:
    return create_sandbox_manager_app(
        backend=ProcessBackend(acknowledged_unsafe=True),
        shared_session_supervisor=_StubSupervisor(),  # type: ignore[arg-type]
        token="secret",
        ephemeral_sign_in_runner=runner,
    )


def test_host_ephemeral_sign_in_refuses_non_keepable_runtimes() -> None:
    runner = _FakeRunner()
    app = _host_app(runner)
    with TestClient(app) as client:
        headers = {"X-Agent-Workspace-Token": "secret"}
        for runtime in ("claude-code", "antigravity", "unknown"):
            resp = client.post(
                "/subscription-sign-ins",
                json={"runtime_id": runtime},
                headers=headers,
            )
            assert resp.status_code == 422
    assert runner.created == []


def test_host_ephemeral_sign_in_stream_harvest_and_cleanup() -> None:
    runner = _FakeRunner()
    app = _host_app(runner)
    headers = {"X-Agent-Workspace-Token": "secret"}
    with TestClient(app) as client:
        created = client.post(
            "/subscription-sign-ins",
            json={"runtime_id": "grok", "rows": 24, "cols": 80},
            headers=headers,
        )
        assert created.status_code == 200
        session_id = created.json()["id"]

        with client.stream(
            "GET",
            f"/subscription-sign-ins/{session_id}/stream?after=0",
            headers=headers,
        ) as stream:
            body = "".join(stream.iter_text())
        assert "event: attached" in body
        assert "event: output" in body
        assert "event: exit" in body

        # The answer may be lost, so the sandbox keeps the login until it is told to go.
        path = f"/subscription-sign-ins/{session_id}"
        for _ in range(2):
            harvested = client.post(f"{path}/harvest", headers=headers)
            assert harvested.status_code == 200
            payload = harvested.json()
            assert payload["changed"] is True
            assert base64.b64decode(payload["content"]) == b'{"access_token":"tok_123"}'
        assert client.delete(path, headers=headers).status_code == 200
        assert runner.created[0][1].cleaned is True
        assert client.post(f"{path}/harvest", headers=headers).status_code == 404


def test_host_ephemeral_sign_in_input_and_cancel_cleanup() -> None:
    runner = _FakeRunner(wait_for_input=True)
    app = _host_app(runner)
    headers = {"X-Agent-Workspace-Token": "secret"}
    with TestClient(app) as client:
        created = client.post(
            "/subscription-sign-ins",
            json={"runtime_id": "codex"},
            headers=headers,
        )
        assert created.status_code == 200
        session_id = created.json()["id"]

        # Harvest before exit is refused with 409.
        premature = client.post(f"/subscription-sign-ins/{session_id}/harvest", headers=headers)
        assert premature.status_code == 409

        # Cancel immediately destroys container.
        deleted = client.delete(f"/subscription-sign-ins/{session_id}", headers=headers)
        assert deleted.status_code == 200
        assert runner.created[0][1].cleaned is True


def test_host_ephemeral_sign_in_enforces_concurrency_cap() -> None:
    runner = _FakeRunner(wait_for_input=True)
    manager = EphemeralSignInManager(runner=runner, max_sessions=1)
    first = manager.create(runtime_id="grok")
    with pytest.raises(Exception) as exc_info:
        manager.create(runtime_id="codex")
    assert getattr(exc_info.value, "status_code", None) == 429
    manager.delete(first["id"])
    manager.close()


def _pool_host(
    name: str,
    *,
    status: str = "online",
    versions: tuple[str, ...] = ("1.0.92",),
    seen_s: int = 0,
):
    return {
        "host": name,
        "status": status,
        "last_seen_at": datetime(2026, 12, 30, 12, 0, seen_s, tzinfo=UTC),
        "sandbox_manager_url": f"http://{name}:8001",
        "runtime_versions_available": {"grok": list(versions)},
    }


def test_sign_in_hosts_are_ranked_by_version_and_kept_to_the_pinned_one() -> None:
    hosts = [
        _pool_host("host-offline", status="offline"),
        _pool_host("host-draining", status="draining"),
        _pool_host("host-old"),
        _pool_host("host-new", versions=("1.0.92", "1.0.95")),
    ]

    def ranked(pinned: str | None) -> list[tuple[str, str | None]]:
        found = sign_in_host_candidates(
            hosts, runtime="grok", pinned=pinned, selected_version="1.0.95"
        )
        return [(host["host"], version) for host, version in found]

    # Nothing pinned, as in most deployments: every online host takes a sign-in.
    assert ranked(None) == [("host-new", "1.0.95"), ("host-old", "1.0.92")]
    assert ranked("host-old") == [("host-old", "1.0.92")]
    assert ranked("host-offline") == []


def test_of_hosts_that_suit_equally_the_one_heard_from_last_takes_the_sign_in() -> None:
    """The pool is listed by name, which would send every sign-in to one host."""
    new = ("1.0.92", "1.0.95")
    hosts = [
        _pool_host("host-a", versions=new, seen_s=10),
        _pool_host("host-b", versions=new, seen_s=30),
        _pool_host("host-c", seen_s=40),
        _pool_host("host-d", versions=new, seen_s=20),
    ]
    found = sign_in_host_candidates(hosts, runtime="grok", pinned=None, selected_version="1.0.95")
    assert [host["host"] for host, _ in found] == ["host-b", "host-d", "host-a", "host-c"]


def test_docker_ephemeral_runner_uses_private_member_collections_and_cleans_start_failure() -> None:
    from types import SimpleNamespace

    from cloud_agent_host.ephemeral_sign_in import _DockerEphemeralSignInRunner

    calls: list[str] = []

    class _FakeManager:
        class _Backend:
            gid = 1000

            @staticmethod
            def image_menu() -> dict[str, tuple[str, ...]]:
                return {"grok": ("1.0.92",)}

            @staticmethod
            def version_stamp(**_: object) -> dict[str, Any]:
                return {}

        backend = _Backend()

        def create(self, _spec: Any) -> Any:
            calls.append("create")
            return SimpleNamespace(container_id="cid_created")

        def start(self, _spec: Any) -> Any:
            calls.append("start")
            raise RuntimeError("boom on start")

        def remove_ephemeral_sign_in(self, _spec: Any, *, container_id: str) -> None:
            calls.append(f"remove:{container_id}")

    runner = _DockerEphemeralSignInRunner(_FakeManager())  # type: ignore[arg-type]
    with pytest.raises(RuntimeError, match="boom on start"):
        runner.start(session_id="s1", runtime_id="grok", runtime_version=None, rows=24, cols=80)
    assert calls == ["create", "start", "remove:cid_created"]


def test_host_ephemeral_sign_in_refuses_create_when_stopping() -> None:
    runner = _FakeRunner(wait_for_input=True)
    manager = EphemeralSignInManager(runner=runner, max_sessions=2)
    manager.close()
    with pytest.raises(Exception) as exc_info:
        manager.create(runtime_id="grok")
    assert getattr(exc_info.value, "status_code", None) == 503
    assert runner.created == []


def test_pre_task_registry_reserve_blocks_concurrent_overflow() -> None:
    from cloud_agent.api._pre_task_sign_in import PreTaskSignInRegistry

    registry = PreTaskSignInRegistry(max_per_user=1, max_total=4)
    with registry.reserve("user-alice"):
        with pytest.raises(Exception) as exc_info, registry.reserve("user-alice"):
            pass
        assert getattr(exc_info.value, "status_code", None) == 429
    # Slot is released after the reservation exits without put().
    with registry.reserve("user-alice"):
        pass


def test_control_plane_pre_task_sign_in_lifecycle(monkeypatch: pytest.MonkeyPatch) -> None:
    PRE_TASK_SIGN_INS.clear()
    monkeypatch.setenv(
        "AGENT_SETTINGS_ENCRYPTION_KEY", "pre-task-sign-in-test-settings-key-over-32-bytes"
    )
    monkeypatch.setattr(settings, "_values", None)
    monkeypatch.setattr(settings, "_revision", -1)
    settings.apply_settings(
        1,
        settings.encode_changes(
            {
                enabled_key("grok"): True,
                "source_control_encryption_key": "test-secret-key-for-pre-task-login-over-32",
            }
        ),
    )

    stored: list[dict[str, Any]] = []
    held: dict[str, str] = {}
    holds: list[str] = []
    full = {"host-0"}

    class _FakeSubRepo:
        async def keep_owner_login(self, **kwargs: Any) -> str:
            stored.append(kwargs)
            return "kept"

        async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
            return [{"runtime": row["runtime"]} for row in stored if row["user_id"] == user_id]

        async def forget_login(self, *, user_id: str, runtime: str) -> bool:
            return False

        async def hold_sign_in_slot(self, *, slot_id: str, host: str, max_s: float) -> bool:
            # Longer than the host gives the sandbox, which starts after this.
            assert max_s > SIGN_IN_SANDBOX_MAX_S
            if host in full:
                return False
            held[slot_id] = host
            holds.append(host)
            return True

        async def release_sign_in_slot(self, *, slot_id: str) -> None:
            del held[slot_id]

    class _FakeHostPool:
        async def runner_pool(
            self,
        ) -> tuple[list[dict[str, Any]], str | None, dict[str, str], set[str]]:
            return (
                # As the store answers with nothing pinned.
                [{**_pool_host(name), "is_active": False} for name in ("host-0", "host-1")],
                None,
                {},
                set(),
            )

    class _FakeStore:
        subscription_logins = _FakeSubRepo()
        host_pool = _FakeHostPool()

    class _FakeManagerClient(AnswersCalls):
        def __init__(self) -> None:
            self.deleted: list[str] = []
            self.inputs: list[tuple[str, str]] = []
            self.refusal: SandboxManagerError | None = None
            self.refusals = 100

        @answers(START_SIGN_IN)
        async def start(self, _asked: Asked) -> dict[str, Any]:
            if self.refusal is not None and self.refusals > 0:
                self.refusals -= 1
                raise self.refusal
            return {**terminal(id="sgn_test1"), "runtime_id": "grok"}

        @answers(TYPE_INTO_SIGN_IN)
        async def type(self, asked: Asked) -> dict[str, Any]:
            session_id = asked.path["session_id"]
            self.inputs.append((session_id, asked.request.data))
            return terminal(id=session_id)

        @answers(HARVEST_SIGN_IN)
        async def harvest(self, _asked: Asked) -> dict[str, Any]:
            raw = json.dumps({"token": "grok-secret"}).encode("utf-8")
            return {
                "changed": True,
                "content": base64.b64encode(raw).decode("ascii"),
                "digest": login_digest(raw),
            }

        @answers(CANCEL_SIGN_IN)
        async def cancel(self, asked: Asked) -> dict[str, Any]:
            session_id = asked.path["session_id"]
            self.deleted.append(session_id)
            return {"id": session_id, "state": "closed"}

    fake_manager = _FakeManagerClient()
    monkeypatch.setattr(kept_logins_api, "sandbox_manager_for_host", lambda _host: fake_manager)

    current_user = {"user_id": "user-alice"}
    app = FastAPI()
    app.include_router(kept_logins_api.router)
    app.dependency_overrides[require_agent_owner] = lambda: current_user
    app.dependency_overrides[get_storage] = lambda: _FakeStore()

    with TestClient(app) as client:
        # Non-keepable agents (Claude Code, Antigravity) are refused with 404.
        assert (
            client.post("/v1/agent/subscription-logins/claude-code/sign-in", json={}).status_code
            == 404
        )
        assert (
            client.post("/v1/agent/subscription-logins/antigravity/sign-in", json={}).status_code
            == 404
        )

        started = client.post(
            "/v1/agent/subscription-logins/grok/sign-in",
            json={"rows": 24, "cols": 80},
        )
        assert started.status_code == 200
        session_id = started.json()["id"]
        assert session_id == "sgn_test1"
        # It counts on the host that had room.
        assert list(held.values()) == ["host-1"]

        # Another owner cannot touch Alice's session.
        current_user["user_id"] = "user-bob"
        assert (
            client.post(
                f"/v1/agent/subscription-logins/grok/sign-in/{session_id}/complete"
            ).status_code
            == 404
        )
        current_user["user_id"] = "user-alice"

        # Complete harvests and saves encrypted login with job_id=None.
        completed = client.post(f"/v1/agent/subscription-logins/grok/sign-in/{session_id}/complete")
        assert completed.status_code == 200
        assert completed.json() == {"kept": True}
        assert held == {}
        assert len(stored) == 1
        assert stored[0]["job_id"] is None
        assert stored[0]["user_id"] == "user-alice"
        assert stored[0]["runtime"] == "grok"

        # Listing kept sign-ins now includes grok.
        listed = client.get("/v1/agent/subscription-logins")
        assert listed.status_code == 200
        assert [item["runtime"] for item in listed.json()["kept"]] == ["grok"]

        # A cancelled one gives its slot back, and so does one the host refused.
        sign_in = "/v1/agent/subscription-logins/grok/sign-in"
        assert client.post(sign_in, json={}).status_code == 200 and len(held) == 1
        assert client.delete(f"{sign_in}/sgn_test1").status_code == 204 and held == {}
        fake_manager.refusal = SandboxManagerError(429, "Too many sign-ins.")
        assert client.post(sign_in, json={}).status_code == 429 and held == {}

        # A host that did not answer may still start it: the slot stays until it expires.
        fake_manager.refusal = SandboxManagerError(503, "No answer.", answered=False)
        assert client.post(sign_in, json={}).status_code == 503 and len(held) == 1

        # One that was never reached started nothing, however often it is tried.
        held.clear()
        fake_manager.refusal.__cause__ = httpx.ConnectError("refused")
        assert client.post(sign_in, json={}).status_code == 503 and held == {}

        # Another host is tried when this one has trouble of its own, and only then.
        full.clear()
        for refusal, tried, status in (
            (SandboxManagerError(429, "Too many sign-ins."), ["host-0", "host-1"], 200),
            (fake_manager.refusal, ["host-0", "host-1"], 200),
            (SandboxManagerError(422, "Not this agent."), ["host-0"], 503),
            (SandboxManagerError(503, "No answer.", answered=False), ["host-0"], 503),
        ):
            held.clear()
            holds.clear()
            fake_manager.refusal, fake_manager.refusals = refusal, 1
            assert client.post(sign_in, json={}).status_code == status
            assert holds == tried
            PRE_TASK_SIGN_INS.clear()
        fake_manager.refusal = None

        # With every host full, nothing starts.
        full.add("host-0")
        held.clear()
        full.add("host-1")
        refused = client.post(sign_in, json={})
        assert refused.status_code == 503 and held == {}
        assert "busy" in refused.text
    PRE_TASK_SIGN_INS.clear()
