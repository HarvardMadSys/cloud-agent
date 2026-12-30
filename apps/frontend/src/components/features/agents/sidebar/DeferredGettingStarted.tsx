'use client';

import { useState } from 'react';
import { onDemandUnseen, useLoadWhen } from '@/lib/onDemand';
import { useFirstRun } from '@/components/features/agents/composer/firstRun';

const Row = onDemandUnseen(() =>
  import('./GettingStarted').then((module) => module.GettingStarted),
);

/**
 * The row with the next step, for somebody with at most one task. Its code is asked for as soon as
 * the owner is known to be new, beside the read that brings the steps.
 */
export function DeferredGettingStarted() {
  const { newcomer, hidden, step } = useFirstRun();
  useLoadWhen(newcomer && !hidden, Row);
  // From the first step on: after Skip the row says where it went.
  const [shown, setShown] = useState(false);
  if (step && !shown) setShown(true);
  return shown ? <Row /> : null;
}
