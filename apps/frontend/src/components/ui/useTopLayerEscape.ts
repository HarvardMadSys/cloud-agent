'use client';

import { useEffect, useLayoutEffect, useRef, type RefObject } from 'react';
import { useBackCloses } from '@/lib/backCloses';
import { pushLayer } from './escapeLayers';

/** An open popup: Escape, or Back on a phone, closes it and gives focus back to `trigger`. */
export function useTopLayerEscape(
  isOpen: boolean,
  close: () => void,
  trigger: RefObject<HTMLElement | null>,
) {
  const take = () => {
    close();
    trigger.current?.focus();
  };
  const latest = useRef(take);
  useLayoutEffect(() => {
    latest.current = take;
  });
  useEffect(
    () =>
      isOpen ? pushLayer({ level: 'popup', take: () => latest.current(), trigger }) : undefined,
    [isOpen, trigger],
  );
  useBackCloses(isOpen, take);
}
