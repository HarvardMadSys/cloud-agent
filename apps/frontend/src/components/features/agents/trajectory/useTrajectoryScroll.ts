'use client';

// Where the Trajectory's step list stands while its steps change. It follows
// new steps at its end or holds the reader's place, by the rules Chat's
// transcript has (`useConversationScroll`): only the reader's own scroll to the
// end resumes following, and every scroll made here is instant. That hook
// pauses while this view is shown, so the two never write to the page's one
// scroller at the same time.

import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react';

import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import {
  atListEnd,
  leftListEnd,
  shownAnchor,
  stepsAfter,
  topRowIndex,
  type ListEnd,
  type RowPlace,
} from './trajectoryReading';
import type { TrajectoryStep } from './trajectorySteps';

/** How long after a wheel, touch, drag or scroll key a scroll still counts as the reader's. */
const GESTURE_WINDOW_MS = 500;

/** Keys the browser scrolls a focused region with. */
const SCROLL_KEYS = new Set(['ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End', ' ']);

/** The page's scroller, which the list shares with the composer that stays over its end. */
function scrollerOf(section: HTMLElement): HTMLElement | null {
  for (let node = section.parentElement; node; node = node.parentElement) {
    const { overflowY } = getComputedStyle(node);
    if (overflowY === 'auto' || overflowY === 'scroll') return node;
  }
  return null;
}

function rowsOf(section: HTMLElement): HTMLElement[] {
  return [...section.querySelectorAll<HTMLElement>('[data-step-key]')];
}

/** The bottom of the list's sticky header: rows are placed relative to it. */
function headerBottom(section: HTMLElement, scroller: HTMLElement): number {
  const header = section.querySelector('[data-trajectory-header]');
  return (header ?? scroller).getBoundingClientRect()[header ? 'bottom' : 'top'];
}

function dockOf(scroller: HTMLElement): HTMLElement | null {
  return scroller.querySelector<HTMLElement>('[data-composer-dock]');
}

/** The rows' places on screen, read before a change so it can be answered after it. */
interface Places {
  top: RowPlace | null;
  selected: RowPlace | null;
}

function placesOf(section: HTMLElement, scroller: HTMLElement, selectedKey: string | null): Places {
  const edge = headerBottom(section, scroller);
  const rows = rowsOf(section);
  const place = (row: HTMLElement | undefined): RowPlace | null =>
    row ? { key: row.dataset.stepKey ?? '', offset: row.getBoundingClientRect().top - edge } : null;
  return {
    top: place(
      rows[topRowIndex(rows.length, (at) => rows[at].getBoundingClientRect().bottom, edge)],
    ),
    selected: place(rows.find((row) => row.dataset.stepKey === selectedKey)),
  };
}

export interface TrajectoryScroll {
  /** For the section that holds the list and its sticky header. */
  sectionRef: (node: HTMLElement | null) => void;
  /** Listed steps that arrived below the view since the reader left the end. */
  newSteps: number;
  /** Go to the end, and follow it from there. */
  goToEnd: () => void;
  /** The height the composer covers at the foot of the view. */
  dockHeight: number;
}

