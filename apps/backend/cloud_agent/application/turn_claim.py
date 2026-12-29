"""Hand a claimed turn over to the host that took it, or refuse it first.

The turn is checked again before the host learns anything about it: the owner's
Agent access, the repository, the environment and the SSH keys, in that order, and
only then are its credentials minted.

A refusal has already acted on the claim when it is raised. ``Unavailable`` handed
the claim back with no attempt spent, since a retry may pass; ``Refused`` ended the
turn with a reason its owner can read. The caller hands back anything else raised.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Protocol

import httpx

from cloud_agent.application.claim_credentials import (
    mint_clone_token,
    mint_repository_clone_tokens,
)
from cloud_agent.application.kept_logins import claim_kept_login
from cloud_agent.application.model_connections import claim_model_connection
from cloud_agent.application.owner_access import (
    AGENT_ACCESS_WITHDRAWN,
    AgentAccessUnavailable,
    owner_may_use_agent,
)
from cloud_agent.application.prompt_injections import claim_prompt
from cloud_agent.application.sandbox_incidents import sandbox_notes
from cloud_agent.application.ssh_servers import build_ssh_access, servers_for_thread, ssh_key_cipher
from cloud_agent.crypto.credential_cipher import CredentialCipherError
from cloud_agent.domain.errors import Refused, Unavailable
from cloud_agent.domain.execution import FAILED, RUNNING
from cloud_agent.domain.execution_profiles import ExecutionProfile
from cloud_agent.domain.projects import conversation_repositories
from cloud_agent.environments.environments import (
    EnvironmentAccessRevoked,
    EnvironmentEncryptionError,
)
from cloud_agent.logging_utils import get_logger
from cloud_agent.mcp.registry import resolve_for_thread
from cloud_agent.mcp.sandbox_servers import split_bindings
from cloud_agent.memory import memory_tool
from cloud_agent.memory.agent_memory import claim_agent_memories, claim_native_import
from cloud_agent.providers import web_search
from cloud_agent.sandbox_manager.sandbox_manager_client import SandboxManagerError
from cloud_agent.schemas.workers import WorkerClaimRepository, WorkerClaimResponse
from cloud_agent.source_control.entitlement import (
    RepoAccessUnavailable,
    RepoNotAllowed,
    require_entitled_repo,
    require_repositories,
)
from cloud_agent.source_control.github_app import InstallationRefused
from cloud_agent.tokens import mint_worker_token
from cloud_agent_shared.environment import environment_payload
from cloud_agent_shared.event_payloads import flattened_event_payload
from cloud_agent_shared.runtime_catalog import runtimes_supporting_mcp

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from cloud_agent.domain.execution import ClaimRow
    from cloud_agent.ports import (
        AgentMemoryRepository,
        AttachmentRepository,
        AttemptCommands,
        HostPoolRepository,
        McpConnectionRepository,
        ModelConnectionRepository,
        SourceControlRepository,
        SshServerRepository,
    )
    from cloud_agent.ports.environment_snapshots import EnvironmentSnapshotRepository
    from cloud_agent.ports.environments import EnvironmentExecutionRepository
    from cloud_agent.ports.sandbox_incidents import SandboxIncidentRepository
    from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
    from cloud_agent.schemas.workers import WorkerClaimAttestation
    from cloud_agent_shared.environment import BoundEnvironment
    from cloud_agent_shared.kept_logins import KeptLogin
    from cloud_agent_shared.model_connections import ModelConnectionAccess
    from cloud_agent_shared.sandbox_mcp import SandboxMcpServer
    from cloud_agent_shared.ssh_access import SshAccess

#: The claim route's logger name, which the deployment's log pipeline selects on.
logger = get_logger("cloud_agent.api.routes")

#: How long a handed-back claim waits before it is eligible again.
_RETRY_AFTER_S = 30


class ClaimStorage(Protocol):
    """The capabilities a claim's hand-over reads and acts on."""

    agent_memory: AgentMemoryRepository
    attachments: AttachmentRepository
    attempt_commands: AttemptCommands
    host_pool: HostPoolRepository
    mcp: McpConnectionRepository
    model_connections: ModelConnectionRepository
    sandbox_incidents: SandboxIncidentRepository
    source_control: SourceControlRepository
    subscription_logins: SubscriptionLoginRepository

    @property
    def environments(self) -> EnvironmentExecutionRepository:
        """Environment persistence needed by this flow."""
        ...

    environment_snapshots: EnvironmentSnapshotRepository
    ssh_servers: SshServerRepository


@dataclass(frozen=True, slots=True)
class _Credentials:
    """What the claim mints once every check has passed."""

    worker_token: str
    model_connection: ModelConnectionAccess
    clone_token: str | None
    repository_clone_tokens: dict[str, str | None]
    kept_login: KeptLogin | None


