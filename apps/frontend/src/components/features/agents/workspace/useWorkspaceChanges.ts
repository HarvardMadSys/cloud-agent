'use client';

import { useCallback, useEffect, useMemo, useState } from 'react';

import { changedPaths } from '../adapt/workspaceGit';
import { isTooLarge } from '../readFailures';
import type { AgentJob, AgentWorkspaceGitChange } from '../types';
import { loadWorkspaceChanges } from './workspaceGitCache';
import { deletedWorkspacePaths } from './workspaceGitMetadata';

type ChangesJob = Pick<
  AgentJob,
  | 'id'
  | 'threadId'
  | 'sandboxId'
  | 'diffFiles'
  | 'diffFileDetails'
  | 'workspaceChangeCount'
  | 'workspaceGitChanges'
  | 'workspaceGitRevision'
>;

/** Why a list the status read left out is not here: its size, or a read that failed. */
export type ChangeListFailure = 'too-large' | 'failed';

export interface WorkspaceChanges {
  /** The changed files, or `undefined` until a list the status read left out is here. */
  paths: string[] | undefined;
  failure: ChangeListFailure | null;
  retry: () => void;
  /** The run deleted the file that is missing. */
  missingDeleted: boolean;
}

interface ListRead {
  /** The conversation whose workspace was read. */
  threadId: string;
  changes?: AgentWorkspaceGitChange[];
  failure?: ChangeListFailure;
}

/**
 * The changed files by name. The status read names them while they are few. A longer list is read
 * here, once it is `shown` or a file is `missing` and may be one the run deleted; the last list
 * stays until the workspace's next is here.
 */
export function useWorkspaceChanges(
  job: ChangesJob,
  { active, shown, missing }: { active: boolean; shown: boolean; missing: string | null },
): WorkspaceChanges {
  const { id, threadId, sandboxId, workspaceGitRevision, diffFileDetails } = job;
  const omitted = job.workspaceChangeCount !== undefined;
  const wanted = active && omitted && (shown || missing !== null);
  const [read, setRead] = useState<ListRead>();
  const [attempt, setAttempt] = useState(0);
  const retry = useCallback(() => {
    setRead(undefined);
    setAttempt((value) => value + 1);
  }, []);

  useEffect(() => {
    if (!wanted) return undefined;
    let cancelled = false;
    const settle = (next: ListRead) => {
      if (!cancelled) setRead(next);
    };
    loadWorkspaceChanges({ id, threadId, sandboxId, workspaceGitRevision }).then(
      (changes) => settle({ threadId, changes }),
      (cause: unknown) => settle({ threadId, failure: isTooLarge(cause) ? 'too-large' : 'failed' }),
    );
    return () => {
      cancelled = true;
    };
  }, [attempt, id, sandboxId, threadId, wanted, workspaceGitRevision]);

  const longer = read?.threadId === threadId ? read : undefined;
  const changes = omitted ? longer?.changes : job.workspaceGitChanges;
  const deleted = useMemo(
    () => deletedWorkspacePaths(diffFileDetails, changes),
    [diffFileDetails, changes],
  );
  return {
    paths: omitted ? longer?.changes && changedPaths(longer.changes) : job.diffFiles,
    failure: (omitted && longer?.failure) || null,
    retry,
    missingDeleted: missing !== null && deleted.has(missing),
  };
}
