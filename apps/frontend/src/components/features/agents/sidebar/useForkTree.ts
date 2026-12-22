import { useCallback, useEffect, useMemo } from 'react';
import type { SidebarPreferences } from './sidebarPreferences';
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
}

/** A list narrower than this, in px, leaves a parent's title too little room beside its chevron. */
const NARROW_LIST = 240;

export function useForkOptions(
  { foldedForks: folded, order }: SidebarPreferences,
  updatePreferences: (change: (old: SidebarPreferences) => SidebarPreferences) => void,
  listWidth: number,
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
  const ownPlace = order === 'manual';
  const narrow = listWidth < NARROW_LIST;
  return useMemo(
    () => ({ folded, ownPlace, narrow, setFolded }),
    [folded, ownPlace, narrow, setFolded],
  );
}

/**
 * One list's rows with each fork under its parent (`forkTree`). Opening a task unfolds the families
 * it is in, also when a parent loads later; the reader may fold them again while it stays open.
 */
export function useForkTree(
  rows: SidebarConversation[],
  { folded, ownPlace, setFolded }: ForkOptions,
  activeKey: string | null,
): TreeRow[] {
  const path = JSON.stringify(forkPath(rows, activeKey));
  useEffect(() => {
    const above: string[] = JSON.parse(path);
    // Not even an empty change: a list drawn before the saved layout is read would replace it.
    if (above.length) setFolded(above, false);
  }, [activeKey, path, setFolded]);
  return forkTree(rows, { folded, ownPlace });
}
