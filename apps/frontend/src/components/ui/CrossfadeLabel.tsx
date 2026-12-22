'use client';

import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react';
import { fadeAllowed, UI_DURATION_FAST_MS } from '@/lib/motion';

/** How long a passing state is said before the next may take its place. */
const HOLD_MS = 300;

/** Whether the browser can fade one state into the next. One that cannot says each at once. */
function fades(): boolean {
  return typeof document !== 'undefined' && fadeAllowed(document.documentElement);
}

/**
 * `value`, held back so that each state named by `id` is said for at least
 * `HOLD_MS`: a run passes through some of its states in less time than it
 * takes to read them, and a label that keeps changing reads as a flicker. Of
 * several states that pass meanwhile only the newest is said. One that is
 * `final` (Done, Failed, Stopped) is said at once, as is the first after
 * nothing (a null value).
 */
export function useHeldState<T>(value: T, id: string, final = false): T {
  const [shown, setShown] = useState({ value, id });
  const since = useRef(0);
  const latest = useRef({ value, id });
  latest.current = { value, id };
  const changed = shown.id !== id;
  // A clock or an output in `value` goes on until the state is over, and a
  // state held past its end keeps the last of it.
  const last = useRef(value);
  if (!changed) last.current = value;
  const passing = changed && !final && last.current !== null;
  const holding = passing && fades() && Date.now() - since.current < HOLD_MS;
  if (changed && !holding) setShown({ value, id });
  useLayoutEffect(() => {
    since.current = Date.now();
  }, [shown.id]);
  useEffect(() => {
    if (!holding) return undefined;
    const left = Math.max(0, HOLD_MS - (Date.now() - since.current));
    const timer = setTimeout(() => setShown({ ...latest.current }), left);
    return () => clearTimeout(timer);
  }, [holding]);
  return holding ? last.current : value;
}

/**
 * A label whose words change in place: the old ones fade out as the new ones
 * fade in, in one grid cell, so it is never empty and never two widths in a
 * row. `id` names what it says; content that changes under the same `id` (a
 * count, a translation) is simply redrawn. What it opens on is simply there.
 *
 * The words leaving are hidden from assistive technology at once.
 */
export function CrossfadeLabel({
  id,
  className = '',
  children,
}: {
  id: string;
  className?: string;
  children: ReactNode;
}) {
  const [said, setSaid] = useState<{ id: string; turn: number }>({ id, turn: 0 });
  const [leaving, setLeaving] = useState<{ words: ReactNode; turn: number } | null>(null);
  const words = useRef<ReactNode>(children);
  if (said.id !== id) {
    setSaid({ id, turn: said.turn + 1 });
    setLeaving(fades() ? { words: words.current, turn: said.turn } : null);
  }
  useLayoutEffect(() => {
    words.current = children;
  });
  useEffect(() => {
    if (!leaving) return undefined;
    const timer = setTimeout(() => setLeaving(null), UI_DURATION_FAST_MS);
    return () => clearTimeout(timer);
  }, [leaving]);
  return (
    <span className={`inline-grid min-w-0 [&>*]:col-start-1 [&>*]:row-start-1 ${className}`}>
      {leaving ? (
        <span
          key={leaving.turn}
          aria-hidden="true"
          data-exit-ghost=""
          className="ui-label-out pointer-events-none min-w-0 truncate"
        >
          {leaving.words}
        </span>
      ) : null}
      <span key={said.turn} className={`min-w-0 truncate ${said.turn > 0 ? 'ui-label-in' : ''}`}>
        {children}
      </span>
    </span>
  );
}
