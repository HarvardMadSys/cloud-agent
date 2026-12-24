'use client';

import { useCallback, useEffect, useState, type RefObject } from 'react';

/**
 * Puts focus back once the control that had it has gone, as with its row. The function it returns
 * takes the `data-focus` of the controls to try, in order. Once the change is drawn, the first of
 * them inside `within` that can take focus gets it, else `fallback`. Focus the owner has moved
 * meanwhile stays.
 */
export function useRefocus(
  within: RefObject<HTMLElement>,
  fallback?: RefObject<HTMLElement>,
): (names: string | string[]) => void {
  const [wanted, setWanted] = useState<string[] | null>(null);
  useEffect(() => {
    if (!wanted) return;
    setWanted(null);
    const active = document.activeElement;
    if (active && active !== document.body) return;
    const controls = [...(within.current?.querySelectorAll<HTMLElement>('[data-focus]') ?? [])];
    const target = wanted
      .map((name) =>
        controls.find(
          (control) =>
            control.dataset.focus === name &&
            !control.matches(':disabled') &&
            !control.closest('[hidden]'),
        ),
      )
      .find(Boolean);
    (target ?? fallback?.current)?.focus();
  }, [wanted, within, fallback]);
  return useCallback((names) => setWanted([names].flat()), []);
}
