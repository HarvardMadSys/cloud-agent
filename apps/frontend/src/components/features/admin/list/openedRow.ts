import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MouseEvent,
  type RefObject,
} from 'react';
import { ROW_OPENER } from './listKeyboard';

// The row whose page was opened is kept in the list's own entry of the history, so that Back, from
// however far, returns to it, and a new visit of the list does not. The entry also keeps how many
// pages the list had: another visit, in an entry of its own, does not change them. A change of the
// filters writes the entry anew, without all this.

const OPENED_ROW = 'openedRow';

export interface OpenedRow {
  /** The `name` of its `ListTable`: its page may be drawn while this entry is current. */
  list: string;
  key: string;
  /** The rows over and under it. */
  before: string | undefined;
  after: string | undefined;
  /** Which row of the list it was, counted from 0. */
  at: number;
  /** How far it was below the top of what scrolls the page, and how far that was scrolled. */
  top: number;
  scrolled: number;
  /** How many pages the list had after the first. */
  later: number;
}

const topOf = (row: Element) =>
  row.getBoundingClientRect().top - (row.closest('main')?.getBoundingClientRect().top ?? 0);

const LEAVES = `a[${ROW_OPENER}], a[role="menuitem"]`;

/**
 * As a press on a row's own link, or on one in its menu, leaves the list in this tab. The rows have
 * their keys as `data-row`, and the handler is on what holds all of them.
 */
export function rememberRow(
  { target, currentTarget, button, ...keys }: MouseEvent<HTMLElement>,
  { list, later }: Pick<OpenedRow, 'list' | 'later'>,
) {
  if (button !== 0 || keys.metaKey || keys.ctrlKey || keys.shiftKey || keys.altKey) return;
  if (!(target instanceof Element)) return;
  const row = target.closest(LEAVES)?.closest<HTMLElement>('[data-row]');
  if (!row?.dataset.row) return;
  const rows = [...currentTarget.querySelectorAll<HTMLElement>('[data-row]')];
  const at = rows.indexOf(row);
  const opened: OpenedRow = {
    list,
    key: row.dataset.row,
    before: rows[at - 1]?.dataset.row,
    after: rows[at + 1]?.dataset.row,
    at,
    top: topOf(row),
    scrolled: row.closest('main')?.scrollTop ?? 0,
    later,
  };
  writeOpened(opened);
}

/** With the state that the entry has, which the router reads. */
const writeOpened = (opened: OpenedRow | null) =>
  window.history.replaceState({ ...window.history.state, [OPENED_ROW]: opened }, '');

/** Undefined where the entry has none, and null where other filters were chosen since. */
const written = () => window.history.state?.[OPENED_ROW] as OpenedRow | null | undefined;

/** The row of `list` that this entry of the history was left by. */
export function openedRow(list: string): OpenedRow | null {
  const opened = typeof window === 'undefined' ? null : written();
  return opened?.list === list ? opened : null;
}

/** As other filters are chosen: the row was opened under the ones before. */
export function forgetOpenedRow() {
  if (written()) writeOpened(null);
}

const address = () => window.location.pathname + window.location.search;

/**
 * The row to return to, for as long as the list is open at the same address. The router writes the
 * entry anew without it as what it fetched for the page arrives, which may be before the rows do.
 * It is put back, for the next return.
 */
export function useOpenedRow(list: string): OpenedRow | null {
  const [opened, setOpened] = useState(() => {
    const row = openedRow(list);
    return row && { row, at: address() };
  });
  if (opened && (written() === null || opened.at !== address())) setOpened(null);
  useEffect(() => {
    // The sidebar's link to this list, without the filters, has an entry of its own.
    if (opened?.at === address() && written() === undefined) writeOpened(opened.row);
  });
  return opened?.row ?? null;
}

/**
 * Which of `keys` to return to, or -1: the row that was opened or, where what was done on its page
 * has taken it off the list, the one now in its place. That is known by a row that was beside it,
 * or once the list is read to its `end`. Until then the row may be among those not read.
 */
export function rowToReturnTo(
  keys: readonly string[],
  opened: OpenedRow | null,
  end: boolean,
): number {
  if (!opened) return -1;
  const at = keys.indexOf(opened.key);
  if (at >= 0) return at;
  const after = opened.after === undefined ? -1 : keys.indexOf(opened.after);
  if (after >= 0) return after;
  const before = opened.before === undefined ? -1 : keys.indexOf(opened.before);
  if (before >= 0 && before + 1 < keys.length) return before + 1;
  return end ? Math.min(opened.at, keys.length - 1) : -1;
}

/** What the reader does to go on from where the page is. */
const READER = ['pointerdown', 'keydown', 'click', 'wheel'];

/**
 * As the rows are drawn, puts the one to return to where the opened one was on the screen, with the
 * focus on its name. While that row is not among them, the page is as far down as it was, or as it
 * goes, with the focus on the list, until more rows bring it or the reader goes on from there.
 * `place` is what holds the rows, or what stands in their place where there are none left; `end`,
 * whether the list was read to its end.
 */
export function useReturnToRow(
  place: RefObject<HTMLElement>,
  opened: OpenedRow | null,
  end: boolean,
) {
  const over = useRef(opened === null);
  useEffect(() => {
    if (over.current) return undefined;
    const goesOn = (event: Event) => {
      // The swipe that goes back still rolls out sideways on the list.
      if (event instanceof WheelEvent && Math.abs(event.deltaX) > Math.abs(event.deltaY)) return;
      over.current = true;
    };
    READER.forEach((event) => window.addEventListener(event, goesOn, true));
    return () => READER.forEach((event) => window.removeEventListener(event, goesOn, true));
  }, []);
  useLayoutEffect(() => {
    const list = place.current;
    if (over.current || !opened || !list) return;
    const scroller = list.closest('main');
    const focused = document.activeElement ?? document.body;
    if (focused !== document.body && focused !== list) {
      over.current = true;
      return;
    }
    const rows = [...list.querySelectorAll<HTMLElement>('[data-row]')];
    const keys = rows.map((row) => row.dataset.row ?? '');
    const row = rows[rowToReturnTo(keys, opened, end)];
    if (row) {
      over.current = true;
      if (scroller) scroller.scrollTop += topOf(row) - opened.top;
      row.querySelector<HTMLElement>(`[${ROW_OPENER}]`)?.focus({ preventScroll: true });
      return;
    }
    if (scroller) scroller.scrollTop = opened.scrolled;
    list.tabIndex = -1;
    list.focus({ preventScroll: true });
  });
}

/**
 * All of this for a list of one page that is not a `ListTable`. Give the answer to the element that
 * holds the rows, or what stands in their place, in a component that is mounted with them.
 */
export function useListPlace(list: string) {
  const ref = useRef<HTMLDivElement>(null);
  useReturnToRow(ref, useOpenedRow(list), true);
  return {
    ref,
    onClickCapture: (event: MouseEvent<HTMLElement>) => rememberRow(event, { list, later: 0 }),
  };
}
