'use client';

import { useEffect, useLayoutEffect, useRef } from 'react';
import { PHONE_QUERY } from './phoneQuery';

// On a phone, Back closes what is open over the page, one thing for one press, before it leaves the
// page; elsewhere only what asks for it. Each open thing has a history entry over the page's own,
// made as it opens.
//
// One closed in another way leaves its entry behind. Taking it out would be a move, for which the
// router drops a page that is on its way, as after a tap on a link in the task list. The next thing
// to open takes that entry over, and a Back that finds nothing to close goes on past it.

/** Which page an entry belongs to, and how many of that page's entries are under it. */
interface Mark {
  page: string;
  depth: number;
}

const MARK = 'openOver';

interface OpenThing {
  close: () => void;
}

const things: OpenThing[] = [];
/** The mark of the entry the browser is at. */
let at: Mark | null = null;
/** That entry as last written. The page's entries under it can have an earlier address. */
let written = { state: null as object | null, pathname: '', search: '' };

const markOf = (state: unknown): Mark | null =>
  (state as Record<string, Mark> | null)?.[MARK] ?? null;

function noteEntry() {
  const { state } = window.history;
  const { pathname, search } = window.location;
  at = markOf(state);
  written = { state, pathname, search };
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
  window.history.pushState({ ...window.history.state, [MARK]: { page, depth: depth + 1 } }, '');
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
  const { pathname, search, hash } = window.location;
  if (last.pathname !== pathname || last.search !== search) {
    const fragment = last.pathname === pathname ? hash : '';
    window.history.replaceState(
      { ...last.state, [MARK]: to },
      '',
      last.pathname + last.search + fragment,
    );
  }
  if (to.depth > from.depth) return;
  if (things.length <= to.depth) {
    window.history.go(things.length - 1 - to.depth);
    return;
  }
  for (const thing of things.slice(to.depth).reverse()) thing.close();
  // What does not close, such as a dialog that is saving, gets its entry back.
  setTimeout(() => {
    if (at?.page === to.page && things.length > at.depth) addEntry(at);
  });
}

if (typeof window !== 'undefined') {
  noteEntry();
  watchWrites(window);
  // Before the router's own listener.
  window.addEventListener('popstate', moved, true);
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
