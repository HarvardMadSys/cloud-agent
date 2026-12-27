import type { AgentConfigApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

/**
 * The repositories a task may be sent to now. `/config` lists allowlisted ones with GitHub
 * disconnected too, but choosing one needs the connection.
 */
export function selectableRepos(config: AgentConfigApi | null): string[] {
  return config?.github_connected ? config.repos : [];
}

/**
 * GitHub did not answer for all of the account's repositories: one that `/config` leaves out may
 * still be theirs, so no choice is made or taken away because of it.
 */
export function reposIncomplete(config: AgentConfigApi | null): boolean {
  return Boolean(config?.github_connected && config.repos_incomplete);
}

/** What New task says of GitHub, over the task box where there is a `notice`. */
export function sourceControlState(config: AgentConfigApi | null) {
  const locked = config?.github_load_status === 'unavailable';
  const connected = config?.github_connected === true;
  const unreachable = !locked && reposIncomplete(config);
  // Connected, but the App has been given no repository yet.
  const noRepositories = connected && config.repos.length === 0 && !unreachable;
  return {
    disconnected: config?.github_connected === false,
    unreachable,
    noRepositories,
    notice: locked || unreachable || noRepositories,
  };
}

/** An incomplete `config` with the repositories of the answer `before` it added to its own. */
export function withKnownRepos(
  config: AgentConfigApi,
  before: AgentConfigApi | null | undefined,
): AgentConfigApi {
  if (!reposIncomplete(config) || !before?.github_connected) return config;
  return { ...config, repos: [...new Set([...config.repos, ...before.repos])] };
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
