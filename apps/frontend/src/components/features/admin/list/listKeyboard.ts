import { useEffect, type RefObject } from 'react';
import { isBareKey, KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';

const OWNS_KEYS = `${KEYBOARD_INPUT_SELECTOR}, [role="dialog"], dialog, [role="menu"]`;

/** Whether a key pressed at `target` is the page's, not that of a field, a dialog or a menu. */
function isPageKey(event: KeyboardEvent): boolean {
  if (!isBareKey(event)) return false;
  if (event.target instanceof Element && event.target.closest(OWNS_KEYS)) return false;
  return !document.querySelector('[aria-modal="true"]');
}

/** Whether it is the key of the one dialog that is open, not of a field or a menu in it. */
function isDrawerKey(event: KeyboardEvent): boolean {
  if (!isBareKey(event)) return false;
  const own = `${KEYBOARD_INPUT_SELECTOR}, [role="menu"]`;
  if (event.target instanceof Element && event.target.closest(own)) return false;
  return document.querySelectorAll('[aria-modal="true"]').length === 1;
}

/** `/` goes to the list's search. */
export function useSearchKey(field: RefObject<HTMLInputElement>) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if (event.key !== '/' || !field.current || !isPageKey(event)) return;
      event.preventDefault();
      field.current.focus();
      field.current.select();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [field]);
}

/** Marks the control that opens a row (`RowName`). */
export const ROW_OPENER = 'data-row-opener';

/**
 * What the drawer of a row gives the focus back to: the control that opens the row, by its key.
 * Where `list`, the `name` of its `ListTable`, does not have that row, it is the first one's, and
 * without rows the `heading`: the page's (`ListHead`), or that of the list's own section.
 */
export const rowOpener = (
  key: string,
  list: string,
  heading = 'h1[tabindex]',
): RefObject<HTMLElement> => ({
  get current() {
    const rows = `[data-list="${CSS.escape(list)}"] [data-row`;
    const own = `${rows}="${CSS.escape(key)}"] [${ROW_OPENER}]`;
    for (const place of [own, `${rows}] [${ROW_OPENER}]`, heading]) {
      const found = document.querySelector<HTMLElement>(place);
      if (found) return found;
    }
    return null;
  },
});

/** With the drawer of a row open, `j` and `k` go to the next row and the one before. */
export function useRowWalk(
  keys: string[],
  open: string | null | undefined,
  onWalk: ((key: string) => void) | undefined,
) {
  useEffect(() => {
    if (!open || !onWalk) return undefined;
    const press = (event: KeyboardEvent) => {
      if ((event.key !== 'j' && event.key !== 'k') || !isDrawerKey(event)) return;
      const at = keys.indexOf(open);
      const next = at < 0 ? undefined : keys[at + (event.key === 'j' ? 1 : -1)];
      if (next === undefined) return;
      event.preventDefault();
      onWalk(next);
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  });
}

/** `j` and `k` move the focus to the next row and the one before, which Enter then opens. */
export function useRowKeys(table: RefObject<HTMLElement>) {
  useEffect(() => {
    const press = (event: KeyboardEvent) => {
      if ((event.key !== 'j' && event.key !== 'k') || !isPageKey(event)) return;
      const row = document.activeElement?.closest('tr');
      // The rows of another list on the page.
      if (row && !table.current?.contains(row)) return;
      const openers = [...(table.current?.querySelectorAll<HTMLElement>(`[${ROW_OPENER}]`) ?? [])];
      const at = openers.findIndex((opener) => opener.closest('tr') === row);
      const next = openers[at < 0 ? 0 : at + (event.key === 'j' ? 1 : -1)];
      if (!next) return;
      event.preventDefault();
      next.focus();
    };
    window.addEventListener('keydown', press);
    return () => window.removeEventListener('keydown', press);
  }, [table]);
}