async def hand_over_claim(
    store: ClaimStorage,
    claim: ClaimRow,
    *,
    app_credentials: Any | None,
    owners: Any,
    attestation: WorkerClaimAttestation,
    host: str,
) -> WorkerClaimResponse:
    """Check, credential and describe one claimed turn for the host that took it.

    Raises:
        Refused: after ending the turn.
        Unavailable: after handing the claim back.
    """
    warn_on_unbounded_untrusted_group(claim, attestation, host=host)
    await require_owner_agent_access(store, owners, claim)
    await require_entitled_repository(store, claim, app_credentials=app_credentials)
    capabilities = attestation.runner_capabilities
    environment, environment_snapshot = await claim_environment(store, claim, attestation)
    ssh_state, ssh_access = await claim_ssh_access(store, claim)
    credentials = await _mint_credentials(
        store, claim, capabilities, app_credentials=app_credentials
    )
    mcp_aliases, sandbox_mcp_servers = await mcp_bindings(store, claim)
    # For the whole conversation: a rebuilt sandbox restores every upload the chat carried.
    thread_attachment_count = await store.attachments.count_thread_attachments(
        thread_id=str(claim["thread_id"])
    )
    task_prompt, context_injections = await _task_prompt(store, claim, ssh_state)
    native_memory_import = await claim_native_import(
        store.agent_memory,
        claim["user_id"],
        claim["repo"] or None,
        claim["runtime"],
        project_id=claim.get("project_id"),
    )
    return WorkerClaimResponse(
        native_memory_import=native_memory_import,
        waits_for_sign_in=True,
        thread_attachment_count=thread_attachment_count,
        turn_attachment_count=len(claim.get("attachments") or []),
        job_id=claim["id"],
        thread_id=str(claim["thread_id"]),
        parent_job_id=claim.get("parent_job_id"),
        turn_no=claim.get("turn_no") or 1,
        attempt_id=claim["attempt_id"],
        attempt_no=claim["attempt_no"],
        unserved_attempts=claim.get("unserved_attempts") or 0,
        unserved_seconds=claim.get("unserved_seconds") or 0.0,
        repo=claim["repo"],
        base_sha=claim["base_sha"],
        repositories=[
            WorkerClaimRepository(
                repo=str(entry["repo"]),
                mount_path=str(entry["mount_path"]),
                base_sha=entry.get("base_sha"),
                clone_token=credentials.repository_clone_tokens.get(str(entry["repo"])),
            )
            for entry in (claim.get("thread_repositories") or [])
        ],
        task_prompt=task_prompt,
        context_injections=context_injections,
        environment=(environment_payload(environment) if environment is not None else None),
        environment_snapshot=environment_snapshot,
        ssh_access=ssh_access,
        model_connection=credentials.model_connection,
        kept_login=credentials.kept_login,
        plugins=claim.get("plugins") or [],
        runtime=claim["runtime"],
        model=claim["model"],
        execution_profile=ExecutionProfile(claim.get("execution_profile", "trusted-v1")),
        reasoning_effort=claim.get("reasoning_effort"),
        runtime_version=claim.get("runtime_version"),
        thread_sandbox=claim.get("thread_sandbox"),
        worker_token=credentials.worker_token,
        clone_token=credentials.clone_token,
        # Aliases only: the runner learns nothing about where a connection points.
        mcp_bindings=mcp_aliases,
        sandbox_mcp_servers=sandbox_mcp_servers,
        # Refusing one nested too deep to answer with would strand the turn on its lease.
        metadata=claim["metadata"] and flattened_event_payload(claim["metadata"]),
    )


def claim_fence(claim: ClaimRow) -> dict[str, Any]:
    """The ``(job_id, attempt_id, lease_generation)`` fence of a claim."""
    # Named, so the lease-fence check can see it carries the generation.
    fence = {
        "job_id": claim["id"],
        "attempt_id": claim["attempt_id"],
        "lease_generation": claim["lease_generation"],
    }
    return fence


async def _hand_back(store: ClaimStorage, claim: ClaimRow, error: Unavailable) -> Unavailable:
    """Return the claim to the queue, spending no attempt, and give back ``error``."""
    await store.attempt_commands.release_claim(
        **claim_fence(claim), retry_after_seconds=_RETRY_AFTER_S
    )
    return error


async def _end_turn(
    store: ClaimStorage, claim: ClaimRow, *, detail: str, event: str, error: Refused
) -> Refused:
    """Fail the claimed turn with the owner-facing ``detail``, log ``event``, give back ``error``."""
    await store.attempt_commands.transition(
        **claim_fence(claim),
        from_states=(RUNNING,),
        to_state=FAILED,
        detail=detail,
    )
    logger.warning(event, extra={"event": event, "job_id": claim["id"]})
    return error


