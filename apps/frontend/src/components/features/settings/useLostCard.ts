'use client';

import { useCallback, useEffect, useRef, useState, type FocusEvent } from 'react';
import type { ModelConnection } from '@/lib/api/modelConnections';
import { cardFocus } from './ModelConnectionCard';

/**
 * Notices a card that was redrawn or went while it had focus, or the connection in the form
 * (`editing`) going, because the list was read again. Focus moves to the card as redrawn, else to
 * the next one, the one before, or what `refocus` falls back on. `gone` names the connection until
 * the list or the form changes. An action of the owner's own places its focus before this looks.
 */
export function useLostCard(
  connections: ModelConnection[] | undefined,
  editing: string | null,
  refocus: (names: string[]) => void,
) {
  const [gone, setGone] = useState<{ name: string; edited: boolean } | null>(null);
  const focused = useRef<HTMLElement | null>(null);
  const shown = useRef(connections);

  useEffect(() => {
    const before = shown.current ?? [];
    // The form closing leaves the name of what closed it.
    if (shown.current === connections && editing === null) return;
    shown.current = connections;
    const had = focused.current;
    const active = document.activeElement;
    const lost =
      had && !had.isConnected && (!active || active === document.body)
        ? had.closest<HTMLElement>('[data-connection]')?.dataset.connection
        : undefined;
    const missing = before.find(
      ({ id }) =>
        (id === lost || id === editing) && !connections?.some((connection) => connection.id === id),
    );
    setGone(missing ? { name: missing.name, edited: missing.id === editing } : null);
    if (lost === undefined) return;
    focused.current = null;
    const at = before.findIndex(({ id }) => id === lost);
    const others = [...before.slice(at + 1), ...before.slice(0, Math.max(at, 0)).reverse()];
    const control = had?.dataset.focus?.slice(lost.length + 1) ?? 'more';
    refocus([...cardFocus(lost, control, 'more'), ...others.flatMap(({ id }) => cardFocus(id))]);
  }, [connections, editing, refocus]);

  const onFocus = useCallback((event: FocusEvent<HTMLElement>) => {
    focused.current = event.target;
  }, []);
  // React sends none for an element it removes.
  const onBlur = useCallback(() => {
    focused.current = null;
  }, []);
  return { gone, onFocus, onBlur };
}
