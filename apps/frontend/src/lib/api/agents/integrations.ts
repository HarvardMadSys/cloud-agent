import { jsonRequest, requestJson, requestOk } from '../request';
import type { TranslationKey } from '@/lib/i18n/translate';
import { worded } from '@/lib/utils/errors';

export interface CreateGitHubRepositoryRequest {
  name: string;
  description?: string;
  private: boolean;
}

export interface CreatedGitHubRepository {
  repo: string;
  web_url: string;
  /** Whether the connected GitHub App can already use the repository. */
  accessible: boolean;
}

/** Never retried automatically: a failed response can follow a repository GitHub did create. */
export async function createGitHubRepository(
  request: CreateGitHubRepositoryRequest,
): Promise<CreatedGitHubRepository> {
  return requestJson('/v1/agent/repositories', jsonRequest('POST', request));
}

export type AgentIntegrationProvider = 'github' | 'gitlab';

/** The deployment's side of a provider, not the user's connection to it. */
export type SourceControlLoadStatus = 'unconfigured' | 'unavailable' | 'ready';

export interface AgentIntegrationAccountApi {
  id: string;
  label: string;
}

export interface AgentIntegrationProviderApi {
  provider: AgentIntegrationProvider;
  configured: boolean;
  connected: boolean;
  connect_url: string | null;
  manage_url?: string | null;
  capabilities: string[];
  accounts: AgentIntegrationAccountApi[];
  repositories: unknown[];
  error?: string | null;
  load_status?: SourceControlLoadStatus;
}

export interface AgentIntegrationsApi {
  providers: AgentIntegrationProviderApi[];
}

export async function getAgentIntegrations(): Promise<AgentIntegrationsApi> {
  return requestJson('/v1/agent/integrations');
}

export interface GitHubConnectionApi {
  connections: unknown[];
  install_url: string | null;
}

/** Refusals said in the reader's language, by code (`_busy` in `api/source_control.py`). */
const DISCONNECT_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  source_control_busy: 'integrations.refused.busy',
};

/** The same for connecting (`_busy` and `_oauth_error` there). */
const CONNECT_REFUSALS: Readonly<Record<string, TranslationKey>> = {
  source_control_busy: 'integrations.refused.connectBusy',
  oauth_state_invalid: 'integrations.refused.expired',
  source_control_connect_failed: 'integrations.refused.failed',
};

export async function connectGitHub(code: string, state: string): Promise<GitHubConnectionApi> {
  return requestJson<GitHubConnectionApi>(
    '/v1/agent/integrations/github/connect',
    jsonRequest('POST', { code, state }),
  ).catch(worded(CONNECT_REFUSALS));
}

export async function connectGitLab(
  code: string,
  state: string,
): Promise<AgentIntegrationProviderApi> {
  return requestJson<AgentIntegrationProviderApi>(
    '/v1/agent/integrations/gitlab/connect',
    jsonRequest('POST', { code, state }),
  ).catch(worded(CONNECT_REFUSALS));
}

/**
 * Forgets the token, the account and every installation, and withdraws the App's authorization at
 * GitHub.
 */
export async function disconnectGitHubAccount(): Promise<AgentIntegrationsApi> {
  return requestJson<AgentIntegrationsApi>('/v1/agent/integrations/github', {
    method: 'DELETE',
  }).catch(worded(DISCONNECT_REFUSALS));
}

export async function disconnectAgentIntegration(
  provider: AgentIntegrationProvider,
  connectionId: string,
): Promise<void> {
  await requestOk(
    `/v1/agent/integrations/${provider}/connections/${encodeURIComponent(connectionId)}`,
    { method: 'DELETE' },
  ).catch(worded(DISCONNECT_REFUSALS));
}

export interface RepoBranchesApi {
  default: string | null;
  branches: string[];
  /** The repository may have branches that `branches` leaves out. */
  truncated?: boolean;
}

export async function listRepoBranches(repo: string): Promise<RepoBranchesApi> {
  return requestJson(`/v1/agent/branches?repo=${encodeURIComponent(repo)}`);
}
