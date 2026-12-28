"""Admission checks a submitted job or follow-up passes before it is written."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

from cloud_agent.application.mcp_binding_selection import prepare_bindings
from cloud_agent.application.model_connections import (
    model_connections_enabled,
    resolve_turn_connection,
)
from cloud_agent.attachments.models import AttachmentError
from cloud_agent.attachments.selection import resolve_attachments
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.execution_profiles import (
    RESERVED_EXECUTION_METADATA_KEYS,
    default_execution_profile,
)
from cloud_agent.domain.model_connections import ModelConnectionUnusable
from cloud_agent.domain.projects import ProjectNotFound
from cloud_agent.domain.queued_turns import MAX_QUEUED_TURNS_SETTING
from cloud_agent.domain.requests import request_fingerprint
from cloud_agent.domain.ssh_servers import SshServerUnavailable
from cloud_agent.goals.models import GOAL_REPORT_RUNTIMES, GOAL_UNSUPPORTED
from cloud_agent.logging_utils import get_logger
from cloud_agent.schemas.jobs import BASE_REF_METADATA_KEY, RESET_REASONING_EFFORT
from cloud_agent.settings import integer_setting
from cloud_agent.skills.models import SkillError
from cloud_agent.skills.selection import resolve_skills
from cloud_agent.source_control.entitlement import (
    RepoNotAllowed,
    require_entitled_repo,
    require_repositories,
)
from cloud_agent.source_control.github_app import CommitNotOnBranch
from cloud_agent_shared.git.temporary_workspace import TEMPORARY_WORKSPACE_BASE_SHA
from cloud_agent_shared.plugins import validate_sandbox_plugins
from cloud_agent_shared.runtime_catalog import (
    registered_runtimes,
    runtimes_supporting_mcp,
)

if TYPE_CHECKING:
    from typing import Any

    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import (
        AttachmentRepository,
        ConversationCommands,
        McpConnectionRepository,
        ModelConnectionRepository,
        ProjectRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )
    from cloud_agent.schemas.jobs import AgentJobCreate
    from cloud_agent.schemas.mcp import McpBindingInput


#: The routes' logger name, which the deployment's log pipeline selects on.
logger = get_logger("cloud_agent.api.routes")


class _JobCreationStorage(Protocol):
    """What creating a job reaches for: the write surface, and MCP resolution."""

    conversation_commands: ConversationCommands
    mcp: McpConnectionRepository
    model_connections: ModelConnectionRepository
    projects: ProjectRepository
    attachments: AttachmentRepository
    skills: SkillRepository
    source_control: SourceControlPort


def _invalid(message: str) -> Refused:
    return Refused("invalid", "invalid_request", message)


def model_connection_required() -> Refused:
    """409 for a turn that names no model connection: there is no other source."""
    return Refused(
        "conflict",
        "model_connection_required",
        "Choose a model from one of your own model connections, or add one in Settings.",
    )


def model_connection_unusable(exc: ModelConnectionUnusable) -> Refused:
    """400 for a turn its owner's connection cannot run: waiting would not improve it."""
    details: dict[str, str | list[str]] = {"reason": exc.reason}
    if exc.offered:
        details["offered_efforts"] = list(exc.offered)
    return Refused("invalid", "model_connection_unusable", str(exc), details=details)


async def require_connection_source(
    connections: ModelConnectionRepository,
    *,
    user_id: str,
    connection_id: str,
    runtime: str,
    model: str,
    reasoning_effort: str | None,
) -> None:
    """Refuse a turn on a connection it cannot run on."""
    try:
        if not model_connections_enabled():
            raise ModelConnectionUnusable("feature_disabled")
        await resolve_turn_connection(
            connections,
            user_id=user_id,
            connection_id=connection_id,
            runtime=runtime,
            model=model,
            reasoning_effort=reasoning_effort,
        )
    except ModelConnectionUnusable as exc:
        raise model_connection_unusable(exc) from None


async def _admit_effort(
    body: AgentJobCreate, user: dict[str, Any], *, connections: ModelConnectionRepository
) -> str | None:
    """The effort a new job runs with (``None`` is Auto), once its connection admits the job."""
    if body.model_connection_id is None:
        raise model_connection_required()
    effort = (
        None if body.reasoning_effort in (None, RESET_REASONING_EFFORT) else body.reasoning_effort
    )
    await require_connection_source(
        connections,
        user_id=user["user_id"],
        connection_id=body.model_connection_id,
        runtime=body.runtime,
        model=body.model,
        reasoning_effort=effort,
    )
    return effort


async def _resolve_mcp_bindings(
    requested: list[McpBindingInput] | None,
    *,
    runtime: str,
    store: McpConnectionRepository,
    user_id: str,
) -> list[dict[str, Any]]:
    """Settle which MCP connections a new session may use, or refuse to create it.

    Resolved against the *creating user's* connections. Omitted choices inherit the
    owner's connected servers at claim time. A failure is never a silent drop: a task
    written around a missing tool would quietly produce the wrong work.
    """
    if not requested:
        return []
    if runtime not in runtimes_supporting_mcp():
        supported = ", ".join(runtimes_supporting_mcp()) or "none"
        raise _invalid(
            f"the {runtime!r} runtime cannot be given MCP connections on this "
            f"deployment. Runtimes that can: {supported}."
        )
    return await prepare_bindings(store, requested, user_id=user_id, require_usable=True)


