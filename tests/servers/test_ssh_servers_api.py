"""SSH servers are registered, checked and selected only by their owner."""

from __future__ import annotations

import copy
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from tests.support.owners import SESSIONS, use_session_secret
from tests.support.ssh_keys import host_key, parses_as_ed25519

from cloud_agent.api import ssh_servers as api
from cloud_agent.api.deps import get_owner_directory, get_storage
from cloud_agent.api.errors import install_domain_errors
from cloud_agent.application.integrations.ssh_servers import CheckFailed, ssh_key_cipher
from cloud_agent.domain.agent_access import AgentAccess
from cloud_agent.domain.ssh_servers import (
    CHECK_EVENTS,
    SshServerConflict,
    SshServerUnavailable,
)

PATH = "/v1/agent/ssh-servers"
_HOST_KEY = host_key()
_SCAN = [{"type": "ssh-ed25519", "key": _HOST_KEY, "fingerprint": "SHA256:abcdefgh"}]


class FakeSshServers:
    """The port, in memory."""

    def __init__(self) -> None:
        self.rows: dict[str, dict[str, Any]] = {}
        self.events: list[dict[str, Any]] = []
        self.bindings: dict[str, dict[str, bool]] = {}
        self.threads = {"athr_mine": "owner-1", "athr_theirs": "owner-2"}

    def _event(self, user_id, server_id, kind, thread_id=None, detail=None):
        self.events.append(
            {
                "user_id": user_id,
                "server_id": server_id,
                "kind": kind,
                "thread_id": thread_id,
                "detail": detail or {},
            }
        )

    def _live(self, user_id, server_id):
        row = self.rows.get(server_id)
        if row is None or row["user_id"] != user_id or row["archived_at"] is not None:
            return None
        return row

    async def create_ssh_server(self, *, user_id, values):
        if any(
            row["user_id"] == user_id and row["name"] == values["name"] and not row["archived_at"]
            for row in self.rows.values()
        ):
            raise SshServerConflict(values["name"])
        now = datetime.now(UTC)
        row = {
            "user_id": user_id,
            "pinned_ipv4": None,
            "host_key_type": None,
            "host_key": None,
            "scanned_ipv4": None,
            "scanned_host_keys": None,
            "pending_public_key": None,
            "pending_private_key_ciphertext": None,
            "status": "pending",
            "last_check_at": None,
            "last_check_error": None,
            "revision": 1,
            "created_at": now,
            "updated_at": now,
            "archived_at": None,
            **values,
        }
        self.rows[values["id"]] = row
        self._event(user_id, values["id"], "created")
        return copy.deepcopy(row)

    async def list_ssh_servers(self, *, user_id):
        return [
            copy.deepcopy(row)
            for row in self.rows.values()
            if row["user_id"] == user_id and row["archived_at"] is None
        ]

    async def get_ssh_server(self, *, user_id, server_id):
        row = self._live(user_id, server_id)
        return None if row is None else copy.deepcopy(row)

    async def update_ssh_server(self, *, user_id, server_id, revision, values, event, detail=None):
        row = self._live(user_id, server_id)
        if row is None or row["revision"] != revision:
            return None
        if "name" in values and any(
            other is not row and other["user_id"] == user_id and other["name"] == values["name"]
            for other in self.rows.values()
        ):
            raise SshServerConflict(values["name"])
        row.update(values)
        row["revision"] += 1
        self._event(user_id, server_id, event, detail=detail)
        return copy.deepcopy(row)

    async def archive_ssh_server(self, *, user_id, server_id):
        row = self._live(user_id, server_id)
        if row is None:
            return None
        row.update(
            archived_at=datetime.now(UTC),
            status="pending",
            private_key_ciphertext=None,
            pending_public_key=None,
            pending_private_key_ciphertext=None,
        )
        self._event(user_id, server_id, "archived")
        return copy.deepcopy(row)

    async def reserve_ssh_check(self, *, user_id, server_id, step, limit, seconds):
        used = sum(
            1
            for event in self.events
            if event["user_id"] == user_id and event["kind"] in CHECK_EVENTS
        )
        if used >= limit:
            return None
        self._event(
            user_id, server_id, "check_failed", detail={"step": step, "error": "unfinished"}
        )
        return len(self.events) - 1

    async def finish_ssh_check(self, *, check_id, kind, detail):
        assert kind in CHECK_EVENTS
        assert self.events[check_id]["detail"]["error"] == "unfinished"
        self.events[check_id].update(kind=kind, detail=detail)

    async def list_thread_ssh_bindings(self, *, user_id, thread_id):
        if self.threads.get(thread_id) != user_id:
            return None
        return [
            {
                "server_id": server_id,
                "enabled": enabled,
                "name": self.rows[server_id]["name"],
                "status": self.rows[server_id]["status"],
            }
            for server_id, enabled in self.bindings.get(thread_id, {}).items()
            if self.rows[server_id]["archived_at"] is None
        ]

    async def replace_thread_ssh_bindings(self, *, user_id, thread_id, server_ids):
        if self.threads.get(thread_id) != user_id:
            return None
        current = self.bindings.get(thread_id, {})
        refused = [
            server_id
            for server_id in server_ids
            if (row := self._live(user_id, server_id)) is None
            or (row["status"] != "ready" and not current.get(server_id))
        ]
        if refused:
            raise SshServerUnavailable(refused)
        current = self.bindings.setdefault(thread_id, {})
        for server_id in current:
            current[server_id] = server_id in server_ids
        for server_id in server_ids:
            current[server_id] = True
        return await self.list_thread_ssh_bindings(user_id=user_id, thread_id=thread_id)


