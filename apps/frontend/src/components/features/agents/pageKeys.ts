// Which keys are the task page's to answer, by where they are pressed.

import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';

/** Marks a side panel that is open as a sheet over the page (`job-detail/narrowSheet.tsx`). */
export const SHEET = 'data-narrow-sheet';

/**
 * A dialog other than a side panel's sheet. Handlers that leave Escape and shortcuts to dialogs
 * still take them inside a sheet.
 */
export const OTHER_DIALOG = `[role="dialog"]:not([${SHEET}])`;

/** A key pressed alone answers only outside every field, dialog and menu, and the workspace. */
const OWNS_KEYS = `${KEYBOARD_INPUT_SELECTOR}, ${OTHER_DIALOG}, [role="menu"], [data-shortcut-recorder], #job-workspace-pane, .xterm`;

/** Whether a key pressed at `target` is the page's to answer. */
export function takesSingleKeys(target: EventTarget | null): boolean {
  return !(target instanceof Element && target.closest(OWNS_KEYS));
}
