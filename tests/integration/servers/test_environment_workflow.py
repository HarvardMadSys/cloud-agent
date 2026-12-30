"""Real HTTP and Postgres acceptance for reusable environment configuration."""

from __future__ import annotations

from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import pytest
from tests.integration.servers.test_pending_message_queue import (
    _OWNER,
    _claim_body,
    api as api,
)
from tests.support.model_connections import OWNER_ID

from cloud_agent.api import environments
from cloud_agent.domain.projects import resolve_project_repositories
from cloud_agent.schemas.environments import (
    EnvironmentDefault,
    EnvironmentImportPreview,
    EnvironmentList,
    EnvironmentRunView,
    EnvironmentVersions,
    EnvironmentView,
    GlobalEnvironmentView,
    RuntimeRefreshed,
    WorkspaceEnvironmentView,
)

if TYPE_CHECKING:
    import httpx
    from pydantic import BaseModel

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


def _sent(model: type[BaseModel], response: httpx.Response, status: int = 200) -> Any:
    """The body of ``response``, which ``model`` describes: no key it leaves out, none missing."""
    assert response.status_code == status, response.text
    model.model_validate_json(response.content)
    return response.json()


async def test_environment_create_test_bind_rotate_reuse_and_archive_via_http(api, monkeypatch):
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "http-environment-key")
    api.app.include_router(environments.router)
    monkeypatch.setattr(
        "cloud_agent.environments.environment_source.resolve_test_commit",
        AsyncMock(return_value="a" * 40),
    )
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job",
        AsyncMock(return_value=None),
    )
    http = api.client
    response = await http.patch(
        "/v1/agent/environment-globals",
        json={
            "revision": 0,
            "variables": [{"name": "APP_ENV", "value": "global", "secret": False}],
        },
    )
    assert response.status_code == 200, response.text
    body = {
        "name": "Development",
        "repo": "owner/name",
        "revision": 0,
        "setup_script": "npm ci",
        "start_script": "npm run dev &",
        "verify_script": "npm test",
        "actions": [{"id": "test", "name": "Run tests", "command": "npm test", "cwd": "."}],
        "variables": [
            {"name": "TOKEN", "value": "http-secret-one"},
            {"name": "APP_ENV", "value": "local", "secret": False},
        ],
    }
    response = await http.post("/v1/agent/environments", json=body)
    env = _sent(EnvironmentView, response, 201)
    assert "http-secret-one" not in response.text
    assert env["revision"] == 1
    response = await http.post(
        "/v1/agent/environment-runs",
        headers={"Idempotency-Key": "test-key"},
        json={"environment_id": env["id"], "environment_revision": 1, "global_revision": 1},
    )
    test = _sent(EnvironmentRunView, response, 201)
    assert test["state"] == "queued"
    attestation = _claim_body("test-worker")["attestation"]
    response = await http.post(
        "/v1/agent/worker/environment-runs/claim",
        json={"attestation": attestation},
    )
    assert response.status_code == 200, response.text
    leased = response.json()
    assert leased and leased["id"] == test["id"]
    assert not {"sandbox_token", "mcp_token", "github_token"} & leased.keys()
    response = await http.post(
        f"/v1/agent/worker/environment-runs/{test['id']}",
        json={
            "generation": leased["lease_generation"],
            "state": "succeeded",
            "cleanup_complete": True,
            "steps": [{"phase": "setup", "state": "succeeded", "output": "http-secret-one"}],
        },
    )
    assert response.status_code == 200, response.text
    response = await http.get(f"/v1/agent/environment-runs/{test['id']}")
    assert _sent(EnvironmentRunView, response)["state"] == "succeeded"
    assert response.json()["cleanup_complete"] is True
    assert "http-secret-one" not in response.text
    assert "[secret:TOKEN]" in response.text
    first = await api.create(
        "First bound task",
        environment_id=env["id"],
        environment_revision=1,
        global_revision=1,
    )
    path = f"/v1/agent/jobs/{first['id']}/thread/environment"
    original = _sent(WorkspaceEnvironmentView, await http.get(path))
    assert original["revision"] == 1
    assert {v["name"]: v["source"] for v in original["variables"]} == {
        "APP_ENV": "environment",
        "TOKEN": "environment",
    }
    update = {
        **body,
        "revision": 1,
        "setup_script": "npm ci --ignore-scripts",
        "variables": [{"name": "TOKEN", "value": "http-secret-two"}],
    }
    response = await http.patch(f"/v1/agent/environments/{env['id']}", json=update)
    assert response.status_code == 200, response.text
    assert response.json()["revision"] == 2
    # Sent again after a lost answer, it is answered again; another change is refused.
    repeated = await http.patch(f"/v1/agent/environments/{env['id']}", json=update)
    assert (repeated.status_code, repeated.json()["revision"]) == (200, 2)
    stale = await http.patch(
        f"/v1/agent/environments/{env['id']}", json={**update, "setup_script": "make deps"}
    )
    assert stale.status_code == 409
    assert stale.json()["current_revision"] == 2
    bound = (await http.get(path)).json()
    assert bound["binding_id"] == original["binding_id"]
    assert bound["revision"] == 1 and bound["setup_script"] == "npm ci"
    assert bound["has_new_version"] is True
    second = await api.create(
        "New version task", environment_id=env["id"], environment_revision=2, global_revision=1
    )
    newer = await http.get(f"/v1/agent/jobs/{second['id']}/thread/environment")
    assert newer.status_code == 200, newer.text
    assert newer.json()["revision"] == 2
    assert newer.json()["setup_script"] == "npm ci --ignore-scripts"
    assert newer.json()["binding_id"] != original["binding_id"]
    deleted = await http.delete(f"/v1/agent/environments/{env['id']}?revision=2")
    assert deleted.status_code == 204
    assert (await http.get("/v1/agent/environments?repo=owner/name")).json()["environments"] == []
    archived = await http.get(path)
    assert _sent(WorkspaceEnvironmentView, archived)["revision"] == 1
    assert archived.json()["environment_archived"] is True
    assert archived.json()["has_new_version"] is False
    assert "http-secret-one" not in archived.text


