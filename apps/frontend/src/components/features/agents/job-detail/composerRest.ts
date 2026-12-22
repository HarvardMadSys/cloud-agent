'use client';

// On the Trajectory and Context tabs the follow-up composer rests as one line,
// the box alone, so the step list or the dashboard keeps the height the
// controls and a second line of box would take. Focus anywhere in it, a menu
// it opened in a portal included, opens the full composer; it rests again once
// focus has left it with nothing written. Chat keeps the full composer.
//
// A press elsewhere takes focus on pointerdown, and folding the composer at
// that moment would move the list under the pointer before the press ends,
// so the click would land on another row. The composer waits for the press
// to end.

import { useCallback, useEffect, useRef, useState, type FocusEvent } from 'react';

/** The tabs a reader reads on, where the composer gives its height to the page. */
const RESTING_VIEWS = new Set(['trajectory', 'context']);

/** Whether `view` is a tab where the composer and its queue fold to one line. */
export function restingView(view: string): boolean {
  return RESTING_VIEWS.has(view);
}

export interface ComposerRest {
  /** One line: the box without its controls. */
  resting: boolean;
  /** For the composer's box, so a portalled menu inside it counts too. */
  onFocus: () => void;
  onBlur: (event: FocusEvent<HTMLElement>) => void;
}

/**
 * The box's first lines and classes, and the display of the controls under
 * it, resting or open. Either way the box starts at one line and grows with
 * what is written (`useAutoGrow`).
 */
export function composerBox(resting: boolean) {
  return resting
    ? { rows: 1, className: 'rounded-2xl py-2', controls: 'hidden' }
    : { rows: 1, className: 'rounded-t-2xl pb-1 pt-3', controls: 'flex' };
}

/**
 * Whether the composer rests now: on the Trajectory or Context tab, out of use,
 * with nothing written or attached and its prompt options closed.
 */
export function useComposerRest({
  view,
  draft,
  attachments,
  optionsOpen,
}: {
  view: string;
  draft: string;
  attachments: number;
  optionsOpen: boolean;
}): ComposerRest {
  const canRest = restingView(view) && draft === '' && attachments === 0 && !optionsOpen;
  const [inUse, setInUse] = useState(false);
  const inside = useRef(false);
  const pressed = useRef(false);
  const leaving = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The listeners waiting for the press that took focus away to end.
  const waiting = useRef<AbortController | null>(null);
  // Drop a pending check and its listeners: before another is set up, when
  // focus comes back, and on unmount.
  const stopLeaving = useCallback(() => {
    if (leaving.current) clearTimeout(leaving.current);
    leaving.current = null;
    waiting.current?.abort();
    waiting.current = null;
  }, []);

  useEffect(() => {
    if (!inUse) return;
    const down = () => {
      pressed.current = true;
    };
    const up = () => {
      pressed.current = false;
    };
    window.addEventListener('pointerdown', down, true);
    window.addEventListener('pointerup', up, true);
    window.addEventListener('pointercancel', up, true);
    return () => {
      window.removeEventListener('pointerdown', down, true);
      window.removeEventListener('pointerup', up, true);
      window.removeEventListener('pointercancel', up, true);
      pressed.current = false;
    };
  }, [inUse]);

  useEffect(() => stopLeaving, [stopLeaving]);

  const onFocus = useCallback(() => {
    stopLeaving();
    inside.current = true;
    setInUse(true);
  }, [stopLeaving]);

  const onBlur = useCallback(
    (event: FocusEvent<HTMLElement>) => {
      inside.current = false;
      const box = event.currentTarget;
      function leave() {
        leaving.current = null;
        // Focus moved within the composer, or the window lost it and will give it back.
        if (inside.current || box.contains(document.activeElement)) return;
        if (!pressed.current) {
          setInUse(false);
          return;
        }
        // After the click the press makes.
        const ended = new AbortController();
        waiting.current = ended;
        const later = () => {
          stopLeaving();
          leaving.current = setTimeout(leave, 0);
        };
        window.addEventListener('pointerup', later, { capture: true, signal: ended.signal });
        window.addEventListener('pointercancel', later, { capture: true, signal: ended.signal });
      }
      stopLeaving();
      leaving.current = setTimeout(leave, 0);
    },
    [stopLeaving],
  );

  return { resting: canRest && !inUse, onFocus, onBlur };
}
