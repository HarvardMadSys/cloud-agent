import {
  getAgentIntegrations,
  type AgentIntegrationProvider,
  type AgentIntegrationProviderApi,
} from '@/lib/api/agents';

/**
 * Where an owner adds repositories: the App's installation page or, while no installation is
 * recorded, connecting again. GitHub keeps the browser on its own page when the App is installed
 * already, so an installation the service has yet to record would never be; connecting reads them
 * all, and offers the installation page when there is none.
 */
export function repositoriesUrl({
  accounts,
  connect_url: connect,
  manage_url: manage,
}: Pick<AgentIntegrationProviderApi, 'accounts' | 'connect_url' | 'manage_url'>): string | null {
  return (accounts.length ? manage : (connect ?? manage)) ?? null;
}

/**
 * Where GitHub takes the owner for one step, or `null` when this deployment cannot send them
 * there. `manage`, to choose repositories, falls back to connecting. Read at the moment of
 * leaving: each link carries a single-use state that expires in minutes.
 */
export async function githubAccessUrl(kind: 'connect' | 'manage'): Promise<string | null> {
  const { providers } = await getAgentIntegrations();
  const github = providers.find((provider) => provider.provider === 'github');
  if (!github) return null;
  return (kind === 'manage' ? repositoriesUrl(github) : null) ?? github.connect_url ?? null;
}

/** Where connecting `provider` starts, with a new state, or `null` when it cannot. */
export async function connectUrl(provider: AgentIntegrationProvider): Promise<string | null> {
  const { providers } = await getAgentIntegrations();
  return providers.find((entry) => entry.provider === provider)?.connect_url ?? null;
}

/** Its own function so a test can stand in for the browser. */
export function leaveFor(url: string): void {
  window.location.assign(url);
}
