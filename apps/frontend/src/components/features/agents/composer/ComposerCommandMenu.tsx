'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { useComposerMenuLayout } from './useComposerMenuLayout';
import { useT } from '@/components/providers';
import type { OfferedCommand } from '../goal/useGoalCommand';
import { MENU_HEADING, MENU_ROW } from '@/components/ui/menuStyles';
import { ExitGhost } from '@/lib/exitGhost';
import { COMPOSER_MENU_DETAIL, COMPOSER_MENU_SURFACE } from './composerMenuStyles';

// The commands the composer offers, above the box while one is being chosen. The list never takes
// focus: the box keeps the caret and names the highlighted row through `aria-activedescendant`. A
// command that cannot act now is still listed, and its row says why.

/**
 * Keep the highlighted row inside the list's own scroll box; the first row brings the heading back
 * too. `scrollIntoView` would also scroll the conversation behind it.
 */
function useActiveRowShown(panel: RefObject<HTMLDivElement>, rowId: string | undefined) {
  useEffect(() => {
    const list = panel.current;
    const row = rowId ? document.getElementById(rowId) : null;
    if (!list || !row || !list.contains(row)) return;
    const style = getComputedStyle(list);
    const first = !row.previousElementSibling;
    const top = first ? 0 : row.offsetTop - (parseFloat(style.paddingTop) || 0);
    const bottom = row.offsetTop + row.offsetHeight + (parseFloat(style.paddingBottom) || 0);
    if (top < list.scrollTop) list.scrollTop = top;
    else if (bottom > list.scrollTop + list.clientHeight) {
      list.scrollTop = bottom - list.clientHeight;
    }
  }, [panel, rowId]);
}

export function ComposerCommandMenu({
  id,
  entries,
  activeIndex,
  onHighlight,
  onChoose,
}: {
  id: string;
  entries: OfferedCommand[];
  activeIndex: number;
  onHighlight: (index: number) => void;
  onChoose: (index: number) => void;
}) {
  const t = useT();
  const panel = useRef<HTMLDivElement>(null);
  const menuStyle = useComposerMenuLayout(entries.length > 0, panel);
  const active = entries[activeIndex];
  useActiveRowShown(panel, active ? `${id}-${active.name}` : undefined);
  if (entries.length === 0) return null;
  return (
    <div
      ref={panel}
      // It grows from the edge of the box it hangs off.
      className={`${COMPOSER_MENU_SURFACE} ui-pop ${menuStyle?.top ? 'origin-top' : 'origin-bottom'}`}
      style={menuStyle}
    >
      <p className={MENU_HEADING}>{t('commands.title')}</p>
      <div role="listbox" id={id} aria-label={t('commands.title')}>
        {entries.map((entry, index) => {
          const detail = entry.unavailable ?? t(entry.detailKey);
          return (
            <button
              key={entry.name}
              id={`${id}-${entry.name}`}
              type="button"
              role="option"
              aria-selected={index === activeIndex}
              // Still chosen like the others: choosing it says why it cannot act.
              aria-disabled={entry.unavailable ? true : undefined}
              // The pointer must not take the caret out of the box.
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => onHighlight(index)}
              onClick={() => onChoose(index)}
              className={`${MENU_ROW} ${
                index === activeIndex ? 'bg-surface-hover text-foreground' : ''
              }`}
            >
              {entry.icon}
              <span className={`shrink-0 ${entry.unavailable ? 'text-secondary' : ''}`}>
                {t(entry.labelKey)}
              </span>
              <span title={detail} className={COMPOSER_MENU_DETAIL}>
                {detail}
              </span>
            </button>
          );
        })}
      </div>
      <ExitGhost />
    </div>
  );
}
