'use client';

import { useState } from 'react';

/**
 * Whether what is open was opened while this component was on the page, for
 * an entrance (`ui-enter`, `ui-arrive`) on what a disclosure reveals. `open`
 * is the disclosure's state: a boolean, or the id of the one open row. It
 * answers false for as long as that is what it was at mount, so a panel that
 * a link or a saved preference opened with the page is simply there, and only
 * one the reader opens arrives.
 */
export function useOpenedAfterMount<T>(open: T): boolean {
  const [atMount, setAtMount] = useState<{ open: T } | null>({ open });
  // Decided while rendering, so the render that opens a panel already knows.
  if (atMount && !Object.is(atMount.open, open)) setAtMount(null);
  return atMount === null;
}
