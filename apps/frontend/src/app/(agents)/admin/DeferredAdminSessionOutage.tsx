'use client';

import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

/**
 * The admin console's session outage screen, kept out of the app shell that every user loads.
 */
export const DeferredAdminSessionOutage = onDemand<object>(
  () => import('./AdminSessionOutage').then((module) => module.AdminSessionOutage),
  (_, waiting) => (
    <div className="mx-auto w-full max-w-2xl p-6">
      <PartWaiting {...waiting} />
    </div>
  ),
);
