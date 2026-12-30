"""What one process of the control plane shares among its routes, its loops and its metrics.

The start builds one of the classes below and attaches it to the application, and
:func:`services_of` reads it. Every field is required, so a service that nobody built fails the
start, and no route finds it missing later.

A listener whose routes keep more for themselves has a class beside them that extends one of these:
``api/services.py`` and ``relays/model/services.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from datetime import datetime

    import httpx
    from starlette.applications import Starlette

    from cloud_agent.accounts.directory import LocalOwnerDirectory
    from cloud_agent.accounts.mail import AccountMailer
    from cloud_agent.accounts.mail_retries import MailRetries
    from cloud_agent.accounts.sms import SmsSender
    from cloud_agent.application.compute.compute_resources import ComputeCommands
    from cloud_agent.application.profiling_control import PolicySnapshots
    from cloud_agent.mcp.catalog import McpCatalog
    from cloud_agent.source_control.source_control_runtime import SourceControlRuntime
    from cloud_agent.storage.assembly import Storage
    from cloud_agent.workers.job_event_signal import JobEventSignal
    from cloud_agent.workers.owner_change_signal import OwnerChangeSignal
    from cloud_agent.workers.profiling_control import ProfilingPolicyWorker
    from cloud_agent.workers.work_signal import WorkSignal


ReadinessCheck = Literal["database", "background_loops", "execution"]


class ReadinessChecks(Protocol):
    """What ``GET /readyz`` asks."""

    async def failed_checks(self) -> tuple[ReadinessCheck, ...]:
        """The checks that fail now; empty when the control plane is ready."""
        ...


class BackgroundLoopHealth(Protocol):
    """One background loop of this process."""

    @property
    def name(self) -> str:
        """The name it was started under."""
        ...

    @property
    def working(self) -> bool:
        """Whether it does its work now: running, and not crashing again and again."""
        ...

    @property
    def restarts(self) -> int:
        """How often it was started again after a crash, since the process started."""
        ...

    @property
    def succeeded_at(self) -> float:
        """When a pass last ended without a failure, in seconds since 1970."""
        ...


class BackgroundLoopStates(Protocol):
    """What this process knows of its loops, which its lifespan keeps."""

    def states(self) -> Sequence[BackgroundLoopHealth]:
        """Every loop this process started. Called from a thread of its own."""
        ...


@dataclass(frozen=True, kw_only=True)
class ListenerServices:
    """What every listener has. The MCP relay has nothing else."""

    storage: Storage
    #: The account directory that every owner check reads.
    owners: LocalOwnerDirectory
    #: The process's outbound connection pool, for requests that carry their own deadline.
    http: httpx.AsyncClient
    background_loops: BackgroundLoopStates
    readiness: ReadinessChecks


@dataclass(frozen=True, kw_only=True)
class SourceControlServices(ListenerServices):
    """What a listener has that acts on GitHub or GitLab for an owner."""

    source_control: SourceControlRuntime


@dataclass(frozen=True, kw_only=True)
class GitHubRelayServices(SourceControlServices):
    """What the GitHub relay has."""

    #: Its own client: a clone or a push holds its connection for as long as it runs.
    upstream: httpx.AsyncClient
    #: When the certificate it serves ends, if it serves TLS itself.
    certificate_end: datetime | None


@dataclass(frozen=True, kw_only=True)
class MainServices(SourceControlServices):
    """What the main process has, which serves the owner and admin API and runs the loops."""

    mcp_catalog: McpCatalog
    compute_commands: ComputeCommands
    profiling_policy_worker: ProfilingPolicyWorker
    #: The profiling policy that asking hosts share a read of.
    host_policy_snapshots: PolicySnapshots
    #: What idle hosts wait on.
    work_signal: WorkSignal
    #: What wakes owners' event streams.
    job_event_signal: JobEventSignal
    #: The change sets that owners' change streams read.
    owner_change_signal: OwnerChangeSignal
    account_mailer: AccountMailer
    #: The further attempts at account mail, which shutdown drops.
    mail_retries: MailRetries
    #: The text message provider that the settings select now, if any.
    sms_sender: Callable[[], SmsSender | None]


def attach_services(app: Starlette, services: ListenerServices) -> None:
    """Give ``app`` the services its routes read. Only for a start, before it serves."""
    app.state.services = services


def services_of[S: ListenerServices](app: Starlette, kind: type[S]) -> S:
    """The services of ``app``, which must be of ``kind``."""
    services = getattr(app.state, "services", None)
    if not isinstance(services, kind):
        raise RuntimeError(f"This application has no {kind.__name__}: {type(services).__name__}")
    return services
