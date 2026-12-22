'use client';

// What the Context view reads after it is first drawn fades in when it comes,
// so a chart or a total settles into the page instead of popping up in it.
// Parts that come together do so one just after another, from the top. Each
// part does this once: a later read of it, or another request selected, draws
// over what is there, and what the view opens on is simply there.

import { useLayoutEffect, useRef, type RefObject } from 'react';

import {
  fadeAllowed,
  motionAllowed,
  UI_DURATION_ENTER_MS,
  UI_DURATION_FAST_MS,
  UI_EASE,
  UI_STAGGER_MOST,
  UI_STAGGER_MS,
} from '@/lib/motion';

/** The parts that came in the update now being drawn. */
let coming: HTMLElement[] = [];

function fadeTogether() {
  const parts = coming.sort((one, other) =>
    one.compareDocumentPosition(other) & Node.DOCUMENT_POSITION_FOLLOWING ? -1 : 1,
  );
  coming = [];
  parts.forEach((part, index) => {
    const moves = motionAllowed(part);
    part.animate([{ opacity: 0, offset: 0 }], {
      duration: moves ? UI_DURATION_ENTER_MS : UI_DURATION_FAST_MS,
      easing: UI_EASE,
      delay: moves ? Math.min(index, UI_STAGGER_MOST - 1) * UI_STAGGER_MS : 0,
      fill: 'backwards',
    });
  });
}

function fadeInLate(parts: Iterable<HTMLElement>) {
  for (const part of parts) {
    if (!fadeAllowed(part)) continue;
    // Run after every effect of this update, and before it is painted.
    if (coming.length === 0) queueMicrotask(fadeTogether);
    coming.push(part);
  }
}

/** For the element that holds what is read late: it fades in the first time it is `ready`. */
export function useLateContent<T extends HTMLElement>(ready: boolean): RefObject<T> {
  const element = useRef<T>(null);
  const seen = useRef(ready);
  useLayoutEffect(() => {
    if (!ready || seen.current) return;
    seen.current = true;
    if (element.current) fadeInLate([element.current]);
  }, [ready]);
  return element;
}

/** For an element that is empty until what it holds is read, by a component that cannot tell. */
export function useLateLine<T extends HTMLElement>(): RefObject<T> {
  const element = useRef<T>(null);
  const seen = useRef<boolean | null>(null);
  useLayoutEffect(() => {
    const filled = Boolean(element.current?.firstElementChild);
    if (filled && seen.current === false && element.current) fadeInLate([element.current]);
    seen.current = filled || Boolean(seen.current);
  });
  return element;
}

/** Marks a section of the view, for `useLateSections`. */
export const CONTEXT_SECTION = 'data-context-section';

/** For the element that holds the whole view: its sections fade in when the first read ends. */
export function useLateSections<T extends HTMLElement>(ready: boolean): RefObject<T> {
  const root = useRef<T>(null);
  const seen = useRef(ready);
  useLayoutEffect(() => {
    if (!ready || seen.current) return;
    seen.current = true;
    fadeInLate(root.current?.querySelectorAll<HTMLElement>(`[${CONTEXT_SECTION}]`) ?? []);
  }, [ready]);
  return root;
}
