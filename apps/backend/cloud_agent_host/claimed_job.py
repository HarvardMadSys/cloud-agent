"""Claim payloads and lease failures at the host's control-plane boundary."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from typing import Any, Protocol, runtime_checkable

from cloud_agent_shared.environment import BoundEnvironment
from cloud_agent_shared.environment_snapshots import EnvironmentSnapshotRef
from cloud_agent_shared.kept_logins import KeptLogin
from cloud_agent_shared.model_connections import ModelConnectionAccess
from cloud_agent_shared.plugins import MAX_SANDBOX_PLUGINS, validate_sandbox_plugins
from cloud_agent_shared.sandbox_mcp import SandboxMcpServer, parse_sandbox_mcp_servers
from cloud_agent_shared.ssh_access import SshAccess


class LeaseLost(Exception):
    """Raised when this attempt no longer owns the job and must stop."""


class ClaimUnreachable(Exception):
    """No answer to a claim, or to a wait for work, arrived, so this host has no turn to run."""


@dataclass(frozen=True)
class ClaimedRepository:
    """One bound repository in a Named Project conversation's frozen workspace snapshot."""

    repo: str
    mount_path: str
    base_sha: str | None = None
    # Runner-only prefetch credential; never enters the sandbox container.
    clone_token: str | None = field(default=None, repr=False)


@dataclass
class ClaimedJob:
    """What the control plane handed the enrolled host."""

    job_id: str
    thread_id: str
    attempt_id: int
    attempt_no: int
    #: Null for a temporary workspace, which starts empty.
    repo: str | None
    base_sha: str | None
    task_prompt: str
    runtime: str
    model: str
    worker_token: str
    #: Non-empty for a Named Project conversation: each bound repository under ``/workspace/<mount_path>``.
    repositories: tuple[ClaimedRepository, ...] = ()
    execution_profile: str = "trusted-v1"
    # None is Auto: no flag, whatever the CLI and model default to.
    reasoning_effort: str | None = None
    environment: BoundEnvironment | None = field(default=None, repr=False)
    # What a new workspace of this binding may start from.
    environment_snapshot: EnvironmentSnapshotRef | None = None
    # The group's whole SSH state, private keys included; only once a chat selected a server.
    ssh_access: SshAccess | None = field(default=None, repr=False)
    # Key included. None only for an environment test, which runs no agent.
    model_connection: ModelConnectionAccess | None = field(default=None, repr=False)
    # The owner's sign-in the deployment keeps across chats, login file included.
    kept_login: KeptLogin | None = field(default=None, repr=False)
    plugins: list[dict[str, str]] = field(default_factory=list)
    # What the runner clones with. Never put in .git/config or the sandbox environment.
    clone_token: str | None = None
    # The branch this conversation started from. The checkout pins the name locally:
    # a shallow clone has no remote-tracking branch to diff against.
    base_ref: str | None = None
    parent_job_id: str | None = None
    turn_no: int = 1
    # Aliases only: the sandbox reaches the servers through the MCP relay.
    mcp_bindings: list[str] = field(default_factory=list)
    sandbox_mcp_servers: tuple[SandboxMcpServer, ...] = ()
    # ``None`` means the image's symlinked default.
    runtime_version: str | None = None
    # Absent only until the first claimed turn reserves its sandbox.
    thread_sandbox: dict[str, Any] | None = None
    # Uploads of the whole conversation; zero skips the fetch.
    thread_attachment_count: int = 0
    # A retained container already holds the earlier turns' files.
    turn_attachment_count: int = 0
    #: What the platform wrapped the prompt in, by size.
    context_injections: tuple[dict[str, Any], ...] = ()
    #: Whether settlement gives the control plane the notes the chat's CLI keeps.
    native_memory_import: bool = False
    #: How often this turn went back because its sandbox manager was away, and how long ago first.
    unserved_attempts: int = 0
    unserved_s: float = 0.0
    #: Whether the control plane shows the owner a turn that waits for their sign-in.
    waits_for_sign_in: bool = False
    #: Whether the control plane reads the ``stage`` events of a startup.
    reads_stages: bool = False

    @classmethod
    def from_response(cls, body: dict[str, Any]) -> ClaimedJob:
        """Build from the claim endpoint's response."""
        raw_plugins = body["plugins"]
        if not isinstance(raw_plugins, list) or len(raw_plugins) > MAX_SANDBOX_PLUGINS:
            raise ValueError("claim plugins must be a bounded list")
        environment, snapshot = body["environment"], body["environment_snapshot"]
        ssh_access, kept_login = body["ssh_access"], body["kept_login"]
        connection, thread_sandbox = body["model_connection"], body["thread_sandbox"]
        return cls(
            job_id=body["job_id"],
            thread_id=body["thread_id"],
            parent_job_id=body["parent_job_id"],
            turn_no=body["turn_no"],
            attempt_id=body["attempt_id"],
            attempt_no=body["attempt_no"],
            repo=body["repo"],
            base_sha=body["base_sha"],
            repositories=tuple(
                ClaimedRepository(
                    repo=str(item["repo"]),
                    mount_path=str(item["mount_path"]),
                    base_sha=item.get("base_sha") or None,
                    clone_token=item.get("clone_token") or None,
                )
                for item in (body.get("repositories") or ())
            ),
            task_prompt=body["task_prompt"],
            environment=BoundEnvironment.model_validate(environment) if environment else None,
            environment_snapshot=(
                EnvironmentSnapshotRef.model_validate(snapshot) if snapshot else None
            ),
            ssh_access=SshAccess.model_validate(ssh_access) if ssh_access else None,
            model_connection=(
                ModelConnectionAccess.model_validate(connection) if connection else None
            ),
            kept_login=KeptLogin.model_validate(kept_login) if kept_login else None,
            plugins=validate_sandbox_plugins(body["runtime"], raw_plugins),
            runtime=body["runtime"],
            model=body["model"],
            execution_profile=body["execution_profile"],
            reasoning_effort=body["reasoning_effort"],
            worker_token=body["worker_token"],
            clone_token=body["clone_token"] or None,
            base_ref=_claim_base_ref(body["metadata"]),
            mcp_bindings=body["mcp_bindings"],
            sandbox_mcp_servers=parse_sandbox_mcp_servers(body["sandbox_mcp_servers"]),
            runtime_version=body["runtime_version"] or None,
            thread_sandbox=dict(thread_sandbox) if thread_sandbox else None,
            thread_attachment_count=body["thread_attachment_count"],
            turn_attachment_count=body["turn_attachment_count"],
            context_injections=tuple(body["context_injections"]),
            native_memory_import=body["native_memory_import"],
            # Absent from a control plane of an earlier release.
            unserved_attempts=body.get("unserved_attempts") or 0,
            unserved_s=body.get("unserved_seconds") or 0.0,
            waits_for_sign_in=body.get("waits_for_sign_in") is True,
            reads_stages=body.get("reads_stages") is True,
        )

    @property
    def prompt_lead(self) -> tuple[int, int]:
        """How much of the prompt comes before the owner's own words, in characters.

        First the platform's notes, then the list of attached files.
        """
        chars = {each["producer"]: each["chars"] or 0 for each in self.context_injections}
        files = chars.pop("attachments", 0)
        return sum(chars.values()), files

    def started_context_fields(self) -> dict[str, Any]:
        """What ``started`` records of the platform's prompt wrapping: sizes, never text."""
        return {"context_injections": self.context_injections} if self.context_injections else {}


