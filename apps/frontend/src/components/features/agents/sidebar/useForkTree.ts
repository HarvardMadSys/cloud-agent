import { useCallback, useEffect, useMemo, useRef } from 'react';
import type { SidebarPreferences } from './sidebarPreferences';
import { taskOfAddress } from './useSelectedConversation';
import { forkPath, forkTree, type TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';

/** What the lists share about drawing forks under their tasks. */
export interface ForkOptions {
  /** The tasks whose forks are folded away. */
  folded: readonly string[];
  /** The order is made by hand, so a family stands where its parent was put. */
  ownPlace: boolean;
  /** The list is too narrow for a parent row to give its time and quick actions room. */
  narrow: boolean;
  setFolded: (keys: string[], folded: boolean) => void;
  /** Unfolds the tasks above the open one, each once for as long as that task stays open. */
  unfoldAbove: (open: string, above: string[]) => void;
}

/** A list narrower than this, in px, leaves a parent's title too little room beside its chevron. */
const NARROW_LIST = 240;

export function useForkOptions(
  { foldedForks: folded, order }: SidebarPreferences,
  updatePreferences: (change: (old: SidebarPreferences) => SidebarPreferences) => void,
  listWidth: number,
  activeKey: string | null,
  pathname: string,
): ForkOptions {
  const setFolded = useCallback(
    (keys: string[], fold: boolean) =>
      updatePreferences((old) => {
        const changed = keys.filter((key) => old.foldedForks.includes(key) !== fold);
        if (!changed.length) return old;
        return {
          ...old,
          foldedForks: fold
            ? [...old.foldedForks, ...changed]
            : old.foldedForks.filter((key) => !changed.includes(key)),
        };
      }),
    [updatePreferences],
  );
  // Kept here and not by the lists, which come and go with a search or another grouping while the
  // task stays open and its families as the reader folded them.
  const unfolded = useRef<{ open: string; above: Set<string> } | null>(null);
  const unfoldAbove = useCallback(
    (open: string, above: string[]) => {
      if (unfolded.current?.open !== open) unfolded.current = { open, above: new Set() };
      const done = unfolded.current.above;
      const fresh = above.filter((key) => !done.has(key));
      fresh.forEach((key) => done.add(key));
      // Not even an empty change: a list drawn before the saved layout is read would replace it.
      if (fresh.length) setFolded(fresh, false);
    },
    [setFolded],
  );
  // A task's row is unknown for a moment while it is read again, which does not close the task.
  const closed = activeKey === null && !taskOfAddress(pathname);
  useEffect(() => {
    if (closed || (activeKey && unfolded.current?.open !== activeKey)) unfolded.current = null;
  }, [activeKey, closed]);
  const ownPlace = order === 'manual';
  const narrow = listWidth < NARROW_LIST;
  return useMemo(
    () => ({ folded, ownPlace, narrow, setFolded, unfoldAbove }),
    [folded, ownPlace, narrow, setFolded, unfoldAbove],
  );
}

/**
 * One list's rows with each fork under its parent (`forkTree`). Opening a task unfolds the families
 * it is in, also when a parent loads later; the reader may fold them again while it stays open.
 */
export function useForkTree(
  rows: SidebarConversation[],
  { folded, ownPlace, unfoldAbove }: ForkOptions,
  activeKey: string | null,
): TreeRow[] {
  const path = JSON.stringify(forkPath(rows, activeKey));
  useEffect(() => {
    const above: string[] = JSON.parse(path);
    if (activeKey && above.length) unfoldAbove(activeKey, above);
  }, [activeKey, path, unfoldAbove]);
  return forkTree(rows, { folded, ownPlace });
}
