import { getAgentIntegrations } from '@/lib/api/agents';

/**
 * Where GitHub takes the owner for one step, or `null` when this deployment cannot send them
 * there. `manage`, the App's installation page, falls back to connecting. Read at the moment of
 * leaving: each link carries a single-use state that expires in minutes.
 */
export async function githubAccessUrl(kind: 'connect' | 'manage'): Promise<string | null> {
  const { providers } = await getAgentIntegrations();
  const github = providers.find((provider) => provider.provider === 'github');
  if (!github) return null;
  return (kind === 'manage' ? github.manage_url : null) ?? github.connect_url ?? null;
}

/** Its own function so a test can stand in for the browser. */
export function leaveFor(url: string): void {
  window.location.assign(url);
}