@pytest.fixture()
def repository() -> FakeSshServers:
    return FakeSshServers()


@pytest.fixture()
def pushes(monkeypatch) -> list[dict[str, Any]]:
    seen: list[dict[str, Any]] = []

    async def push(store, **kwargs):
        seen.append(kwargs)

    monkeypatch.setattr(api, "push_ssh_access", push)
    return seen


@pytest.fixture()
def app(monkeypatch, repository, pushes):
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "ssh-test-encryption-key")
    api._check_locks.clear()
    application = FastAPI()
    application.include_router(api.router)
    install_domain_errors(application)

    class Gateway:
        async def agent_access(self, owner):
            return AgentAccess(allowed=True, permissions=["agent.use"])

    application.dependency_overrides[get_owner_directory] = Gateway
    application.dependency_overrides[get_storage] = lambda: SimpleNamespace(
        local_accounts=SESSIONS, ssh_servers=repository, host_pool=object()
    )
    return application


def headers(user_id: str = "owner-1") -> dict[str, str]:
    return {"Authorization": f"Bearer {SESSIONS.sign_in(user_id)}"}


def client(app) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="https://agent.example"
    )


def _checks(monkeypatch, *, scan=None, login=None, resolve="93.184.216.34") -> list[dict]:
    """Replace the network checks; return the logins attempted."""
    logins: list[dict] = []

    async def fake_resolve(address):
        if isinstance(resolve, Exception):
            raise resolve
        return resolve

    async def fake_scan(ipv4, port):
        if isinstance(scan, Exception):
            raise scan
        return scan if scan is not None else copy.deepcopy(_SCAN)

    async def fake_login(**kwargs):
        logins.append(kwargs)
        if login is not None:
            raise login

    monkeypatch.setattr(api, "resolve_public_ipv4", fake_resolve)
    monkeypatch.setattr(api, "scan_host_keys", fake_scan)
    monkeypatch.setattr(api, "check_login", fake_login)
    return logins


async def _create(http, **fields) -> dict[str, Any]:
    body = {"name": "gpu", "address": "gpu.example.org", "username": "ubuntu", **fields}
    response = await http.post(PATH, json=body, headers=headers())
    assert response.status_code == 201, response.text
    return response.json()


async def _ready(http, monkeypatch) -> dict[str, Any]:
    server = await _create(http)
    _checks(monkeypatch)
    scanned = await http.post(
        f"{PATH}/{server['id']}/scan", json={"revision": server["revision"]}, headers=headers()
    )
    assert scanned.status_code == 200, scanned.text
    verified = await http.post(
        f"{PATH}/{server['id']}/verify",
        json={"revision": scanned.json()["revision"], "fingerprint": "SHA256:abcdefgh"},
        headers=headers(),
    )
    assert verified.status_code == 200, verified.text
    return verified.json()


