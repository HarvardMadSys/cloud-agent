import type { ApiSchemas } from '../generated';
import { jsonRequest, requestJson, requestOk } from '../request';
import type { Sent } from '../sent';
import type { TranslationKey } from '@/lib/i18n/translate';
import { worded } from '@/lib/utils/errors';

export type CreateGitHubRepositoryRequest = ApiSchemas['CreateGitHubRepositoryRequest'];

/** `accessible`: whether the connected GitHub App can already use the repository. */
export type CreatedGitHubRepository = ApiSchemas['CreateGitHubRepositoryResponse'];

/** Never retried automatically: a failed response can follow a repository GitHub did create. */
export async function createGitHubRepository(
  request: CreateGitHubRepositoryRequest,
): Promise<CreatedGitHubRepository> {
  return requestJson('/v1/agent/repositories', jsonRequest('POST', request));
}

export type AgentIntegrationProvider = ApiSchemas['SourceControlProviderResponse']['provider'];

/** The deployment's side of a provider, not the user's connection to it. */
export type SourceControlLoadStatus = ApiSchemas['SourceControlProviderResponse']['load_status'];

export type AgentIntegrationAccountApi = Sent<ApiSchemas['SourceControlAccount']>;

export type AgentIntegrationProviderApi = Sent<ApiSchemas['SourceControlProviderResponse']>;

export type AgentIntegrationsApi = Sent<ApiSchemas['SourceControlIntegrationsResponse']>;

export async function getAgentIntegrations(signal?: AbortSignal): Promise<AgentIntegrationsApi> {
  return requestJson('/v1/agent/integrations', { signal });
}

export type GitHubConnectionApi = Sent<ApiSchemas['GitHubConnectionResponse']>;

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

export type ConnectOutcomeApi = Sent<ApiSchemas['ConnectOutcomeResponse']>;

/** What became of the authorization `state` belongs to, when connecting did not answer. */
export async function getConnectOutcome(
  provider: AgentIntegrationProvider,
  state: string,
  signal?: AbortSignal,
): Promise<ConnectOutcomeApi> {
  return requestJson<ConnectOutcomeApi>('/v1/agent/integrations/connect/outcome', {
    ...jsonRequest('POST', { provider, state }),
    signal,
  });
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

/** `truncated`: the repository may have branches that `branches` leaves out. */
export type RepoBranchesApi = Sent<ApiSchemas['RepoBranchesResponse']>;

export async function listRepoBranches(repo: string): Promise<RepoBranchesApi> {
  return requestJson(`/v1/agent/branches?repo=${encodeURIComponent(repo)}`);
}
