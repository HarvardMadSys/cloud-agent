"""Postgres integration tests for named multi-repository projects, frozen snapshots, Fork and erasure."""

from __future__ import annotations

import functools
from typing import TYPE_CHECKING, Any

import asyncpg
import pytest
from tests.support.agent_jobs import (
    create_job as _create_job,
    reserve_shared_chat as _reserve_shared_chat,
)

from cloud_agent.domain.agent_memory import NativeMemory
from cloud_agent.domain.projects import (
    ProjectConflict,
    ProjectNameTaken,
    resolve_project_repositories,
)
from cloud_agent.storage._sql.local_erasure import erase_owner_rows
from cloud_agent_shared.environment import EnvironmentInputError
from cloud_agent_shared.shared_protocol import FORK_HELPER, SHARED_SANDBOX_HELPER_PINS

if TYPE_CHECKING:
    from cloud_agent.storage.assembly import Storage

pytestmark = [pytest.mark.dbtest, pytest.mark.asyncio]


async def _frozen_repositories(pool: asyncpg.Pool, thread_id: str) -> list[asyncpg.Record]:
    """The repositories a conversation was created with, in their order."""
    return await pool.fetch(
        "SELECT repo, mount_path, base_sha FROM agent_thread_repositories "
        "WHERE thread_id = $1 ORDER BY ordinal",
        thread_id,
    )


async def test_named_project_crud_frozen_snapshots_filters_and_fork_on_postgres(
    job_pool, job_store: Storage
) -> None:
    repos = resolve_project_repositories(
        [("org-a/api", None), ("org-b/api", None), ("org-a/web", "web-app")]
    )
    project = await job_store.projects.create_named_project(
        user_id="user-1",
        name="Fullstack Checkout",
        repositories=repos,
    )
    assert project["revision"] == 1
    assert [r["mount_path"] for r in project["repositories"]] == [
        "org-a__api",
        "org-b__api",
        "web-app",
    ]

    with pytest.raises(ProjectNameTaken):
        await job_store.projects.create_named_project(
            user_id="user-1",
            name="  fullstack checkout ",
            repositories=repos[:1],
        )

    # Empty named project already appears in the active sidebar project rollup.
    rollup = await job_store.conversation_queries.list_projects(user_id="user-1", archived=False)
    assert any(p["project_id"] == project["id"] and p["task_count"] == 0 for p in rollup)

    # Create a conversation in the project + a temporary workspace + a single-repo conversation.
    proj_job = await _create_job(
        job_store,
        user_id="user-1",
        repo=None,
        project_id=project["id"],
        thread_repositories=project["repositories"],
        base_sha=None,
        task_prompt="Update protobuf and web client",
    )
    single_job = await _create_job(
        job_store, user_id="user-1", repo="org-a/standalone", task_prompt="Single repo task"
    )
    temp_job = await _create_job(
        job_store, user_id="user-1", repo=None, base_sha="4b825dc642cb6eb9a060e54bf8d69288fbee4904"
    )

    assert proj_job["project_id"] == project["id"]
    assert proj_job["project_name"] == "Fullstack Checkout"
    assert [r["repo"] for r in proj_job["thread_repositories"]] == [
        "org-a/api",
        "org-b/api",
        "org-a/web",
    ]

    # Temporary filter excludes named-project conversations, and project_id filter selects only them.
    only_temp = await job_store.conversation_queries.list_conversations(
        user_id="user-1", temporary=True
    )
    assert [c["job"]["id"] for c in only_temp["conversations"]] == [temp_job["id"]]

    only_proj = await job_store.conversation_queries.list_conversations(
        user_id="user-1", project_id=project["id"]
    )
    assert [c["job"]["id"] for c in only_proj["conversations"]] == [proj_job["id"]]

    only_single = await job_store.conversation_queries.list_jobs(
        user_id="user-1", repo="org-a/standalone"
    )
    assert [j["id"] for j in only_single] == [single_job["id"]]

    sessions_proj = await job_store.conversation_queries.list_sessions(
        user_id="user-1", project_id=project["id"]
    )
    assert [s["job"]["id"] for s in sessions_proj["sessions"]] == [proj_job["id"]]
    assert sessions_proj["total"] == 1

    # Search matches both project name and bound repository name inside the project.
    by_proj_name = await job_store.conversation_queries.list_conversations(
        user_id="user-1", q="Fullstack"
    )
    assert [c["job"]["id"] for c in by_proj_name["conversations"]] == [proj_job["id"]]
    by_sub_repo = await job_store.conversation_queries.list_conversations(
        user_id="user-1", q="org-b/api"
    )
    assert [c["job"]["id"] for c in by_sub_repo["conversations"]] == [proj_job["id"]]

    # Updating the project mutates future conversations only; frozen thread snapshot stays intact.
    with pytest.raises(ProjectConflict):
        await job_store.projects.update_named_project(
            user_id="user-1",
            project_id=project["id"],
            expected_revision=99,
            name="Renamed",
            repositories=resolve_project_repositories([("org-a/only-one", None)]),
        )
    await job_store.projects.update_named_project(
        user_id="user-1",
        project_id=project["id"],
        expected_revision=1,
        name="Checkout v2",
        repositories=resolve_project_repositories([("org-a/only-one", None)]),
    )
    reread = await job_store.conversation_queries.get_job(proj_job["id"])
    assert reread is not None
    assert reread["project_name"] == "Checkout v2"
    assert [r["repo"] for r in reread["thread_repositories"]] == [
        "org-a/api",
        "org-b/api",
        "org-a/web",
    ]


