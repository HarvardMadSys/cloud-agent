import type { FileRestoreApi } from '@/lib/api/agents/fileRestores';
import { mayHaveChanged, type RestoreKind, type Run } from './restoredFiles';

// What the line of a restore offers. The lines load on their own, and this with them.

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
