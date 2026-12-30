'use client';

import { useEffect, useLayoutEffect, useRef } from 'react';
import { PHONE_QUERY } from './phoneQuery';

// On a phone, Back closes what is open over the page, one thing for one press, before it leaves the
// page; elsewhere only what asks for it. Each open thing has a history entry over the page's own,
// made as it opens.
//
// One closed in another way leaves its entry behind. Taking it out would be a move, for which the
// router drops a page that is on its way, as after a tap on a link in the task list. The next thing
// to open takes that entry over, and a Back that finds nothing to close goes on past it. In a new
// tab there is nothing past them, and no script can leave the tab, so that Back ends at the page's
// own entry, however many are left, and the next one leaves.

/** Which page an entry belongs to, and how many of that page's entries are under it. */
interface Mark {
  page: string;
  depth: number;
  /** The tab has nothing before this page. */
  first?: boolean;
}

const MARK = 'openOver';

interface OpenThing {
  close: () => void;
}

const things: OpenThing[] = [];
/** The mark of the entry the browser is at. */
let at: Mark | null = null;
/** That entry as last written. The page's entries under it can have an earlier address. */
let written = { state: null as object | null, address: '', hash: '' };
/** The address that a move between the page's own entries came to, until its `hashchange`. */
let ownMove: string | null = null;

const markOf = (state: unknown): Mark | null =>
  (state as Record<string, Mark> | null)?.[MARK] ?? null;

function noteEntry() {
  const { state } = window.history;
  const { pathname, search, hash } = window.location;
  at = markOf(state);
  written = { state, address: pathname + search + hash, hash };
}

/** An entry keeps its mark when the page, or the router for it, writes another address in it. */
function watchWrites({ history }: Window) {
  const { pushState, replaceState } = history;
  history.pushState = (...entry) => {
    pushState.apply(history, entry);
    noteEntry();
  };
  history.replaceState = (state, ...rest) => {
    replaceState.call(history, at && !markOf(state) ? { ...state, [MARK]: at } : state, ...rest);
    noteEntry();
  };
}

function addEntry({ page, depth }: Mark) {
  const { history } = window;
  const mark = { page, depth: depth + 1 };
  history.pushState({ ...history.state, [MARK]: mark }, '');
  // Nothing is after a new entry, so all but the page's own are before the page.
  if (history.length === mark.depth + 1)
    history.replaceState({ ...history.state, [MARK]: { ...mark, first: true } }, '');
}

function markPage() {
  at = { page: Math.random().toString(36).slice(2), depth: 0 };
  window.history.replaceState(window.history.state, '');
  return at;
}

function moved(event: PopStateEvent) {
  const from = at;
  const last = written;
  noteEntry();
  const to = at;
  if (!from || !to || from.page !== to.page || from.depth === to.depth) return;
  // Still on the page, so nothing here is for the router.
  event.stopImmediatePropagation();
  if (last.address !== written.address) {
    if (last.hash !== written.hash) ownMove = window.location.href;
    window.history.replaceState({ ...last.state, [MARK]: to }, '', last.address);
  }
  if (to.depth > from.depth) return;
  if (things.length <= to.depth) {
    // The browser ignores a move past its first entry.
    const next = Math.max(things.length - 1, from.first ? 0 : -1);
    if (next < to.depth) window.history.go(next - to.depth);
    return;
  }
  for (const thing of things.slice(to.depth).reverse()) thing.close();
  // What does not close, such as a dialog that is saving, gets its entry back.
  setTimeout(() => {
    if (at?.page === to.page && things.length > at.depth) addEntry(at);
  });
}

/** The address is as it was before such a move, so what reads its `#` has nothing to read. */
function hashMoved(event: HashChangeEvent) {
  if (event.newURL === ownMove) event.stopImmediatePropagation();
  ownMove = null;
}

if (typeof window !== 'undefined') {
  noteEntry();
  watchWrites(window);
  // Before the router's own listener.
  window.addEventListener('popstate', moved, true);
  window.addEventListener('hashchange', hashMoved, true);
}

function opened(thing: OpenThing, onAnyScreen: boolean): (() => void) | undefined {
  if (!onAnyScreen && !window.matchMedia?.(PHONE_QUERY).matches) return undefined;
  things.push(thing);
  const under = at ?? markPage();
  if (things.length > under.depth) addEntry(under);
  return () => {
    things.splice(things.indexOf(thing), 1);
  };
}

/** While `active` on a phone, or on any screen, Back calls `close` in place of leaving the page. */
export function useBackCloses(active: boolean, close: () => void, onAnyScreen = false): void {
  const latest = useRef(close);
  useLayoutEffect(() => {
    latest.current = close;
  });
  useEffect(
    () => (active ? opened({ close: () => latest.current() }, onAnyScreen) : undefined),
    [active, onAnyScreen],
  );
}