def warn_on_unbounded_untrusted_group(
    claim: ClaimRow, attestation: WorkerClaimAttestation, *, host: str
) -> None:
    """Log a new untrusted group handed to a host that sets no disk quota.

    A quota is recommended, not required: the group shares one disk with the others.
    """
    if attestation.sandbox_disk_limit_mib != 0:
        return
    if claim.get("execution_profile") != ExecutionProfile.UNTRUSTED_KATA_V1:
        return
    if isinstance(claim.get("thread_sandbox"), dict):
        return
    logger.warning(
        "agent_untrusted_sandbox_without_disk_quota",
        extra={
            "event": "agent_untrusted_sandbox_without_disk_quota",
            "host": host,
            "job_id": claim["id"],
        },
    )


async def require_owner_agent_access(
    store: ClaimStorage,
    owners: Any,
    claim: ClaimRow,
) -> None:
    """Ask the account directory again whether this job's owner may still use Agent.

    A denial ends the job, as released it would only be claimed and refused again. No
    answer hands it back: an unreadable account store is no verdict on the owner.
    """
    try:
        permitted = await owner_may_use_agent(owners, user_id=str(claim["user_id"]))
    except AgentAccessUnavailable as exc:
        logger.warning(
            "agent_job_owner_access_unavailable",
            extra={"event": "agent_job_owner_access_unavailable", "job_id": claim["id"]},
        )
        raise await _hand_back(
            store,
            claim,
            Unavailable(
                "agent_access_unavailable",
                "Could not confirm the owner's Agent access; the job has been "
                "returned to the queue and no attempt was spent.",
            ),
        ) from exc
    if permitted:
        return
    raise await _end_turn(
        store,
        claim,
        detail=AGENT_ACCESS_WITHDRAWN,
        event="agent_job_owner_access_withdrawn",
        error=Refused("forbidden", "agent_access_denied", AGENT_ACCESS_WITHDRAWN),
    )


async def require_entitled_repository(
    store: ClaimStorage, claim: ClaimRow, *, app_credentials: Any | None
) -> None:
    """Re-check the turn's repository (or bound project repositories) before credentials are minted.

    The entitlement may have been withdrawn since the job was created.
    """
    try:
        await require_repositories(
            conversation_repositories(claim),
            lambda repo: require_entitled_repo(
                repo,
                claim["user_id"],
                store=store.source_control,
                app_credentials=app_credentials,
            ),
            project=claim.get("project_name"),
        )
    except RepoAccessUnavailable as exc:
        raise await _hand_back(
            store, claim, Unavailable("source_control_unavailable", str(exc))
        ) from exc
    except RepoNotAllowed as exc:
        raise await _end_turn(
            store,
            claim,
            detail=str(exc),
            event="agent_job_repo_not_allowed",
            error=Refused("forbidden", "repo_not_allowed", str(exc)),
        ) from exc


async def claim_environment(
    store: ClaimStorage,
    claim: ClaimRow,
    attestation: WorkerClaimAttestation,
) -> tuple[BoundEnvironment | None, dict[str, Any] | None]:
    """The chat's required environment and the snapshot it may start from, if any."""
    binding_id = claim.get("environment_binding_id")
    if not binding_id:
        return None, None
    try:
        environment = await store.environments.environment_for_claim(
            claim["user_id"], binding_id, claim["id"]
        )
        if not environment.required:
            return None, None
        await _require_environment_host(store, claim)
    except (SandboxManagerError, EnvironmentEncryptionError):
        raise await _hand_back(
            store,
            claim,
            Unavailable(None, "Waiting for environment-capable host or available encryption"),
        ) from None
    except EnvironmentAccessRevoked as exc:
        # The chat carries a team's Secrets its owner may no longer use.
        raise await _end_turn(
            store,
            claim,
            detail=str(exc),
            event="agent_job_team_environment_revoked",
            error=Refused("forbidden", "team_environment_revoked", str(exc)),
        ) from exc
    return environment, await _environment_snapshot(
        store, claim, binding_id, environment, attestation
    )


async def _require_environment_host(store: ClaimStorage, claim: ClaimRow) -> None:
    """Require the claim's sandbox manager to answer before the turn gets its Secrets."""
    from cloud_agent.sandbox_manager.sandbox_manager_routing import sandbox_manager_for_job

    try:
        broker = await sandbox_manager_for_job(store.host_pool, claim["id"])
        if broker is None:
            raise SandboxManagerError(503, "Sandbox manager is unavailable")
        await broker.require_reachable()
    except (SandboxManagerError, httpx.HTTPError):
        raise SandboxManagerError(503, "Sandbox manager is unavailable") from None