async def test_a_new_server_shows_its_public_key_and_never_the_private_one(app, repository):
    async with client(app) as http:
        server = await _create(http, description="A100 box")
        listed = await http.get(PATH, headers=headers())

    assert server["status"] == "pending"
    assert server["public_key"].startswith("ssh-ed25519 ")
    assert server["public_key"].endswith(f"cloud-agent:gpu-{server['id'][:8]}")
    assert server["public_key"] in server["install_command"]
    assert "authorized_keys" in server["install_command"]
    stored = repository.rows[server["id"]]
    private = ssh_key_cipher().decrypt(stored["private_key_ciphertext"])
    assert parses_as_ed25519(private)
    assert "PRIVATE KEY" not in listed.text and "ciphertext" not in listed.text
    assert listed.headers["cache-control"] == "no-store"
    assert listed.json() == {"configured": True, "servers": [server]}


@pytest.mark.parametrize(
    "fields",
    [
        {"name": "github.com"},
        {"address": "2001:db8::1"},
        {"username": "-oProxyCommand=x"},
        {"description": "line one\nline two"},
        {"port": 0},
    ],
)
async def test_values_that_could_change_the_ssh_configuration_are_refused(app, fields):
    body = {"name": "gpu", "address": "gpu.example.org", "username": "ubuntu", **fields}
    async with client(app) as http:
        response = await http.post(PATH, json=body, headers=headers())
    assert response.status_code == 422


@pytest.mark.parametrize("address", ["10.0.0.5", "169.254.169.254", "100.64.0.1"])
async def test_an_address_no_sandbox_can_reach_is_refused_when_saved(app, address):
    # Before, these saved and were refused only when the host key was read.
    body = {"name": "gpu", "address": address, "username": "ubuntu"}
    async with client(app) as http:
        response = await http.post(PATH, json=body, headers=headers())
    assert response.status_code == 422
    assert "Only public IPv4 addresses can be reached from a sandbox" in response.text


async def test_an_address_in_the_deployments_protected_ranges_is_refused_when_saved(
    app, monkeypatch
):
    # The first check refuses these ranges too, so saving one only put off the refusal.
    monkeypatch.setenv("AGENT_EGRESS_PROTECTED_CIDRS", "93.184.216.0/24")
    body = {"name": "gpu", "address": "93.184.216.34", "username": "ubuntu"}
    async with client(app) as http:
        response = await http.post(PATH, json=body, headers=headers())
    assert response.status_code == 422
    assert "Only public IPv4 addresses can be reached from a sandbox" in response.text


#: What an owner is told for an address that ends in a number but is not
#: written as an IPv4 address is. It names no example address: 203.0.113.7,
#: like every documentation address, is one this field refuses.
_HOW_TO_WRITE_AN_ADDRESS = (
    "Value error, Write an IPv4 address as four decimal numbers from 0 to 255 with no "
    "leading zeros; a host name cannot end in a number"
)


@pytest.mark.parametrize(
    "address",
    [
        "127.1",
        "0177.0.0.1",
        "0x7f.0.0.1",
        "2130706433",
        "127.1.",
        # Four numbers, one with a leading zero, which a resolver reads as
        # octal (010.0.0.5 is 8.0.0.5), or past 255: told the same as the
        # others, however wide the part.
        "010.0.0.5",
        "1.2.3.256",
    ],
)
async def test_an_ipv4_address_not_written_as_four_numbers_is_refused(app, address):
    # Before, these saved as host names, and only the check refused them, once
    # the resolver had read them as the IPv4 addresses they are.
    async with client(app) as http:
        server = await _create(http, name="lab")
        created = await http.post(
            PATH, json={"name": "gpu", "address": address, "username": "u"}, headers=headers()
        )
        changed = await http.patch(
            f"{PATH}/{server['id']}",
            json={"revision": server["revision"], "address": address},
            headers=headers(),
        )
    for response in (created, changed):
        assert response.status_code == 422, response.text
        # Whoever typed one did enter an IPv4 address: say how to write it.
        [refusal] = response.json()["detail"]
        assert refusal["loc"] == ["body", "address"]
        assert refusal["type"] == "value_error"
        assert refusal["msg"] == _HOW_TO_WRITE_AN_ADDRESS


@pytest.mark.parametrize("address", ["example.127", "1.2.3.4.5"])
async def test_a_name_that_ends_in_a_number_is_told_what_a_host_name_cannot_do(app, address):
    # No resolver reads these as an address, so the words must also fit a
    # mistyped host name, not only an address written in shorthand.
    async with client(app) as http:
        response = await http.post(
            PATH, json={"name": "gpu", "address": address, "username": "u"}, headers=headers()
        )
    assert response.status_code == 422, response.text
    [refusal] = response.json()["detail"]
    assert refusal["loc"] == ["body", "address"]
    assert refusal["type"] == "value_error"
    assert refusal["msg"] == _HOW_TO_WRITE_AN_ADDRESS


