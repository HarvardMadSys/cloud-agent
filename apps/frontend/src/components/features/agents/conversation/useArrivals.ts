// What a live run adds to the transcript fades in, so a new message, call or
// milestone is seen to arrive instead of the page changing under the reader.
//
// Only what the stream adds while the page watches a running turn. A task that
// is opened draws what it already holds as it is, and so does a turn whose
// events are still being read, an earlier attempt, a section the reader
// opens, and the turn once it is stored: rows are mounted again in all of
// those, so an entrance tied to mounting would replay for old content. The
// fade is therefore started here, from the keys of the turn's events, on the
// rows already drawn. A transcript row also settles the last few pixels: the
// reading position is found from each row's top, and `transcriptGeometry` takes
// a glide off what it reads. The other lists only fade.

import {
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type RefObject,
} from 'react';

import { arriveInOrder } from '@/lib/glide';
import { motionAllowed, UI_DURATION_ENTER_MS, UI_EASE } from '@/lib/motion';

/**
 * Whether the conversation's events have been read. Until they have, the rows
 * that appear are history arriving in pages, not the run's output.
 */
export const EventsRead = createContext(false);

function outermost(rows: readonly HTMLElement[]): HTMLElement[] {
  return rows.filter((row) => !rows.some((other) => other !== row && other.contains(row)));
}

/**
 * Fades `rows` in, outermost only: a new chip in a new group arrives with the
 * group. Also for the step list, whose rows are placed by their tops too.
 */
export function fadeIn(rows: readonly HTMLElement[]) {
  if (!rows.length) return;
  for (const row of outermost(rows)) {
    // With reduced motion, content is there at once, as `ui-enter` is.
    if (!motionAllowed(row)) continue;
    try {
      row.animate([{ opacity: 0 }, { opacity: 1 }], {
        duration: UI_DURATION_ENTER_MS,
        easing: UI_EASE,
      });
    } catch {
      // No entrance is better than a broken row.
    }
  }
}

/** The elements under `root` that `attribute` gives one of the `fresh` keys. */
function drawnWith(root: Element, attribute: string, fresh: ReadonlySet<string>): HTMLElement[] {
  return [...root.querySelectorAll<HTMLElement>(`[${attribute}]`)].filter(
    (row) =>
      fresh.has(row.getAttribute(attribute) ?? '') &&
      // A grouped row's other anchors mark a place and draw nothing.
      row.getAttribute('aria-hidden') !== 'true',
  );
}

const NONE: readonly string[] = [];

/**
 * Fades in what joins a list after it was first drawn: the elements under
 * `root` whose `attribute` holds a key new to `keys`. Nothing fades on the
 * first draw, nor while the list is not `ready` or on the draw in which it
 * becomes so: what is there by then was there before the reader looked. A
 * key in `known` counts as seen without being drawn. Removing an item is not
 * delayed: nothing here keeps one on the page.
 */
export function useAddedFade(
  root: RefObject<Element | null>,
  attribute: string,
  keys: readonly string[],
  {
    ready = true,
    known = NONE,
    settle = false,
  }: {
    ready?: boolean;
    known?: readonly string[];
    /** Each also settles into place, one just after another. */
    settle?: boolean;
  } = {},
) {
  const seen = useRef(new Set<string>());
  const wasReady = useRef(false);
  useLayoutEffect(() => {
    const fresh = new Set<string>();
    for (const key of keys) {
      if (!seen.current.has(key)) fresh.add(key);
    }
    for (const key of keys) seen.current.add(key);
    for (const key of known) seen.current.add(key);
    const arrive = ready && wasReady.current;
    wasReady.current = ready;
    if (!arrive || fresh.size === 0 || !root.current) return;
    const rows = drawnWith(root.current, attribute, fresh);
    if (settle) arriveInOrder(outermost(rows));
    else fadeIn(rows);
  }, [root, attribute, keys, known, ready, settle]);
}

/**
 * Fades in the transcript rows whose keys join `keys` while the turn is
 * `live` and its events have been read. `known` are the keys of rows another
 * pane shows for now, which are no news when they come back.
 */
export function useArrivals(
  root: RefObject<Element | null>,
  keys: readonly string[],
  known: readonly string[],
  live: boolean,
) {
  const read = useContext(EventsRead);
  useAddedFade(root, 'data-block-key', keys, { ready: read && live, known, settle: true });
}

/**
 * Whether `value` has changed since the component was first drawn. What stands
 * for the new value may then fade in (`ui-enter`), where the value a page
 * opens on is simply there.
 */
export function useChanged<T>(value: T): boolean {
  const [seen, setSeen] = useState(value);
  const [changed, setChanged] = useState(false);
  if (seen !== value) {
    setSeen(value);
    setChanged(true);
  }
  return changed || seen !== value;
}
