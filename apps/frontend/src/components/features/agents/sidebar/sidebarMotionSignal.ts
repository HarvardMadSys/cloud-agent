'use client';

// The task list's width moves when it opens or closes, and the page beside it with it. A part of
// the page laid out by its own width asks here where the motion will end instead of judging each
// width it passes through.

import { createContext } from 'react';

export interface ListMotion {
  /** Whether the list is moving. A new value each time a motion starts or ends. */
  moving: boolean;
  /**
   * How much wider the page will be when the motion ends than it is now, in px, negative while the
   * list opens. Null while no animation runs.
   */
  pageGrowth: () => number | null;
}

/** Outside the agents layout there is no list, and nothing moves. */
export const SidebarMotionSignal = createContext<ListMotion>({
  moving: false,
  pageGrowth: () => null,
});