async def test_every_chat_that_has_an_install_script_has_it_in_its_environment(api, monkeypatch):
    """A host runs the script of the claim's environment and no other."""
    api.app.include_router(environments.router)
    monkeypatch.setattr(
        "cloud_agent.sandbox_manager.sandbox_manager_routing.sandbox_manager_for_job",
        AsyncMock(return_value=SimpleNamespace(require_reachable=AsyncMock())),
    )
    body = {"name": "Development", "repo": "owner/name", "revision": 0, "setup_script": "npm ci"}
    saved = _sent(EnvironmentView, await api.client.post("/v1/agent/environments", json=body), 201)
    development, none = {"environment_id": saved["id"]}, {"environment_id": None}
    own = {"setup_script": "make deps"}

    async def handed(job: dict[str, Any]) -> str | None:
        """The script a host gets with this turn, which then ends."""
        claim = await api.claim(job["id"])
        assert claim["setup_script"] is None
        ended = await api.client.post(
            f"/v1/agent/worker/jobs/{job['id']}/finish",
            json={"state": "failed", "detail": "ended failed"},
            headers={"Authorization": f"Bearer {claim['worker_token']}"},
        )
        assert ended.status_code == 200, ended.text
        return (claim["environment"] or {}).get("setup_script")

    starts = {
        "nothing chosen": ({}, "npm ci"),
        "an environment": (development, "npm ci"),
        "an environment, its script switched off": ({**development, "setup_script": None}, None),
        "an environment, with another script": ({**development, **own}, "make deps"),
        "no environment": (none, None),
        "no environment, with a script": ({**none, **own}, "make deps"),
        "no repository, with a script": ({"repo": None, "base_sha": None, **own}, "make deps"),
    }
    scripts = {
        name: await handed(await api.create(name, **fields))
        for name, (fields, _script) in starts.items()
    }
    source = await api.create("to fork", **none, **own)
    await api.run(source)
    sent = await api.send((await api.fork(source))["thread_id"], "go on")
    assert sent.status_code == 201, sent.text
    scripts["a fork"] = await handed(sent.json()["job"])

    expected = {name: script for name, (_fields, script) in starts.items()}
    assert scripts == {**expected, "a fork": "make deps"}


