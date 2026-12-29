'use client';

import { useState } from 'react';

/**
 * Why the last read failed, also while the next one is on its way, which clears `error`: what
 * stands there for a failure does not come and go with every try.
 */
export function useFailure(error: string | null, waiting: boolean): string | null {
  const [last, setLast] = useState(error);
  const failure = error ?? (waiting ? last : null);
  if (failure !== last) setLast(failure);
  return failure;
}
