"""Unit tests for disposable pre-task subscription sign-in (host + control plane)."""

from __future__ import annotations

import base64
import json
import queue
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from cloud_agent import settings
from cloud_agent.api import kept_logins as kept_logins_api
from cloud_agent.api._owner_auth import require_agent_owner
from cloud_agent.api._pre_task_sign_in import PRE_TASK_SIGN_INS
from cloud_agent.api.deps import get_storage
from cloud_agent.application.kept_logins import choose_sign_in_host
from cloud_agent.domain.subscriptions import enabled_key
from cloud_agent_host.container.sandbox import ProcessBackend, TerminalProcess
from cloud_agent_host.ephemeral_sign_in import EphemeralSignInManager
from cloud_agent_host.kept_logins import KeptLoginCopy
from cloud_agent_host.sandbox_manager import create_app as create_sandbox_manager_app
from cloud_agent_shared.kept_logins import login_digest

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


class _StubSupervisor:
    def start(self) -> None:
        return None

    def close(self) -> None:
        return None

    def refuse_deleted(self, _predicate: Any) -> None:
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

        harvested = client.post(
            f"/subscription-sign-ins/{session_id}/harvest",
            headers=headers,
        )
        assert harvested.status_code == 200
        payload = harvested.json()
        assert payload["changed"] is True
        assert base64.b64decode(payload["content"]) == b'{"access_token":"tok_123"}'
        assert runner.created[0][1].cleaned is True

        # Session is gone once harvested.
        again = client.post(
            f"/subscription-sign-ins/{session_id}/harvest",
            headers=headers,
        )
        assert again.status_code == 404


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


def test_choose_sign_in_host_prefers_active_host_with_runtime() -> None:
    hosts = [
        {
            "host": "host-offline",
            "status": "offline",
            "sandbox_manager_url": "http://10.0.0.1:8001",
            "runtime_versions_available": {"grok": ["1.0.92"]},
            "is_active": True,
        },
        {
            "host": "host-a",
            "status": "online",
            "sandbox_manager_url": "http://10.0.0.2:8001",
            "runtime_versions_available": {"grok": ["1.0.92", "1.0.95"]},
            "is_active": False,
        },
        {
            "host": "host-b",
            "status": "online",
            "sandbox_manager_url": "http://10.0.0.3:8001",
            "runtime_versions_available": {"grok": ["1.0.92", "1.0.95"]},
            "is_active": True,
        },
    ]
    chosen = choose_sign_in_host(hosts, runtime="grok", selected_version="1.0.95")
    assert chosen is not None
    assert chosen[0]["host"] == "host-b"
    assert chosen[1] == "1.0.95"

    # Draining / inactive hosts are excluded even when online.
    assert choose_sign_in_host([hosts[1]], runtime="grok", selected_version="1.0.95") is None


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
            def version_stamp() -> dict[str, Any]:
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

    class _FakeSubRepo:
        async def keep_owner_login(self, **kwargs: Any) -> str:
            stored.append(kwargs)
            return "kept"

        async def list_kept_logins(self, *, user_id: str) -> list[dict[str, Any]]:
            return [{"runtime": row["runtime"]} for row in stored if row["user_id"] == user_id]

        async def forget_login(self, *, user_id: str, runtime: str) -> bool:
            return False

        async def upsert_snapshot(self, **_kwargs: Any) -> None:
            return None

        async def record_job_snapshot(self, **_kwargs: Any) -> bool:
            return True

        async def record_job_rate_limit(self, **_kwargs: Any) -> bool:
            return True

        async def list_snapshots(self, *, user_id: str) -> list[dict[str, Any]]:
            return []

        async def delete_snapshot(self, *, user_id: str, runtime: str) -> bool:
            return False

    class _FakeHostPool:
        async def runner_pool(
            self,
        ) -> tuple[list[dict[str, Any]], str | None, dict[str, str], set[str]]:
            return (
                [
                    {
                        "host": "host-1",
                        "status": "online",
                        "sandbox_manager_url": "http://127.0.0.1:9001",
                        "runtime_versions_available": {"grok": ["1.0.92"]},
                        "is_active": True,
                    }
                ],
                "host-1",
                {},
                set(),
            )

    class _FakeStore:
        subscription_logins = _FakeSubRepo()
        host_pool = _FakeHostPool()

    class _FakeManagerClient:
        def __init__(self) -> None:
            self.deleted: list[str] = []
            self.inputs: list[tuple[str, str]] = []

        async def create_ephemeral_sign_in(self, **_kwargs: Any) -> dict[str, Any]:
            return {"id": "sgn_test1", "state": "running", "rows": 24, "cols": 80, "last_seq": 0}

        async def send_ephemeral_sign_in_input(
            self, session_id: str, *, data_b64: str
        ) -> dict[str, Any]:
            self.inputs.append((session_id, data_b64))
            return {"id": session_id, "state": "running"}

        async def harvest_ephemeral_sign_in(self, session_id: str) -> dict[str, Any]:
            raw = json.dumps({"token": "grok-secret"}).encode("utf-8")
            return {
                "changed": True,
                "content": base64.b64encode(raw).decode("ascii"),
                "digest": login_digest(raw),
            }

        async def delete_ephemeral_sign_in(self, session_id: str) -> dict[str, Any]:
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
        assert len(stored) == 1
        assert stored[0]["job_id"] is None
        assert stored[0]["user_id"] == "user-alice"
        assert stored[0]["runtime"] == "grok"

        # Listing kept sign-ins now includes grok.
        listed = client.get("/v1/agent/subscription-logins")
        assert listed.status_code == 200
        assert [item["runtime"] for item in listed.json()["kept"]] == ["grok"]
    PRE_TASK_SIGN_INS.clear()
