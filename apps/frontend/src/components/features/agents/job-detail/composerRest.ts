'use client';

// On the Trajectory and Context tabs the follow-up composer rests as one line. Focus anywhere in
// it, portalled menus included, opens it; it rests again once focus has left with nothing written.
// Folding on pointerdown would move the list under the pointer and the click would land on another
// row, so it waits for the press to end.

import { useCallback, useEffect, useRef, useState, type FocusEvent } from 'react';
import { usePhone } from '@/lib/phoneScreen';

const RESTING_VIEWS = new Set(['trajectory', 'context']);

/** Whether `view` is a tab where the composer and its queue fold to one line. */
export function restingView(view: string): boolean {
  return RESTING_VIEWS.has(view);
}

interface ComposerRest {
  resting: boolean;
  /** For the composer's box, so a portalled menu inside it counts too. */
  onFocus: () => void;
  onBlur: (event: FocusEvent<HTMLElement>) => void;
}

export function composerBox(resting: boolean) {
  return resting
    ? { className: 'rounded-2xl py-2', controls: 'hidden' }
    : { className: 'rounded-t-2xl pb-1 pt-3', controls: 'flex' };
}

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
  // A phone's message box is one row everywhere, so it has nothing to fold.
  const phone = usePhone();
  const canRest = !phone && restingView(view) && draft === '' && attachments === 0 && !optionsOpen;
  const [inUse, setInUse] = useState(false);
  const inside = useRef(false);
  const pressed = useRef(false);
  const leaving = useRef<ReturnType<typeof setTimeout> | null>(null);
  // The listeners waiting for the press that took focus away to end.
  const waiting = useRef<AbortController | null>(null);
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
