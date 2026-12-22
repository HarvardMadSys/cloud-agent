'use client';

import { useCallback, useState } from 'react';

import { accountFlag } from '../accountFlag';

// Whether the Trajectory's execution overview is open as the full card or folded to its strip, kept
// in this browser for every account. Folded by default, so the step list has the height.

const { storageKey, useFlag } = accountFlag('agents.trajectory.overview.', false);

export const OVERVIEW_EXPANDED_STORAGE_KEY = storageKey('expanded');

/**
 * The stored choice as it was when the overview was first drawn: after that only a press here
 * changes it. Opened in another tab, it must not push the rows down under a reader in this one.
 */
export function useOverviewExpanded(): [boolean, (expanded: boolean) => void] {
  const [stored, store] = useFlag('expanded');
  const [expanded, setExpanded] = useState(stored);
  const update = useCallback(
    (next: boolean) => {
      setExpanded(next);
      store(next);
    },
    [store],
  );
  return [expanded, update];
}
