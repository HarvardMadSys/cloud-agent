'use client';

import type { ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./ActivityList').ActivityList>;

/** The list of a pane that shows only when the reader asks for it (`usePreloadedViews`). */
export const DeferredActivityList = onDemand<Props>(
  () => import('./ActivityList').then((module) => module.ActivityList),
  (_, waiting) => (
    <div className="p-4 text-sm text-secondary">
      <PartWaiting {...waiting} />
    </div>
  ),
);