async def _environment_snapshot(
    store: ClaimStorage,
    claim: ClaimRow,
    binding_id: str,
    environment: BoundEnvironment,
    attestation: WorkerClaimAttestation,
) -> dict[str, Any] | None:
    """The installation snapshot a new workspace may start from, if any."""
    if not (
        environment.setup_script
        and environment.setup_fingerprint
        # Only a workspace this turn creates can start from a snapshot.
        and not claim.get("thread_sandbox")
    ):
        return None
    return await store.environment_snapshots.snapshot_for_claim(
        user_id=claim["user_id"],
        binding_id=binding_id,
        base_image=attestation.sandbox_image_digest,
    )


async def claim_ssh_access(
    store: ClaimStorage, claim: ClaimRow
) -> tuple[dict[str, Any] | None, SshAccess | None]:
    """The group's SSH state and the access the host applies from it.

    Both are ``None`` when none of the group's chats ever selected a server.
    """
    ssh_state = await store.ssh_servers.ssh_group_state(thread_id=str(claim["thread_id"]))
    if ssh_state is None:
        return None, None
    try:
        ssh_access = build_ssh_access(ssh_state, ssh_key_cipher())
    except (CredentialCipherError, ValueError):
        raise await _hand_back(
            store, claim, Unavailable(None, "Waiting for available encryption")
        ) from None
    return ssh_state, ssh_access


async def _mint_credentials(
    store: ClaimStorage,
    claim: ClaimRow,
    capabilities: Sequence[str],
    *,
    app_credentials: Any | None,
) -> _Credentials:
    """Mint the turn's credentials, now that it is known to be runnable."""
    # The runner's own control credential; it never enters the sandbox.
    worker_token = mint_worker_token(**claim_fence(claim))
    model_connection = await claim_model_connection(store, claim, capabilities)
    # The host puts a kept sign-in in the chat before its CLI starts.
    kept_login = (
        await claim_kept_login(store, user_id=str(claim["user_id"]), runtime=claim["runtime"])
        if model_connection.subscription
        else None
    )
    # Read-only, the runner's. The sandbox's own credentials come with its residency.
    try:
        clone_token = await mint_clone_token(
            store.attempt_commands, claim, app_credentials=app_credentials
        )
        repository_clone_tokens = await mint_repository_clone_tokens(
            store.attempt_commands, claim, app_credentials=app_credentials
        )
    except InstallationRefused as exc:
        # An allowlisted repository's: a connected one is refused by the check before this.
        raise await _end_turn(
            store,
            claim,
            detail=str(exc),
            event="agent_job_installation_refused",
            error=Refused("forbidden", "repo_not_allowed", str(exc)),
        ) from exc
    return _Credentials(
        worker_token=worker_token,
        model_connection=model_connection,
        clone_token=clone_token,
        repository_clone_tokens=repository_clone_tokens,
        kept_login=kept_login,
    )


async def mcp_bindings(
    store: ClaimStorage, claim: ClaimRow
) -> tuple[list[str], list[SandboxMcpServer]]:
    """The relay aliases the turn's runtime addresses, and the sandbox's own servers.

    Resolved at every claim, so newly connected servers join existing conversations.
    """
    if claim["runtime"] not in runtimes_supporting_mcp():
        return [], []
    mcp_aliases, sandbox_mcp_servers = split_bindings(
        # The claim names servers, not their tools.
        await resolve_for_thread(store.mcp, thread_id=str(claim["thread_id"]), load_snapshot=False)
    )
    if web_search.configured():
        mcp_aliases.append(web_search.RUNTIME_SERVER_ID)
    mcp_aliases.append(memory_tool.RUNTIME_SERVER_ID)
    return mcp_aliases, sandbox_mcp_servers


async def _task_prompt(
    store: ClaimStorage,
    claim: ClaimRow,
    ssh_state: dict[str, Any] | None,
) -> tuple[str, list[dict[str, Any]]]:
    """The task prompt the agent receives, and what each wrapper added to it."""
    # Durable memories are only offered where the memory tools can be reached.
    durable_memories = (
        await claim_agent_memories(
            store.agent_memory,
            claim["user_id"],
            claim["repo"] or None,
            project_id=claim.get("project_id"),
        )
        if claim["runtime"] in runtimes_supporting_mcp()
        else None
    )
    notes = await sandbox_notes(store.sandbox_incidents, claim)
    # The chats of one workspace share its checkouts, on the branch of the chat that made it.
    sandbox: Mapping[str, Any] = claim.get("thread_sandbox") or {}
    return claim_prompt(
        claim["task_prompt"],
        attachments=claim.get("attachments"),
        memories=durable_memories,
        skills=claim.get("skills"),
        ssh_servers=servers_for_thread(ssh_state, str(claim["thread_id"])),
        goal=claim.get("goal"),
        plugins=claim.get("plugins") or [],
        sandbox=notes,
        project_name=claim.get("project_name"),
        repositories=claim.get("thread_repositories"),
        branch_thread_id=str(sandbox.get("origin_thread_id") or claim["thread_id"]),
    )
