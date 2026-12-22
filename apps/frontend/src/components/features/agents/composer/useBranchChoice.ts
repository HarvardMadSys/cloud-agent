import { useCallback, useEffect, useRef, useState } from 'react';
import { listRepoBranches, type AgentConfigApi } from '@/lib/api/agents';

interface BranchDraft {
  repo: string;
  branch: string;
}

/**
 * The branch picker's state. `branch` is `''` for the repository's own default, and
 * `branchOptionsRepo` the repository the list was read for, `null` while it is on its way.
 * `picked` is the owner's own choice, which a list read again for the same repository keeps.
 */
export function useBranchChoice(draft: BranchDraft | null) {
  const [branches, setBranches] = useState<string[]>([]);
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
    branch,
    setBranch,
    picked,
    pickBranch,
    branchOptionsRepo,
    setBranchOptionsRepo,
  };
}

/**
 * Reload the branches when the repository changes. They are dropped at once, so the previous
 * repository's branch can never be sent with this one.
 */
export function useBranchList(
  { setBranches, setBranch, picked, setBranchOptionsRepo }: ReturnType<typeof useBranchChoice>,
  repo: string,
  temporary: boolean,
  config: AgentConfigApi | null,
  draft: BranchDraft | null,
) {
  useEffect(() => {
    setBranchOptionsRepo(null);
    setBranches([]);
    setBranch('');
    if (picked.current?.repo !== repo) picked.current = null;
    // It starts from one empty commit.
    if (!repo || temporary || !config?.github_connected) return undefined;
    let cancelled = false;
    listRepoBranches(repo)
      .then((found) => {
        if (cancelled) return;
        setBranches(found.branches);
        setBranchOptionsRepo(repo);
        const restored = picked.current?.branch ?? (draft?.repo === repo ? draft.branch : '');
        setBranch(
          found.branches.includes(restored) ? restored : (found.default ?? found.branches[0] ?? ''),
        );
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
    setBranch,
    picked,
    setBranchOptionsRepo,
  ]);
}
