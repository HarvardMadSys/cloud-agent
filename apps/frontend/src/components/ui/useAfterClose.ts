import { useCallback, useEffect, useRef } from 'react';

/**
 * Keeps one thing to do for when `open` is over. Nothing behind an open sheet takes the focus, so
 * what a sheet's row opens waits for the sheet to be gone.
 */
export function useAfterClose(open: boolean): (act: () => void) => void {
  const next = useRef<(() => void) | null>(null);
  useEffect(() => {
    if (open) return;
    const act = next.current;
    next.current = null;
    act?.();
  }, [open]);
  return useCallback((act) => {
    next.current = act;
  }, []);
}