export function useTrajectoryScroll({
  steps,
  shown,
  listed,
  narrowed,
  selectedKey,
  live,
  loading,
  opensElsewhere,
}: {
  /** Every step, in order. */
  steps: readonly TrajectoryStep[];
  /** The steps with a row in the list. */
  shown: readonly TrajectoryStep[];
  /** The steps the search and the filter keep, without the rows shown as their context. */
  listed: readonly TrajectoryStep[];
  /** A search or a filter is on. */
  narrowed: boolean;
  selectedKey: string | null;
  /** The newest run has not ended. */
  live: boolean;
  /** The page is still reading the conversation, so a step that appears is not news. */
  loading: boolean;
  /** The page opened for a run or a linked step, which a live list must not scroll past. */
  opensElsewhere: boolean;
}): TrajectoryScroll {
  const [section, sectionRef] = useState<HTMLElement | null>(null);
  const [newSteps, setNewSteps] = useState(0);
  const [dockHeight, setDockHeight] = useState(0);

  // A live run opens following its end, as Chat does.
  const following = useRef(live && selectedKey === null && !opensElsewhere);
  const places = useRef<Places>({ top: null, selected: null });
  /** The scroll offset and its limit when this hook last looked. */
  const seen = useRef<ListEnd | null>(null);
  const before = useRef({ narrowed, live, selectedKey });
  /** The newest step when the reader was last at the end: later ones are new. */
  const lastSeenKey = useRef<string | null>(null);
  const wrote = useRef(false);
  const gestureAt = useRef(Number.NEGATIVE_INFINITY);
  const latest = useRef({ steps, listed, selectedKey, loading });
  latest.current = { steps, listed, selectedKey, loading };

  const scrollTo = useCallback((scroller: HTMLElement, top: number) => {
    const from = scroller.scrollTop;
    // `behavior: 'auto'` is instant here: nothing styles this scroller to be smooth.
    scroller.scrollTo({ top, behavior: 'auto' });
    // Only a write that moved the list has a scroll event to come.
    if (scroller.scrollTop !== from) wrote.current = true;
  }, []);

  /** Record where the list now stands, and count what is new below it. */
  const look = useCallback((node: HTMLElement, scroller: HTMLElement) => {
    const { steps, listed, selectedKey, loading } = latest.current;
    const end: ListEnd = {
      top: scroller.scrollTop,
      max: scroller.scrollHeight - scroller.clientHeight,
    };
    seen.current = end;
    places.current = placesOf(node, scroller, selectedKey);
    const known = stepsAfter(steps, listed, lastSeenKey.current);
    if (loading || known === null || atListEnd(end)) {
      lastSeenKey.current = steps.at(-1)?.key ?? null;
      setNewSteps(0);
    } else {
      setNewSteps(known);
    }
  }, []);

  /** Go to the end if the list still follows it: something else may have scrolled away. */
  const keepEnd = useCallback(
    (scroller: HTMLElement) => {
      const max = scroller.scrollHeight - scroller.clientHeight;
      if (leftListEnd(seen.current, { top: scroller.scrollTop, max })) following.current = false;
      else scrollTo(scroller, max);
    },
    [scrollTo],
  );

  const restore = useCallback(
    (node: HTMLElement, scroller: HTMLElement, place: RowPlace | null) => {
      const row = place && rowsOf(node).find((item) => item.dataset.stepKey === place.key);
      if (!row || !place) return;
      const moved = row.getBoundingClientRect().top - headerBottom(node, scroller) - place.offset;
      if (Math.abs(moved) >= 1) scrollTo(scroller, scroller.scrollTop + moved);
    },
    [scrollTo],
  );

  /** The search and filter are off again: the selected row stays put, or else the top one. */
  const restoreCleared = useCallback(
    (node: HTMLElement, scroller: HTMLElement, selectedKey: string | null) => {
      const { selected, top } = places.current;
      restore(node, scroller, selected ?? top);
      const row = rowsOf(node).find((item) => item.dataset.stepKey === selectedKey);
      if (row) {
        const { top: rowTop, bottom } = row.getBoundingClientRect();
        const foot = (dockOf(scroller) ?? scroller).getBoundingClientRect();
        const limit = dockOf(scroller) ? foot.top : foot.bottom;
        // Hidden until now, or scrolled out of the narrowed list.
        if (rowTop < headerBottom(node, scroller) - 1 || bottom > limit + 1) {
          row.scrollIntoView({ block: 'nearest' });
          wrote.current = true;
        }
      }
      const max = scroller.scrollHeight - scroller.clientHeight;
      following.current &&= atListEnd({ top: scroller.scrollTop, max });
    },
    [restore],
  );

  // Before the browser paints a changed list: follow its end, or put the row
  // the reader was on back where it was.
  useLayoutEffect(() => {
    const was = before.current;
    before.current = { narrowed, live, selectedKey };
    const scroller = section && scrollerOf(section);
    if (!section || !scroller || scroller.clientHeight === 0) return;
    // Opening a step, from a link too, holds the list on it.
    if (selectedKey !== null && selectedKey !== was.selectedKey) following.current = false;
    // A run that starts while the reader is at the end is followed.
    const wasAtEnd = seen.current !== null && atListEnd(seen.current);
    if (live && !was.live && wasAtEnd && selectedKey === null) following.current = true;

    if (was.narrowed && !narrowed) restoreCleared(section, scroller, selectedKey);
    else if (following.current) keepEnd(scroller);
    else restore(section, scroller, shownAnchor(places.current.top, steps, shown));
    look(section, scroller);
  }, [
    section,
    steps,
    shown,
    listed,
    narrowed,
    live,
    loading,
    selectedKey,
    keepEnd,
    look,
    restore,
    restoreCleared,
  ]);

  // Every other change of height: the line of the step in progress, a call's
  // output under it, the composer, the window.
  useEffect(() => {
    const scroller = section && scrollerOf(section);
    if (!section || !scroller || typeof ResizeObserver === 'undefined') return undefined;
    const dock = dockOf(scroller);
    const observer = new ResizeObserver(() => {
      setDockHeight(dock?.offsetHeight ?? 0);
      if (scroller.clientHeight === 0) return;
      if (following.current) keepEnd(scroller);
      look(section, scroller);
    });
    observer.observe(scroller);
    for (const node of [scroller.firstElementChild, dock]) if (node) observer.observe(node);
    return () => observer.disconnect();
  }, [section, keepEnd, look]);

  useEffect(() => {
    const scroller = section && scrollerOf(section);
    if (!section || !scroller) return undefined;
    const isAtEnd = () =>
      atListEnd({ top: scroller.scrollTop, max: scroller.scrollHeight - scroller.clientHeight });
    const noteGesture = () => {
      gestureAt.current = performance.now();
      wrote.current = false;
      if (!isAtEnd()) following.current = false;
    };
    const onScroll = () => {
      const byReader = !wrote.current && performance.now() - gestureAt.current < GESTURE_WINDOW_MS;
      wrote.current = false;
      if (byReader) following.current = isAtEnd();
      else if (following.current) {
        const max = scroller.scrollHeight - scroller.clientHeight;
        // Focus, a selection or find in page scrolled the list: it stays there.
        if (leftListEnd(seen.current, { top: scroller.scrollTop, max })) following.current = false;
      }
      look(section, scroller);
    };
    const onPointerDown = (event: PointerEvent) => {
      // A press on the scrollbar lands on the scroller itself.
      if (event.target === scroller) noteGesture();
    };
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target instanceof Element ? event.target : null;
      if (target?.closest(KEYBOARD_INPUT_SELECTOR)) return;
      if (SCROLL_KEYS.has(event.key)) noteGesture();
    };
    const passive = { passive: true };
    scroller.addEventListener('scroll', onScroll, passive);
    scroller.addEventListener('wheel', noteGesture, passive);
    scroller.addEventListener('touchstart', noteGesture, passive);
    scroller.addEventListener('touchmove', noteGesture, passive);
    scroller.addEventListener('pointerdown', onPointerDown);
    scroller.addEventListener('keydown', onKeyDown);
    return () => {
      scroller.removeEventListener('scroll', onScroll);
      scroller.removeEventListener('wheel', noteGesture);
      scroller.removeEventListener('touchstart', noteGesture);
      scroller.removeEventListener('touchmove', noteGesture);
      scroller.removeEventListener('pointerdown', onPointerDown);
      scroller.removeEventListener('keydown', onKeyDown);
    };
  }, [section, look]);

  const goToEnd = useCallback(() => {
    const scroller = section && scrollerOf(section);
    if (!section || !scroller) return;
    following.current = true;
    scrollTo(scroller, scroller.scrollHeight - scroller.clientHeight);
    look(section, scroller);
    // The button goes with the steps it counted, so focus moves to the region it scrolled.
    scroller.focus({ preventScroll: true });
  }, [section, look, scrollTo]);

  return { sectionRef, newSteps, goToEnd, dockHeight };
}
