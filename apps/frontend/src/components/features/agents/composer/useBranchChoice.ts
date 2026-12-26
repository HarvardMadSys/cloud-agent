import { useCallback, useEffect, useRef, useState } from 'react';
import { listRepoBranches, type AgentConfigApi } from '@/lib/api/agents';
import type { Translator } from '@/lib/i18n/translate';
import { isNamedProject } from '@/lib/temporaryWorkspace';

interface BranchDraft {
  repo: string;
  branch: string;
}

/**
 * The branch picker's state. `branch` is `''` for the repository's own default, and
 * `branchOptionsRepo` the repository the list was read for, `null` while it is on its way.
 * `truncated` says that the repository may have branches the list leaves out. `picked` is the
 * owner's own choice, which a list read again for the same repository keeps.
 */
export function useBranchChoice(draft: BranchDraft | null) {
  const [branches, setBranches] = useState<string[]>([]);
  const [truncated, setTruncated] = useState(false);
  const [branch, setBranch] = useState(draft?.branch ?? '');
  const [branchOptionsRepo, setBranchOptionsRepo] = useState<string | null>(null);
  const picked = useRef<BranchDraft | null>(null);
  const pickBranch = useCallback((repo: string, next: string) => {
    picked.current = { repo, branch: next };
    setBranch(next);
  }, []);
  return {
    branches,
    setBranches,
    truncated,
    setTruncated,
    branch,
    setBranch,
    picked,
    pickBranch,
    branchOptionsRepo,
    setBranchOptionsRepo,
  };
}

/**
 * The branch New task's draft keeps for `repo`: only the owner's own pick, now or on an earlier
 * visit. A default the list filled in is read again next time.
 */
export function ownBranch(picked: BranchDraft | null, draft: BranchDraft | null, repo: string) {
  if (picked?.repo === repo) return picked.branch;
  return draft?.repo === repo ? draft.branch : '';
}

/** What the picker says under a list that may leave branches out. */
export function branchListNote(truncated: boolean, t: Translator): string | undefined {
  return truncated ? t('composer.branchesTruncated') : undefined;
}

/**
 * Reload the branches when the repository changes. They are dropped at once, so the previous
 * repository's branch can never be sent with this one.
 */
export function useBranchList(
  {
    setBranches,
    setTruncated,
    setBranch,
    picked,
    setBranchOptionsRepo,
  }: ReturnType<typeof useBranchChoice>,
  repo: string,
  temporary: boolean,
  config: AgentConfigApi | null,
  draft: BranchDraft | null,
) {
  useEffect(() => {
    setBranchOptionsRepo(null);
    setBranches([]);
    setTruncated(false);
    setBranch('');
    if (picked.current?.repo !== repo) picked.current = null;
    // It starts from one empty commit, or checks out each project repository's default branch.
    if (!repo || temporary || isNamedProject(repo) || !config?.github_connected) return undefined;
    let cancelled = false;
    listRepoBranches(repo)
      .then((found) => {
        if (cancelled) return;
        const truncated = found.truncated ?? false;
        const restored = picked.current?.branch ?? (draft?.repo === repo ? draft.branch : '');
        const listed = found.branches.includes(restored);
        // A list that leaves branches out does not say that this one is gone, and starting the
        // task checks it.
        const unlisted = truncated && !listed && restored !== '';
        setBranches(unlisted ? [...found.branches, restored] : found.branches);
        setTruncated(truncated);
        setBranchOptionsRepo(repo);
        setBranch(listed || unlisted ? restored : (found.default ?? found.branches[0] ?? ''));
      })
      .catch(() => {
        // A working state: the job then runs against the repository's own default.
        if (!cancelled) setBranchOptionsRepo(repo);
      });
    return () => {
      cancelled = true;
    };
  }, [
    config?.github_connected,
    repo,
    temporary,
    draft,
    setBranches,
    setTruncated,
    setBranch,
    picked,
    setBranchOptionsRepo,
  ]);
}