def require_registered_runtime(runtime: str) -> None:
    """400 unless ``runtime`` names a harness this deployment registered."""
    known = registered_runtimes()
    if runtime not in known:
        raise _invalid(
            f"unknown runtime {runtime!r}; this deployment registers: " + ", ".join(known)
        )


async def resolve_skill_selection(
    store: SkillRepository, *, user_id: str, skill_ids: list[int] | None
) -> list[dict[str, Any]] | None:
    """Resolve owned instruction snapshots before persisting a submission."""
    try:
        return await resolve_skills(store, user_id=user_id, skill_ids=skill_ids)
    except SkillError as exc:
        raise Refused("invalid", "invalid_skill_selection", str(exc)) from exc


def _attachment_selection_error(exc: AttachmentError) -> Refused:
    """The owner-facing refusal for uploads a submission cannot carry."""
    return Refused("invalid", "invalid_attachment_selection", str(exc))


async def resolve_attachment_selection(
    store: AttachmentRepository, *, user_id: str, attachment_ids: list[int] | None
) -> list[dict[str, Any]] | None:
    """Resolve staged uploads into the manifest a submission retains."""
    try:
        return await resolve_attachments(store, user_id=user_id, attachment_ids=attachment_ids)
    except AttachmentError as exc:
        raise _attachment_selection_error(exc) from exc


async def _require_base_on_branch(
    app_credentials: Any, *, repo: str, base_sha: str, base_ref: str | None
) -> None:
    """Refuse a base commit outside the history of ``base_ref``, else the default branch."""
    try:
        await app_credentials.require_commit_on_branch(repo, base_sha, branch=base_ref)
    except CommitNotOnBranch as exc:
        raise _invalid(
            f"{exc}. A job can only start from a commit in one of the "
            "repository's branches: name the branch as base_ref, alone to "
            "start from its tip or with a base_sha it contains."
        ) from exc
    except Exception as exc:
        raise _invalid(f"could not verify base commit {base_sha[:12]} in {repo}: {exc}") from exc


async def _admit_repository(
    body: AgentJobCreate,
    repo: str,
    user: dict[str, Any],
    *,
    source_control: SourceControlPort,
    app_credentials: Any | None,
) -> str | None:
    """Check the owner may work on ``repo`` and return the commit the job starts from."""
    # The platform later mints a real installation token for this repository. Without this
    # check a requester could name any repository the App reaches and read it back.
    try:
        await require_entitled_repo(
            repo,
            user["user_id"],
            store=source_control,
            app_credentials=app_credentials,
        )
    except RepoNotAllowed as exc:
        raise Refused("forbidden", "repo_not_allowed", str(exc)) from exc
    # The job stores the sha, since the branch moves.
    base_sha = body.base_sha
    if base_sha is None and body.base_ref and app_credentials is not None:
        try:
            base_sha = await app_credentials.resolve_ref(repo, body.base_ref)
        except Exception as exc:
            raise _invalid(f"could not resolve {body.base_ref!r} in {repo}: {exc}") from exc
    # GitHub serves any object of the repository's network by hash, a fork's pull request
    # head included, so neither a commit nor a resolved ref is by itself part of the
    # repository's history. A job's base is fixed at creation, so once is enough.
    if base_sha is not None and app_credentials is not None:
        await _require_base_on_branch(
            app_credentials, repo=repo, base_sha=base_sha, base_ref=body.base_ref
        )
    return base_sha


async def _admit_project(
    project_id: str,
    user: dict[str, Any],
    *,
    projects: ProjectRepository,
    source_control: SourceControlPort,
    app_credentials: Any | None,
) -> list[dict[str, Any]]:
    """Verify the owner's named project and current access to every bound repository."""
    project = await projects.get_named_project(user_id=user["user_id"], project_id=project_id)
    if project is None:
        raise Refused("not_found", "project_not_found", "Project not found.")
    repos = list(project.get("repositories") or [])
    if not repos:
        raise _invalid("This project has no repositories configured.")
    try:
        await require_repositories(
            [str(item["repo"]) for item in repos],
            lambda repo: require_entitled_repo(
                repo,
                user["user_id"],
                store=source_control,
                app_credentials=app_credentials,
            ),
            project=str(project["name"]),
        )
    except RepoNotAllowed as exc:
        raise Refused("forbidden", "repo_not_allowed", str(exc)) from exc
    return repos


