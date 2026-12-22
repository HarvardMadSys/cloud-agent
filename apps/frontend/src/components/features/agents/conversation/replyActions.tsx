'use client';

import {
  createContext,
  useContext,
  useMemo,
  useState,
  type Dispatch,
  type ReactNode,
  type SetStateAction,
} from 'react';
import { createPortal } from 'react-dom';

/** Where a turn's last row has room for its reply's actions; null until that row is drawn. */
interface Room {
  place: HTMLElement | null;
  setPlace: Dispatch<SetStateAction<HTMLElement | null>>;
}

const RoomContext = createContext<Room | null>(null);

/**
 * One turn, whose last row holds its reply's Copy and Fork from here. The reply still draws them,
 * because it knows its text: a long one is read in parts, and Copy takes the parts on the page.
 */
export function ReplyActionsRoom({ children }: { children: ReactNode }) {
  const [place, setPlace] = useState<HTMLElement | null>(null);
  const room = useMemo(() => ({ place, setPlace }), [place]);
  return <RoomContext.Provider value={room}>{children}</RoomContext.Provider>;
}

/** Whether the turn's last row is where the reply's actions go. */
export function useHasReplyActionsRoom(): boolean {
  return useContext(RoomContext) !== null;
}

/** The place in the turn's last row. It takes no room while the reply has no actions. */
export function ReplyActionsPlace() {
  const room = useContext(RoomContext);
  if (!room) return null;
  return <span ref={room.setPlace} className="ui-quiet-group empty:hidden" />;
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
  return room.place ? createPortal(children, room.place) : null;
}
