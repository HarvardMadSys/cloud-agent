import { useEffect, useState } from 'react';
import { listRepoBranches, type AgentConfigApi } from '@/lib/api/agents';

/** What a restored draft says about the branch its task starts from. */
interface BranchDraft {
  repo: string;
  branch: string;
}

/**
 * The branch picker's state: the branches on offer, the chosen one (`''` for
 * the repository's own default), and the repository the list was read for
 * (`null` while it is on its way).
 */
export function useBranchChoice(draft: BranchDraft | null) {
  const [branches, setBranches] = useState<string[]>([]);
  const [branch, setBranch] = useState(draft?.branch ?? '');
  const [branchOptionsRepo, setBranchOptionsRepo] = useState<string | null>(null);
  return { branches, setBranches, branch, setBranch, branchOptionsRepo, setBranchOptionsRepo };
}

/**
 * Branches follow the selected repository, so they reload when it changes —
 * and are dropped at once, so the previous repository's branch can never be
 * sent with this one while the new list is on its way.
 */
export function useBranchList(
  { setBranches, setBranch, setBranchOptionsRepo }: ReturnType<typeof useBranchChoice>,
  repo: string,
  temporary: boolean,
  config: AgentConfigApi | null,
  draft: BranchDraft | null,
) {
  useEffect(() => {
    setBranchOptionsRepo(null);
    setBranches([]);
    setBranch('');
    // A temporary workspace has no branches: it starts from one empty commit.
    if (!repo || temporary || !config?.github_connected) return undefined;
    let cancelled = false;
    listRepoBranches(repo)
      .then((found) => {
        if (cancelled) return;
        setBranches(found.branches);
        setBranchOptionsRepo(repo);
        const restored = draft?.repo === repo ? draft.branch : '';
        setBranch(
          found.branches.includes(restored) ? restored : (found.default ?? found.branches[0] ?? ''),
        );
      })
      .catch(() => {
        // No branch list is a working state: the job then runs against the
        // repository's own default, which is what omitting a ref means.
        if (!cancelled) {
          setBranches([]);
          setBranch('');
          setBranchOptionsRepo(repo);
        }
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
    setBranchOptionsRepo,
  ]);
}
