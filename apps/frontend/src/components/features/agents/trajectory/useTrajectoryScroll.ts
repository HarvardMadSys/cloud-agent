'use client';

// Where the Trajectory's step list stands while its steps change. It follows
// new steps at its end or holds the reader's place, by the rules Chat's
// transcript has (`useConversationScroll`): only the reader's own scroll to the
// end resumes following, and every scroll made here is instant. That hook
// pauses while this view is shown, so the two never write to the page's one
// scroller at the same time.

import {
  useCallback,
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type MutableRefObject,
} from 'react';

import { KEYBOARD_INPUT_SELECTOR } from '@/lib/keyboardShortcuts';
import { fadeIn } from '../conversation/useArrivals';
import type { TodoSection } from './planSections';
import {
  arrivedStepKeys,
  atListEnd,
  clampedToEnd,
  leftListEnd,
  newStepCount,
  NO_NEWS,
  sectionAnchor,
  shownAnchor,
  stepsArrived,
  stepsSeen,
  topRowIndex,
  type ListEnd,
  type RowPlace,
  type StepNews,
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

/** The list's step rows and the headers of its to-do sections, in order. */
interface Rows {
  all: readonly HTMLElement[];
  selected?: HTMLElement;
}

/** What a place names: a step's key, or a to-do section's for its header. */
function placeKey(row: HTMLElement): string {
  return row.dataset.stepKey ?? row.dataset.sectionKey ?? '';
}

function rowsOf(section: HTMLElement | null, selectedKey: string | null): Rows {
  if (!section) return { all: [] };
  const all = [...section.querySelectorAll<HTMLElement>('[data-step-key], [data-section-key]')];
  return { all, selected: all.find((row) => row.dataset.stepKey === selectedKey) };
}

/**
 * Where the list's sticky header ends once it sticks: rows are placed relative
 * to it. At the top of the page the header itself is lower, by the padding
 * above it, so its own position would change with the scroll.
 */
function headerBottom(section: HTMLElement, scroller: HTMLElement): number {
  const header = section.querySelector('[data-trajectory-header]');
  return scroller.getBoundingClientRect().top + (header?.getBoundingClientRect().height ?? 0);
}

function endOf(scroller: HTMLElement): ListEnd {
  return { top: scroller.scrollTop, max: scroller.scrollHeight - scroller.clientHeight };
}

function dockOf(scroller: HTMLElement): HTMLElement | null {
  return scroller.querySelector<HTMLElement>('[data-composer-dock]');
}

/** The rows' places on screen, read before a change so it can be answered after it. */
/** Where rows show: from the list's sticky header down to the composer. */
function viewOf(section: HTMLElement, scroller: HTMLElement): { edge: number; foot: number } {
  const dock = dockOf(scroller);
  const foot = dock ? dock.getBoundingClientRect().top : scroller.getBoundingClientRect().bottom;
  return { edge: headerBottom(section, scroller), foot };
}

/**
 * What stays in place when a click on `target` opens or folds something in the
 * list: what opens, from its top, or the button that folds it. A section's
 * header is held by `holdSection`, and the list's own header does not scroll.
 */
function toggledBy(target: Element): HTMLElement | null {
  const button = target.closest<HTMLElement>('[aria-expanded]');
  if (!button || button.closest('[data-section-key], [data-trajectory-header]')) return null;
  const opens = button.getAttribute('aria-expanded') === 'false';
  const content = document.getElementById(button.getAttribute('aria-controls') ?? '');
  return opens && content ? content : button;
}

interface Places {
  top: RowPlace | null;
  selected: RowPlace | null;
}

function placesOf({ all: rows, selected }: Rows, edge: number): Places {
  const place = (row: HTMLElement | undefined): RowPlace | null =>
    row ? { key: placeKey(row), offset: row.getBoundingClientRect().top - edge } : null;
  return {
    top: place(
      rows[topRowIndex(rows.length, (at) => rows[at].getBoundingClientRect().bottom, edge)],
    ),
    selected: place(selected),
  };
}

/** What the list was drawn for. */
interface Drawn {
  narrowed: boolean;
  live: boolean;
  selectedKey: string | null;
  source: string;
}

/** Whether a list that was `following` its end still is, or starts to, now that it changed. */
function follows(following: boolean, was: Drawn, now: Drawn, seen: ListEnd | null): boolean {
  // Opening a step, from a link too, holds the list on it.
  if (now.selectedKey !== null) return following && now.selectedKey === was.selectedKey;
  // A run that starts while the reader is at the end is followed.
  const starts = now.live && !was.live && seen !== null && atListEnd(seen);
  return following || starts;
}

/** The place to hold when the list changed: the top one, or where its row went. */
function topAnchor(
  { all }: Rows,
  top: RowPlace | null,
  steps: readonly TrajectoryStep[],
  shown: readonly TrajectoryStep[],
  sectionOf: ReadonlyMap<string, TodoSection>,
): RowPlace | null {
  const drawn = new Set(all.map(placeKey));
  const place = sectionAnchor(top, drawn, sectionOf);
  return place && drawn.has(place.key) ? place : shownAnchor(place, steps, shown);
}

export interface TrajectoryScroll {
  /** For the section that holds the list and its sticky header. */
  sectionRef: (node: HTMLElement | null) => void;
  /** Listed steps that arrived below the view since the reader left the end. */
  newSteps: number;
  /** Go to the end, and follow it from there. */
  goToEnd: () => void;
  /** Bring a row or a turn's header into view, for the page rather than by the reader. */
  bringIntoView: (node: HTMLElement) => void;
  /**
   * Keep a section's header where it is on screen, or bring it to the nearest
   * edge, through the fold about to be drawn.
   */
  holdSection: (sectionKey: string) => void;
  /** Whether a row or a section's header shows between the list's header and the composer. */
  isInView: (key: string) => boolean;
  /** The height the composer covers at the foot of the view. */
  dockHeight: number;
}

export function useTrajectoryScroll({
  steps,
  shown,
  reached,
  listed,
  narrowed,
  selectedKey,
  live,
  loading,
  source,
  opensElsewhere,
  sectionOf,
  topKey,
}: {
  /** Every step, in order. */
  steps: readonly TrajectoryStep[];
  /** The steps with a row in the list: none folded into a section. */
  shown: readonly TrajectoryStep[];
  /** The same, with those folded into a section, whose header counts them. */
  reached: readonly TrajectoryStep[];
  /** The steps the search and the filter keep, without the rows shown as their context. */
  listed: readonly TrajectoryStep[];
  /** A search or a filter is on. */
  narrowed: boolean;
  selectedKey: string | null;
  /** The newest run has not ended. */
  live: boolean;
  /** The page is reading the conversation, for the first time or again. */
  loading: boolean;
  /** Whose steps these are: a subagent's option value, or '' for every agent. */
  source: string;
  /** The page opened for a run or a linked step, which a live list must not scroll past. */
  opensElsewhere: boolean;
  /** The to-do section of each step in one. */
  sectionOf: ReadonlyMap<string, TodoSection>;
  /** Told which row or section is at the top of the view. */
  topKey: MutableRefObject<string | null>;
}): TrajectoryScroll {
  const [section, sectionRef] = useState<HTMLElement | null>(null);
  const [newSteps, setNewSteps] = useState(0);
  const [dockHeight, setDockHeight] = useState(0);

  // A live run opens following its end, as Chat does.
  const following = useRef(live && selectedKey === null && !opensElsewhere);
  /**
   * The list was scrolled, or a step was opened: its rows are held. Until then
   * it stays at its top while steps join above, as a fork's inherited ones do.
   */
  const placed = useRef(selectedKey !== null || opensElsewhere);
  /** The list's rows as last drawn, so that a scroll does not look for them again. */
  const rows = useRef<Rows>({ all: [] });
  /** Where they stood. A list without rows leaves the last places there were. */
  const places = useRef<Places>({ top: null, selected: null });
  /** The scroll offset and its limit when this hook last looked. */
  const seen = useRef<ListEnd | null>(null);
  const before = useRef<Drawn>({ narrowed, live, selectedKey, source });
  const news = useRef<StepNews>(NO_NEWS);
  /** The sources whose list was read whole: from then on, a step that joins it is news. */
  const read = useRef(new Set<string>());
  /** The section header to keep in place through a fold, and whether the end was followed. */
  const pinned = useRef<{ place: RowPlace; following: boolean } | null>(null);
  /** The scroll event to come is of a write made here, or of a list that got shorter. */
  const wrote = useRef(false);
  const clamped = useRef(false);
  /** What to keep in place through the change of height a click on a toggle is about to make. */
  const toggled = useRef<{ node: HTMLElement; offset: number; at: number } | null>(null);
  const gestureAt = useRef(Number.NEGATIVE_INFINITY);
  const latestReached = useRef(reached);
  latestReached.current = reached;

  const scrollTo = useCallback((scroller: HTMLElement, top: number) => {
    const from = scroller.scrollTop;
    // `behavior: 'auto'` is instant here: nothing styles this scroller to be smooth.
    scroller.scrollTo({ top, behavior: 'auto' });
    // Only a write that moved the list has a scroll event to come.
    if (scroller.scrollTop !== from) wrote.current = true;
  }, []);

  /** Before anything here moves the list: whether it was scrolled since it was last looked at. */
  const noteMoved = useCallback((scroller: HTMLElement) => {
    const now = endOf(scroller);
    if (clampedToEnd(seen.current, now)) clamped.current = true;
    else if (seen.current !== null && seen.current.top !== now.top) placed.current = true;
  }, []);

  /** Record where the list now stands. At its end, no step it shows is new any more. */
  const look = useCallback(
    (node: HTMLElement, scroller: HTMLElement) => {
      const end = endOf(scroller);
      seen.current = end;
      // A search without a match says nothing about where the reader was.
      if (rows.current.all.length === 0) return;
      places.current = placesOf(rows.current, headerBottom(node, scroller));
      topKey.current = places.current.top?.key ?? null;
      if (!atListEnd(end)) return;
      news.current = stepsSeen(news.current, latestReached.current);
      setNewSteps(0);
    },
    [topKey],
  );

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
      const row = place && rows.current.all.find((item) => placeKey(item) === place.key);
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
      const from = scroller.scrollTop;
      restore(node, scroller, selected?.key === selectedKey ? selected : top);
      const row = rows.current.selected;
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
      // Holding the row took the list away from its top: from here on it is held.
      if (scroller.scrollTop !== from) placed.current = true;
      following.current &&= atListEnd(endOf(scroller));
    },
    [restore],
  );

  /**
   * Hold `top`, or after a section opened or folded, its header; the end is
   * then followed on only while the list still reaches it.
   */
  const hold = useCallback(
    (node: HTMLElement, scroller: HTMLElement, top: RowPlace | null) => {
      const pin = pinned.current;
      restore(node, scroller, pin?.place ?? top);
      if (!pin) return;
      const max = scroller.scrollHeight - scroller.clientHeight;
      following.current = pin.following && atListEnd({ top: scroller.scrollTop, max });
    },
    [restore],
  );

  /**
   * After a click opened or folded something inside a row or a card: hold it
   * where it was, and follow the end on only while the list still reaches it.
   * Whether there was such a click.
   */
  const holdToggled = useCallback(
    (node: HTMLElement, scroller: HTMLElement): boolean => {
      const held = toggled.current;
      toggled.current = null;
      if (!held?.node.isConnected) return false;
      if (performance.now() - held.at >= GESTURE_WINDOW_MS) return false;
      const moved =
        held.node.getBoundingClientRect().top - headerBottom(node, scroller) - held.offset;
      if (Math.abs(moved) >= 1) scrollTo(scroller, scroller.scrollTop + moved);
      following.current &&= atListEnd(endOf(scroller));
      placed.current = true;
      return true;
    },
    [scrollTo],
  );

  /** The steps changed. A list's first read is not news, nor is turning to one agent's. */
  const arrive = useCallback(
    (steps: readonly TrajectoryStep[], loading: boolean, source: string, turned: boolean) => {
      const oneAgent = source !== '';
      const quiet = !read.current.has(source) || (turned && oneAgent);
      news.current = stepsArrived(news.current, steps, { quiet, oneAgent });
      if (!loading) read.current.add(source);
    },
    [],
  );

  // Before the browser paints a changed list: follow its end, or put the row
  // the reader was on back where it was.
  useLayoutEffect(() => {
    const was = before.current;
    before.current = { narrowed, live, selectedKey, source };
    const hadRows = rows.current.all.length > 0;
    rows.current = rowsOf(section, selectedKey);
    const known = news.current;
    arrive(steps, loading, source, source !== was.source);
    // What the run just added fades in. Opacity only: a row is placed by its top.
    const arrived = new Set(arrivedStepKeys(known, news.current, steps));
    if (arrived.size > 0)
      fadeIn(rows.current.all.filter((row) => arrived.has(row.dataset.stepKey ?? '')));
    const scroller = section && scrollerOf(section);
    if (!section || !scroller || scroller.clientHeight === 0) return;
    noteMoved(scroller);
    if (selectedKey !== null) placed.current = true;
    following.current = follows(following.current, was, before.current, seen.current);

    // Following outlasts a search that left no row to hold instead.
    const cleared = was.narrowed && !narrowed;
    if (following.current && !(cleared && hadRows)) keepEnd(scroller);
    else if (cleared) restoreCleared(section, scroller, selectedKey);
    else if (placed.current) {
      const { top } = places.current;
      hold(section, scroller, topAnchor(rows.current, top, steps, shown, sectionOf));
    }
    pinned.current = null;
    setNewSteps(newStepCount(news.current, listed));
    look(section, scroller);
  }, [
    section,
    steps,
    shown,
    listed,
    narrowed,
    live,
    loading,
    source,
    selectedKey,
    sectionOf,
    arrive,
    hold,
    keepEnd,
    look,
    noteMoved,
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
      noteMoved(scroller);
      if (!holdToggled(section, scroller) && following.current) keepEnd(scroller);
      look(section, scroller);
    });
    observer.observe(scroller);
    for (const node of [scroller.firstElementChild, dock]) if (node) observer.observe(node);
    return () => observer.disconnect();
  }, [section, holdToggled, keepEnd, look, noteMoved]);

  useEffect(() => {
    const scroller = section && scrollerOf(section);
    if (!section || !scroller) return undefined;
    const noteGesture = () => {
      gestureAt.current = performance.now();
      wrote.current = false;
      if (!atListEnd(endOf(scroller))) following.current = false;
    };
    const onScroll = () => {
      noteMoved(scroller);
      const byPage = wrote.current || clamped.current;
      wrote.current = false;
      clamped.current = false;
      const now = endOf(scroller);
      const byReader = !byPage && performance.now() - gestureAt.current < GESTURE_WINDOW_MS;
      if (byReader && rows.current.all.length > 0) following.current = atListEnd(now);
      // Something other than the reader's gesture scrolled the list: it stays there.
      else if (following.current && leftListEnd(seen.current, now)) following.current = false;
      look(section, scroller);
    };
    const onClick = (event: MouseEvent) => {
      const node = event.target instanceof Element ? toggledBy(event.target) : null;
      if (!node) return;
      const offset = node.getBoundingClientRect().top - headerBottom(section, scroller);
      toggled.current = { node, offset, at: performance.now() };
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
    section.addEventListener('click', onClick);
    return () => {
      scroller.removeEventListener('scroll', onScroll);
      scroller.removeEventListener('wheel', noteGesture);
      scroller.removeEventListener('touchstart', noteGesture);
      scroller.removeEventListener('touchmove', noteGesture);
      scroller.removeEventListener('pointerdown', onPointerDown);
      scroller.removeEventListener('keydown', onKeyDown);
      section.removeEventListener('click', onClick);
    };
  }, [section, look, noteMoved]);

  const goToEnd = useCallback(() => {
    const scroller = section && scrollerOf(section);
    if (!section || !scroller) return;
    following.current = true;
    scrollTo(scroller, scroller.scrollHeight - scroller.clientHeight);
    look(section, scroller);
    // The button goes with the steps it counted, so focus moves to the region it scrolled.
    scroller.focus({ preventScroll: true });
  }, [section, look, scrollTo]);

  const bringIntoView = useCallback(
    (node: HTMLElement) => {
      const scroller = section && scrollerOf(section);
      const from = scroller?.scrollTop;
      node.scrollIntoView?.({ block: 'nearest' });
      if (scroller && scroller.scrollTop !== from) wrote.current = true;
    },
    [section],
  );

  const holdSection = useCallback(
    (sectionKey: string) => {
      const scroller = section && scrollerOf(section);
      const row = rows.current.all.find((item) => placeKey(item) === sectionKey);
      if (!section || !scroller || !row) return;
      const { edge, foot } = viewOf(section, scroller);
      const limit = foot - row.offsetHeight;
      const top = Math.max(edge, Math.min(row.getBoundingClientRect().top, limit));
      const place = { key: sectionKey, offset: top - edge };
      pinned.current = { place, following: following.current };
      following.current = false;
      placed.current = true;
    },
    [section],
  );

  const isInView = useCallback(
    (key: string) => {
      const scroller = section && scrollerOf(section);
      const row = rows.current.all.find((item) => placeKey(item) === key);
      if (!section || !scroller || !row) return row !== undefined;
      const { edge, foot } = viewOf(section, scroller);
      const { top, bottom } = row.getBoundingClientRect();
      return bottom > edge && top < foot;
    },
    [section],
  );

  return { sectionRef, newSteps, goToEnd, bringIntoView, holdSection, isInView, dockHeight };
}
