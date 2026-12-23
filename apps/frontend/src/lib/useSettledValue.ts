'use client';

import { useEffect, useState } from 'react';

/** `value` once it has stood for `ms`: a run of changes ends in one. With 0 it follows at once. */
export function useSettledValue<T>(value: T, ms: number): T {
  const [settled, setSettled] = useState(value);
  useEffect(() => {
    if (Object.is(settled, value)) return undefined;
    const timer = setTimeout(() => setSettled(() => value), ms);
    return () => clearTimeout(timer);
  }, [value, settled, ms]);
  return ms === 0 ? value : settled;
}