async def test_a_public_address_and_a_host_name_still_save(app):
    async with client(app) as http:
        for name, address in (
            ("gpu", "93.184.216.34"),
            ("lab", "lab.example.org"),
            ("dns", "8.8.8.8"),
            # A number may begin a name; only its last label decides.
            ("ntp", "0.pool.ntp.org"),
            ("hex", "0x7f.example.org"),
            ("web", "1e100.net"),
            # Hex is a number only with its 0x,
            ("box", "a9fea9fe"),
            # and only with a digit after it: glibc's inet_aton refuses a bare
            # 0x, so this is a name to resolve.
            ("odd", "127.0x"),
        ):
            response = await http.post(
                PATH, json={"name": name, "address": address, "username": "u"}, headers=headers()
            )
            assert response.status_code == 201, response.text
            assert response.json()["address"] == address


async def test_names_are_unique_per_owner_not_per_deployment(app):
    async with client(app) as http:
        await _create(http)
        taken = await http.post(
            PATH,
            json={"name": "gpu", "address": "1.2.3.4", "username": "u"},
            headers=headers(),
        )
        other = await http.post(
            PATH,
            json={"name": "gpu", "address": "1.2.3.4", "username": "u"},
            headers=headers("owner-2"),
        )
    assert taken.status_code == 409
    assert taken.json()["detail"]["error"]["type"] == "ssh_server_name_taken"
    assert other.status_code == 201


async def test_another_owner_cannot_see_or_touch_a_server(app):
    async with client(app) as http:
        server = await _create(http)
        sid = server["id"]
        listed = await http.get(PATH, headers=headers("owner-2"))
        changed = await http.patch(
            f"{PATH}/{sid}", json={"revision": 1, "name": "mine"}, headers=headers("owner-2")
        )
        deleted = await http.delete(f"{PATH}/{sid}", headers=headers("owner-2"))
    assert listed.json()["servers"] == []
    assert changed.status_code == 404
    assert deleted.status_code == 404


async def test_a_check_pins_the_confirmed_key_and_address_and_pushes(
    app, monkeypatch, repository, pushes
):
    async with client(app) as http:
        server = await _create(http)
        logins = _checks(monkeypatch)
        scanned = await http.post(
            f"{PATH}/{server['id']}/scan", json={"revision": 1}, headers=headers()
        )
        assert scanned.json()["scan"] == {
            "address": "93.184.216.34",
            "host_keys": [{"type": "ssh-ed25519", "fingerprint": "SHA256:abcdefgh"}],
        }
        assert scanned.json()["status"] == "pending"
        unknown = await http.post(
            f"{PATH}/{server['id']}/verify",
            json={"revision": scanned.json()["revision"], "fingerprint": "SHA256:somethingelse"},
            headers=headers(),
        )
        verified = await http.post(
            f"{PATH}/{server['id']}/verify",
            json={"revision": scanned.json()["revision"], "fingerprint": "SHA256:abcdefgh"},
            headers=headers(),
        )

    assert unknown.status_code == 422
    body = verified.json()
    assert body["status"] == "ready"
    assert body["pinned_address"] == "93.184.216.34"
    assert body["host_key"]["type"] == "ssh-ed25519"
    assert body["scan"] is None
    (login,) = logins
    assert login["ipv4"] == "93.184.216.34" and login["host_key"] == _HOST_KEY
    assert parses_as_ed25519(login["private_key"])
    assert pushes == [{"server_id": server["id"]}]
    kinds = [event["kind"] for event in repository.events]
    assert "scanned" in kinds and "verified" in kinds
    assert "check_failed" not in kinds


async def test_a_failed_check_is_recorded_and_explained_without_the_remotes_output(
    app, monkeypatch, repository
):
    async with client(app) as http:
        server = await _create(http)
        _checks(monkeypatch, resolve=CheckFailed("not_public"))
        refused = await http.post(
            f"{PATH}/{server['id']}/scan", json={"revision": 1}, headers=headers()
        )
        listed = await http.get(PATH, headers=headers())

    assert refused.status_code == 422
    assert refused.json()["detail"]["error"]["type"] == "ssh_check_not_public"
    (shown,) = listed.json()["servers"]
    assert shown["last_check_error"] == "not_public"
    assert "public IPv4" in shown["last_check_message"]
    assert [event["kind"] for event in repository.events].count("check_failed") == 1


