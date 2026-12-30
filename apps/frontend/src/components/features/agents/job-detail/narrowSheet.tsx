'use client';

import { useLayoutEffect, type RefObject } from 'react';
import { inertOutside } from '@/components/ui/useModalDialog';
import { useMediaQuery } from '@/lib/useMediaQuery';
import { ExitGhost } from '@/lib/exitGhost';

// Below 1024px a side panel opens as a sheet over the page, a modal layer with the page dimmed and
// inert behind it. On a phone it rises from the foot of the screen, and the workspace, the
// trajectory and the context are pages: each covers the conversation, under the bar that names it,
// and the bar stays in use.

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

/** A page of the task on a phone, in the row of panes. Its edge shows while it slides. */
export const PART_PAGE = 'absolute inset-0 z-20 bg-surface shadow-[-1px_0_0_rgb(var(--ui-border))]';

/** A sheet on a phone, as `DialogFrame` draws one. It leaves the bar of the page to be seen. */
export const FOOT_SHEET =
  'fixed inset-x-0 bottom-view-b z-40 rounded-t-[20px] border-t border-border bg-surface pb-safe-b pl-safe-l pr-safe-r shadow-card';

/** How tall it is at most, also over a keyboard. */
export const FOOT_SHEET_ROOM =
  'calc(100dvh - var(--ui-view-top) - var(--ui-view-bottom) - var(--ui-safe-top) - 3.25rem)';

export const useNarrowLayout = () => useMediaQuery(NARROW_QUERY);

export const useWideLayout = () => useMediaQuery('(min-width: 1024px)');

export function sheetRole(sheet: boolean) {
  return sheet
    ? ({ role: 'dialog', 'aria-modal': true, [SHEET]: '' } as const)
    : ({ role: 'region' } as const);
}

/** While `panel` is an open sheet, the page behind it is inert and focus is inside it. */
export function useSheet(panel: RefObject<HTMLElement>, open: boolean) {
  useLayoutEffect(() => {
    const node = panel.current;
    if (!open || !node) return undefined;
    // Released in the commit that closes the sheet, so the control that opened it can take focus
    // back in the next frame.
    const release = inertOutside(node, (element) => element.hasAttribute(SCRIM));
    if (!node.contains(document.activeElement)) node.focus({ preventScroll: true });
    return release;
  }, [open, panel]);
}

/** While `panel` is an open page, what it covers is inert: what comes before it in its row. */
export function usePartPage(panel: RefObject<HTMLElement>, open: boolean) {
  useLayoutEffect(() => {
    const node = panel.current;
    if (!open || !node) return undefined;
    return inertOutside(
      node,
      (element) =>
        element.parentElement !== node.parentElement ||
        !(element.compareDocumentPosition(node) & Node.DOCUMENT_POSITION_FOLLOWING),
    );
  }, [open, panel]);
}

export function SheetScrim({ onClose }: { onClose: () => void }) {
  return (
    <div
      {...{ [SCRIM]: '' }}
      aria-hidden="true"
      onClick={onClose}
      className="ui-scrim fixed inset-0 z-40 cursor-default lg:hidden"
    >
      <ExitGhost />
    </div>
  );
}