async def test_deleting_a_project_stops_an_admitted_turn_before_releasing_it(
    job_pool, job_store: Storage
) -> None:
    project = await job_store.projects.create_named_project(
        user_id="user-1",
        name="Active project",
        repositories=resolve_project_repositories([("org/api", None), ("org/web", None)]),
    )
    job, claim, sandbox = await _reserve_shared_chat(
        job_store,
        user_id="user-1",
        repo=None,
        project_id=project["id"],
        thread_repositories=project["repositories"],
        base_sha=None,
        fork_helper_version=SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
    )
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence, container_id="container-active-project", context_status="new"
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence, residency_generation=sandbox["residency_generation"], job_id=job["id"]
    )

    result = await job_store.projects.delete_named_project(
        user_id="user-1", project_id=project["id"], conversations_action="delete"
    )

    assert result["affected_conversations"] == 1
    assert result["released_residencies"] == []
    [stopping] = result["stopping_turns"]
    assert stopping["attempt_id"] == claim["attempt_id"]
    assert await job_pool.fetchval(
        "SELECT cancel_requested FROM agent_jobs WHERE id = $1", job["id"]
    )


async def test_fenced_base_recording_fork_copy_schema_invariants_and_erasure(
    job_pool, job_store: Storage
) -> None:
    repos = resolve_project_repositories([("org-a/api", "api"), ("org-a/web", "web")])
    project = await job_store.projects.create_named_project(
        user_id="user-1", name="Service Pair", repositories=repos
    )
    job, claim, sandbox = await _reserve_shared_chat(
        job_store,
        user_id="user-1",
        repo=None,
        project_id=project["id"],
        thread_repositories=project["repositories"],
        base_sha=None,
        fork_helper_version=SHARED_SANDBOX_HELPER_PINS[FORK_HELPER],
    )
    # Record resolved base_shas under the live attempt fence.
    sha_api = "1111111111111111111111111111111111111111"
    sha_web = "2222222222222222222222222222222222222222"
    assert not await job_store.projects.record_thread_repository_bases(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"] + 1,
        repository_bases=[("org-a/api", sha_api)],
    )
    assert await job_store.projects.record_thread_repository_bases(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        repository_bases=[("org-a/api", sha_api), ("org-a/web", sha_web)],
    )
    snap = await _frozen_repositories(job_pool, job["thread_id"])
    assert [(r["repo"], r["base_sha"]) for r in snap] == [
        ("org-a/api", sha_api),
        ("org-a/web", sha_web),
    ]

    # Finish turn 1 via real sandbox settlement and prepare a Fork -> child inherits project_id & frozen base_shas.
    fence = {
        "thread_id": job["thread_id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
        "sandbox_generation": sandbox["generation"],
        "activation_generation": sandbox["activation_generation"],
    }
    assert await job_store.sandbox.mark_thread_sandbox_running(
        **fence,
        container_id="container-proj-fork",
        context_status="new",
    )
    assert await job_store.sandbox.admit_thread_sandbox_turn(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
    )
    # While the turn is live and admitted, GitHub Relay resolves all frozen project repositories
    # and records multiple pull requests into workspace_pull_requests.
    caller = await job_store.github_relay.resolve_github_caller(
        thread_id=job["thread_id"],
        residency_generation=sandbox["residency_generation"],
    )
    assert caller is not None
    assert caller["repo"] is None
    assert caller["repos"] == ("org-a/api", "org-a/web")
    await job_store.github_relay.record_pull_request(
        thread_id=job["thread_id"],
        job_id=job["id"],
        user_id="user-1",
        repo="org-a/api",
        number=101,
        url="https://github.com/org-a/api/pull/101",
        head_ref=f"agent/{job['thread_id']}",
        base_ref="main",
        draft=False,
    )
    await job_store.github_relay.record_pull_request(
        thread_id=job["thread_id"],
        job_id=job["id"],
        user_id="user-1",
        repo="org-a/web",
        number=202,
        url="https://github.com/org-a/web/pull/202",
        head_ref=f"agent/{job['thread_id']}",
        base_ref="main",
        draft=True,
    )
    live_job = await job_store.conversation_queries.get_job(job["id"])
    assert live_job is not None
    pr_list = (live_job.get("thread_sandbox") or {}).get("workspace_pull_requests") or []
    assert {(pr["repo"], pr["number"], pr["draft"]) for pr in pr_list} == {
        ("org-a/api", 101, False),
        ("org-a/web", 202, True),
    }

    assert await job_store.sandbox.settle_thread_sandbox(
        **fence,
        residency_generation=sandbox["residency_generation"],
        job_id=job["id"],
        context_status="live",
        native_session_id="native-proj-fork",
        idle_timeout_seconds=1800,
        base_sha=None,
    )
    assert await job_store.attempt_commands.transition(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        to_state="succeeded",
    )
    fork_prep = await job_store.session_fork.prepare_session_fork(
        source_job_id=job["id"], user_id="user-1", idempotency_key="fork-proj-1"
    )
    assert fork_prep is not None
    fork_snap = await _frozen_repositories(job_pool, fork_prep["target_thread_id"])
    assert [(r["repo"], r["mount_path"], r["base_sha"]) for r in fork_snap] == [
        ("org-a/api", "api", sha_api),
        ("org-a/web", "web", sha_web),
    ]

    # Schema invariants: cross-owner FK, dual target (repo + project_id), and unsafe mount_path all fail in SQL.
    async with job_pool.acquire() as conn:
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "UPDATE agent_threads SET repo = 'org-a/api' WHERE id = $1",
                job["thread_id"],
            )
        with pytest.raises(asyncpg.ForeignKeyViolationError):
            await conn.execute(
                "INSERT INTO agent_project_repositories (project_id, user_id, repo, mount_path, ordinal) "
                "VALUES ($1, 'someone-else', 'org-a/extra', 'extra', 5)",
                project["id"],
            )
        with pytest.raises(asyncpg.CheckViolationError):
            await conn.execute(
                "INSERT INTO agent_project_repositories (project_id, user_id, repo, mount_path, ordinal) "
                "VALUES ($1, 'user-1', 'org-a/extra', '-flag', 5)",
                project["id"],
            )

        # Mark sandboxes deleted and verify account erasure removes all project & thread repository rows.
        await conn.execute(
            "UPDATE agent_sandboxes "
            "SET deletion_state = 'deleted', deletion_discard = TRUE "
            "WHERE user_id = 'user-1'"
        )
        async with conn.transaction():
            await erase_owner_rows(conn, "user-1")
        for table in ("agent_projects", "agent_project_repositories", "agent_thread_repositories"):
            assert (
                await conn.fetchval(f"SELECT count(*) FROM {table} WHERE user_id = 'user-1'") == 0
            )


