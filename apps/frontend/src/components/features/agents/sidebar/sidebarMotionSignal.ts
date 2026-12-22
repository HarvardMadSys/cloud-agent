'use client';

// The task list's width moves when it opens or closes (`sidebarMotion.ts` in
// the agents layout), and the page beside it narrows or widens with it. A part
// of the page that lays itself out by its own width, such as the task header
// choosing its rows (`useHeaderRows.ts`), asks here where the motion will end
// instead of judging each width the motion passes through.

import { createContext } from 'react';

export interface ListMotion {
  /** Whether the list is moving. A new value each time a motion starts or ends. */
  moving: boolean;
  /**
   * How much wider the page beside the list will be when the motion ends than
   * it is drawn now, in px, negative while the list opens. Null while no
   * animation runs: before a motion's animation has started and once it has
   * ended or been cancelled.
   */
  pageGrowth: () => number | null;
}

/** Outside the agents layout there is no list, and nothing moves. */
export const SidebarMotionSignal = createContext<ListMotion>({
  moving: false,
  pageGrowth: () => null,
});
