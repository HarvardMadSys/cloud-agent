import { useCallback, useState } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { selectableRepos } from './repositoryChoice';

/**
 * The composer's repository, `''` for none. It is empty until the owner picks one: a task changes a
 * real repository, so where it runs is never a default. Only the temporary workspace, which changes
 * none, is chosen when there is no repository on offer.
 *
 * While `provisional`, a kept config that offers none shows that workspace without choosing it: the
 * config that confirms it may offer some. `held` is the choice itself, for the draft.
 *
 * `chosen` says that the owner picked one themselves since `request`, the repository the page was
 * opened for, was applied. It stays true when a later config drops the pick.
 */
export function useRepositoryChoice(
  drafted: string | undefined,
  config: AgentConfigApi | null,
  provisional: boolean,
  request = '',
) {
  const [held, setRepo] = useState(drafted ?? '');
  const [pickedUnder, setPickedUnder] = useState<string | null>(null);
  const none = provisional && selectableRepos(config).length === 0;
  const repo = held || (none ? TEMPORARY_WORKSPACE : '');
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
  return { repo, held, setRepo, pickRepo, applyRepo, chosen: pickedUnder === request };
}
