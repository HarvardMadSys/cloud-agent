'use client';

// Which groups of repeated calls are open. A group starts folded, unless one
// of its calls failed or is still going, or a live run is on it. It then
// changes only when the reader folds or opens it, or when something reaches a
// call inside. A search or filter has no groups: its matches are rows.

import { useCallback, useState } from 'react';

import { startsOpen, type CallGroup } from './callGroups';

type Folds = ReadonlyMap<string, boolean>;

const NONE: Folds = new Map();

function withOpen(folds: Folds, key: string, open: boolean): Folds {
  return new Map(folds).set(key, open);
}

export interface CallGroupFolds {
  groupOf: ReadonlyMap<string, CallGroup>;
  isOpen: (group: CallGroup) => boolean;
  toggle: (group: CallGroup) => void;
  /** Open the group that holds a step, so its row is in the list. */
  reveal: (stepKey: string) => void;
}

export function useCallGroups({
  groupOf,
  liveKey,
  loading,
  selectedKey,
}: {
  groupOf: ReadonlyMap<string, CallGroup>;
  /** The last step of a live run: its group grows, and stays open under the reader. */
  liveKey: string | null;
  /** The conversation is still being read, so its last step may not be its newest. */
  loading: boolean;
  selectedKey: string | null;
}): CallGroupFolds {
  const [folds, setFolds] = useState<Folds>(NONE);
  const [revealed, setRevealed] = useState<string | null>(null);

  // Settled while rendering, as the sections' folds are (`useSectionFolds`).
  const live = liveKey === null ? undefined : groupOf.get(liveKey);
  if (!loading && live && !folds.has(live.key)) {
    setFolds((current) => withOpen(current, live.key, true));
  }
  const selected = selectedKey === null ? undefined : groupOf.get(selectedKey);
  const reached = selected ? selectedKey : null;
  if (revealed !== reached) {
    setRevealed(reached);
    if (selected) setFolds((current) => withOpen(current, selected.key, true));
  }

  const isOpen = useCallback(
    (group: CallGroup) => folds.get(group.key) ?? (group === live || startsOpen(group)),
    [folds, live],
  );
  const toggle = useCallback(
    (group: CallGroup) =>
      setFolds((current) =>
        withOpen(current, group.key, !(current.get(group.key) ?? startsOpen(group))),
      ),
    [],
  );
  const reveal = useCallback(
    (stepKey: string) => {
      const group = groupOf.get(stepKey);
      if (group) setFolds((current) => withOpen(current, group.key, true));
    },
    [groupOf],
  );
  return { groupOf, isOpen, toggle, reveal };
}
