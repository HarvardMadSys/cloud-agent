'use client';

import { useEffect, useRef, type RefObject } from 'react';
import { useComposerMenuLayout } from './useComposerMenuLayout';
import { useT } from '@/components/providers';
import type { OfferedCommand } from '../goal/useGoalCommand';
import {
  COMPOSER_MENU_SURFACE,
  COMPOSER_MENU_HEADING,
  COMPOSER_MENU_ROW,
  COMPOSER_MENU_DETAIL,
} from './composerMenuStyles';
import { ExitGhost } from '@/lib/exitGhost';

// The commands the composer offers, drawn above the box while one is being
// chosen. The reference is the plus menu's own sheet, because this is the same
// kind of surface — a short list hanging off the composer — and a second visual
// language for it would read as a second kind of thing.
//
// The list never takes focus. The box keeps the caret, the menu names the
// highlighted row to it through `aria-activedescendant`, and the pointer is
// stopped from moving focus on the way in: a completion must not end the
// sentence the owner is in the middle of typing, or drop a phone's keyboard.
//
// A command that cannot act now is still listed, so the owner learns it
// exists: its row says why in place of its description.

/**
 * Keep the highlighted row inside the list's own scroll box, with the box's
 * padding around it; the first row brings the heading back too. Only the list
 * scrolls: `scrollIntoView` would also scroll the conversation behind it.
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
      // It grows from the edge of the box it hangs off: the lower edge above
      // the box, the upper edge where the layout puts it below.
      className={`${COMPOSER_MENU_SURFACE} ui-pop ${menuStyle?.top ? 'origin-top' : 'origin-bottom'}`}
      style={menuStyle}
    >
      <p className={COMPOSER_MENU_HEADING}>{t('commands.title')}</p>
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
              // The pointer must not take the caret out of the box: a click here
              // finishes what is being typed, it does not move to a control.
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => onHighlight(index)}
              onClick={() => onChoose(index)}
              className={`${COMPOSER_MENU_ROW} ${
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
