'use client';

import { useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';
import { inertOutside } from '@/components/ui/useModalDialog';
import { isFreshEscape } from '@/lib/keyboardShortcuts';
import { ExitGhost } from '@/lib/exitGhost';

// Below 1024px a side panel opens as a sheet over the page, a modal layer with the page dimmed and
// inert behind it.

/** Tailwind's `max-lg`. */
const NARROW_QUERY = 'not all and (min-width: 1024px)';

const SHEET = 'data-narrow-sheet';

/** Marks the dimmed page behind a sheet, which stays clickable to close it. */
const SCRIM = 'data-sheet-scrim';

/**
 * A dialog other than a side panel's sheet. Handlers that leave Escape and shortcuts to dialogs
 * still take them inside a sheet.
 */
export const OTHER_DIALOG = `[role="dialog"]:not([${SHEET}])`;

/** Whether the query matches; false until the first effect and where `matchMedia` is missing. */
function useMediaQuery(media: string): boolean {
  const [matches, setMatches] = useState(false);
  useEffect(() => {
    if (typeof window.matchMedia !== 'function') return undefined;
    const query = window.matchMedia(media);
    const sync = () => setMatches(query.matches);
    sync();
    query.addEventListener('change', sync);
    return () => query.removeEventListener('change', sync);
  }, [media]);
  return matches;
}

export const useNarrowLayout = () => useMediaQuery(NARROW_QUERY);

export const useWideLayout = () => useMediaQuery('(min-width: 1024px)');

export function sheetRole(sheet: boolean) {
  return sheet
    ? ({ role: 'dialog', 'aria-modal': true, [SHEET]: '' } as const)
    : ({ role: 'region' } as const);
}

/**
 * While `panel` is an open sheet, the page behind it is inert and focus is inside it. With
 * `onEscape`, an Escape from outside the sheet and every other dialog goes to it instead of
 * stopping the run; the sheet's own handler takes those inside it.
 */
export function useSheet(panel: RefObject<HTMLElement>, open: boolean, onEscape?: () => void) {
  const escape = useRef(onEscape);
  escape.current = onEscape;
  useLayoutEffect(() => {
    const node = panel.current;
    if (!open || !node) return undefined;
    // Released in the commit that closes the sheet, so the control that opened it can take focus
    // back in the next frame.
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
