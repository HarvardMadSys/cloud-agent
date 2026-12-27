"""Unit tests for named multi-repository projects: domain rules, CRUD API, and job target validation."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from tests.support.fake_storage import _MCP_ENCRYPTION_KEY, FakeStorage
from tests.support.jobs import _build_app
from tests.support.owners import on_connection, use_session_secret

from cloud_agent.domain.projects import (
    MAX_PROJECT_REPOSITORIES,
    ProjectInvalid,
    resolve_project_repositories,
)
from cloud_agent.schemas.jobs import AgentJobCreate


def _make_client(monkeypatch: pytest.MonkeyPatch) -> tuple[TestClient, FakeStorage]:
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    monkeypatch.setenv("AGENT_SANDBOX_MANAGER_TOKEN", "api-test-sandbox-manager-secret")
    use_session_secret(monkeypatch)
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", "org-a/api,org-b/api,org-a/web")
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _MCP_ENCRYPTION_KEY)
    store = FakeStorage()
    return TestClient(_build_app(store)), store


def test_resolve_project_repositories_disambiguates_same_basename_collisions() -> None:
    resolved = resolve_project_repositories(
        [
            ("org-a/api", None),
            ("org-b/api", None),
            ("org-a/web", None),
        ]
    )
    assert [(r.repo, r.mount_path, r.ordinal) for r in resolved] == [
        ("org-a/api", "org-a__api", 0),
        ("org-b/api", "org-b__api", 1),
        ("org-a/web", "web", 2),
    ]


def test_resolve_project_repositories_rejects_unsafe_mounts_duplicates_and_bounds() -> None:
    with pytest.raises(ProjectInvalid, match="between 1 and 10"):
        resolve_project_repositories([])
    with pytest.raises(ProjectInvalid, match="between 1 and 10"):
        resolve_project_repositories(
            [(f"org/repo-{i}", None) for i in range(MAX_PROJECT_REPOSITORIES + 1)]
        )
    with pytest.raises(ProjectInvalid, match="more than once"):
        resolve_project_repositories([("org/Web", None), ("ORG/web", None)])
    for unsafe in ("-flag", ".git", "..", "a/b"):
        with pytest.raises(ProjectInvalid):
            resolve_project_repositories([("org/web", unsafe)])
    with pytest.raises(ProjectInvalid, match="collides"):
        resolve_project_repositories([("org/web", "shared"), ("org/api", "SHARED")])


def test_agent_job_create_enforces_exclusive_target_selection() -> None:
    # Omitting both repo and project_id is still refused so clients never get a silent empty workspace.
    with pytest.raises(ValidationError, match="Field required"):
        AgentJobCreate.model_validate({"task_prompt": "hi", "model": "gpt-5"})

    # Explicit null repo remains the temporary workspace fast path.
    temp = AgentJobCreate.model_validate({"repo": None, "task_prompt": "hi", "model": "gpt-5"})
    assert temp.repo is None and temp.project_id is None

    # Passing project_id without repo succeeds.
    proj = AgentJobCreate.model_validate(
        {"project_id": "aproj_0123456789abcdef", "task_prompt": "hi", "model": "gpt-5"}
    )
    assert proj.project_id == "aproj_0123456789abcdef" and proj.repo is None

    # Combining repo and project_id, or passing base_ref/environment_id with project_id, is refused.
    with pytest.raises(ValidationError, match="cannot be combined"):
        AgentJobCreate.model_validate(
            {
                "repo": "org/web",
                "project_id": "aproj_0123456789abcdef",
                "task_prompt": "hi",
                "model": "gpt-5",
            }
        )
    for forbidden_field, val in (
        ("base_ref", "dev"),
        ("base_sha", "abcdef1234567"),
        ("environment_id", "env_123"),
    ):
        with pytest.raises(ValidationError, match="must be omitted when project_id is set"):
            AgentJobCreate.model_validate(
                {
                    "project_id": "aproj_0123456789abcdef",
                    forbidden_field: val,
                    "task_prompt": "hi",
                    "model": "gpt-5",
                }
            )


def test_named_projects_crud_entitlement_and_frozen_job_snapshot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _store = _make_client(monkeypatch)

    # Forbidden repository is rejected on project creation.
    denied = client.post(
        "/v1/agent/named-projects",
        json={"name": "Denied", "repositories": [{"repo": "secret-org/private"}]},
    )
    assert denied.status_code == 403

    # Create project with colliding basenames -> auto-disambiguated.
    created = client.post(
        "/v1/agent/named-projects",
        json={
            "name": "Checkout Stack",
            "repositories": [{"repo": "org-a/api"}, {"repo": "org-b/api"}],
        },
    )
    assert created.status_code == 201, created.text
    project = created.json()
    project_id = project["id"]
    assert project["revision"] == 1
    assert [r["mount_path"] for r in project["repositories"]] == ["org-a__api", "org-b__api"]

    # Duplicate project name (case-insensitive) is refused with 409.
    dup = client.post(
        "/v1/agent/named-projects",
        json={"name": "checkout stack", "repositories": [{"repo": "org-a/web"}]},
    )
    assert dup.status_code == 409

    # Create a job in the named project -> freezes repository snapshot.
    job_res = client.post(
        "/v1/agent/jobs",
        json=on_connection(
            {
                "project_id": project_id,
                "task_prompt": "Sync API contracts",
            }
        ),
    )
    assert job_res.status_code == 201, job_res.text
    job = job_res.json()
    assert job["project_id"] == project_id
    assert job["project_name"] == "Checkout Stack"
    assert job["repo"] is None
    assert job["output_branch"].startswith("agent/")
    assert [r["repo"] for r in job["repositories"]] == ["org-a/api", "org-b/api"]

    # Filter jobs and project rollup by project_id.
    filtered = client.get(f"/v1/agent/jobs?project_id={project_id}")
    assert filtered.status_code == 200
    assert [item["id"] for item in filtered.json()["jobs"]] == [job["id"]]

    rollup = client.get("/v1/agent/projects")
    assert rollup.status_code == 200
    assert any(
        item["project_id"] == project_id and item["project_name"] == "Checkout Stack"
        for item in rollup.json()["projects"]
    )

    # Combining project_id with repo or temporary filter is refused with 422.
    bad_filter = client.get(f"/v1/agent/jobs?project_id={project_id}&temporary=true")
    assert bad_filter.status_code == 422

    # Updating the project with stale revision fails with 409; current revision succeeds
    # without mutating the already-created job's frozen snapshot!
    conflict = client.patch(
        f"/v1/agent/named-projects/{project_id}",
        json={"revision": 99, "name": "Checkout v2", "repositories": [{"repo": "org-a/web"}]},
    )
    assert conflict.status_code == 409

    updated = client.patch(
        f"/v1/agent/named-projects/{project_id}",
        json={
            "revision": 1,
            "name": "Checkout v2",
            "repositories": [{"repo": "org-a/web", "mount_path": "frontend"}],
        },
    )
    assert updated.status_code == 200
    assert updated.json()["revision"] == 2
    assert updated.json()["repositories"] == [
        {"repo": "org-a/web", "mount_path": "frontend", "ordinal": 0}
    ]

    # Existing job still retains its frozen 2-repo snapshot.
    reread = client.get(f"/v1/agent/jobs/{job['id']}")
    assert reread.status_code == 200
    assert [r["repo"] for r in reread.json()["repositories"]] == ["org-a/api", "org-b/api"]

    # Built-in 1:1 Project Environment lazy-loads at revision 0 and publishes masked secrets.
    env_get = client.get(f"/v1/agent/named-projects/{project_id}/environment")
    assert env_get.status_code == 200, env_get.text
    assert env_get.json()["environment"]["revision"] == 0
    assert env_get.json()["environment"]["project_id"] == project_id

    env_put = client.put(
        f"/v1/agent/named-projects/{project_id}/environment",
        json={
            "revision": 0,
            "setup_script": "cd /workspace/frontend && npm ci",
            "start_script": "",
            "verify_script": "",
            "update_script": "",
            "actions": [{"id": "act_1", "name": "Test All", "command": "pytest"}],
            "variables": [
                {
                    "name": "API_PORT",
                    "operation": "replace",
                    "value": "4000",
                    "secret": False,
                    "phase": "both",
                },
                {
                    "name": "SHARED_SECRET",
                    "operation": "replace",
                    "value": "super-secret-value-12345",
                    "secret": True,
                    "phase": "runtime",
                },
            ],
        },
    )
    assert env_put.status_code == 200, env_put.text
    saved_env = env_put.json()["environment"]
    assert saved_env["revision"] == 1
    assert saved_env["setup_script"] == "cd /workspace/frontend && npm ci"
    vars_by_name = {v["name"]: v for v in saved_env["variables"]}
    assert vars_by_name["API_PORT"]["value"] == "4000"
    assert vars_by_name["SHARED_SECRET"]["value"] is None
    assert vars_by_name["SHARED_SECRET"]["is_set"] is True

    # Stale environment revision fails with 409.
    stale_env = client.put(
        f"/v1/agent/named-projects/{project_id}/environment",
        json={"revision": 0, "variables": []},
    )
    assert stale_env.status_code == 409

    # Soft-deleting with conversations=archive archives the project's conversation.
    deleted = client.delete(f"/v1/agent/named-projects/{project_id}?conversations=archive")
    assert deleted.status_code == 200
    assert deleted.json()["affected_conversations"] == 1
    assert client.get(f"/v1/agent/named-projects/{project_id}").status_code == 404
