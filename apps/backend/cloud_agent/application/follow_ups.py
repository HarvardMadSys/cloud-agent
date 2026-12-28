"""The checks every writer of a person's next turn makes before it is written."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

from cloud_agent.application.job_admission import (
    model_connection_required,
    require_connection_source,
    resolve_attachment_selection,
    resolve_skill_selection,
)
from cloud_agent.domain.conversation_refusals import (
    SandboxContextLost,
    SessionArchived,
    SessionResetRefused,
)
from cloud_agent.domain.errors import Refused
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.schemas.jobs import RESET_REASONING_EFFORT
from cloud_agent.source_control.entitlement import (
    RepoNotAllowed,
    require_entitled_repo,
    require_repositories,
)
from cloud_agent_shared.runtime_catalog import RUNTIME_CATALOG

if TYPE_CHECKING:
    from cloud_agent.domain.execution import JobRow
    from cloud_agent.ports import (
        AttachmentRepository,
        ModelConnectionRepository,
        SkillRepository,
        SourceControlRepository as SourceControlPort,
    )


class _FollowUpStorage(Protocol):
    attachments: AttachmentRepository
    skills: SkillRepository
    source_control: SourceControlPort
    model_connections: ModelConnectionRepository


@dataclass(frozen=True)
class PreparedFollowUp:
    """A follow-up's per-turn choices, resolved and checked.

    ``None`` inherits the parent's. ``model_connection_id`` means nothing without
    ``model``, and ``reset_reasoning_effort`` clears an inherited level back to Auto.
    """

    model: str | None
    reasoning_effort: str | None
    reset_reasoning_effort: bool
    skills: list[dict[str, Any]] | None
    attachments: list[dict[str, Any]] | None
    model_connection_id: str | None = None


async def _prepare_model(
    parent: JobRow,
    *,
    user: dict[str, Any],
    model: str | None,
    model_connection_id: str | None,
    reasoning_effort: str | None,
    store: _FollowUpStorage,
) -> tuple[str | None, bool]:
    """The validated effort and whether it resets, for one turn.

    An inherited connection and effort are checked again now, so a message is
    refused while its author is looking.
    """
    reset_effort = reasoning_effort == RESET_REASONING_EFFORT
    requested_effort = None if reset_effort else reasoning_effort
    effective_effort = (
        None if reset_effort else (requested_effort or parent.get("reasoning_effort"))
    )
    connection_id = model_connection_id if model else parent.get("model_connection_id")
    if not connection_id:
        raise model_connection_required()
    await require_connection_source(
        store.model_connections,
        user_id=user["user_id"],
        connection_id=str(connection_id),
        runtime=parent["runtime"],
        model=model or parent["model"],
        reasoning_effort=effective_effort,
    )
    return requested_effort, reset_effort


def refuse_session_reset(parent: JobRow, prompt: str) -> None:
    """Refuse a message that would drop the session the conversation continues."""
    for runtime in RUNTIME_CATALOG:
        if runtime.name == parent["runtime"] and runtime.resets_session(prompt):
            raise SessionResetRefused(runtime.reset_commands)


async def prepare_follow_up(
    parent: JobRow,
    *,
    user: dict[str, Any],
    prompt: str,
    skill_ids: list[int] | None,
    attachment_ids: list[int] | None,
    model: str | None,
    reasoning_effort: str | None,
    store: _FollowUpStorage,
    app_credentials: Any | None,
    model_connection_id: str | None = None,
) -> PreparedFollowUp:
    """Check a follow-up against the turn it would follow, and resolve it.

    The archive and lost-context checks are advisory: the store repeats them under
    the thread lock. They come first so a closed conversation costs no lookup.
    """
    if parent.get("archived_at") is not None:
        raise SessionArchived()
    retained = parent.get("thread_sandbox")
    if isinstance(retained, dict) and (
        retained.get("context_status") == "lost" or retained.get("state") == "lost"
    ):
        raise SandboxContextLost()
    refuse_session_reset(parent, prompt)
    effort, reset_effort = await _prepare_model(
        parent,
        user=user,
        model=model,
        model_connection_id=model_connection_id,
        reasoning_effort=reasoning_effort,
        store=store,
    )
    try:
        await require_repositories(
            conversation_repositories(parent),
            lambda repo: require_entitled_repo(
                repo,
                user["user_id"],
                store=store.source_control,
                app_credentials=app_credentials,
            ),
            project=parent.get("project_name"),
        )
    except RepoNotAllowed as exc:
        raise Refused("forbidden", "repo_not_allowed", str(exc)) from exc
    skills = (
        await resolve_skill_selection(store.skills, user_id=user["user_id"], skill_ids=skill_ids)
        if skill_ids is not None
        else None
    )
    attachments = await resolve_attachment_selection(
        store.attachments, user_id=user["user_id"], attachment_ids=attachment_ids
    )
    return PreparedFollowUp(
        model=model or None,
        model_connection_id=model_connection_id if model else None,
        reasoning_effort=effort,
        reset_reasoning_effort=reset_effort,
        skills=skills,
        attachments=attachments,
    )
