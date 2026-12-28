import type { FileChangesApi, FileRestoreApi } from '@/lib/api/agents/fileRestores';

/** To before a run, the undoing of that, or the undoing of the undoing. */
export type RestoreKind = 'restore' | 'undo' | 'again';

export interface RestoreRequest {
  kind: RestoreKind;
  /** Sent again under it, a request is not done again. */
  id: string;
  jobId: string;
  turn: number;
  /** The earlier restore that `undo` and `again` reverse. */
  reverses?: string | null;
  /** It was sent before, and its answer never came. */
  sent?: boolean;
}

/** Whether they are any but those left alone. */
export function changesFiles({ returns, changes, goes }: FileChangesApi): boolean {
  return [returns, changes, goes].some((files) => files.count > 0);
}

/** Whether it did something to the files, as far as is known: its answer may never have come. */
export function mayHaveChanged(restore: FileRestoreApi): boolean {
  return !restore.complete || changesFiles(restore.changes);
}

export interface Run {
  id: string;
  created_at?: string | null;
}

/**
 * The restores by the run they came after, oldest first. One from before the first run on the page
 * has no place on it.
 */
export function restoresByRun(
  runs: readonly Run[],
  restores: readonly FileRestoreApi[],
): Map<string, FileRestoreApi[]> {
  const byRun = new Map<string, FileRestoreApi[]>();
  for (const restore of [...restores].reverse()) {
    if (restore.finished_at && !mayHaveChanged(restore)) continue;
    const at = Date.parse(restore.requested_at);
    const run = runs.findLast((row) => row.created_at && Date.parse(row.created_at) <= at);
    if (run) byRun.set(run.id, [...(byRun.get(run.id) ?? []), restore]);
  }
  return byRun;
}
