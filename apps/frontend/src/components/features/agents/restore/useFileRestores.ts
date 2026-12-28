'use client';

import { useCallback, useEffect, useMemo, useRef, useState, type MutableRefObject } from 'react';

import type { AgentJobApi } from '@/lib/api/agents';
import { listFileRestores, type FileRestoreApi } from '@/lib/api/agents/fileRestores';
import type { TranslationKey } from '@/lib/i18n/translate';
import { usePoll } from '@/lib/usePoll';
import { isActiveJobState } from '../conversationJob';
import type { AgentJob } from '../types';
import { workspaceMayHaveChanged } from '../workspace/workspaceGitNews';
import {
  repeatableRestore,
  restoreKinds,
  restoresByRun,
  undoableRestore,
  type RestoreKind,
  type RestoreRequest,
} from './restoredFiles';

export interface FileRestores {
  threadId?: string;
  /** The page's turn, whose files are those of every turn. */
  jobId: string;
  /** The conversation's runs whose files the service saved, or says why not, by id. */
  runs: ReadonlyMap<string, AgentJobApi>;
  /** Why no run's files can be restored now, or null. */
  blocked: TranslationKey | null;
  after: ReadonlyMap<string, FileRestoreApi[]>;
  kinds: ReadonlyMap<string, RestoreKind>;
  undoable: string | null;
  /** The restore whose answer never came, while nothing came after it. */
  repeatable: string | null;
  asked: RestoreRequest | null;
  ask: (request: RestoreRequest | null) => void;
  /** To call once a restore ended, whatever came of it. */
  settled: () => void;
  /** Goes up with each of those: whoever shows files reads them again. */
  version: number;
  /** Closes the dialog on a restore. */
  done: () => void;
  /** Set by that, for the restore's line to take a focus that was lost. */
  justDone: MutableRefObject<boolean>;
}

const NONE: FileRestoreApi[] = [];

/** Another tab, or a fork's page, restores the same files. */
const READ_MS = 60_000;
const READ_UNFINISHED_MS = 10_000;

/** Changes when a restore is asked for, and again when it ends. */
const newest = ([last]: readonly FileRestoreApi[]) => last && `${last.id} ${last.finished_at}`;

/** What the conversation's page offers and says about putting its files back. */
export function useFileRestores(
  job: Pick<AgentJob, 'id' | 'threadId' | 'state' | 'archivedAt'>,
  threadJobs: readonly AgentJobApi[],
): FileRestores {
  const { id: jobId, threadId, state } = job;
  const runs = useMemo(
    () => new Map(threadJobs.filter((row) => row.files_saved != null).map((row) => [row.id, row])),
    [threadJobs],
  );
  const [read, setRead] = useState<{ threadId?: string; restores: FileRestoreApi[] } | null>(null);
  const [version, setVersion] = useState(0);
  const [asked, ask] = useState<RestoreRequest | null>(null);
  useEffect(() => ask(null), [threadId]);
  const justDone = useRef(false);

  // Nothing is asked where the service saves no files.
  const saves = runs.size > 0;
  useEffect(() => {
    if (!saves) return undefined;
    let current = true;
    listFileRestores(jobId).then(
      (restores) => {
        if (current) setRead({ threadId, restores });
      },
      // The page works without them, and reads them again at the next change.
      () => undefined,
    );
    return () => {
      current = false;
    };
  }, [saves, jobId, threadId, state, version]);

  const settled = useCallback(() => {
    setVersion((value) => value + 1);
    if (threadId) workspaceMayHaveChanged(threadId);
  }, [threadId]);

  const done = useCallback(() => {
    justDone.current = true;
    ask(null);
  }, []);

  const restores = read?.threadId === threadId ? (read?.restores ?? NONE) : NONE;
  usePoll(
    async () => {
      const found = await listFileRestores(jobId);
      if (read?.threadId !== threadId || newest(found) === newest(restores)) return;
      setRead({ threadId, restores: found });
      settled();
    },
    !saves || !read ? null : restores[0]?.finished_at === null ? READ_UNFINISHED_MS : READ_MS,
    { everyReturn: true },
  );
  const kinds = useMemo(() => restoreKinds(restores), [restores]);
  const after = useMemo(() => restoresByRun(threadJobs, restores), [threadJobs, restores]);
  const undoable = useMemo(() => undoableRestore(restores), [restores]);
  const repeatable = useMemo(() => repeatableRestore(threadJobs, restores), [threadJobs, restores]);
  const blocked = isActiveJobState(state)
    ? 'fork.blocked.running'
    : job.archivedAt
      ? 'restore.blocked.archived'
      : null;
  return useMemo(
    () => ({
      threadId,
      jobId,
      runs,
      blocked,
      after,
      kinds,
      undoable,
      repeatable,
      asked,
      ask,
      settled,
      done,
      version,
      justDone,
    }),
    [
      threadId,
      jobId,
      runs,
      blocked,
      after,
      kinds,
      undoable,
      repeatable,
      asked,
      settled,
      done,
      version,
    ],
  );
}