@pytest.mark.parametrize("step", ["scan", "login"])
async def test_a_check_that_fails_after_an_edit_leaves_the_edited_server_alone(
    app, monkeypatch, repository, step
):
    async with client(app) as http:
        server = await _create(http)
        sid = server["id"]
        path, body = f"{PATH}/{sid}/scan", {"revision": server["revision"]}
        _checks(monkeypatch)
        if step == "login":
            scanned = await http.post(path, json=body, headers=headers())
            path = f"{PATH}/{sid}/verify"
            body = {"revision": scanned.json()["revision"], "fingerprint": "SHA256:abcdefgh"}
        edited: list[dict[str, Any]] = []

        async def edit_then_fail(*_args, **_kwargs):
            answer = await http.patch(
                f"{PATH}/{sid}",
                json={"revision": body["revision"], "address": "corrected.example.org"},
                headers=headers(),
            )
            assert answer.status_code == 200, answer.text
            edited.append(answer.json())
            raise CheckFailed("timeout")

        monkeypatch.setattr(
            api, "scan_host_keys" if step == "scan" else "check_login", edit_then_fail
        )
        failed = await http.post(path, json=body, headers=headers())
        listed = await http.get(PATH, headers=headers())

    assert failed.status_code == 422
    assert failed.json()["detail"]["error"]["type"] == "ssh_check_timeout"
    assert listed.json()["servers"] == edited
    (check,) = [event for event in repository.events if event["kind"] == "check_failed"]
    assert check["detail"] == {"step": step, "error": "timeout"}


async def test_checks_are_limited_per_owner_per_hour(app, monkeypatch, repository):
    async with client(app) as http:
        server = await _create(http)
        _checks(monkeypatch)
        for _ in range(api.CHECKS_PER_HOUR):
            repository._event("owner-1", server["id"], "scanned")
        limited = await http.post(
            f"{PATH}/{server['id']}/scan", json={"revision": 1}, headers=headers()
        )
        await _create(http, name="other")
        elsewhere = await http.get(PATH, headers=headers("owner-2"))
    assert limited.status_code == 429
    assert limited.json()["detail"]["error"]["type"] == "ssh_check_limit"
    assert elsewhere.status_code == 200


@pytest.mark.parametrize("step", ["scan", "login"])
async def test_a_check_is_counted_before_it_dials_however_it_ends(
    app, monkeypatch, repository, step
):
    async with client(app) as http:
        server = await _create(http)
        _checks(monkeypatch)
        sid, revision = server["id"], server["revision"]
        path, body = f"{PATH}/{sid}/scan", {"revision": revision}
        if step == "login":
            scanned = await http.post(path, json=body, headers=headers())
            path = f"{PATH}/{sid}/verify"
            body = {
                "revision": scanned.json()["revision"],
                "fingerprint": "SHA256:abcdefgh",
            }
        before = len(repository.events)
        # Ends the way a request cut off does: with nothing said about the server.
        cut = RuntimeError("cut off")
        _checks(monkeypatch, **{"scan" if step == "scan" else "login": cut})
        with pytest.raises(RuntimeError, match="cut off"):
            await http.post(path, json=body, headers=headers())
        (event,) = repository.events[before:]
        assert event["kind"] == "check_failed"
        assert event["detail"] == {"step": step, "error": "unfinished"}

        while len(repository.events) < before + api.CHECKS_PER_HOUR:
            repository._event("owner-1", sid, "verified")
        dialled = _checks(monkeypatch)
        limited = await http.post(path, json=body, headers=headers())
    assert limited.status_code == 429
    assert limited.json()["detail"]["error"]["type"] == "ssh_check_limit"
    assert dialled == []


async def test_changing_how_to_reach_a_server_sends_it_back_to_checking(app, monkeypatch, pushes):
    async with client(app) as http:
        ready = await _ready(http, monkeypatch)
        renamed = await http.patch(
            f"{PATH}/{ready['id']}",
            json={"revision": ready["revision"], "description": "now with notes"},
            headers=headers(),
        )
        moved = await http.patch(
            f"{PATH}/{ready['id']}",
            json={"revision": renamed.json()["revision"], "port": 2222},
            headers=headers(),
        )
        stale = await http.patch(
            f"{PATH}/{ready['id']}",
            json={"revision": ready["revision"], "name": "late"},
            headers=headers(),
        )
    assert renamed.json()["status"] == "ready"
    body = moved.json()
    assert (body["status"], body["port"], body["pinned_address"], body["host_key"]) == (
        "pending",
        2222,
        None,
        None,
    )
    assert stale.status_code == 409
    assert pushes[-1] == {"server_id": ready["id"]}


