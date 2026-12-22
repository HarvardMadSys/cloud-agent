import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { UI_DURATION_SMOOTH_MS } from '@/lib/motion';

/**
 * Keeps an archive from being two. The rows close the gap an archived one
 * leaves, and the next row's Archive button stops under a pointer that has not
 * moved, where a second click would take that task as well. From `hold()` the
 * rows' actions are off until the rows have settled and the reader has moved
 * the pointer, tapped, or pressed a key.
 */
export function useRowGuard(list: RefObject<HTMLElement | null>) {
  const [held, setHeld] = useState(false);
  // Followed all the time: a browser also reports a pointer that stands still
  // when what is under it moves, and only a new position is the reader's.
  const pointer = useRef({ x: -1, y: -1 });
  useEffect(() => {
    const follow = ({ clientX, clientY }: PointerEvent) => {
      pointer.current = { x: clientX, y: clientY };
    };
    const node = list.current;
    node?.addEventListener('pointermove', follow, { passive: true });
    node?.addEventListener('pointerdown', follow, { passive: true });
    return () => {
      node?.removeEventListener('pointermove', follow);
      node?.removeEventListener('pointerdown', follow);
    };
  }, [list]);

  useEffect(() => {
    if (!held) return;
    const from = pointer.current;
    let settled = false;
    let acted = false;
    const release = () => {
      if (settled && acted) setHeld(false);
    };
    const act = (event: Event) => {
      if (event.type === 'pointermove') {
        const { clientX, clientY } = event as PointerEvent;
        if (clientX === from.x && clientY === from.y) return;
      }
      acted = true;
      release();
    };
    const timer = setTimeout(() => {
      settled = true;
      release();
    }, UI_DURATION_SMOOTH_MS);
    const touch = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse') act(event);
    };
    window.addEventListener('pointermove', act, { passive: true });
    window.addEventListener('pointerdown', touch, true);
    window.addEventListener('keydown', act, true);
    return () => {
      clearTimeout(timer);
      window.removeEventListener('pointermove', act);
      window.removeEventListener('pointerdown', touch, true);
      window.removeEventListener('keydown', act, true);
    };
  }, [held]);

  const hold = useCallback(() => setHeld(true), []);
  return { held, hold };
}
