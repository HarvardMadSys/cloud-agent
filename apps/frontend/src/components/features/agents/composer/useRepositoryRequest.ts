import { useEffect, useRef } from 'react';
import type { AgentConfigApi } from '@/lib/api/agents';
import { isNamedProject, TEMPORARY_WORKSPACE } from '@/lib/temporaryWorkspace';
import { reposIncomplete } from './repositoryChoice';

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
 *
 * From a `provisional` config, the account's last answer, the request is applied only when it is on
 * offer there: one that is not may have been added since. The config that confirms it applies the
 * request when the first could not, or when the repository it gave is gone, and never over an agent
 * or a repository chosen in between.
 *
 * A config that lacks some repositories, as GitHub did not answer, takes the request at its word.
 * The first complete one applies it again.
 */
export function useRepositoryRequest({
  initialRepo,
  config,
  provisional = false,
  chosen = false,
  asked = false,
  draft,
  setRuntime,
  setRepo,
  setUnavailableRepo,
  setRepoPickerFromTask,
  setRepoPickerOpen,
}: {
  initialRepo: string | undefined;
  config: AgentConfigApi | null;
  provisional?: boolean;
  /** Whether the owner picked a repository themselves since this request was made. */
  chosen?: boolean;
  /** Whether a real repository was ever asked for. */
  asked?: boolean;
  draft: RequestDraft | null;
} & RequestSetters) {
  const applied = useRef<AppliedRequest | null>(null);
  // The composer has been drawn from a provisional config, with the draft's agent.
  const drawnEarly = useRef(false);
  const owned = useRef(chosen);
  owned.current = chosen;
  const askedFor = useRef(asked);
  askedFor.current = asked;
  useEffect(() => {
    const set = {
      setRuntime,
      setRepo,
      setUnavailableRepo,
      setRepoPickerFromTask,
      setRepoPickerOpen,
    };
    if (provisional) drawnEarly.current = true;
    const before = applied.current;
    const next = nextRequest(before, initialRepo, config, provisional, draft);
    if (!config || !next) return;
    applied.current = next;
    // It needs no connection and is always on offer.
    if (initialRepo === TEMPORARY_WORKSPACE) {
      setRepo(TEMPORARY_WORKSPACE);
      setUnavailableRepo(null);
      return;
    }
    // Picked while the page still waited to apply this request, or to confirm it. A pick that the
    // confirmed config has dropped leaves the choice empty: the request was already turned down.
    if (owned.current) return;
    const early = drawnEarly.current;
    if (reposIncomplete(config)) drawnEarly.current = true;
    // Back from GitHub: the owner's own last choices outrank the link that opened the page.
    if (next.first && draft && restoreDraft(config, draft, initialRepo, !early, set)) return;
    // Once drawn, the picker would open under a reader who is already writing.
    const none = askedFor.current ? '' : TEMPORARY_WORKSPACE;
    applyRequest(config, draft, initialRepo, none, next.first && (provisional || !early), set);
  }, [
    config,
    provisional,
    draft,
    initialRepo,
    setRuntime,
    setRepo,
    setUnavailableRepo,
    setRepoPickerFromTask,
    setRepoPickerOpen,
  ]);
}

interface AppliedRequest {
  request: string;
  /**
   * Applied from a provisional or incomplete config, so the one that confirms it applies the
   * request again.
   */
  provisional: boolean;
  /** The page opened with it, so the draft's choices count. */
  first: boolean;
}

/** The request to apply now, or null while there is none, or it waits for a config. */
function nextRequest(
  before: AppliedRequest | null,
  initialRepo: string | undefined,
  config: AgentConfigApi | null,
  provisional: boolean,
  draft: RequestDraft | null,
): AppliedRequest | null {
  const request = initialRepo ?? '';
  const again = before?.request === request;
  const unconfirmed = provisional || reposIncomplete(config);
  if (again && (unconfirmed || !before.provisional)) return null;
  const next = { request, provisional: unconfirmed, first: again ? before.first : before === null };
  if (!config || request === TEMPORARY_WORKSPACE) return config && { ...next, provisional: false };
  if (!config.github_connected) return null;
  return provisional && !onOffer(config, request || draft?.repo) ? null : next;
}

/** Whether `config` lists repositories, `wanted` among them when there is one. */
function onOffer(config: AgentConfigApi, wanted: string | undefined): boolean {
  if (isNamedProject(wanted)) return config.github_connected;
  if (config.repos.length === 0) return false;
  return !wanted || wanted === TEMPORARY_WORKSPACE || config.repos.includes(wanted);
}

/**
 * Puts back the draft's repository where it is still on offer, and with `agent` its agent. True
 * when the repository was put back, which settles the request.
 */
function restoreDraft(
  config: AgentConfigApi,
  draft: RequestDraft,
  initialRepo: string | undefined,
  agent: boolean,
  { setRuntime, setRepo, setUnavailableRepo }: RequestSetters,
): boolean {
  if (agent && draft.runtime && config.runtimes.includes(draft.runtime)) setRuntime(draft.runtime);
  if (
    (!initialRepo || draft.repo === initialRepo) &&
    draft.repo &&
    (draft.repo === TEMPORARY_WORKSPACE ||
      (isNamedProject(draft.repo) && config.github_connected) ||
      reposIncomplete(config) ||
      config.repos.includes(draft.repo))
  ) {
    setRepo(draft.repo);
    setUnavailableRepo(null);
    return true;
  }
  return false;
}

/**
 * Chooses the repository the link asked for, or none, and says when it is not on offer. `none` is
 * the choice where the account has no repository at all.
 */
function applyRequest(
  config: AgentConfigApi,
  draft: RequestDraft | null,
  initialRepo: string | undefined,
  none: string,
  ask: boolean,
  { setRepo, setUnavailableRepo, setRepoPickerFromTask, setRepoPickerOpen }: RequestSetters,
) {
  const incomplete = reposIncomplete(config);
  const available = Boolean(initialRepo && (incomplete || onOffer(config, initialRepo)));
  setRepo(available ? initialRepo! : config.repos.length || incomplete ? '' : none);
  setUnavailableRepo(initialRepo && !available ? initialRepo : null);
  // Back with a task written and nowhere to run it yet: ask where, as Enter would have.
  if (ask && draft?.task.trim() && !available && config.repos.length > 0) {
    setRepoPickerFromTask(true);
    setRepoPickerOpen(true);
  }
}