async def test_project_builtin_environment_and_isolated_project_memory_on_postgres(
    job_pool, job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "test-environment-secret-key-32-bytes!!"
    )
    repos = resolve_project_repositories([("org-a/api", "api"), ("org-a/web", "web")])
    project = await job_store.projects.create_named_project(
        user_id="user-env", name="Monorepo Replacement", repositories=repos
    )

    # 1. Save Global Variables AND built-in Project Environment (verifying partial index coexistence!).
    await job_store.environments.save_environment(
        "user-env",
        repo=None,
        name="Global",
        environment_id=None,
        revision=0,
        document={},
        edits=[
            {
                "name": "GLOBAL_LOG_LEVEL",
                "operation": "replace",
                "value": "info",
                "secret": False,
                "phase": "both",
            },
            {
                "name": "PORT",
                "operation": "replace",
                "value": "3000",
                "secret": False,
                "phase": "both",
            },
        ],
    )
    save = functools.partial(
        job_store.environments.save_project_environment,
        "user-env",
        project["id"],
        revision=0,
        document={
            "setup_script": "cd /workspace/api && make proto",
            "start_script": "echo ready",
            "verify_script": "",
            "update_script": "",
            "actions": [{"id": "act_proto", "name": "Build Proto", "command": "make proto"}],
        },
        edits=[
            {
                "name": "PORT",
                "operation": "replace",
                "value": "8080",
                "secret": False,
                "phase": "both",
            },
            {
                "name": "PROJECT_TOKEN",
                "operation": "replace",
                "value": "proj-secret-token-9999",
                "secret": True,
                "phase": "runtime",
            },
        ],
    )
    saved_proj_env = await save()
    # Sent again after its answer was lost, the save makes no second version.
    repeated = await save()
    assert repeated["environment"]["id"] == saved_proj_env["environment"]["id"]
    assert repeated["environment"]["revision"] == 1
    assert saved_proj_env["environment"]["revision"] == 1
    assert saved_proj_env["environment"]["project_id"] == project["id"]
    assert saved_proj_env["globals"]["revision"] == 1

    # Creating a project job auto-binds its built-in 1:1 environment + Global Variables (with no snapshot fingerprint).
    job, claim, sandbox = await _reserve_shared_chat(
        job_store,
        user_id="user-env",
        repo=None,
        project_id=project["id"],
        thread_repositories=project["repositories"],
        base_sha=None,
    )
    binding_id = job["environment_binding_id"]
    assert binding_id is not None
    bound = await job_store.environments.environment_for_claim("user-env", binding_id, job["id"])
    assert bound.required is True
    assert bound.setup_script == "cd /workspace/api && make proto"
    assert bound.setup_fingerprint == ""
    bound_vars = {v.name: v.value for v in bound.variables}
    assert bound_vars["GLOBAL_LOG_LEVEL"] == "info"
    assert bound_vars["PORT"] == "8080"
    assert bound_vars["PROJECT_TOKEN"] == "proj-secret-token-9999"

    # 2. Independent Project Memory scope: isolated from single-repo memories and from global-only tasks.
    await job_store.agent_memory.add_memory(
        "user-env", None, "Always write concise commit messages"
    )
    await job_store.agent_memory.add_memory(
        "user-env", "org-a/api", "Single-repo rule that must never bleed into named projects"
    )
    proj_mem = await job_store.agent_memory.add_memory(
        "user-env",
        None,
        "Run protobuf codegen in /workspace/api before editing /workspace/web",
        project_id=project["id"],
    )
    assert proj_mem["project_id"] == project["id"]

    # Project task sees ONLY Project memory + User Global memory (never org-a/api's memory!).
    task_mems = await job_store.agent_memory.task_memories(
        "user-env", None, project_id=project["id"]
    )
    assert [m["content"] for m in task_mems["project"]] == [
        "Run protobuf codegen in /workspace/api before editing /workspace/web"
    ]
    assert [m["content"] for m in task_mems["user"]] == ["Always write concise commit messages"]

    # Temporary workspace / User Global scope does NOT see Project memory!
    global_mems = await job_store.agent_memory.task_memories("user-env", None)
    assert global_mems["project"] == []
    assert [m["content"] for m in global_mems["user"]] == ["Always write concise commit messages"]

    # Native Claude Code note import targets the Named Project's pending memory queue!
    assert await job_store.agent_memory.native_import_enabled(
        "user-env", None, project_id=project["id"]
    )
    imported = await job_store.agent_memory.import_native_memories(
        job_id=job["id"],
        attempt_id=claim["attempt_id"],
        lease_generation=claim["lease_generation"],
        runtime=job["runtime"],
        memories=[
            NativeMemory(
                runtime=job["runtime"],
                name="MEMORY.md",
                content="Keep /workspace/api and /workspace/web OpenAPI schemas synchronized",
            )
        ],
    )
    assert imported is not None and imported["state"] == "imported" and imported["imported"] == 1
    listed_proj_mems = await job_store.agent_memory.list_memories(
        "user-env", None, project_id=project["id"]
    )
    assert len(listed_proj_mems["pending"]) == 1
    pending_id = listed_proj_mems["pending"][0]["id"]
    approved = await job_store.agent_memory.approve_memory(
        "user-env", pending_id, expected_version=0
    )
    assert approved["status"] == "active" and approved["project_id"] == project["id"]

    # Named projects appear in memory_named_projects.
    named_list = await job_store.agent_memory.memory_named_projects("user-env")
    assert named_list == [{"id": project["id"], "name": "Monorepo Replacement"}]

    # Soft-deleting the project archives its built-in 1:1 environment, and account erasure cleans everything.
    await job_store.projects.delete_named_project(
        user_id="user-env", project_id=project["id"], conversations_action="keep"
    )
    async with job_pool.acquire() as conn:
        archived_at = await conn.fetchval(
            "SELECT archived_at FROM agent_environments WHERE project_id = $1",
            project["id"],
        )
        assert archived_at is not None
        await conn.execute(
            "UPDATE agent_sandboxes "
            "SET deletion_state = 'deleted', deletion_discard = TRUE "
            "WHERE id = $1",
            sandbox["sandbox_id"],
        )
        async with conn.transaction():
            await erase_owner_rows(conn, "user-env")
        for table in (
            "agent_environments",
            "agent_memories",
            "agent_memory_settings",
            "agent_native_memory_imports",
        ):
            assert (
                await conn.fetchval(f"SELECT count(*) FROM {table} WHERE user_id = 'user-env'") == 0
            )


