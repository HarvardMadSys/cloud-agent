import { useRef, useState, type SyntheticEvent } from 'react';
import type { Translator } from '@/lib/i18n/translate';
import { moveBeside, withGroupOrder } from './sidebarManualOrder';
import { manualOrder, type SidebarPreferences } from './sidebarPreferences';
import type { SidebarReorderProps } from './SidebarRows';
import type { TreeRow } from './sidebarTree';
import type { SidebarConversation } from './useConversationList';

/** A row or the family it is in, and the rows that one can be ordered among. */
interface Place {
  id: string;
  ids: string[];
}

/**
 * Handles only what happens inside the row itself. React also brings it the events of a dialog
 * opened from it, which is drawn elsewhere in the page.
 */
function inRow<E extends SyntheticEvent<HTMLElement>>(handle: (event: E) => void) {
  return (event: E) => {
    if (event.currentTarget.contains(event.target as Node)) handle(event);
  };
}

/**
 * Drag and drop, and Alt+ArrowUp or Alt+ArrowDown, for the manual order of projects and of the rows
 * in each group. A row moves only among the peers of its group. `announcement` tells a screen
 * reader that a row moved.
 */
export function useSidebarReorder(
  preferences: SidebarPreferences,
  updatePreferences: (change: (old: SidebarPreferences) => SidebarPreferences) => void,
  searching: boolean,
  t: Translator,
) {
  const drag = useRef<{ group: string; id: string } | null>(null);
  const [announcement, setAnnouncement] = useState('');
  const pointerAllowsDrag = useRef(true);
  const [dropTarget, setDropTarget] = useState<{
    group: string;
    id: string;
    position: 'before' | 'after';
  } | null>(null);
  function reorder(group: string, ids: string[], source: string, target: string, after: boolean) {
    const next = moveBeside(ids, source, target, after);
    updatePreferences((old) => withGroupOrder(old, group, ids, next));
    setAnnouncement(t('sidebar.moved'));
  }
  /** `above`: the families the row is in, the nearest first, for a drop that goes beside one. */
  function reorderProps(
    group: string,
    ids: string[],
    id: string,
    above: Place[] = [],
  ): SidebarReorderProps {
    if (preferences.order !== 'manual' || searching) return {};
    /** What a drop on this row goes beside: the dragged row's own peer. */
    const placeOfDrop = (): Place | undefined => {
      const dragged = drag.current;
      if (dragged?.group !== group) return undefined;
      const place = [{ id, ids }, ...above].find((level) => level.ids.includes(dragged.id));
      return place?.id === dragged.id ? undefined : place;
    };
    const positionAt = (place: Place, element: HTMLElement, y: number): 'before' | 'after' => {
      // A fork's row is in the lower part of its family.
      if (place.id !== id) return 'after';
      const rect = element.getBoundingClientRect();
      return y > rect.top + rect.height / 2 ? 'after' : 'before';
    };
    return {
      draggable: true,
      title: t('sidebar.reorderHint'),
      'data-drop-position':
        dropTarget?.group === group && dropTarget.id === id ? dropTarget.position : undefined,
      onPointerDownCapture: inRow((event) => {
        pointerAllowsDrag.current = !(event.target as Element).closest(
          'button:not([data-reorder-project]), [data-row-action]',
        );
      }),
      onDragStart: inRow((event) => {
        if (
          !pointerAllowsDrag.current ||
          (event.target as Element).closest('button:not([data-reorder-project]), [data-row-action]')
        ) {
          event.preventDefault();
          event.stopPropagation();
          return;
        }
        drag.current = { group, id };
        setDropTarget(null);
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.clearData?.();
        event.dataTransfer.setData('text/plain', id);
        event.stopPropagation();
      }),
      onDragEnd: inRow(() => {
        drag.current = null;
        setDropTarget(null);
        pointerAllowsDrag.current = true;
      }),
      onDragOver: inRow((event) => {
        const place = placeOfDrop();
        if (!place) {
          setDropTarget(null);
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
        const position = positionAt(place, event.currentTarget, event.clientY);
        setDropTarget((old) =>
          old?.group === group && old.id === place.id && old.position === position
            ? old
            : { group, id: place.id, position },
        );
      }),
      onDragLeave: inRow((event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          const left = placeOfDrop()?.id;
          setDropTarget((old) => (old?.group === group && old.id === left ? null : old));
        }
      }),
      onDrop: inRow((event) => {
        event.preventDefault();
        event.stopPropagation();
        const place = placeOfDrop();
        if (place)
          reorder(
            group,
            place.ids,
            drag.current!.id,
            place.id,
            positionAt(place, event.currentTarget, event.clientY) === 'after',
          );
        drag.current = null;
        setDropTarget(null);
        pointerAllowsDrag.current = true;
      }),
      onKeyDown: inRow((event) => {
        if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const index = ids.indexOf(id),
          target = ids[index + (event.key === 'ArrowDown' ? 1 : -1)];
        if (target) reorder(group, ids, id, target, event.key === 'ArrowDown');
      }),
    };
  }
  function orderedRows(rows: SidebarConversation[], group = `repo:${rows[0]?.job.repo}`) {
    if (preferences.order !== 'manual') return rows;
    return manualOrder(rows, preferences.tasks[group] ?? [], (row) => row.key);
  }
  function taskReorder(
    rows: SidebarConversation[],
    row: SidebarConversation,
    group = `repo:${row.job.repo}`,
  ) {
    return reorderProps(
      group,
      rows.map((peer) => peer.key),
      row.key,
    );
  }
  /**
   * A row of a list drawn as a tree moves among its siblings, and its family with it. A drop on any
   * row of a family goes beside that family; below it, the place is marked after its last row.
   */
  function treeReorder(entry: TreeRow, group = `repo:${entry.row.job.repo}`): SidebarReorderProps {
    const place = ({ row, siblings }: TreeRow) => ({
      id: row.key,
      ids: siblings.map((peer) => peer.key),
    });
    const above: Place[] = [];
    for (let family = entry.parent; family; family = family.parent) above.push(place(family));
    const own = place(entry);
    const props = reorderProps(group, own.ids, own.id, above);
    if (!('draggable' in props)) return props;
    const { id, position } = dropTarget?.group === group ? dropTarget : {};
    const after = position === 'after' && id !== undefined && entry.closes.includes(id);
    const before = position === 'before' && id === entry.row.key;
    return { ...props, 'data-drop-position': after ? 'after' : before ? 'before' : undefined };
  }
  return { announcement, reorderProps, orderedRows, taskReorder, treeReorder };
}
