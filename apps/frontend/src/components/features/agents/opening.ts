'use client';

import { createContext, useContext, useEffect, useState, type MutableRefObject } from 'react';

// A signed-in page opens with a frame in the server's HTML (`OpeningShell`), which the shell then
// replaces. What the frame leaves for the parts that take its place is here.

/** What was in the frame's task box, and where the caret was, as it went. */
export interface TypedTask {
  /** The account the frame was drawn for. */
  userId: string | undefined;
  text: string;
  start: number;
  end: number;
  focused: boolean;
}

export interface Opening {
  /** The frame is on screen: what takes its place is already there, and plays no entrance. */
  drawn: boolean;
  typed: TypedTask | null;
}

/** The layout's own, so nothing here is shared between requests. */
export const OpeningContext = createContext<MutableRefObject<Opening> | null>(null);

export function useOpening(): MutableRefObject<Opening> | null {
  return useContext(OpeningContext);
}

/**
 * Whether the frame had this part in it already, so that it plays no entrance. False once the part
 * has been hidden: it arrives when it is `shown` again.
 */
export function useWasDrawn(shown = true): boolean {
  const opening = useOpening();
  const [drawn, setDrawn] = useState(() => opening?.current.drawn ?? false);
  useEffect(() => {
    if (!shown) setDrawn(false);
  }, [shown]);
  return drawn;
}
