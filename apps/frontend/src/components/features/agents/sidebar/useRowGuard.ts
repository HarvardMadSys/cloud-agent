import { useCallback, useEffect, useRef, useState, type RefObject } from 'react';
import { UI_DURATION_SMOOTH_MS } from '@/lib/motion';

/** Time for the rows to stop, and as long again to see what is under the pointer now. */
const LONGEST_MS = 2 * UI_DURATION_SMOOTH_MS;

/**
 * Keeps an archive from being two. The rows close the gap an archived one
 * leaves, and the next row's Archive button stops under a pointer that has not
 * moved, where a second click would take that task as well. From `hold()` the
 * rows' Pin and Archive buttons are off until the rows have settled and the
 * reader has moved the pointer, tapped, or pressed a key, and never for longer
 * than `LONGEST_MS`: a screen reader's clicks come with none of those.
 */
export function useRowGuard(list: RefObject<HTMLElement | null>) {
  /** Which archive the actions are off after, counting from 1; 0 when they are on. */
  const [turn, setTurn] = useState(0);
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
    if (!turn) return;
    const from = pointer.current;
    let settled = false;
    let acted = false;
    const release = () => {
      if (settled && acted) setTurn(0);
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
    const limit = setTimeout(() => setTurn(0), LONGEST_MS);
    const touch = (event: PointerEvent) => {
      if (event.pointerType !== 'mouse') act(event);
    };
    window.addEventListener('pointermove', act, { passive: true });
    window.addEventListener('pointerdown', touch, true);
    window.addEventListener('keydown', act, true);
    return () => {
      clearTimeout(timer);
      clearTimeout(limit);
      window.removeEventListener('pointermove', act);
      window.removeEventListener('pointerdown', touch, true);
      window.removeEventListener('keydown', act, true);
    };
  }, [turn]);

  const hold = useCallback(() => setTurn((last) => last + 1), []);
  return { held: turn > 0, hold };
}
