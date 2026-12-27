import { useCallback, useRef, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { isNamedProject, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { reposIncomplete, selectableRepos } from './repositoryChoice';

/** The choice where no repository was ever asked for. */
function unasked(config: AgentConfigApi | null): string {
  return reposIncomplete(config) || selectableRepos(config).length ? '' : TEMPORARY_WORKSPACE;
}

/**
 * The composer's repository, `''` for none. It is empty until the owner picks one: a task changes a
 * real repository, so where it runs is never a default. Only the temporary workspace, which changes
 * none, is chosen when there is no repository on offer and none was ever asked for: a task written
 * for a repository never runs without it by itself.
 *
 * While `provisional`, a kept config that offers none shows that workspace without choosing it: the
 * config that confirms it may offer some. `held` is the choice itself, for the draft.
 *
 * `chosen` says that the owner picked one themselves since `request`, the repository the page was
 * opened for, was applied. It stays true when a later config drops the pick.
 *
 * `settleRepo` drops a choice that a confirmed config no longer offers. `asked` is kept with the
 * draft, or the next visit would take the empty choice for none ever made.
 */
export function useRepositoryChoice(
  draft: { repo: string; repoLost?: boolean } | null,
  config: AgentConfigApi | null,
  provisional: boolean,
  request = '',
) {
  const [held, setRepo] = useState(draft?.repo ?? '');
  const [pickedUnder, setPickedUnder] = useState<string | null>(null);
  // Whether the draft, the link or the owner ever named a real one.
  const asked = useRef(draft?.repoLost === true);
  if ([held, request].some((name) => name && name !== TEMPORARY_WORKSPACE)) asked.current = true;
  const repo = held || (provisional && !asked.current ? unasked(config) : '');
  const pickRepo = useCallback(
    (next: string) => {
      setPickedUnder(request);
      setRepo(next);
    },
    [request],
  );
  /** Sets the repository a request asks for, in place of a pick. */
  const applyRepo = useCallback((next: string) => {
    setPickedUnder(null);
    setRepo(next);
  }, []);
  const settleRepo = useCallback((cfg: AgentConfigApi) => {
    // The GitHub App has not loaded, so nothing is known, and no task can start.
    if (cfg.github_load_status === 'unavailable') return;
    setRepo((current) =>
      current === TEMPORARY_WORKSPACE ||
      (isNamedProject(current) && cfg.github_connected) ||
      (current && (reposIncomplete(cfg) || selectableRepos(cfg).includes(current)))
        ? current
        : asked.current
          ? ''
          : unasked(cfg),
    );
  }, []);
  return {
    repo,
    held,
    asked: asked.current,
    setRepo,
    settleRepo,
    pickRepo,
    applyRepo,
    chosen: pickedUnder === request,
  };
}
