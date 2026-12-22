import { type RefObject } from 'react';
import { useFlipRows } from '@/lib/useFlipRows';
import type { TreeRow } from './sidebarTree';

/**
 * The task list's rows slide to where a pin, an archive or a drag puts them
 * (`useFlipRows`). Not in a search, whose results are another list, and not
 * while the list is away: collapsed, or behind the settings' own list.
 */
export function useSidebarRowMotion(
  list: RefObject<HTMLElement | null>,
  { active, collapsed, searching }: { active: boolean; collapsed: boolean; searching: boolean },
) {
  useFlipRows(list, active && !collapsed && !searching);
}

/**
 * What a task's row is followed by as it moves. A search lists rows that are
 * also in the list behind it, so its rows are not followed.
 */
export function taskFlipKey(key: string, search: boolean | undefined): string | undefined {
  return search ? undefined : key;
}

/** The task whose fold hides a fork's row, so that a family of any size fades as it is folded. */
export function taskFlipUnder(tree: TreeRow | undefined): string | undefined {
  return tree?.parent?.row.key;
}
