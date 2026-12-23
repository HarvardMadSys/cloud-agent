'use client';

import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

/**
 * The page of an account that waits for access, for a layout that every other reader loads too.
 * Not `next/dynamic`, which leaves the visitors' home page up while the code downloads.
 */
export const DeferredWaitlistPanel = onDemand<object>(
  () => import('./WaitlistPanel').then((module) => module.WaitlistPanel),
  (_, waiting) => (
    <div className="mx-auto w-full max-w-lg p-6">
      <PartWaiting {...waiting} />
    </div>
  ),
);
