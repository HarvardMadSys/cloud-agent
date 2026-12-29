'use client';

import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import { isComposingText, isFreshEscape } from '@/lib/keyboardShortcuts';

// What an Escape closes: one layer for one press. The open popups and dialogs are asked first, the
// last opened before the others; then, once what has focus has let the key pass, the preview under
// the pointer, the panes, and the page, which stops the run. A part of a pane that has its own use
// for the key is asked before the panes: when both open at once React runs its effect first, so the
// pane would count as last.

const LEVELS = ['tip', 'popup', 'preview', 'part', 'pane', 'page'] as const;

interface Layer {
  level: (typeof LEVELS)[number];
  /** Closes the layer, or returns false to leave the key to the next one. */
  take: (event: KeyboardEvent) => void | false;
  trigger?: RefObject<HTMLElement | null>;
}

const open: Layer[] = [];

function offer(event: KeyboardEvent, capturing: boolean) {
  if (event.key !== 'Escape' || event.defaultPrevented || isComposingText(event)) return;
  if (!capturing && !isFreshEscape(event)) return;
  const asked = open
    .filter(({ level }) => (level === 'popup' || level === 'tip') === capturing)
    .reverse()
    .sort((a, b) => LEVELS.indexOf(a.level) - LEVELS.indexOf(b.level));
  for (const layer of asked) {
    if (layer.take(event) === false) continue;
    event.preventDefault();
    if (capturing) event.stopImmediatePropagation();
    return;
  }
}

if (typeof window !== 'undefined') {
  window.addEventListener('keydown', (event) => offer(event, true), true);
  window.addEventListener('keydown', (event) => offer(event, false));
}

/** Puts a layer on top of its level, and returns what takes it off. */
export function pushLayer(layer: Layer): () => void {
  open.push(layer);
  return () => {
    const at = open.indexOf(layer);
    if (at >= 0) open.splice(at, 1);
  };
}

/** Whether the top popup was opened from `element`, a dialog that then leaves it its keys. */
export function popupOpenIn(element: HTMLElement): boolean {
  const top = open.filter(({ level }) => level === 'popup').at(-1);
  return element.contains(top?.trigger?.current ?? null);
}

/** While `active`, an Escape that no layer above takes goes to `take`. */
export function useEscape(active: boolean, level: Layer['level'], take: Layer['take']) {
  const latest = useRef(take);
  useLayoutEffect(() => {
    latest.current = take;
  });
  useEffect(
    () => (active ? pushLayer({ level, take: (event) => latest.current(event) }) : undefined),
    [active, level],
  );
}
