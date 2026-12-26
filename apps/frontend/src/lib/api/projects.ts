import { announceAgentSessionsChanged } from './agentSessionEvents';
import {
  variableEditPayload,
  type EnvironmentConfig,
  type GlobalEnvironment,
  type SavedEnvironment,
  type VariableEdit,
} from './environments';
import type { ApiSchemas } from './generated';
import { jsonRequest, requestJson, withQuery } from './request';
import type { Sent } from './sent';

export type NamedProjectApi = Sent<ApiSchemas['NamedProjectResponse']>;
export type ProjectRepositoryInputApi = ApiSchemas['ProjectRepositoryInput'];
export type ProjectRepositoryViewApi = Sent<ApiSchemas['ProjectRepositoryView']>;
export type ThreadRepositoryViewApi = Sent<ApiSchemas['ThreadRepositoryView']>;
export type WorkspacePullRequestViewApi = Sent<ApiSchemas['AgentPullRequestSummary']>;
export type NamedProjectDeleteApi = Sent<ApiSchemas['NamedProjectDeleteResponse']>;
export type ProjectConversationsAction = 'keep' | 'archive' | 'delete';

export interface ProjectEnvironmentEnvelope {
  environment: EnvironmentConfig;
  globals: GlobalEnvironment;
}

type ProjectListener = () => void;
const listeners = new Set<ProjectListener>();

export function onNamedProjectsChanged(listener: ProjectListener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

export function announceNamedProjectsChanged(): void {
  for (const listener of listeners) listener();
}

export async function listNamedProjects(signal?: AbortSignal): Promise<NamedProjectApi[]> {
  const res = await requestJson<{ projects: NamedProjectApi[] }>('/v1/agent/named-projects', {
    signal,
  });
  return res.projects;
}

export async function getNamedProject(
  projectId: string,
  signal?: AbortSignal,
): Promise<NamedProjectApi> {
  return requestJson(`/v1/agent/named-projects/${encodeURIComponent(projectId)}`, { signal });
}

export async function createNamedProject(body: {
  name: string;
  repositories: ProjectRepositoryInputApi[];
}): Promise<NamedProjectApi> {
  const created = await requestJson<NamedProjectApi>(
    '/v1/agent/named-projects',
    jsonRequest('POST', body),
  );
  announceNamedProjectsChanged();
  announceAgentSessionsChanged({ threadIds: [] });
  return created;
}

export async function updateNamedProject(
  projectId: string,
  body: {
    revision: number;
    name: string;
    repositories: ProjectRepositoryInputApi[];
  },
): Promise<NamedProjectApi> {
  const updated = await requestJson<NamedProjectApi>(
    `/v1/agent/named-projects/${encodeURIComponent(projectId)}`,
    jsonRequest('PATCH', body),
  );
  announceNamedProjectsChanged();
  announceAgentSessionsChanged({ threadIds: [] });
  return updated;
}

export async function deleteNamedProject(
  projectId: string,
  conversations: ProjectConversationsAction = 'keep',
): Promise<NamedProjectDeleteApi> {
  const path = withQuery(`/v1/agent/named-projects/${encodeURIComponent(projectId)}`, {
    conversations,
  });
  const result = await requestJson<NamedProjectDeleteApi>(path, { method: 'DELETE' });
  announceNamedProjectsChanged();
  announceAgentSessionsChanged({ threadIds: [] });
  return result;
}

function toProjectEnvironmentConfig(
  raw: Omit<SavedEnvironment, 'id'> & { id: string | null; project_id?: string | null },
): EnvironmentConfig {
  return {
    ...raw,
    id: raw.id ?? null,
    repo: null,
  };
}

export async function getNamedProjectEnvironment(
  projectId: string,
  signal?: AbortSignal,
): Promise<ProjectEnvironmentEnvelope> {
  const raw = await requestJson<{
    environment: Omit<SavedEnvironment, 'id'> & { id: string | null; project_id?: string | null };
    globals: GlobalEnvironment;
  }>(`/v1/agent/named-projects/${encodeURIComponent(projectId)}/environment`, { signal });
  return {
    environment: toProjectEnvironmentConfig(raw.environment),
    globals: raw.globals,
  };
}

export async function saveNamedProjectEnvironment(
  projectId: string,
  value: Pick<
    EnvironmentConfig,
    'revision' | 'setup_script' | 'start_script' | 'verify_script' | 'update_script' | 'actions'
  > & {
    variables: VariableEdit[];
  },
): Promise<ProjectEnvironmentEnvelope> {
  const raw = await requestJson<{
    environment: Omit<SavedEnvironment, 'id'> & { id: string | null; project_id?: string | null };
    globals: GlobalEnvironment;
  }>(
    `/v1/agent/named-projects/${encodeURIComponent(projectId)}/environment`,
    jsonRequest('PUT', {
      revision: value.revision,
      setup_script: value.setup_script,
      start_script: value.start_script,
      verify_script: value.verify_script,
      update_script: value.update_script ?? '',
      actions: value.actions,
      variables: variableEditPayload(value.variables),
    }),
  );
  return {
    environment: toProjectEnvironmentConfig(raw.environment),
    globals: raw.globals,
  };
}