def _variables(prefix: str, operation: str = "replace") -> list[dict[str, Any]]:
    """Edits of 80 variables: two such sets are more than one environment holds."""
    value = {"value": "test-value"} if operation == "replace" else {}
    return [{"name": f"{prefix}{at}", "operation": operation, **value} for at in range(80)]


async def test_a_projects_environment_is_not_checked_as_the_accounts_globals(
    job_store: Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(
        "AGENT_SOURCE_CONTROL_ENCRYPTION_KEY", "test-environment-secret-key-32-bytes!!"
    )
    environments = job_store.environments
    project = await job_store.projects.create_named_project(
        user_id="alice",
        name="Shop",
        repositories=resolve_project_repositories([("o/a", "a"), ("o/b", "b")]),
    )
    env: dict[str, Any] = {"revision": 0}
    for edits in (_variables("A"), _variables("A", "remove"), _variables("B")):
        saved = await environments.save_project_environment(
            "alice",
            project["id"],
            revision=env["revision"],
            document={"setup_script": "npm ci"},
            edits=edits,
        )
        env = saved["environment"]

    # Merged with the current version, as globals are with every environment, it would not fit.
    env = await environments.restore_environment("alice", env["id"], revision=3, source_revision=1)
    assert (env["revision"], env["project_id"]) == (4, project["id"])
    env = await environments.restore_environment("alice", env["id"], revision=4, source_revision=2)
    save = functools.partial(
        environments.save_environment,
        "alice",
        repo=None,
        name="Shop",
        document={"setup_script": "npm ci"},
    )
    glob = await save(
        environment_id=None, revision=0, document={}, name="Global", edits=_variables("G")
    )

    # With the globals it does not fit, which every chat of the project would find out.
    with pytest.raises(EnvironmentInputError):
        await environments.restore_environment("alice", env["id"], revision=5, source_revision=1)
    with pytest.raises(EnvironmentInputError):
        await save(
            environment_id=env["id"], project_id=project["id"], revision=5, edits=_variables("A")
        )

    # Neither is saved as the other.
    one = [{"name": "ONE", "operation": "replace", "value": "test-value"}]
    for environment_id, project_id in (
        (env["id"], None),
        (glob["id"], project["id"]),
        (None, project["id"]),
    ):
        with pytest.raises(EnvironmentInputError, match="project cannot be changed"):
            await save(
                environment_id=environment_id,
                project_id=project_id,
                revision=5 if environment_id == env["id"] else 1,
                document={},
                edits=one,
            )
    env = await save(environment_id=env["id"], project_id=project["id"], revision=5, edits=one)
    assert (env["revision"], env["setup_script"]) == (6, "npm ci")
