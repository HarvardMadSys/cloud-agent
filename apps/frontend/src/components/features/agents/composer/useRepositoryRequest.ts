import { useEffect, useRef } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';

interface RequestDraft {
  task: string;
  repo: string;
  runtime: string;
}

/** The composer state a repository request sets. */
interface RequestSetters {
  setRuntime: (runtime: string) => void;
  setRepo: (repo: string) => void;
  setUnavailableRepo: (repo: string | null) => void;
  setRepoPickerFromTask: (fromTask: boolean) => void;
  setRepoPickerOpen: (open: boolean) => void;
}

/**
 * The one place a repository is chosen for the owner: they opened the page from a project's "New
 * task in …". Applied when the request changes, so refreshing the list cannot overwrite a choice
 * made since. An unavailable request is reported and leaves the choice empty. While GitHub is
 * disconnected the request is kept for when the repositories come back.
 */
export function useRepositoryRequest({
  initialRepo,
  config,
  draft,
  setRuntime,
  setRepo,
  setUnavailableRepo,
  setRepoPickerFromTask,
  setRepoPickerOpen,
}: {
  initialRepo: string | undefined;
  config: AgentConfigApi | null;
  draft: RequestDraft | null;
} & RequestSetters) {
  const appliedRequest = useRef<string | null>(null);
  useEffect(() => {
    const set = {
      setRuntime,
      setRepo,
      setUnavailableRepo,
      setRepoPickerFromTask,
      setRepoPickerOpen,
    };
    // It needs no connection and is always on offer.
    if (initialRepo === TEMPORARY_WORKSPACE) {
      if (!config || appliedRequest.current === initialRepo) return;
      appliedRequest.current = initialRepo;
      setRepo(TEMPORARY_WORKSPACE);
      setUnavailableRepo(null);
      return;
    }
    if (!config?.github_connected || appliedRequest.current === (initialRepo ?? '')) return;
    const first = appliedRequest.current === null;
    appliedRequest.current = initialRepo ?? '';
    // Back from GitHub: the owner's own last choices outrank the link that opened the page.
    if (first && draft && restoreDraft(config, draft, initialRepo, set)) return;
    applyRequest(config, draft, initialRepo, first, set);
  }, [
    config,
    draft,
    initialRepo,
    setRuntime,
    setRepo,
    setUnavailableRepo,
    setRepoPickerFromTask,
    setRepoPickerOpen,
  ]);
}

/**
 * Puts back the draft's agent and repository where they are still on offer. True when the
 * repository was put back, which settles the request.
 */
function restoreDraft(
  config: AgentConfigApi,
  draft: RequestDraft,
  initialRepo: string | undefined,
  { setRuntime, setRepo, setUnavailableRepo }: RequestSetters,
): boolean {
  if (draft.runtime && config.runtimes.includes(draft.runtime)) setRuntime(draft.runtime);
  if (
    (!initialRepo || draft.repo === initialRepo) &&
    draft.repo &&
    (draft.repo === TEMPORARY_WORKSPACE || config.repos.includes(draft.repo))
  ) {
    setRepo(draft.repo);
    setUnavailableRepo(null);
    return true;
  }
  return false;
}

/** Chooses the repository the link asked for, or none, and says when it is not on offer. */
function applyRequest(
  config: AgentConfigApi,
  draft: RequestDraft | null,
  initialRepo: string | undefined,
  first: boolean,
  { setRepo, setUnavailableRepo, setRepoPickerFromTask, setRepoPickerOpen }: RequestSetters,
) {
  const available = Boolean(initialRepo && config.repos.includes(initialRepo));
  setRepo(available ? initialRepo! : config.repos.length === 0 ? TEMPORARY_WORKSPACE : '');
  setUnavailableRepo(initialRepo && !available ? initialRepo : null);
  // Back with a task written and nowhere to run it yet: ask where, as Enter would have.
  if (first && draft?.task.trim() && !available && config.repos.length > 0) {
    setRepoPickerFromTask(true);
    setRepoPickerOpen(true);
  }
}
