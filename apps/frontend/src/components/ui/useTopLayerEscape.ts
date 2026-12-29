'use client';

import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import { pushLayer } from './escapeLayers';

/** An open popup: Escape closes it and gives focus back to `trigger`. */
export function useTopLayerEscape(
  isOpen: boolean,
  close: () => void,
  trigger: RefObject<HTMLElement | null>,
) {
  const latest = useRef(close);
  useLayoutEffect(() => {
    latest.current = close;
  });
  useEffect(() => {
    if (!isOpen) return undefined;
    const take = () => {
      latest.current();
      trigger.current?.focus();
    };
    return pushLayer({ level: 'popup', take, trigger });
  }, [isOpen, trigger]);
}
