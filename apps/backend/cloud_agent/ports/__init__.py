"""Contracts that have several implementations, and storage ports still to be removed.

A port is a :class:`typing.Protocol` that its callers and its implementations
both import. It stays only while it has several implementations, as
``change_wakes`` and the adapters in ``external`` do. The ones exported here each
repeat one repository: do not add another. A repository's own methods and their
docstrings are its contract, and callers reach them through
``cloud_agent.storage.assembly.Storage``. Nothing here imports
``cloud_agent.storage``.
"""

from __future__ import annotations

from cloud_agent.ports.accounts import LocalAccountRepository, OwnerWorkTermination
from cloud_agent.ports.admin_tokens import AdminTokenRepository
from cloud_agent.ports.agent_memory import AgentMemoryRepository
from cloud_agent.ports.attachments import AttachmentRepository
from cloud_agent.ports.attempt_commands import AttemptCommands
from cloud_agent.ports.attempt_summaries import AttemptSummaries
from cloud_agent.ports.audit import AuditRepository
from cloud_agent.ports.audit_log import AuditLogQueries
from cloud_agent.ports.command_executions import CommandExecutionQueries
from cloud_agent.ports.compute_resources import ComputeResourceRepository
from cloud_agent.ports.context_queries import ContextQueries
from cloud_agent.ports.conversation_commands import ConversationCommands
from cloud_agent.ports.conversation_queries import ConversationQueries
from cloud_agent.ports.credential_queries import CredentialQueries
from cloud_agent.ports.environments import (
    EnvironmentBindingRepository,
    EnvironmentConfigurationRepository,
    EnvironmentExecutionRepository,
    EnvironmentRepository,
    EnvironmentRunRepository,
    EnvironmentWorkspaceRepository,
)
from cloud_agent.ports.execution_queries import ExecutionQueries
from cloud_agent.ports.file_activity import FileActivityQueries
from cloud_agent.ports.file_restores import FileRestoreRepository
from cloud_agent.ports.github_relay import GitHubRelayRepository
from cloud_agent.ports.goal_wakeups import GoalWakeupRepository
from cloud_agent.ports.goals import GoalRepository
from cloud_agent.ports.host_capacity import HostCapacityRepository
from cloud_agent.ports.host_pool import HostPoolRepository
from cloud_agent.ports.ledger import LedgerRepository
from cloud_agent.ports.mcp import McpConnectionRepository
from cloud_agent.ports.mcp_catalog import McpCatalogRepository
from cloud_agent.ports.model_connections import ModelConnectionRepository
from cloud_agent.ports.operation_measurements import (
    MeasurementWriteResult,
    OperationMeasurements,
)
from cloud_agent.ports.operator_models import OperatorModelRepository
from cloud_agent.ports.owner_usage import OwnerUsageQueries
from cloud_agent.ports.pending_messages import PendingMessageRepository
from cloud_agent.ports.profiling_control import ProfilingControl
from cloud_agent.ports.projects import ProjectRepository
from cloud_agent.ports.residency import ResidencyRepository
from cloud_agent.ports.sandbox import SandboxRepository
from cloud_agent.ports.session_fork import SessionForkRepository
from cloud_agent.ports.settings import SettingsRepository
from cloud_agent.ports.skills import SkillRepository
from cloud_agent.ports.source_control import SourceControlRepository
from cloud_agent.ports.ssh_servers import SshServerRepository
from cloud_agent.ports.subscription_logins import SubscriptionLoginRepository
from cloud_agent.ports.subscription_models import SubscriptionModelRepository
from cloud_agent.ports.team_admin import TeamAdminQueries
from cloud_agent.ports.trajectories import Trajectories
from cloud_agent.ports.trajectory_conversion import TrajectoryConversion
from cloud_agent.ports.user_profile import UserProfileRepository
from cloud_agent.ports.web_search import WebSearchAdmission, WebSearchRepository

__all__ = [
    "AdminTokenRepository",
    "AgentMemoryRepository",
    "AttachmentRepository",
    "AttemptCommands",
    "AttemptSummaries",
    "AuditLogQueries",
    "AuditRepository",
    "CommandExecutionQueries",
    "ComputeResourceRepository",
    "ContextQueries",
    "ConversationCommands",
    "ConversationQueries",
    "CredentialQueries",
    "EnvironmentBindingRepository",
    "EnvironmentConfigurationRepository",
    "EnvironmentExecutionRepository",
    "EnvironmentRepository",
    "EnvironmentRunRepository",
    "EnvironmentWorkspaceRepository",
    "ExecutionQueries",
    "FileActivityQueries",
    "FileRestoreRepository",
    "GitHubRelayRepository",
    "GoalRepository",
    "GoalWakeupRepository",
    "HostCapacityRepository",
    "HostPoolRepository",
    "LedgerRepository",
    "LocalAccountRepository",
    "McpCatalogRepository",
    "McpConnectionRepository",
    "MeasurementWriteResult",
    "ModelConnectionRepository",
    "OperationMeasurements",
    "OperatorModelRepository",
    "OwnerUsageQueries",
    "OwnerWorkTermination",
    "PendingMessageRepository",
    "ProfilingControl",
    "ProjectRepository",
    "ResidencyRepository",
    "SandboxRepository",
    "SessionForkRepository",
    "SettingsRepository",
    "SkillRepository",
    "SourceControlRepository",
    "SshServerRepository",
    "SubscriptionLoginRepository",
    "SubscriptionModelRepository",
    "TeamAdminQueries",
    "Trajectories",
    "TrajectoryConversion",
    "UserProfileRepository",
    "WebSearchAdmission",
    "WebSearchRepository",
]
