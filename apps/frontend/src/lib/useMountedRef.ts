'use client';

import { useEffect, useRef } from 'react';

/**
 * Whether the component is still mounted, for work that finishes after an
 * await: a request that answers after the component unmounted must not set
 * its state.
 *
 * True from the first render and false once the component unmounts. The
 * effect sets it true again when React mounts the same component a second
 * time, as Strict Mode and Fast Refresh do.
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