async def create_job_as(
    body: AgentJobCreate,
    user: dict[str, Any],
    *,
    job_store: _JobCreationStorage,
    app_credentials: Any | None,
    client_request_id: str | None = None,
) -> JobRow:
    """Create one job for ``user``, once every admission check passes.

    A resend under the same ``client_request_id`` is answered with the job the first send made,
    whatever the checks would say of it now: a lost response must not become a 4xx.
    """
    if client_request_id is None:
        return await _admit_and_create_job(
            body, user, job_store=job_store, app_credentials=app_credentials
        )
    sent = body.model_dump(mode="json")
    if "environment_id" in body.model_fields_set:
        sent["environment_id_provided"] = True
    fingerprint = request_fingerprint("create", sent)

    async def made_before() -> JobRow | None:
        return await job_store.conversation_commands.replayed_submission(
            user_id=user["user_id"], client_request_id=client_request_id, fingerprint=fingerprint
        )

    replayed = await made_before()
    if replayed is not None:
        return replayed
    try:
        return await _admit_and_create_job(
            body,
            user,
            job_store=job_store,
            app_credentials=app_credentials,
            client_request_id=client_request_id,
            fingerprint=fingerprint,
        )
    except Refused:
        # The first send may have made its job since that look, and the job has the uploads.
        replayed = await made_before()
        if replayed is None:
            raise
        return replayed


async def _admit_and_create_job(
    body: AgentJobCreate,
    user: dict[str, Any],
    *,
    job_store: _JobCreationStorage,
    app_credentials: Any | None,
    client_request_id: str | None = None,
    fingerprint: str | None = None,
) -> JobRow:
    require_registered_runtime(body.runtime)
    if body.goal is not None and body.runtime not in GOAL_REPORT_RUNTIMES:
        raise Refused("invalid", "goal_unsupported", GOAL_UNSUPPORTED)
    try:
        plugins = validate_sandbox_plugins(body.runtime, body.plugins or [])
    except ValueError as exc:
        raise Refused(
            "invalid",
            "invalid_plugin_selection",
            str(exc),
        ) from exc
    reasoning_effort = await _admit_effort(body, user, connections=job_store.model_connections)
    thread_repositories: list[dict[str, Any]] | None = None
    if body.project_id is not None:
        thread_repositories = await _admit_project(
            body.project_id,
            user,
            projects=job_store.projects,
            source_control=job_store.source_control,
            app_credentials=app_credentials,
        )
        base_sha: str | None = None
    elif body.repo is None:
        # The one empty commit every temporary workspace starts from, recorded so that
        # later turns and forks carry it like any other base.
        base_sha = TEMPORARY_WORKSPACE_BASE_SHA
    else:
        base_sha = await _admit_repository(
            body,
            body.repo,
            user,
            source_control=job_store.source_control,
            app_credentials=app_credentials,
        )

    metadata = dict(body.metadata or {})
    metadata.pop(BASE_REF_METADATA_KEY, None)
    # Server-owned facts: caller metadata must not contradict the audit trail.
    for key in RESERVED_EXECUTION_METADATA_KEYS:
        metadata.pop(key, None)
    if body.base_ref:
        metadata[BASE_REF_METADATA_KEY] = body.base_ref
    mcp_bindings = await _resolve_mcp_bindings(
        body.mcp_bindings, runtime=body.runtime, store=job_store.mcp, user_id=user["user_id"]
    )
    try:
        execution_profile = default_execution_profile().value
    except ValueError as exc:
        raise Unavailable("invalid_configuration", str(exc)) from exc
    skills = await resolve_skill_selection(
        job_store.skills, user_id=user["user_id"], skill_ids=body.skill_ids
    )
    attachments = await resolve_attachment_selection(
        job_store.attachments, user_id=user["user_id"], attachment_ids=body.attachment_ids
    )
    try:
        job = await job_store.conversation_commands.create_job(
            user_id=user["user_id"],
            repo=body.repo,
            project_id=body.project_id,
            thread_repositories=thread_repositories,
            task_prompt=body.task_prompt,
            runtime=body.runtime,
            model=body.model,
            model_connection_id=body.model_connection_id,
            execution_profile=execution_profile,
            reasoning_effort=reasoning_effort,
            base_sha=base_sha,
            environment_selection={
                "environment_id": body.environment_id,
                "environment_id_provided": "environment_id" in body.model_fields_set,
                "environment_revision": body.environment_revision,
                "global_revision": body.global_revision,
                "has_setup_override": "setup_script" in body.model_fields_set,
                "setup_override": body.setup_script,
            },
            plugins=plugins,
            metadata=metadata or None,
            mcp_bindings=mcp_bindings,
            skills=skills,
            attachments=attachments,
            goal=body.goal,
            client_request_id=client_request_id,
            # Over the request as sent: a branch may move between two sends.
            client_request_fingerprint=fingerprint,
            ssh_server_ids=body.ssh_server_ids,
            max_queued_turns_per_user=integer_setting(MAX_QUEUED_TURNS_SETTING),
        )
    except ProjectNotFound as exc:
        raise Refused("not_found", "project_not_found", str(exc)) from exc
    except SshServerUnavailable as exc:
        raise _invalid(
            "Only your SSH servers that passed their check can be selected: "
            f"{', '.join(exc.server_ids)}."
        ) from exc
    except AttachmentError as exc:
        # The store's transaction decides: another submission may have taken the upload.
        raise _attachment_selection_error(exc) from exc
    logger.info(
        "agent_job_created",
        extra={"event": "agent_job_created", "job_id": job["id"], "runtime": body.runtime},
    )
    return job
