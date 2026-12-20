import { useRef, useState } from 'react';
import type { Translator } from '@/lib/i18n/translate';
import { moveBeside, withGroupOrder } from './sidebarManualOrder';
import { manualOrder, type SidebarPreferences } from './sidebarPreferences';
import type { SidebarReorderProps } from './SidebarRows';
import type { SidebarConversation } from './useConversationList';

/**
 * Drag and drop, and Alt+ArrowUp or Alt+ArrowDown, for the manual order of
 * projects and of the rows in each group. A row moves only among the peers of
 * its group, and only while the order is manual and no search is shown.
 * `announcement` tells a screen reader that a row moved.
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
  function reorder(group: string, ids: string[], source: string, target: string, after = false) {
    const next = moveBeside(ids, source, target, after);
    updatePreferences((old) => withGroupOrder(old, group, ids, next));
    setAnnouncement(t('sidebar.moved'));
  }
  function reorderProps(group: string, ids: string[], id: string): SidebarReorderProps {
    if (preferences.order !== 'manual' || searching) return {};
    const canDrop = () =>
      drag.current?.group === group && drag.current.id !== id && ids.includes(drag.current.id);
    const positionAt = (element: HTMLElement, y: number): 'before' | 'after' => {
      const rect = element.getBoundingClientRect();
      return y > rect.top + rect.height / 2 ? 'after' : 'before';
    };
    return {
      draggable: true,
      title: t('sidebar.reorderHint'),
      'data-drop-position':
        dropTarget?.group === group && dropTarget.id === id ? dropTarget.position : undefined,
      onPointerDownCapture: (event) => {
        pointerAllowsDrag.current = !(event.target as Element).closest(
          'button:not([data-reorder-project]), [data-row-action]',
        );
      },
      onDragStart: (event) => {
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
      },
      onDragEnd: () => {
        drag.current = null;
        setDropTarget(null);
        pointerAllowsDrag.current = true;
      },
      onDragOver: (event) => {
        if (!canDrop()) {
          setDropTarget(null);
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
        const position = positionAt(event.currentTarget, event.clientY);
        setDropTarget((old) =>
          old?.group === group && old.id === id && old.position === position
            ? old
            : { group, id, position },
        );
      },
      onDragLeave: (event) => {
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) {
          setDropTarget((old) => (old?.group === group && old.id === id ? null : old));
        }
      },
      onDrop: (event) => {
        event.preventDefault();
        event.stopPropagation();
        if (canDrop())
          reorder(
            group,
            ids,
            drag.current!.id,
            id,
            positionAt(event.currentTarget, event.clientY) === 'after',
          );
        drag.current = null;
        setDropTarget(null);
        pointerAllowsDrag.current = true;
      },
      onKeyDown: (event) => {
        if (!event.altKey || !['ArrowUp', 'ArrowDown'].includes(event.key)) return;
        event.preventDefault();
        event.stopPropagation();
        const index = ids.indexOf(id),
          target = ids[index + (event.key === 'ArrowDown' ? 1 : -1)];
        if (target) reorder(group, ids, id, target, event.key === 'ArrowDown');
      },
    };
  }
  function orderedRows(rows: SidebarConversation[], group = `repo:${rows[0]?.job.repo}`) {
    if (preferences.order !== 'manual') return rows;
    const result = manualOrder(rows, preferences.tasks[group] ?? [], (row) => row.key);
    return result;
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
  return { announcement, reorderProps, orderedRows, taskReorder };
}
