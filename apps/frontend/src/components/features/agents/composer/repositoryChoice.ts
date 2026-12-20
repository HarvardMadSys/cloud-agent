import type { AgentConfigApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

/**
 * The repositories a task may be sent to now. Choosing one needs a connected
 * GitHub, allowlisted repositories included — `/config` lists those either
 * way — so until then the temporary workspace is the only place to run.
 */
export function selectableRepos(config: AgentConfigApi | null): string[] {
  return config?.github_connected ? config.repos : [];
}

/** A refreshed config must still admit this workspace before a task can run. */
export function canRunInRepository(
  config: AgentConfigApi | null,
  repo: string,
  refreshing: boolean,
) {
  if (!config || refreshing || config.github_load_status === 'unavailable') return false;
  return repo === TEMPORARY_WORKSPACE || (config.github_connected && Boolean(repo));
}
