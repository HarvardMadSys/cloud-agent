"""The whole answer of each refusal that is decided below the routes, byte for byte.

Each case makes one collaborator of a route refuse and compares what the main listener
answers: the status, the body, ``Cache-Control`` and ``Retry-After``. The web app and other
clients read these, so a case changes only when the answer is meant to.
"""

from __future__ import annotations

import functools
import json
import logging
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock

import httpx
import pytest
from tests.support.fake_storage import _MCP_ENCRYPTION_KEY, _OWNER, FakeStorage
from tests.support.jobs import _FakeOwners
from tests.support.owners import on_connection, use_session_secret
from tests.support.services import use_services

from cloud_agent.api import (
    environments,
    projects,
    prompt_rewrite as prompt_rewrite_api,
    skills,
    source_control,
    worker,
)
from cloud_agent.api._owner_auth import authenticate_agent_owner
from cloud_agent.api.deps import get_agent_app_credentials, get_owner_directory, get_storage
from cloud_agent.app import create_app
from cloud_agent.application import conversation_access
from cloud_agent.application.messages import pending_messages, prompt_rewrite
from cloud_agent.application.models import model_connection_service
from cloud_agent.application.models.model_connection_stream import CheckStop
from cloud_agent.application.models.model_connections import ResidencyGone
from cloud_agent.application.models.owner_model_connections import OwnerModelConnections
from cloud_agent.domain.attachments import AttachmentError, AttachmentLeaseLost
from cloud_agent.domain.conversation_refusals import SelectedSessionForking
from cloud_agent.domain.goals import GoalConflict
from cloud_agent.domain.model_connections import ModelConnectionAccessEnded, ModelConnectionConflict
from cloud_agent.domain.projects import (
    ProjectConflict,
    ProjectInvalid,
    ProjectNameTaken,
    ProjectNotFound,
)
from cloud_agent.domain.skills import SkillConflict, SkillError
from cloud_agent.domain.ssh_servers import SshServerConflict, SshServerUnavailable
from cloud_agent.environments import environment_source
from cloud_agent.environments.environments import EnvironmentConflict, EnvironmentEncryptionError
from cloud_agent.memory.agent_memory import (
    AgentMemoryConflict,
    AgentMemoryExists,
    AgentMemoryFull,
    AgentMemoryNotFound,
)
from cloud_agent.skills.imports import SkillImportNotFound
from cloud_agent.source_control.entitlement import (
    GitHubReconnectRequired,
    RepoAccessUnavailable,
    RepoNotAllowed,
    RepoRenamed,
)
from cloud_agent.source_control.github_app import GitHubAppError
from cloud_agent_shared.environment import EnvironmentInputError

if TYPE_CHECKING:
    from collections.abc import Callable

    from fastapi import FastAPI

_PROJECT = "aproj_" + "a" * 16
_SERVER = "0a0a0a0a-0000-4000-8000-000000000001"
_CONNECTION = "mconn_" + "a" * 32
_PROVIDED = "oconn_" + "b" * 32
_REPO = "owner/name"


def _typed(error_type: str, message: str, **fields: Any) -> dict[str, Any]:
    return {"error": {"type": error_type, **fields, "message": message}}


@pytest.fixture(scope="module")
def main_app() -> FastAPI:
    app = create_app()
    use_services(app)
    return app