async def test_environment_answers_are_what_their_published_models_describe(api, monkeypatch):
    """Each answer validates against the model the API publishes for it, key for key."""
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "http-environment-key")
    api.app.include_router(environments.router)
    monkeypatch.setattr(
        "cloud_agent.environments.environment_source.resolve_test_commit",
        AsyncMock(return_value="a" * 40),
    )
    http = api.client
    unsaved = _sent(GlobalEnvironmentView, await http.get("/v1/agent/environment-globals"))
    assert unsaved["id"] is None and "updated_at" not in unsaved
    variables = [{"name": "REGION", "value": "east", "secret": False, "phase": "runtime"}]
    response = await http.patch(
        "/v1/agent/environment-globals", json={"revision": 0, "variables": variables}
    )
    _sent(EnvironmentView, response)
    _sent(GlobalEnvironmentView, await http.get("/v1/agent/environment-globals"))
    body = {
        "name": "Development",
        "repo": "owner/name",
        "revision": 0,
        "setup_script": "npm ci",
        "actions": [{"id": "test", "name": "Run tests", "command": "npm test", "cwd": "."}],
        "variables": [{"name": "TOKEN", "value": "http-secret-one"}],
    }
    env = _sent(EnvironmentView, await http.post("/v1/agent/environments", json=body), 201)
    _sent(EnvironmentView, await http.get(f"/v1/agent/environments/{env['id']}"))
    chosen = await http.put(
        "/v1/agent/environment-default?repo=owner/name",
        json={"environment_id": env["id"], "revision": 1},
    )
    _sent(EnvironmentDefault, chosen)
    tested = await http.post(
        "/v1/agent/environment-runs",
        json={"environment_id": env["id"], "environment_revision": 1, "global_revision": 1},
    )
    run = _sent(EnvironmentRunView, tested, 201)
    _sent(EnvironmentRunView, await http.post(f"/v1/agent/environment-runs/{run['id']}/cancel"))
    listed = _sent(EnvironmentList, await http.get("/v1/agent/environments?repo=owner/name"))
    assert listed["environments"][0]["is_default"] is True
    assert listed["environments"][0]["latest_test"]["id"] == run["id"]
    imported = {
        "environment_id": env["id"],
        "revision": 1,
        "text": "MODE=fast",
        "ordinary_names": ["MODE"],
    }
    preview = await http.post("/v1/agent/environment-import/preview", json=imported)
    _sent(EnvironmentImportPreview, preview)
    saved = await http.post("/v1/agent/environment-import", json=imported)
    assert _sent(EnvironmentView, saved)["revision"] == 2
    versions = await http.get(f"/v1/agent/environments/{env['id']}/versions")
    assert len(_sent(EnvironmentVersions, versions)["versions"]) == 2
    restored = await http.post(
        f"/v1/agent/environments/{env['id']}/restore", json={"revision": 2, "source_revision": 1}
    )
    _sent(EnvironmentView, restored)
    copied = await http.post(
        f"/v1/agent/environments/{env['id']}/copy",
        json={"revision": 3, "repo": "owner/name", "name": "Copy"},
    )
    _sent(EnvironmentView, copied)
    copy_versions = await http.get(f"/v1/agent/environments/{copied.json()['id']}/versions")
    assert _sent(EnvironmentVersions, copy_versions)["versions"][0]["changes"] == [
        {"operation": "copy"}
    ]
    _sent(EnvironmentVersions, await http.get("/v1/agent/environment-globals/versions"))
    _sent(
        EnvironmentView,
        await http.post(
            "/v1/agent/environment-globals/restore", json={"revision": 1, "source_revision": 1}
        ),
    )
    job = await api.create(
        "Bound task", environment_id=env["id"], environment_revision=3, global_revision=2
    )
    path = f"/v1/agent/jobs/{job['id']}/thread/environment"
    bound = _sent(WorkspaceEnvironmentView, await http.get(path))
    refreshed = await http.post(
        f"{path}/runtime", json={"runtime_revision": bound["runtime_revision"]}
    )
    _sent(RuntimeRefreshed, refreshed)
    after = _sent(WorkspaceEnvironmentView, await http.get(path))
    assert after["runtime_variables"] is not None


async def test_an_import_into_a_projects_environment_keeps_its_scripts(api):
    api.app.include_router(environments.router)
    project = await api.store.projects.create_named_project(
        user_id=_OWNER,
        name="Shop",
        repositories=resolve_project_repositories([("o/a", "a"), ("o/b", "b")]),
    )
    saved = await api.store.environments.save_project_environment(
        _OWNER, project["id"], revision=0, document={"setup_script": "npm ci"}, edits=[]
    )
    batch = {
        "environment_id": saved["environment"]["id"],
        "revision": 1,
        "text": "TOKEN=private-one",
    }
    response = await api.client.post("/v1/agent/environment-import", json=batch)
    assert response.status_code == 200, response.text
    imported = response.json()
    assert (imported["revision"], imported["setup_script"]) == (2, "npm ci")
    assert [one["name"] for one in imported["variables"]] == ["TOKEN"]


