"""Postgres implementations of the capabilities the ports declare, one module each."""

from __future__ import annotations

from cloud_agent.storage.repositories.accounts import PostgresLocalAccountRepository
from cloud_agent.storage.repositories.admin_tokens import PostgresAdminTokenRepository
from cloud_agent.storage.repositories.agent_memory import PostgresAgentMemoryRepository
from cloud_agent.storage.repositories.attachments import PostgresAttachmentRepository
from cloud_agent.storage.repositories.attempt_commands import PostgresAttemptCommands
from cloud_agent.storage.repositories.attempt_summaries import PostgresAttemptSummaryRepository
from cloud_agent.storage.repositories.audit import PostgresAuditRepository
from cloud_agent.storage.repositories.audit_log import PostgresAuditLogRepository
from cloud_agent.storage.repositories.change_wakes import PostgresChangeWakes
from cloud_agent.storage.repositories.command_execution_queries import (
    PostgresCommandExecutionQueries,
)
from cloud_agent.storage.repositories.compute import PostgresComputeResourceRepository
from cloud_agent.storage.repositories.configuration import PostgresConfigurationRepository
from cloud_agent.storage.repositories.context_queries import PostgresContextQueries
from cloud_agent.storage.repositories.conversation_commands import PostgresConversationCommands
from cloud_agent.storage.repositories.conversation_queries import PostgresConversationQueries
from cloud_agent.storage.repositories.credential_queries import PostgresCredentialQueries
from cloud_agent.storage.repositories.execution_queries import PostgresExecutionQueries
from cloud_agent.storage.repositories.file_activity import PostgresFileActivityQueries
from cloud_agent.storage.repositories.file_restores import PostgresFileRestoreRepository
from cloud_agent.storage.repositories.github_relay import PostgresGitHubRelayRepository
from cloud_agent.storage.repositories.goal_wakeups import PostgresGoalWakeupRepository
from cloud_agent.storage.repositories.goals import PostgresGoalRepository
from cloud_agent.storage.repositories.host_capacity import PostgresHostCapacityRepository
from cloud_agent.storage.repositories.host_pool import PostgresHostPoolRepository
from cloud_agent.storage.repositories.ledger import PostgresLedgerRepository
from cloud_agent.storage.repositories.mcp import PostgresMcpConnectionRepository
from cloud_agent.storage.repositories.mcp_catalog import PostgresMcpCatalogRepository
from cloud_agent.storage.repositories.metrics import PostgresMetricsQueries
from cloud_agent.storage.repositories.model_connections import (
    PostgresModelConnectionRepository,
)
from cloud_agent.storage.repositories.model_preferences import (
    PostgresModelPreferenceRepository,
)
from cloud_agent.storage.repositories.notification_maintenance import (
    PostgresNotificationMaintenanceRepository,
)
from cloud_agent.storage.repositories.operation_measurements import (
    PostgresOperationMeasurementRepository,
)
from cloud_agent.storage.repositories.operator_models import PostgresOperatorModelRepository
from cloud_agent.storage.repositories.owner_usage import PostgresOwnerUsageRepository
from cloud_agent.storage.repositories.owner_work import PostgresOwnerWorkRepository
from cloud_agent.storage.repositories.pending_messages import PostgresPendingMessageRepository
from cloud_agent.storage.repositories.profiling_control import (
    PostgresProfilingControlRepository,
)
from cloud_agent.storage.repositories.projects import PostgresProjectRepository
from cloud_agent.storage.repositories.residency import PostgresResidencyRepository
from cloud_agent.storage.repositories.sandbox.repository import PostgresSandboxRepository
from cloud_agent.storage.repositories.sandbox_incidents import PostgresSandboxIncidentRepository
from cloud_agent.storage.repositories.session_fork import PostgresSessionForkRepository
from cloud_agent.storage.repositories.settings import PostgresSettingsRepository
from cloud_agent.storage.repositories.skills import PostgresSkillRepository
from cloud_agent.storage.repositories.source_control import PostgresSourceControlRepository
from cloud_agent.storage.repositories.ssh_servers import PostgresSshServerRepository
from cloud_agent.storage.repositories.subscription_logins import (
    PostgresSubscriptionLoginRepository,
)
from cloud_agent.storage.repositories.subscription_models import (
    PostgresSubscriptionModelRepository,
)
from cloud_agent.storage.repositories.team_admin import PostgresTeamAdminQueries
from cloud_agent.storage.repositories.teams import PostgresTeamRepository
from cloud_agent.storage.repositories.trajectories import PostgresTrajectoryRepository
from cloud_agent.storage.repositories.trajectory_conversion import PostgresTrajectoryConversion
from cloud_agent.storage.repositories.user_profile import PostgresUserProfileRepository
from cloud_agent.storage.repositories.web_search import PostgresWebSearchRepository
from cloud_agent.storage.repositories.work_insights import PostgresWorkInsightsRepository

__all__ = [
    "PostgresAdminTokenRepository",
    "PostgresAgentMemoryRepository",
    "PostgresAttachmentRepository",
    "PostgresAttemptCommands",
    "PostgresAttemptSummaryRepository",
    "PostgresAuditLogRepository",
    "PostgresAuditRepository",
    "PostgresChangeWakes",
    "PostgresCommandExecutionQueries",
    "PostgresComputeResourceRepository",
    "PostgresConfigurationRepository",
    "PostgresContextQueries",
    "PostgresConversationCommands",
    "PostgresConversationQueries",
    "PostgresCredentialQueries",
    "PostgresExecutionQueries",
    "PostgresFileActivityQueries",
    "PostgresFileRestoreRepository",
    "PostgresGitHubRelayRepository",
    "PostgresGoalRepository",
    "PostgresGoalWakeupRepository",
    "PostgresHostCapacityRepository",
    "PostgresHostPoolRepository",
    "PostgresLedgerRepository",
    "PostgresLocalAccountRepository",
    "PostgresMcpCatalogRepository",
    "PostgresMcpConnectionRepository",
    "PostgresMetricsQueries",
    "PostgresModelConnectionRepository",
    "PostgresModelPreferenceRepository",
    "PostgresNotificationMaintenanceRepository",
    "PostgresOperationMeasurementRepository",
    "PostgresOperatorModelRepository",
    "PostgresOwnerUsageRepository",
    "PostgresOwnerWorkRepository",
    "PostgresPendingMessageRepository",
    "PostgresProfilingControlRepository",
    "PostgresProjectRepository",
    "PostgresResidencyRepository",
    "PostgresSandboxIncidentRepository",
    "PostgresSandboxRepository",
    "PostgresSessionForkRepository",
    "PostgresSettingsRepository",
    "PostgresSkillRepository",
    "PostgresSourceControlRepository",
    "PostgresSshServerRepository",
    "PostgresSubscriptionLoginRepository",
    "PostgresSubscriptionModelRepository",
    "PostgresTeamAdminQueries",
    "PostgresTeamRepository",
    "PostgresTrajectoryConversion",
    "PostgresTrajectoryRepository",
    "PostgresUserProfileRepository",
    "PostgresWebSearchRepository",
    "PostgresWorkInsightsRepository",
]