async def test_a_rotated_key_replaces_the_old_one_only_after_it_logs_in(
    app, monkeypatch, repository
):
    async with client(app) as http:
        ready = await _ready(http, monkeypatch)
        old_public = ready["public_key"]
        rotating = await http.post(
            f"{PATH}/{ready['id']}/rotate-key",
            json={"revision": ready["revision"]},
            headers=headers(),
        )
        body = rotating.json()
        assert body["public_key"] == old_public
        assert body["pending_public_key"] not in (None, old_public)
        new_public = body["pending_public_key"]
        logins = _checks(monkeypatch, login=CheckFailed("auth_failed"))
        failed = await http.post(
            f"{PATH}/{ready['id']}/verify",
            json={"revision": body["revision"], "fingerprint": ready["host_key"]["fingerprint"]},
            headers=headers(),
        )
        assert failed.status_code == 422
        current = (await http.get(PATH, headers=headers())).json()["servers"][0]
        assert current["public_key"] == old_public and current["status"] == "ready"
        logins = _checks(monkeypatch)
        promoted = await http.post(
            f"{PATH}/{ready['id']}/verify",
            json={"revision": current["revision"], "fingerprint": ready["host_key"]["fingerprint"]},
            headers=headers(),
        )
    assert promoted.status_code == 200, promoted.text
    assert promoted.json()["public_key"] == new_public
    assert promoted.json()["pending_public_key"] is None
    (login,) = logins
    stored = repository.rows[ready["id"]]
    assert login["private_key"] == ssh_key_cipher().decrypt(stored["private_key_ciphertext"])


async def test_deleting_erases_the_key_and_cuts_access_at_once(
    app, monkeypatch, repository, pushes
):
    async with client(app) as http:
        ready = await _ready(http, monkeypatch)
        deleted = await http.delete(f"{PATH}/{ready['id']}", headers=headers())
        listed = await http.get(PATH, headers=headers())
    assert deleted.status_code == 204
    assert listed.json()["servers"] == []
    assert repository.rows[ready["id"]]["private_key_ciphertext"] is None
    assert pushes[-1] == {"server_id": ready["id"]}


async def test_a_chat_selects_only_its_owners_ready_servers(app, monkeypatch, repository, pushes):
    async with client(app) as http:
        ready = await _ready(http, monkeypatch)
        pending = await _create(http, name="lab")
        chosen = await http.put(
            f"{PATH}/threads/athr_mine/bindings",
            json={"server_ids": [ready["id"]]},
            headers=headers(),
        )
        refused = await http.put(
            f"{PATH}/threads/athr_mine/bindings",
            json={"server_ids": [pending["id"]]},
            headers=headers(),
        )
        foreign = await http.put(
            f"{PATH}/threads/athr_theirs/bindings",
            json={"server_ids": [ready["id"]]},
            headers=headers(),
        )
        malformed = await http.put(
            f"{PATH}/threads/athr_mine/bindings",
            json={"server_ids": ["not-a-uuid"]},
            headers=headers(),
        )
        cleared = await http.put(
            f"{PATH}/threads/athr_mine/bindings", json={"server_ids": []}, headers=headers()
        )
        listed = await http.get(f"{PATH}/threads/athr_mine/bindings", headers=headers())

    assert chosen.json() == {
        "bindings": [{"server_id": ready["id"], "name": "gpu", "status": "ready", "enabled": True}]
    }
    assert refused.status_code == 422
    assert foreign.status_code == 404
    assert malformed.status_code == 422
    assert cleared.json()["bindings"][0]["enabled"] is False
    assert listed.json() == cleared.json()
    assert pushes.count({"thread_ids": ["athr_mine"]}) == 2


async def test_without_an_encryption_key_servers_cannot_be_added(app, monkeypatch):
    monkeypatch.delenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY")
    async with client(app) as http:
        listed = await http.get(PATH, headers=headers())
        created = await http.post(
            PATH,
            json={"name": "gpu", "address": "1.2.3.4", "username": "u"},
            headers=headers(),
        )
    assert listed.json() == {"configured": False, "servers": []}
    assert created.status_code == 503