# ``cloud_agent.schemas.jobs.BASE_REF_METADATA_KEY``, which this package cannot import.
_BASE_REF_METADATA_KEY = "_agent_base_ref"
_MAX_BASE_REF_CHARS = 256


def _claim_base_ref(metadata: Any) -> str | None:
    """The conversation's base branch, or ``None`` when the claim names none.

    ``git check-ref-format`` judges it when the branch is pinned; this only keeps a
    value that cannot be a branch name out of git's argv.
    """
    ref = (metadata or {}).get(_BASE_REF_METADATA_KEY)
    if not isinstance(ref, str):
        return None
    # Before stripping, which would turn a trailing newline into a normal name.
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in ref):
        return None
    ref = ref.strip()
    if not ref or len(ref) > _MAX_BASE_REF_CHARS:
        return None
    return ref


@runtime_checkable
class _HoldsSecrets(Protocol):
    """A claim value that names the credentials it puts into the sandbox."""

    def secrets(self) -> dict[str, str]:
        """Each credential by the name its ``[secret:NAME]`` marker shows."""
        ...


def claim_secret_values(job: ClaimedJob) -> dict[str, str]:
    """Every value the claim put in the sandbox that output must never show.

    In field order, which is the order the redactor picks a value's name in.
    ``tests/unit/test_claim_secret_masking.py`` proves every ``Masked`` field is named.
    """
    values: dict[str, str] = {}
    for item in fields(job):
        value = getattr(job, item.name)
        for holder in value if isinstance(value, tuple | list) else (value,):
            if isinstance(holder, _HoldsSecrets):
                values.update(holder.secrets())
    return values


def model_connection_launch(job: ClaimedJob) -> dict[str, Any]:
    """The process-fixed launch fields of a turn's owner connection; none without one.

    A live process is compared against them, so a changed key starts a new process.
    """
    return job.model_connection.launch_fields() if job.model_connection is not None else {}


def require_residency_connection(job: ClaimedJob, residency: dict[str, Any]) -> None:
    """Refuse a residency whose connection key or plan is not what this turn's claim named.

    The owner changed the connection, or a verification moved the model's path, while
    this turn was starting; its launch and token were settled for the claim's.
    """
    access = job.model_connection
    expected = (access.revision, access.plan.identity) if access is not None else (None, None)
    held = (residency.get("model_connection_revision"), residency.get("model_connection_plan"))
    if held != expected:
        raise ValueError("the model connection changed while this turn was starting")
