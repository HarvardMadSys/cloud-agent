import type { FileRestoreApi } from '@/lib/api/agents/fileRestores';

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

/** Whether it did something to the files, as far as is known: its answer may never have come. */
function mayHaveChanged(restore: FileRestoreApi): boolean {
  const { returns, changes, goes } = restore.changes;
  return !restore.complete || [returns, changes, goes].some((files) => files.count > 0);
}

/** What each restore was. One that reverses an undoing has put the restored files back again. */
export function restoreKinds(restores: readonly FileRestoreApi[]): Map<string, RestoreKind> {
  const kinds = new Map<string, RestoreKind>();
  for (const { id, reverses } of [...restores].reverse()) {
    kinds.set(id, !reverses ? 'restore' : kinds.get(reverses) === 'undo' ? 'again' : 'undo');
  }
  return kinds;
}

/**
 * The restore whose undoing is offered: the last one, unless it did nothing. An earlier one would
 * be undone together with those after it, which its line does not say.
 */
export function undoableRestore(restores: readonly FileRestoreApi[]): string | null {
  const last = restores.find(mayHaveChanged);
  return last?.reversible ? last.id : null;
}

interface Run {
  id: string;
  created_at?: string | null;
}

/**
 * The restores by the run they came after, oldest first. One from before the first run on the page
 * has no place on it, such as a restore from before this task was forked.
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

/**
 * The restore that may be sent again because its answer never came. After a later run or restore
 * the service refuses it, since doing it then would undo that one.
 */
export function repeatableRestore(
  runs: readonly Run[],
  restores: readonly FileRestoreApi[],
): string | null {
  const [last] = restores;
  if (!last || last.finished_at) return null;
  const at = Date.parse(last.requested_at);
  return runs.some((run) => run.created_at && Date.parse(run.created_at) > at) ? null : last.id;
}