async def test_a_secret_without_a_value_is_told_apart_and_still_hides_a_global_one(api):
    api.app.include_router(environments.router)
    http = api.client
    saved = await http.patch(
        "/v1/agent/environment-globals",
        json={
            "revision": 0,
            "variables": [
                {"name": "TOKEN", "value": "http-secret-one"},
                {"name": "UNUSED", "value": ""},
            ],
        },
    )
    listed = (await http.get("/v1/agent/environment-globals")).json()
    history = (await http.get("/v1/agent/environment-globals/versions")).json()["versions"][0]
    for view in (_sent(EnvironmentView, saved), listed, history):
        assert {v["name"]: (v["value"], v["is_set"]) for v in view["variables"]} == {
            "TOKEN": (None, True),
            "UNUSED": (None, False),
        }
    body = {
        "name": "Development",
        "repo": "owner/name",
        "revision": 0,
        "variables": [{"name": "TOKEN", "value": ""}],
    }
    env = _sent(EnvironmentView, await http.post("/v1/agent/environments", json=body), 201)
    assert [v["is_set"] for v in env["variables"]] == [False]
    job = await api.create(
        "Bound task", environment_id=env["id"], environment_revision=1, global_revision=1
    )
    view = await http.get(f"/v1/agent/jobs/{job['id']}/thread/environment")
    binding_id = _sent(WorkspaceEnvironmentView, view)["binding_id"]
    bound = await api.store.environments.get_environment_binding(OWNER_ID, binding_id)
    assert bound.values("runtime") == {"TOKEN": "", "UNUSED": ""}


async def test_an_import_sent_again_after_its_answer_was_lost_is_answered_again(api):
    api.app.include_router(environments.router)
    http = api.client
    batch = {"revision": 0, "global_revision": 0, "text": "TOKEN=private-one"}
    for _ in range(2):
        saved = _sent(EnvironmentView, await http.post("/v1/agent/environment-import", json=batch))
        assert saved["revision"] == 1
    other = await http.post(
        "/v1/agent/environment-import", json=batch | {"text": "TOKEN=another-private-one"}
    )
    assert other.status_code == 409
    assert other.json()["detail"] == "Global variables changed; preview the import again"


async def test_a_version_that_is_not_current_is_refused_with_a_code_of_its_own(api, monkeypatch):
    """New task and the environment dialog read again after the code, not after the words."""
    api.app.include_router(environments.router)
    monkeypatch.setattr(
        "cloud_agent.environments.environment_source.resolve_test_commit",
        AsyncMock(return_value="a" * 40),
    )
    http = api.client
    body = {"name": "Development", "repo": "owner/name", "revision": 0, "setup_script": "npm ci"}
    env = _sent(EnvironmentView, await http.post("/v1/agent/environments", json=body), 201)
    current = {"environment_id": env["id"], "environment_revision": 1, "global_revision": 0}
    task = {
        "repo": "owner/name",
        "task_prompt": "fix it",
        "model": "glm-5.1",
        "model_connection_id": api.connection.get("id"),
        "base_sha": "a" * 40,
    }

    async def refusal(path: str, request: dict[str, Any]) -> tuple[int, str, int]:
        response = await http.post(path, json=request, headers={"Idempotency-Key": "one-click"})
        answer = response.json()
        return response.status_code, answer["detail"]["error"]["type"], answer["current_revision"]

    changed = {"variables": [{"name": "REGION", "value": "east", "secret": False}], "revision": 0}
    assert (await http.patch("/v1/agent/environment-globals", json=changed)).status_code == 200
    assert await refusal("/v1/agent/jobs", task | current) == (409, "environment_changed", 1)
    assert await refusal("/v1/agent/environment-runs", current) == (409, "environment_changed", 1)

    # The same click goes through once it names what is current.
    current["global_revision"] = 1
    response = await http.post(
        "/v1/agent/jobs", json=task | current, headers={"Idempotency-Key": "one-click"}
    )
    assert response.status_code == 201, response.text

    gone = await http.delete(f"/v1/agent/environments/{env['id']}?revision=1")
    assert gone.status_code == 204
    response = await http.post("/v1/agent/jobs", json=task | current)
    assert response.status_code == 404
    assert response.json()["detail"]["error"]["type"] == "environment_not_found"