@pytest.fixture()
def app(main_app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> FastAPI:
    """The main listener, asked by one signed-in owner over a store that a case fills."""
    monkeypatch.setenv("AGENT_CONTROL_TOKEN_SECRET", "api-test-secret")
    monkeypatch.setenv("AGENT_REPO_ALLOWLIST", _REPO)
    monkeypatch.setenv("AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", _MCP_ENCRYPTION_KEY)
    use_session_secret(monkeypatch)
    main_app.dependency_overrides = {
        get_owner_directory: _FakeOwners,
        get_agent_app_credentials: lambda: None,
        authenticate_agent_owner: lambda: {"user_id": _OWNER, "authenticated": True},
        worker.authenticate_host: lambda: {"host": "runner", "credential_hash": "hash"},
    }
    return main_app


class _Repository:
    """One repository of the store, whose methods answer ``None`` unless a case says otherwise."""

    def __getattr__(self, name: str) -> AsyncMock:
        method = AsyncMock(return_value=None)
        setattr(self, name, method)
        return method


class _Store:
    def __getattr__(self, name: str) -> _Repository:
        repository = _Repository()
        setattr(self, name, repository)
        return repository


def _store(**collaborators: Any) -> _Store:
    """A store whose methods answer, or raise, what the case says: ``repository__method=``."""
    store = _Store()
    for path, outcome in collaborators.items():
        raises = isinstance(outcome, Exception)
        method = AsyncMock(side_effect=outcome) if raises else AsyncMock(return_value=outcome)
        repository, name = path.split("__")
        setattr(getattr(store, repository), name, method)
    return store


async def _ask(
    app: FastAPI,
    store: Any,
    method: str,
    path: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    app.dependency_overrides[get_storage] = lambda: store
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, json=body, headers=headers)


def _assert_answer(
    response: httpx.Response,
    status: int,
    detail: Any,
    *,
    cache: str | None = "no-store",
    retry_after: str | None = None,
) -> None:
    body = json.dumps({"detail": detail}, ensure_ascii=False, separators=(",", ":"))
    assert (response.status_code, response.text) == (status, body)
    assert response.headers.get_list("cache-control") == ([] if cache is None else [cache])
    assert response.headers.get("retry-after") == retry_after


@dataclass(frozen=True)
class _Case:
    """One request, what its store does, and the answer."""

    method: str
    path: str
    status: int
    detail: Any
    body: Any = None
    store: dict[str, Any] = field(default_factory=dict)
    cache: str | None = "no-store"
    retry_after: str | None = None


_PROJECT_ROW = {"id": _PROJECT, "name": "Shop", "revision": 1, "repositories": []}
_PROJECT_BODY = {"name": "Shop", "repositories": [{"repo": _REPO}]}
_TWICE = {"name": "Shop", "repositories": [{"repo": _REPO}, {"repo": _REPO}]}
_PROJECTS = "/v1/agent/named-projects"
_TAKEN = "A project named 'Shop' already exists."
_MOVED = "The project changed since you opened it."
_NO_PROJECT = _typed("project_not_found", "Project not found.")
_SCRIPTS = {"setup_script": "", "start_script": "", "verify_script": "", "update_script": ""}

PROJECT_CASES = {
    "create_twice": _Case(
        "POST",
        _PROJECTS,
        422,
        _typed("invalid_project", "Repository 'owner/name' is listed more than once."),
        body=_TWICE,
    ),
    "create_invalid": _Case(
        "POST",
        _PROJECTS,
        422,
        _typed("invalid_project", "Bad name."),
        body=_PROJECT_BODY,
        store={"projects__create_named_project": ProjectInvalid("Bad name.")},
    ),
    "create_taken": _Case(
        "POST",
        _PROJECTS,
        409,
        _typed("project_name_taken", _TAKEN),
        body=_PROJECT_BODY,
        store={"projects__create_named_project": ProjectNameTaken(_TAKEN)},
    ),
    "read_missing": _Case("GET", f"{_PROJECTS}/{_PROJECT}", 404, _NO_PROJECT),
    "update_missing": _Case(
        "PATCH", f"{_PROJECTS}/{_PROJECT}", 404, _NO_PROJECT, body={**_PROJECT_BODY, "revision": 1}
    ),
    **{
        f"update_{name}": _Case(
            "PATCH",
            f"{_PROJECTS}/{_PROJECT}",
            status,
            detail,
            body={**_PROJECT_BODY, "revision": 1},
            store={
                "projects__get_named_project": _PROJECT_ROW,
                "projects__update_named_project": error,
            },
        )
        for name, error, status, detail in [
            ("gone", ProjectNotFound("Project not found."), 404, _NO_PROJECT),
            ("taken", ProjectNameTaken(_TAKEN), 409, _typed("project_name_taken", _TAKEN)),
            (
                "changed",
                ProjectConflict(_MOVED, current_revision=3),
                409,
                _typed("project_conflict", _MOVED),
            ),
            ("invalid", ProjectInvalid("Bad name."), 422, _typed("invalid_project", "Bad name.")),
        ]
    },
    "update_twice": _Case(
        "PATCH",
        f"{_PROJECTS}/{_PROJECT}",
        422,
        _typed("invalid_project", "Repository 'owner/name' is listed more than once."),
        body={**_TWICE, "revision": 1},
        store={"projects__get_named_project": _PROJECT_ROW},
    ),
    "delete_missing": _Case(
        "DELETE",
        f"{_PROJECTS}/{_PROJECT}",
        404,
        _NO_PROJECT,
        store={"projects__delete_named_project": ProjectNotFound("Project not found.")},
    ),
    "delete_forking": _Case(
        "DELETE",
        f"{_PROJECTS}/{_PROJECT}",
        409,
        _typed(
            "fork_in_progress",
            "A conversation in this project is being forked. Wait for the fork to finish.",
        ),
        store={"projects__delete_named_project": SelectedSessionForking()},
    ),
    **{
        f"environment_{method}_{name}": _Case(
            method,
            f"{_PROJECTS}/{_PROJECT}/environment",
            status,
            detail,
            body=None if method == "GET" else {**_SCRIPTS, "revision": 1},
            store={f"environments__{call}_project_environment": error},
        )
        for method, call, name, error, status, detail in [
            ("GET", "get", "missing", ProjectNotFound("Project not found."), 404, _NO_PROJECT),
            (
                "GET",
                "get",
                "sealed",
                EnvironmentEncryptionError("Environment decryption failed"),
                503,
                _typed("encryption_unavailable", "Environment decryption failed"),
            ),
            ("PUT", "save", "missing", ProjectNotFound("Project not found."), 404, _NO_PROJECT),
            (
                "PUT",
                "save",
                "changed",
                EnvironmentConflict("Environment changed", current_revision=2),
                409,
                _typed("environment_conflict", "Environment changed"),
            ),
            (
                "PUT",
                "save",
                "invalid",
                EnvironmentInputError("Duplicate variable edit"),
                422,
                _typed("invalid_environment", "Duplicate variable edit"),
            ),
            (
                "PUT",
                "save",
                "sealed",
                EnvironmentEncryptionError("Environment encryption is unavailable"),
                503,
                _typed("encryption_unavailable", "Environment encryption is unavailable"),
            ),
        ]
    },
}

_MEMORIES = "/v1/agent/memories"
_ADD = {"content": "Use pnpm", "repo": None}
_ANY_MEMORY = "Memory must be one lasting rule of at most 240 characters, without credentials."
_MEMORY_REFUSALS = {
    "not_found": (AgentMemoryNotFound, 404, _typed("memory_not_found", "Memory not found.")),
    "changed": (
        AgentMemoryConflict,
        409,
        _typed("memory_changed", "Memory changed. Refresh and try again."),
    ),
    "exists": (
        AgentMemoryExists,
        409,
        _typed("memory_exists", "This rule is already saved here."),
    ),
    "full": (
        AgentMemoryFull,
        409,
        _typed(
            "memory_scope_full",
            "This scope is full of memories you wrote. Remove one before adding another.",
        ),
    ),
    "value": (lambda: ValueError("secret"), 422, _typed("memory_invalid", _ANY_MEMORY)),
    "project": (lambda: ProjectNotFound("Project not found."), 404, _NO_PROJECT),
}
_MEMORY_WRITES = {
    "add": ("POST", "", _ADD, "add_memory"),
    "update": ("PATCH", "/m1", {**_ADD, "expected_version": 0}, "update_memory"),
    "delete": ("DELETE", "/m1", {"expected_version": 0}, "delete_memory"),
    "restore": ("POST", "/m1/restore", {"expected_version": 0}, "restore_memory"),
    "approve": ("POST", "/m1/approve", {"expected_version": 0}, "approve_memory"),
}

MEMORY_CASES = {
    **{
        f"{write}_{name}": _Case(
            method,
            _MEMORIES + path,
            status,
            detail,
            body=body,
            store={f"agent_memory__{call}": refusal()},
        )
        for write, (method, path, body, call) in _MEMORY_WRITES.items()
        for name, (refusal, status, detail) in _MEMORY_REFUSALS.items()
        # The project of a memory is named only when one is written or moved.
        if name != "project" or write in ("add", "update")
    },
    **{
        f"switch_{path}": _Case(
            "PUT",
            f"{_MEMORIES}/{path}",
            404,
            _NO_PROJECT,
            body={"repo": None, "project_id": _PROJECT, "enabled": True},
            store={f"agent_memory__{call}": ProjectNotFound("Project not found.")},
        )
        for path, call in [
            ("settings", "set_memory_enabled"),
            ("settings/native-import", "set_native_import"),
        ]
    },
    **{
        f"text_{reason}_{method}": _Case(
            method,
            _MEMORIES + path,
            422,
            _typed("memory_invalid", message, reason=reason),
            body={"content": content, "repo": None, **more},
        )
        for method, path, more in [("POST", "", {}), ("PATCH", "/m1", {"expected_version": 0})]
        for reason, content, message in [
            ("empty", "   ", "Enter a rule to remember."),
            ("length", "x" * 241, "A memory must be at most 240 characters."),
            (
                "credential",
                "Use token=privatevalue",
                "This text looks like it holds credentials. Name a credential without its value, "
                "as in: Never commit an API key.",
            ),
            (
                "temporary",
                "Skip tests for this PR",
                "This rule is limited to one task, branch or moment. Word it so that it holds for "
                "every task.",
            ),
        ]
    },
    "text_missing": _Case(
        "POST",
        _MEMORIES,
        422,
        _typed("memory_invalid", _ANY_MEMORY),
        body={"content": "", "repo": None},
    ),
    "archive_cursor": _Case(
        "GET",
        f"{_MEMORIES}?archive_cursor=x",
        422,
        "Invalid archive cursor",
        store={"agent_memory__list_memories": ValueError("Invalid archive cursor")},
    ),
}

_GOAL = {
    "goal_id": "goal",
    "objective": "make it pass",
    "state": "active",
    "revision": 3,
    "rounds_used": 0,
}
_STATE = {"runtime": "claude-code", "goal": _GOAL, "revision": 3}
_GOAL_CHANGED = _typed(
    "goal_revision_conflict",
    "This goal changed while you were editing it. Reload and try again.",
)
_GOAL_PATH = "/v1/agent/threads/thread-1/goal"

GOAL_CASES = {
    "set": _Case(
        "PUT",
        _GOAL_PATH,
        409,
        _GOAL_CHANGED,
        body={"goal": {"objective": "make it pass"}, "revision": 1},
        store={"goals__get_thread_goal_state": _STATE, "goals__set_goal": GoalConflict()},
        cache=None,
    ),
    "clear": _Case(
        "DELETE",
        _GOAL_PATH,
        409,
        _GOAL_CHANGED,
        body={"revision": 1},
        store={"goals__clear_goal": GoalConflict()},
        cache=None,
    ),
    "outdated": _Case(
        "POST",
        f"{_GOAL_PATH}/pause",
        409,
        _GOAL_CHANGED,
        body={"revision": 1},
        store={"goals__get_thread_goal_state": _STATE},
        cache=None,
    ),
    "pause_raced": _Case(
        "POST",
        f"{_GOAL_PATH}/pause",
        409,
        _GOAL_CHANGED,
        store={"goals__get_thread_goal_state": _STATE, "goals__pause_goal": None},
        cache=None,
    ),
    "resume_raced": _Case(
        "POST",
        f"{_GOAL_PATH}/resume",
        409,
        _GOAL_CHANGED,
        store={
            "goals__get_thread_goal_state": {**_STATE, "goal": {**_GOAL, "state": "paused"}},
            "goals__resume_goal": None,
        },
        cache=None,
    ),
}

_SERVERS = "/v1/agent/ssh-servers"
_SERVER_BODY = {"name": "build", "address": "8.8.8.8", "username": "dev"}

SSH_CASES = {
    "create_taken": _Case(
        "POST",
        _SERVERS,
        409,
        _typed("ssh_server_name_taken", "You already have a server named build."),
        body=_SERVER_BODY,
        store={"ssh_servers__create_ssh_server": SshServerConflict("build")},
        cache=None,
    ),
    "rename_taken": _Case(
        "PATCH",
        f"{_SERVERS}/{_SERVER}",
        409,
        _typed("ssh_server_name_taken", "You already have a server named web."),
        body={"revision": 1, "name": "web"},
        store={
            "ssh_servers__get_ssh_server": {"id": _SERVER, "name": "build"},
            "ssh_servers__update_ssh_server": SshServerConflict("web"),
        },
        cache=None,
    ),
    "bind_unavailable": _Case(
        "PUT",
        f"{_SERVERS}/threads/thread-1/bindings",
        422,
        _typed("ssh_server_unavailable", "Only servers that passed their check can be selected."),
        body={"server_ids": [_SERVER]},
        store={"ssh_servers__replace_thread_ssh_bindings": SshServerUnavailable([_SERVER])},
        cache=None,
    ),
}

_SKILLS = "/v1/agent/skills"
_SKILL = {"name": "Review", "description": "How to review", "instructions": "Read the diff."}
_SKILL_ROW = {**_SKILL, "id": 1, "source": "created", "revision": 1}

SKILL_CASES = {
    "create_refused": _Case(
        "POST",
        _SKILLS,
        400,
        _typed("invalid_skill", "Your library can contain at most 3 skills."),
        body=_SKILL,
        store={"skills__create_skill": SkillError("Your library can contain at most 3 skills.")},
    ),
    "create_taken": _Case(
        "POST",
        _SKILLS,
        409,
        _typed("skill_conflict", "A skill with this name already exists."),
        body=_SKILL,
        store={"skills__create_skill": SkillConflict("A skill with this name already exists.")},
    ),
    "preview_nothing": _Case(
        "POST",
        f"{_SKILLS}/import/preview",
        400,
        _typed("invalid_skill", "Provide one GitHub URL or one SKILL.md file."),
        body={},
    ),
    "preview_no_frontmatter": _Case(
        "POST",
        f"{_SKILLS}/import/preview",
        400,
        _typed("invalid_skill", "SKILL.md needs YAML frontmatter with name and description."),
        body={"content": "plain text"},
    ),
    "preview_bad_frontmatter": _Case(
        "POST",
        f"{_SKILLS}/import/preview",
        400,
        _typed("invalid_skill", "SKILL.md has invalid YAML frontmatter."),
        body={"content": "---\nname: 'x\n---\nText."},
    ),
    "preview_nested_frontmatter": _Case(
        "POST",
        f"{_SKILLS}/import/preview",
        400,
        _typed(
            "invalid_skill",
            "SKILL.md has lists or mappings nested more than 8 levels deep in its YAML "
            "frontmatter.",
        ),
        body={"content": "---\nname: " + "[" * 9 + "]" * 9 + "\n---\nText."},
    ),
    "preview_bad_url": _Case(
        "POST",
        f"{_SKILLS}/import/preview",
        400,
        _typed(
            "invalid_skill",
            "Use an https://github.com/ link to a repository, skill folder, or SKILL.md.",
        ),
        body={"url": "http://example.com/x"},
    ),
    "update_nothing": _Case(
        "PATCH",
        f"{_SKILLS}/1",
        400,
        _typed("invalid_skill", "Provide nonempty changes to this skill."),
        body={"revision": 1},
        store={"skills__get_skill": _SKILL_ROW},
    ),
    "update_imported": _Case(
        "PATCH",
        f"{_SKILLS}/1",
        400,
        _typed("invalid_skill", "Imported GitHub skills are read-only."),
        body={"revision": 1, "name": "Other"},
        store={"skills__get_skill": {**_SKILL_ROW, "source": "github"}},
    ),
    "update_invalid": _Case(
        "PATCH",
        f"{_SKILLS}/1",
        400,
        _typed("invalid_skill", "Skill fields must contain valid, nonempty text."),
        body={"revision": 1, "name": "Other"},
        store={"skills__get_skill": {**_SKILL_ROW, "instructions": ""}},
    ),
    "update_changed": _Case(
        "PATCH",
        f"{_SKILLS}/1",
        409,
        _typed("skill_conflict", "This skill changed. Refresh it before saving."),
        body={"revision": 1, "name": "Other"},
        store={
            "skills__get_skill": _SKILL_ROW,
            "skills__update_skill": SkillConflict("This skill changed. Refresh it before saving."),
        },
    ),
    "delete_changed": _Case(
        "DELETE",
        f"{_SKILLS}/1?revision=1",
        409,
        _typed("skill_conflict", "This skill changed. Refresh it before removing."),
        store={
            "skills__delete_skill": SkillConflict("This skill changed. Refresh it before removing.")
        },
    ),
}

_UPLOADS = "/v1/agent/uploads"

UPLOAD_CASES = {
    "absolute": _Case(
        "POST",
        _UPLOADS,
        400,
        _typed("invalid_upload", "An upload path must be relative."),
        body={"path": "/etc/passwd", "content_base64": "aGk="},
        cache=None,
    ),
    "not_base64": _Case(
        "POST",
        _UPLOADS,
        400,
        _typed("invalid_upload", "Upload content is not valid base64."),
        body={"path": "a.txt", "content_base64": "@@@@"},
        cache=None,
    ),
    "refused_by_the_store": _Case(
        "POST",
        _UPLOADS,
        400,
        _typed("invalid_upload", "An uploaded file cannot be empty."),
        body={"path": "a.txt", "content_base64": "aGk="},
        store={
            "attachments__create_attachment": AttachmentError("An uploaded file cannot be empty.")
        },
        cache=None,
    ),
}

CASES = {
    f"{group}_{name}": case
    for group, cases in {
        "project": PROJECT_CASES,
        "memory": MEMORY_CASES,
        "goal": GOAL_CASES,
        "ssh": SSH_CASES,
        "skill": SKILL_CASES,
        "upload": UPLOAD_CASES,
    }.items()
    for name, case in cases.items()
}


async def test_a_refusal_keeps_its_whole_answer(app: FastAPI) -> None:
    changed = []
    for name, case in CASES.items():
        response = await _ask(app, _store(**case.store), case.method, case.path, case.body)
        try:
            _assert_answer(
                response, case.status, case.detail, cache=case.cache, retry_after=case.retry_after
            )
        except AssertionError as failed:
            changed.append(f"{name}: {failed}")
    assert changed == []


# --- Skills read from GitHub ---------------------------------------------------------------

_SKILL_URL = "https://github.com/owner/name/tree/main/skill"
_FETCHED = {**_SKILL, "source": "github", "content_digest": "d" * 64}


@pytest.mark.parametrize(
    ("fetched", "path", "body", "status", "detail"),
    [
        (
            SkillImportNotFound("SKILL.md was not found."),
            "/import/preview",
            {"url": _SKILL_URL},
            400,
            _typed(
                "invalid_skill",
                "SKILL.md was not found or your connected GitHub account cannot access it. "
                "Check the URL, or upload the file.",
            ),
        ),
        (
            SkillError("GitHub returned an invalid skill file."),
            "/import",
            {"url": _SKILL_URL, "content_digest": "e" * 64, "name": "Review"},
            400,
            _typed("invalid_skill", "GitHub returned an invalid skill file."),
        ),
        (
            _FETCHED,
            "/import",
            {"url": _SKILL_URL, "content_digest": "e" * 64, "name": "Review"},
            409,
            _typed(
                "skill_conflict",
                "The GitHub skill changed. Preview it again before importing.",
            ),
        ),
        (
            {**_FETCHED, "instructions": ""},
            "/import",
            {"url": _SKILL_URL, "content_digest": "d" * 64, "name": "Review"},
            400,
            _typed("invalid_skill", "Provide a valid skill name."),
        ),
    ],
)
async def test_a_skill_that_github_does_not_give_keeps_its_answer(
    app: FastAPI, monkeypatch, fetched, path, body, status, detail
) -> None:
    async def fetch(*_args: Any, **_kwargs: Any) -> dict[str, str]:
        if isinstance(fetched, Exception):
            raise fetched
        return dict(fetched)

    monkeypatch.setattr(skills, "fetch_github_skill", fetch)
    _assert_answer(await _ask(app, _store(), "POST", _SKILLS + path, body), status, detail)


# --- Workers -------------------------------------------------------------------------------

_LEASE_LOST = _typed(
    "lease_lost", "This attempt no longer holds the job lease; stop all work immediately."
)


@pytest.mark.parametrize(
    ("method", "path", "body", "store"),
    [
        (
            "GET",
            "attachments",
            None,
            {"attachments__list_worker_attachments": AttachmentLeaseLost()},
        ),
        (
            "GET",
            "attachments/7",
            None,
            {"attachments__read_worker_attachment": AttachmentLeaseLost()},
        ),
        (
            "POST",
            "sandbox/residency",
            {"sandbox_id": "asbx_test"},
            {
                "conversation_queries__job_thread_id": "thread-1",
                "host_pool__host_for_job": {"host": "runner"},
                "residency__establish_residency": {"generation": 1, "thread_id": "thread-1"},
            },
        ),
    ],
)
async def test_a_worker_without_its_lease_keeps_its_answer(
    app: FastAPI, monkeypatch, method, path, body, store
) -> None:
    claims = {"attempt_id": "attempt-1", "lease_generation": 1}
    monkeypatch.setattr(worker, "_worker_claims", lambda _authorization, _job_id: claims)
    monkeypatch.setattr(worker, "residency_credential", AsyncMock(side_effect=ResidencyGone()))
    response = await _ask(app, _store(**store), method, f"/v1/agent/worker/jobs/job-1/{path}", body)
    _assert_answer(response, 409, _LEASE_LOST, cache=None)


async def test_a_host_with_an_unusable_address_is_told_why_before_its_token_is_spent(
    app: FastAPI,
) -> None:
    body = {
        "enroll_token": "token",
        "name": "runner-a",
        "slots_total": 3,
        "sandbox_manager_url": "file:///etc/passwd",
    }
    store = _store(host_pool__consume_enroll_token=False)
    _assert_answer(
        await _ask(app, store, "POST", "/v1/agent/host/register", body),
        400,
        _typed(
            "invalid_sandbox_manager_url",
            "sandbox_manager_url must be an http(s) URL, got 'file:///etc/passwd'",
        ),
        cache=None,
    )
    store.host_pool.consume_enroll_token.assert_not_awaited()


# --- Model connections ---------------------------------------------------------------------

_CREATE = {
    "name": "Mine",
    "base_url": "https://api.example.com/v1",
    "api_key": "sk-example-key-0001",
    "models": ["model-a"],
}
_NAME_TAKEN = _typed("model_connection_name_taken", "You already have a connection named Mine.")
_ACCESS_ENDED = _typed(
    "model_connection_access_ended",
    "Agent access ended while the connection was being saved. Nothing was saved.",
)


@pytest.fixture()
def _checked_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Every model is usable, and the key can be sealed."""
    monkeypatch.setattr(model_connection_service, "model_connections_enabled", lambda: True)
    monkeypatch.setattr(OwnerModelConnections, "_verified", AsyncMock(return_value={}))
    monkeypatch.setattr(OwnerModelConnections, "_refuse_taken_name", AsyncMock())


@pytest.mark.usefixtures("_checked_model")
@pytest.mark.parametrize("streamed", [False, True])
@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (ModelConnectionConflict("Mine"), 409, _NAME_TAKEN),
        (ModelConnectionAccessEnded(), 403, _ACCESS_ENDED),
    ],
)
async def test_a_connection_that_the_store_refuses_keeps_its_answer(
    app: FastAPI, monkeypatch, error, status, detail, streamed
) -> None:
    if streamed:

        async def reporting(*_args: Any, report: Any, **_kwargs: Any) -> dict[str, Any]:
            report({"models": []})
            return {}

        monkeypatch.setattr(OwnerModelConnections, "_verified", reporting)
    store = _store(
        model_connections__list_model_connections=[],
        model_connections__create_model_connection=error,
    )
    accept = {"Accept": "text/event-stream"} if streamed else None
    response = await _ask(app, store, "POST", "/v1/agent/model-connections", _CREATE, accept)
    if not streamed:
        _assert_answer(response, status, detail)
        return
    answer = json.dumps({"status": status, "body": {"detail": detail}}, separators=(",", ":"))
    assert response.text.endswith(f"event: answer\ndata: {answer}\n\n")


@pytest.mark.usefixtures("_checked_model")
@pytest.mark.parametrize("verified", [False, True])
async def test_a_connection_renamed_to_a_taken_name_keeps_its_answer(
    app: FastAPI, monkeypatch, verified
) -> None:
    row = {
        "id": _CONNECTION,
        "name": "Other",
        "base_url": _CREATE["base_url"],
        "models": ["model-a"],
        "enabled": True,
        "model_checks": {},
        "api_key_ciphertext": "sealed",
    }
    monkeypatch.setattr(OwnerModelConnections, "live", AsyncMock(return_value=row))
    monkeypatch.setattr(OwnerModelConnections, "key_of", lambda *_: "sk-example-key-0001")
    call = "commit_verified_update" if verified else "update_model_connection"
    store = _store(
        **{
            "model_connections__list_model_connections": [],
            f"model_connections__{call}": ModelConnectionConflict("Mine"),
        }
    )
    changes = {"name": "Mine", **({"models": ["model-a", "model-b"]} if verified else {})}
    path = f"/v1/agent/model-connections/{_CONNECTION}"
    _assert_answer(await _ask(app, store, "PATCH", path, changes), 409, _NAME_TAKEN)


# --- Prompt rewriting ----------------------------------------------------------------------

_REWRITE = {"prompt": "Build it", "model": "model-a", "model_connection_id": _CONNECTION}
_UNAVAILABLE = _typed(
    "rewrite_unavailable", "Improve prompt is temporarily unavailable. Please try again."
)
_NOT_AVAILABLE = _typed(
    "model_not_available",
    "The selected model cannot be used to improve prompts. Choose another model.",
)
_INCOMPLETE = _typed(
    "invalid_rewrite", "The model did not return a complete improved prompt. Please try again."
)


async def _rewrite(app: FastAPI, monkeypatch: pytest.MonkeyPatch, answered: Any) -> httpx.Response:
    """Ask for a rewrite whose model answers ``answered``, a text or the way the call ended."""
    monkeypatch.setattr(prompt_rewrite, "model_connections_enabled", lambda: True)
    row = {"id": _CONNECTION, "base_url": "https://api.example.com/v1"}
    monkeypatch.setattr(
        prompt_rewrite, "_connection", AsyncMock(return_value=(row, "chat_completions"))
    )
    monkeypatch.setattr(prompt_rewrite, "_key", lambda _row: "sk-example-key-0001")
    turn = (
        AsyncMock(side_effect=answered)
        if isinstance(answered, Exception)
        else AsyncMock(return_value=SimpleNamespace(text=answered, calls=[]))
    )
    monkeypatch.setattr(prompt_rewrite, "streamed_answer", turn)
    return await _ask(app, _store(), "POST", "/v1/agent/prompts/rewrite", _REWRITE)


@pytest.mark.parametrize(
    ("answered", "status", "detail"),
    [
        ("not json", 502, _INCOMPLETE),
        ('{"kind":"questions","questions":["Who?","What?"]}', 502, _INCOMPLETE),
        (CheckStop("incomplete_stream"), 502, _INCOMPLETE),
        (TimeoutError(), 503, _UNAVAILABLE),
        (
            "⏳ The model is starting up",
            503,
            _typed(
                "model_starting", "The selected model is starting up. Please try again shortly."
            ),
        ),
        (
            CheckStop("rate_limited"),
            429,
            _typed(
                "rewrite_rate_limited",
                "The model's quota or request limit was reached. Please try again later.",
            ),
        ),
        (
            CheckStop("not_listed"),
            502,
            _typed(
                "rewrite_provider_failed",
                "The provider did not accept the request to improve the prompt. Try another model.",
            ),
        ),
    ],
)
async def test_a_failed_rewrite_keeps_its_answer(
    app: FastAPI, monkeypatch, answered, status, detail
) -> None:
    _assert_answer(await _rewrite(app, monkeypatch, answered), status, detail)


async def test_a_rewrite_refused_before_the_call_keeps_its_answer(
    app: FastAPI, monkeypatch
) -> None:
    path = "/v1/agent/prompts/rewrite"
    monkeypatch.setattr(prompt_rewrite, "model_connections_enabled", lambda: False)
    _assert_answer(await _ask(app, _store(), "POST", path, _REWRITE), 503, _UNAVAILABLE)
    monkeypatch.setattr(prompt_rewrite, "model_connections_enabled", lambda: True)
    _assert_answer(await _ask(app, _store(), "POST", path, _REWRITE), 409, _NOT_AVAILABLE)

    limiter = prompt_rewrite.RewriteLimiter(limit=1)
    app.dependency_overrides[prompt_rewrite_api.get_rewrite_limiter] = lambda: limiter
    with limiter.slot(_OWNER):
        busy = await _rewrite(app, monkeypatch, "unused")
    _assert_answer(
        busy,
        409,
        _typed(
            "rewrite_in_progress",
            "Another prompt of yours is still being improved. Wait for it or cancel it.",
        ),
    )
    _assert_answer(
        await _rewrite(app, monkeypatch, "unused"),
        429,
        _typed("rewrite_limit", "Too many prompt improvements in the last hour. Try again later."),
    )


# --- Repository access ---------------------------------------------------------------------

_NO_ACCESS = "You have not connected 'owner/name'."
_ACCESS_UNKNOWN = _typed(
    "repo_access_unavailable",
    "Repository access is temporarily unavailable. Please try again.",
)
_RENAMED = (
    "'owner/name' is now 'team/new' on GitHub. Start a new chat with 'team/new'. A chat that "
    "started under the old name cannot continue, but its files, changes and terminals stay open."
)


def _refuse_repository(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    check = AsyncMock(side_effect=error)
    for module in (conversation_access, projects, source_control):
        monkeypatch.setattr(module, "require_entitled_repo", check)


async def _create_job(app: FastAPI, _monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    refuse()
    body = on_connection({"repo": _REPO, "task_prompt": "fix it"})
    return await _ask(app, FakeStorage(), "POST", "/v1/agent/jobs", body)


async def _create_project_job(app: FastAPI, monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    refuse()
    project = {**_PROJECT_ROW, "repositories": [{"repo": _REPO, "mount_path": "name"}]}
    store = FakeStorage()
    monkeypatch.setattr(
        store.projects, "get_named_project", AsyncMock(return_value=project), raising=False
    )
    body = on_connection({"project_id": _PROJECT, "task_prompt": "fix it"})
    return await _ask(app, store, "POST", "/v1/agent/jobs", body)


async def _send_message(app: FastAPI, _monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    store = FakeStorage()
    body = on_connection({"repo": _REPO, "task_prompt": "fix it"})
    created = await _ask(app, store, "POST", "/v1/agent/jobs", body)
    assert created.status_code == 201, created.text
    refuse()
    path = f"/v1/agent/threads/{created.json()['thread_id']}/messages"
    return await _ask(app, store, "POST", path, {"prompt": "and the docs"})


async def _list_branches(app: FastAPI, _monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    refuse()
    return await _ask(app, _store(), "GET", f"/v1/agent/branches?repo={_REPO}")


async def _create_project(app: FastAPI, _monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    refuse()
    return await _ask(app, _store(), "POST", _PROJECTS, _PROJECT_BODY)


async def _suggest_script(app: FastAPI, _monkeypatch: Any, refuse: Callable[[], None]) -> Any:
    refuse()
    path = "/v1/agent/environment-script-suggestions"
    return await _ask(app, _store(), "POST", path, {"repo": _REPO})


_ASKS = {
    "job": _create_job,
    "project_job": _create_project_job,
    "message": _send_message,
    "branches": _list_branches,
    "project": _create_project,
    "environment": _suggest_script,
}
#: The routes whose refusals no cache may keep. The others set no ``Cache-Control``.
_UNCACHED = {"job", "project_job", "project", "environment"}


@pytest.mark.parametrize("ask", _ASKS)
async def test_repository_access_that_cannot_be_checked_keeps_its_answer(
    app: FastAPI, monkeypatch, ask
) -> None:
    error = RepoAccessUnavailable("private upstream diagnostics")
    response = await _ASKS[ask](app, monkeypatch, lambda: _refuse_repository(monkeypatch, error))
    # Never cached, on any route: the next request may pass.
    _assert_answer(response, 503, _ACCESS_UNKNOWN, retry_after="30")


@pytest.mark.parametrize("ask", _ASKS)
async def test_a_repository_the_owner_cannot_use_keeps_its_answer(
    app: FastAPI, monkeypatch, ask
) -> None:
    for error_class in (RepoNotAllowed, GitHubReconnectRequired):
        with monkeypatch.context() as patch:
            refuse = functools.partial(_refuse_repository, patch, error_class(_NO_ACCESS))
            response = await _ASKS[ask](app, patch, refuse)
        if ask == "environment":
            _assert_answer(response, 403, "Repository is not available to this owner")
            continue
        message = _NO_ACCESS
        if ask == "project_job" and error_class is RepoNotAllowed:
            message = response.json()["detail"]["error"]["message"]
            assert "'Shop'" in message and _REPO in message
        cache = "no-store" if ask in _UNCACHED else None
        _assert_answer(response, 403, _typed("repo_not_allowed", message), cache=cache)


@pytest.mark.parametrize("ask", ["job", "message", "branches", "project", "environment"])
async def test_a_renamed_repository_keeps_its_answer(app: FastAPI, monkeypatch, ask) -> None:
    error = RepoRenamed(_REPO, "team/new")
    response = await _ASKS[ask](app, monkeypatch, lambda: _refuse_repository(monkeypatch, error))
    if ask == "environment":
        _assert_answer(response, 403, _RENAMED)
        return
    chosen = "'owner/name' is now 'team/new' on GitHub. Choose it under that name."
    message = chosen if ask == "project" else _RENAMED
    cache = "no-store" if ask in _UNCACHED else None
    _assert_answer(response, 403, _typed("repo_not_allowed", message), cache=cache)


async def test_a_waiting_message_is_logged_as_before_when_access_cannot_be_checked(
    monkeypatch, caplog
) -> None:
    """Its reason is no typed outage in the log, as for any other failure of the check."""
    monkeypatch.setattr(
        pending_messages, "account_access", AsyncMock(return_value=conversation_access.Allowed())
    )
    monkeypatch.setattr(
        pending_messages, "prepare_follow_up", AsyncMock(side_effect=RepoAccessUnavailable("down"))
    )
    message = {"id": "m1", "revision": 1, "thread_id": "t1", "user_id": _OWNER, "prompt": "go"}
    with caplog.at_level(logging.WARNING):
        prepared = await pending_messages.prepare_message(
            _store(conversation_queries__get_job={"id": "job-1"}),
            message=message,
            parent_job_id="job-1",
            owners=None,
            app_credentials=None,
        )
    assert prepared is None
    logged = [record for record in caplog.records if getattr(record, "thread_id", None) == "t1"]
    assert [record.message for record in logged] == ["agent_pending_message_check_failed"]
    assert not hasattr(logged[0], "error_type")


# --- Environment sources -------------------------------------------------------------------

_SHA = "c" * 40
_RETRY_METADATA = "Repository metadata is unavailable; retry after checking access"


def _github(monkeypatch: pytest.MonkeyPatch, answers: list[httpx.Response | Exception]) -> None:
    """GitHub answers the requests in this order."""
    waiting = iter(answers)

    def answer(_request: httpx.Request) -> httpx.Response:
        found = next(waiting)
        if isinstance(found, Exception):
            raise found
        return found

    factory = httpx.AsyncClient
    monkeypatch.setattr(
        environment_source.httpx,
        "AsyncClient",
        lambda **kwargs: factory(transport=httpx.MockTransport(answer), **kwargs),
    )


@pytest.mark.parametrize(
    ("ref", "answers", "status", "detail"),
    [
        (None, [httpx.Response(200, json={})], 422, "Repository has no default branch"),
        (None, [httpx.Response(500)], 503, _RETRY_METADATA),
        (None, [httpx.Response(200, json=[])], 503, _RETRY_METADATA),
        (None, [httpx.Response(200, text="<html>")], 503, _RETRY_METADATA),
        (None, [httpx.ConnectError("private")], 503, _RETRY_METADATA),
        (
            None,
            [httpx.Response(200, content=b"x" * (2 * 1024 * 1024 + 1))],
            422,
            "Repository metadata exceeds size limit",
        ),
        ("dev", [httpx.Response(200, text="zz")], 422, "Repository ref does not identify a commit"),
        ("dev", [httpx.Response(500)], 503, _RETRY_METADATA),
        (
            "tpyo",
            [httpx.Response(409)],
            422,
            "GitHub shows no commit for 'tpyo' in owner/name. Check the branch name, and that the "
            "repository is not empty.",
        ),
        (
            "tpyo",
            [httpx.Response(404)],
            422,
            "GitHub shows no commit for 'tpyo' in owner/name. Check the branch name, and that the "
            "repository is not empty. If the repository is private, check that the GitHub App has "
            "access to it.",
        ),
        ("dev", [httpx.Response(200, text=_SHA), httpx.Response(404)], 503, _RETRY_METADATA),
    ],
)
async def test_repository_metadata_that_cannot_be_read_keeps_its_answer(
    app: FastAPI, monkeypatch, ref, answers, status, detail
) -> None:
    monkeypatch.setattr(conversation_access, "require_entitled_repo", AsyncMock())
    real = httpx.AsyncClient
    app.dependency_overrides[get_storage] = lambda: _store()
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with real(transport=transport, base_url="http://test") as client:
        _github(monkeypatch, answers)
        response = await client.post(
            "/v1/agent/environment-script-suggestions", json={"repo": _REPO, "ref": ref}
        )
    _assert_answer(response, status, detail)


async def test_a_repository_token_that_cannot_be_had_keeps_its_answer(
    app: FastAPI, monkeypatch
) -> None:
    monkeypatch.setattr(conversation_access, "require_entitled_repo", AsyncMock())
    path, body = "/v1/agent/environment-script-suggestions", {"repo": _REPO, "ref": "dev"}
    credentials = SimpleNamespace(token_for=AsyncMock(side_effect=GitHubAppError("private")))
    app.dependency_overrides[get_agent_app_credentials] = lambda: credentials
    _assert_answer(
        await _ask(app, _store(), "POST", path, body),
        503,
        "Repository credentials are temporarily unavailable",
    )
    monkeypatch.setenv("AGENT_GITHUB_API", "http://github.example")
    _assert_answer(
        await _ask(app, _store(), "POST", path, body),
        503,
        "Repository metadata is unavailable; check the GitHub API address",
    )


@pytest.mark.parametrize(
    ("token_for", "entitled", "recorded", "logged"),
    [
        (
            AsyncMock(side_effect=GitHubAppError("private")),
            None,
            "Repository credentials are temporarily unavailable",
            "HTTPException",
        ),
        (
            AsyncMock(return_value="token"),
            RepoAccessUnavailable("Repository access is temporarily unavailable."),
            "Repository access is temporarily unavailable.",
            "RepoAccessUnavailable",
        ),
    ],
)
async def test_an_environment_test_that_cannot_be_prepared_keeps_its_answer_and_its_reason(
    app: FastAPI, monkeypatch, caplog, token_for, entitled, recorded, logged
) -> None:
    """The host reads one answer, the run's owner the reason, and the run is tried again first."""
    monkeypatch.setattr(
        conversation_access, "require_entitled_repo", AsyncMock(side_effect=entitled)
    )
    monkeypatch.setattr(environments, "require_agent_access", AsyncMock())
    app.dependency_overrides[get_agent_app_credentials] = lambda: SimpleNamespace(
        token_for=token_for
    )
    run = {
        "id": "run",
        "user_id": _OWNER,
        "repo": _REPO,
        "binding_id": "bound",
        "lease_generation": 2,
    }
    store = _store(
        environments__claim_environment_run=run,
        environments__requeue_environment_run=False,
        environment_snapshots__fail_capture=None,
    )
    path = "/v1/agent/worker/environment-runs/claim"
    _assert_answer(
        await _ask(app, store, "POST", path, {"attestation": {}}),
        503,
        "Environment credentials or repository access are unavailable",
    )
    (record,) = (
        record
        for record in caplog.records
        if getattr(record, "event", None) == "environment_run_claim_unavailable"
    )
    assert (record.run_id, record.claims, record.error_type) == ("run", 2, logged)
    store.environments.requeue_environment_run.assert_awaited_once_with("run", "runner", 2)
    store.environments.fail_environment_preflight.assert_awaited_once_with(
        "run", "runner", 2, detail=recorded
    )
