import type { AgentConfigApi } from '@/lib/api/agents';
import type { TranslationKey } from '@/lib/i18n/translate';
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
 * still be theirs, so no choice is made or taken away because of it. Not where GitHub withholds
 * some: that is its answer, until something changes there. While the list is read again, what it
 * withheld last is shown and the next answer is waited for.
 */
export function reposIncomplete(config: AgentConfigApi | null): boolean {
  return Boolean(
    config?.github_connected &&
    config.repos_incomplete &&
    (config.repos_reading || !config.repos_withheld),
  );
}

/** What stands between the account and its repositories, which New task says over the task box. */
export type SourceControlNeed = 'service' | 'github' | 'withheld' | 'reading' | 'repositories';

/**
 * What the pages say of GitHub. `reading`: only the list is not complete yet. `note` is what the
 * list says of itself then, and where GitHub did not answer or withholds some.
 */
export function sourceControlState(config: AgentConfigApi | null) {
  const incomplete = reposIncomplete(config);
  const reading = incomplete && Boolean(config!.repos_reading);
  const withheld = Boolean(config?.github_connected && config.repos_withheld);
  let needs: SourceControlNeed | null = null;
  if (config?.github_load_status === 'unavailable') needs = 'service';
  else if (withheld) needs = config!.repos.length ? null : 'withheld';
  else if (incomplete && !reading) needs = 'github';
  // A list still being read says so itself, once there is one.
  else if (config?.github_connected && !config.repos.length)
    needs = reading ? 'reading' : 'repositories';
  const note: TranslationKey | null = reading
    ? 'connect.stillReading'
    : withheld
      ? 'connect.bodyWithheld'
      : incomplete
        ? 'connect.bodyUnreachable'
        : null;
  return { needs, reading, note };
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
