"""The composition root for persistence: every capability, over one pool.

It has no methods and no SQL: it names one Postgres implementation per capability. Routes and flows
take ``Storage`` and call ``store.<capability>.<method>``, and nothing outside this package names a
repository class. An attribute annotated with a port still has one that repeats its repository; the
annotation goes with the port (``tests/unit/test_storage_ports.py`` lists the ones left).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from cloud_agent.storage.repositories import (
    PostgresAdminTokenRepository,
    PostgresAgentMemoryRepository,
    PostgresAttachmentRepository,
    PostgresAttemptCommands,
    PostgresAttemptSummaryRepository,
    PostgresAuditLogRepository,
    PostgresAuditRepository,
    PostgresChangeWakes,
    PostgresCommandExecutionQueries,
    PostgresComputeResourceRepository,
    PostgresContextQueries,
    PostgresConversationCommands,
    PostgresConversationQueries,
    PostgresCredentialQueries,
    PostgresExecutionQueries,
    PostgresFileActivityQueries,
    PostgresFileRestoreRepository,
    PostgresGitHubRelayRepository,
    PostgresGoalRepository,
    PostgresGoalWakeupRepository,
    PostgresHostCapacityRepository,
    PostgresHostPoolRepository,
    PostgresLedgerRepository,
    PostgresLocalAccountRepository,
    PostgresMcpCatalogRepository,
    PostgresMcpConnectionRepository,
    PostgresMetricsQueries,
    PostgresModelConnectionRepository,
    PostgresModelPreferenceRepository,
    PostgresNotificationMaintenanceRepository,
    PostgresOperationMeasurementRepository,
    PostgresOperatorModelRepository,
    PostgresOwnerUsageRepository,
    PostgresOwnerWorkRepository,
    PostgresPendingMessageRepository,
    PostgresProfilingControlRepository,
    PostgresProjectRepository,
    PostgresResidencyRepository,
    PostgresSandboxIncidentRepository,
    PostgresSandboxRepository,
    PostgresSessionForkRepository,
    PostgresSettingsRepository,
    PostgresSkillRepository,
    PostgresSourceControlRepository,
    PostgresSshServerRepository,
    PostgresSubscriptionLoginRepository,
    PostgresSubscriptionModelRepository,
    PostgresTeamAdminQueries,
    PostgresTeamRepository,
    PostgresTrajectoryConversion,
    PostgresTrajectoryRepository,
    PostgresUserProfileRepository,
    PostgresWebSearchRepository,
    PostgresWorkInsightsRepository,
)
from cloud_agent.storage.repositories.admin.account_impact import (
    PostgresAdminAccountImpactQueries,
)
from cloud_agent.storage.repositories.admin.conversations import (
    PostgresAdminConversationQueries,
)
from cloud_agent.storage.repositories.admin.credentials import PostgresAdminCredentialQueries
from cloud_agent.storage.repositories.admin.database import PostgresAdminDatabaseQueries
from cloud_agent.storage.repositories.admin.overview import PostgresAdminOverviewQueries
from cloud_agent.storage.repositories.admin.runs import PostgresAdminRunQueries
from cloud_agent.storage.repositories.admin.sandboxes import PostgresAdminSandboxQueries
from cloud_agent.storage.repositories.admin.usage import PostgresAdminUsageQueries
from cloud_agent.storage.repositories.environment_snapshots import (
    PostgresEnvironmentSnapshotRepository,
)
from cloud_agent.storage.repositories.environments import PostgresEnvironmentRepository

if TYPE_CHECKING:
    import asyncpg

    from cloud_agent.ports import (
        AdminTokenRepository,
        AgentMemoryRepository,
        AttachmentRepository,
        AttemptCommands,
        AttemptSummaries,
        AuditLogQueries,
        AuditRepository,
        CommandExecutionQueries,
        ComputeResourceRepository,
        ContextQueries,
        ConversationCommands,
        ConversationQueries,
        CredentialQueries,
        ExecutionQueries,
        FileActivityQueries,
        FileRestoreRepository,
        GitHubRelayRepository,
        GoalRepository,
        GoalWakeupRepository,
        HostCapacityRepository,
        HostPoolRepository,
        LedgerRepository,
        LocalAccountRepository,
        McpCatalogRepository,
        McpConnectionRepository,
        ModelConnectionRepository,
        OperationMeasurements,
        OperatorModelRepository,
        OwnerUsageQueries,
        OwnerWorkTermination,
        PendingMessageRepository,
        ProfilingControl,
        ProjectRepository,
        ResidencyRepository,
        SandboxRepository,
        SessionForkRepository,
        SettingsRepository,
        SkillRepository,
        SourceControlRepository,
        SshServerRepository,
        SubscriptionLoginRepository,
        SubscriptionModelRepository,
        TeamAdminQueries,
        Trajectories,
        TrajectoryConversion,
        UserProfileRepository,
        WebSearchRepository,
    )
    from cloud_agent.ports.admin_queries import (
        AdminAccountImpactQueries,
        AdminConversationQueries,
        AdminCredentialQueries,
        AdminDatabaseQueries,
        AdminOverviewQueries,
        AdminRunQueries,
        AdminSandboxQueries,
        AdminUsageQueries,
    )
    from cloud_agent.ports.change_wakes import ChangeWakes
    from cloud_agent.ports.environment_snapshots import EnvironmentSnapshotRepository
    from cloud_agent.ports.environments import EnvironmentRepository
    from cloud_agent.ports.metrics import MetricsQueries
    from cloud_agent.ports.sandbox_incidents import SandboxIncidentRepository


class Storage:
    """Every persistence capability this service has, assembled over one pool."""

    def __init__(self, pool: asyncpg.Pool, wakes: ChangeWakes | None = None) -> None:
        """Build one implementation per capability against the caller's pool.

        ``wakes`` hears what a transaction that stored job events, queued an environment run or
        reserved a conversation's first sandbox changed, once it committed: the lifespan passes
        its process's notifier. Without one, each such commit notifies every listener at once.
        """
        wakes = wakes if wakes is not None else PostgresChangeWakes(pool)
        self._admin_read_models(pool)
        self.environments: EnvironmentRepository = PostgresEnvironmentRepository(pool, wakes)
        self.environment_snapshots: EnvironmentSnapshotRepository = (
            PostgresEnvironmentSnapshotRepository(pool, wakes)
        )
        self._attempts(pool, wakes)
        self._admin_access(pool)
        self.compute_resources: ComputeResourceRepository = PostgresComputeResourceRepository(pool)
        self._conversations(pool)
        self.credential_queries: CredentialQueries = PostgresCredentialQueries(pool)
        self.file_activity_queries: FileActivityQueries = PostgresFileActivityQueries(pool)
        self.file_restores: FileRestoreRepository = PostgresFileRestoreRepository(pool)
        self.github_relay: GitHubRelayRepository = PostgresGitHubRelayRepository(pool)
        self.goals: GoalRepository = PostgresGoalRepository(pool)
        self.goal_wakeups: GoalWakeupRepository = PostgresGoalWakeupRepository(pool)
        self.host_capacity: HostCapacityRepository = PostgresHostCapacityRepository(pool)
        self.host_pool: HostPoolRepository = PostgresHostPoolRepository(pool)
        self.ledger: LedgerRepository = PostgresLedgerRepository(pool)
        self.mcp: McpConnectionRepository = PostgresMcpConnectionRepository(pool)
        self.operation_measurements: OperationMeasurements = PostgresOperationMeasurementRepository(
            pool
        )
        self.mcp_catalog: McpCatalogRepository = PostgresMcpCatalogRepository(pool)
        self.model_preferences = PostgresModelPreferenceRepository(pool)
        self.notification_maintenance = PostgresNotificationMaintenanceRepository(pool)
        self.owner_usage: OwnerUsageQueries = PostgresOwnerUsageRepository(pool)
        self.context_queries: ContextQueries = PostgresContextQueries(pool)
        self.command_executions: CommandExecutionQueries = PostgresCommandExecutionQueries(pool)
        self.profiling_control: ProfilingControl = PostgresProfilingControlRepository(pool)
        self.residency: ResidencyRepository = PostgresResidencyRepository(pool)
        self.sandbox: SandboxRepository = PostgresSandboxRepository(pool, wakes)
        self.sandbox_incidents: SandboxIncidentRepository = PostgresSandboxIncidentRepository(
            pool, wakes
        )
        self.session_fork: SessionForkRepository = PostgresSessionForkRepository(pool)
        self.settings: SettingsRepository = PostgresSettingsRepository(pool)
        self.skills: SkillRepository = PostgresSkillRepository(pool)
        self.attachments: AttachmentRepository = PostgresAttachmentRepository(pool)
        self.source_control: SourceControlRepository = PostgresSourceControlRepository(pool)
        self.ssh_servers: SshServerRepository = PostgresSshServerRepository(pool)
        self.model_connections: ModelConnectionRepository = PostgresModelConnectionRepository(pool)
        self._subscriptions(pool)
        self.operator_models: OperatorModelRepository = PostgresOperatorModelRepository(pool)
        self.work_insights = PostgresWorkInsightsRepository(pool)
        self.agent_memory: AgentMemoryRepository = PostgresAgentMemoryRepository(pool)
        self.user_profile: UserProfileRepository = PostgresUserProfileRepository(pool)
        self.teams = PostgresTeamRepository(pool)
        self.team_admin: TeamAdminQueries = PostgresTeamAdminQueries(pool)
        self.web_search: WebSearchRepository = PostgresWebSearchRepository(pool)
        self.local_accounts: LocalAccountRepository = PostgresLocalAccountRepository(pool)
        self.owner_work: OwnerWorkTermination = PostgresOwnerWorkRepository(pool)

    def _attempts(self, pool: asyncpg.Pool, wakes: ChangeWakes) -> None:
        """The runs of a turn: what drives them, and what is recorded and derived of them."""
        self.attempt_commands: AttemptCommands = PostgresAttemptCommands(pool, wakes)
        self.execution_queries: ExecutionQueries = PostgresExecutionQueries(pool)
        self.trajectories: Trajectories = PostgresTrajectoryRepository(pool)
        self.trajectory_conversion: TrajectoryConversion = PostgresTrajectoryConversion(pool)
        self.attempt_summaries: AttemptSummaries = PostgresAttemptSummaryRepository(pool)

    def _conversations(self, pool: asyncpg.Pool) -> None:
        """Conversations, their waiting messages, and the named projects that group them."""
        self.conversation_commands: ConversationCommands = PostgresConversationCommands(pool)
        self.conversation_queries: ConversationQueries = PostgresConversationQueries(pool)
        self.pending_messages: PendingMessageRepository = PostgresPendingMessageRepository(pool)
        self.projects: ProjectRepository = PostgresProjectRepository(pool)

    def _admin_access(self, pool: asyncpg.Pool) -> None:
        """The admin audit trail, and the named admin tokens whose actions it records."""
        self.audit: AuditRepository = PostgresAuditRepository(pool)
        self.audit_log: AuditLogQueries = PostgresAuditLogRepository(pool)
        self.admin_tokens: AdminTokenRepository = PostgresAdminTokenRepository(pool)

    def _subscriptions(self, pool: asyncpg.Pool) -> None:
        """What owners' own vendor sign-ins keep: their logins, and the models they offer."""
        self.subscription_logins: SubscriptionLoginRepository = PostgresSubscriptionLoginRepository(
            pool
        )
        self.subscription_models: SubscriptionModelRepository = PostgresSubscriptionModelRepository(
            pool
        )

    def _admin_read_models(self, pool: asyncpg.Pool) -> None:
        """The admin read models, and the read behind the private metrics endpoint."""
        self.admin_account_impact: AdminAccountImpactQueries = PostgresAdminAccountImpactQueries(
            pool
        )
        self.admin_conversations: AdminConversationQueries = PostgresAdminConversationQueries(pool)
        self.admin_credentials: AdminCredentialQueries = PostgresAdminCredentialQueries(pool)
        self.admin_database: AdminDatabaseQueries = PostgresAdminDatabaseQueries(pool)
        self.admin_overview: AdminOverviewQueries = PostgresAdminOverviewQueries(pool)
        self.admin_runs: AdminRunQueries = PostgresAdminRunQueries(pool)
        self.admin_sandboxes: AdminSandboxQueries = PostgresAdminSandboxQueries(pool)
        self.admin_usage: AdminUsageQueries = PostgresAdminUsageQueries(pool)
        self.metrics: MetricsQueries = PostgresMetricsQueries(pool)
