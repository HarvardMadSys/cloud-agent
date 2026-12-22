'use client';

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { inertOutside } from '@/components/ui/useModalDialog';
import { isFreshEscape } from '@/lib/keyboardShortcuts';
import { ExitGhost } from '@/lib/exitGhost';

// Below 1024px there is no room for a side panel beside the conversation. The
// workspace and the step inspector then open as a sheet over the page: a modal
// layer of their own, with the page dimmed and inert behind it. The page's
// Chat, Trajectory and Context tabs go on naming the view underneath, which is
// still there when the sheet closes. From 1024px the panels are columns beside
// the conversation.

/** The widths at which a side panel is a sheet: Tailwind's `max-lg`. */
const NARROW_QUERY = 'not all and (min-width: 1024px)';

/** Marks a side panel while it is a sheet. */
const SHEET = 'data-narrow-sheet';

/** Marks the dimmed page behind a sheet, which stays clickable to close it. */
const SCRIM = 'data-sheet-scrim';

/**
 * A dialog other than a side panel's sheet. Handlers that leave Escape and
 * shortcuts to dialogs still take them inside a sheet.
 */
export const OTHER_DIALOG = `[role="dialog"]:not([${SHEET}])`;

/** Whether the window is too narrow for a side panel. False where it cannot be told. */
export function useNarrowLayout(): boolean {
  const [narrow, setNarrow] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined;
    const query = window.matchMedia(NARROW_QUERY);
    const sync = () => setNarrow(query.matches);
    sync();
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, []);
  return narrow;
}

/** A side panel's role: a modal sheet on a narrow screen, else a region beside the conversation. */
export function sheetRole(sheet: boolean) {
  return sheet
    ? ({ role: 'dialog', 'aria-modal': true, [SHEET]: '' } as const)
    : ({ role: 'region' } as const);
}

/**
 * While `panel` is an open sheet, the page behind it is inert and focus is
 * inside it. With `onEscape`, an Escape from outside the sheet and every other
 * dialog, such as one pressed after a click on the dimmed page, goes to it
 * instead of stopping the run; the sheet's own handler takes those inside it.
 */
export function useSheet(panel: RefObject<HTMLElement>, open: boolean, onEscape?: () => void) {
  const escape = useRef(onEscape);
  escape.current = onEscape;
  useLayoutEffect(() => {
    const node = panel.current;
    if (!open || !node) return undefined;
    // Released in the commit that closes the sheet, so the control that
    // opened it can take focus back in the next frame.
    const release = inertOutside(node, (element) => element.hasAttribute(SCRIM));
    if (!node.contains(document.activeElement)) node.focus({ preventScroll: true });
    return release;
  }, [open, panel]);
  useEffect(() => {
    const node = panel.current;
    if (!open || !node) return undefined;
    const onKeyDown = (event: KeyboardEvent) => {
      if (!isFreshEscape(event)) return;
      const target = event.target instanceof Element ? event.target : null;
      if (target && (node.contains(target) || target.closest(`${OTHER_DIALOG}, [role="menu"]`)))
        return;
      if (!escape.current) return;
      event.preventDefault();
      escape.current();
    };
    window.addEventListener('keydown', onKeyDown, true);
    return () => window.removeEventListener('keydown', onKeyDown, true);
  }, [open, panel]);
}

/** The dimmed page behind a sheet; a click on it closes the sheet. */
export function SheetScrim({ onClose }: { onClose: () => void }) {
  return (
    <div
      {...{ [SCRIM]: '' }}
      aria-hidden="true"
      onClick={onClose}
      className="ui-scrim fixed inset-0 z-40 cursor-default bg-gray-900/25 backdrop-blur-[2px] dark:bg-black/50 lg:hidden"
    >
      <ExitGhost />
    </div>
  );
}
