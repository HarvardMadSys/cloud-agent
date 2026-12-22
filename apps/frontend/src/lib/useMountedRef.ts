'use client';

import { useEffect, useRef } from 'react';

/**
 * For work that finishes after an await. The effect sets it true again because Strict Mode and Fast
 * Refresh mount the same component twice.
 */
export function useMountedRef(): { readonly current: boolean } {
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
    };
  }, []);
  return mounted;
}
