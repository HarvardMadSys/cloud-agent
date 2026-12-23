'use client';

import {
  createContext,
  useContext,
  useLayoutEffect,
  useRef,
  useState,
  type ReactNode,
} from 'react';
import { createPortal } from 'react-dom';

/** A turn's place for its reply's actions, wherever the turn's last row is. */
interface Room {
  /** Kept as long as the turn is, and moved into the row, which is another one once stored. */
  container: HTMLElement | null;
  /** The action that had the focus when the row it was in went. */
  focused: HTMLElement | null;
}

const RoomContext = createContext<Room | null>(null);

function newRoom(): Room {
  if (typeof document === 'undefined') return { container: null, focused: null };
  const container = document.createElement('span');
  container.className = 'contents';
  return { container, focused: null };
}

/**
 * One turn, whose last row holds its reply's Copy and Fork from here. The reply still draws them,
 * because it knows its text: a long one is read in parts, and Copy takes the parts on the page.
 */
export function ReplyActionsRoom({ children }: { children: ReactNode }) {
  const [room] = useState(newRoom);
  return <RoomContext.Provider value={room}>{children}</RoomContext.Provider>;
}

/** Whether the turn's last row is where the reply's actions go. */
export function useHasReplyActionsRoom(): boolean {
  return useContext(RoomContext) !== null;
}

/**
 * The place in the turn's last row. It takes no room while the reply has no actions. The buttons
 * themselves move from a row to the one that replaces it, so a tick and the focus stay on them.
 */
export function ReplyActionsPlace() {
  const room = useContext(RoomContext);
  const place = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const container = room?.container;
    if (!room || !container || !place.current) return undefined;
    place.current.append(container);
    const { focused } = room;
    room.focused = null;
    // A moved element loses the focus. Whoever has taken it since keeps it.
    if (focused?.isConnected && document.activeElement === document.body)
      focused.focus({ preventScroll: true });
    return () => {
      const active = document.activeElement;
      room.focused = active instanceof HTMLElement && container.contains(active) ? active : null;
    };
  }, [room]);
  return room ? <span ref={place} className="ui-quiet-group [&:not(:has(button))]:hidden" /> : null;
}

/** Draws the reply's actions in the turn's last row, or as `under` where there is no such row. */
export function ReplyActions({
  under,
  children,
}: {
  under: (actions: ReactNode) => ReactNode;
  children: ReactNode;
}) {
  const room = useContext(RoomContext);
  if (!room) return <>{under(children)}</>;
  return room.container ? createPortal(children, room.container) : null;
}
