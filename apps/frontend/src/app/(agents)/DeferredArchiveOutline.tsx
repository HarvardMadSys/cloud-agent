'use client';

import { onDemand } from '@/lib/onDemand';
import { Waiting } from './OutlineWaiting';

/** The outline of Archived, whose filters no other page needs. Downloaded once the app is idle. */
export const DeferredArchiveOutline = onDemand<object>(
  () =>
    import('@/components/features/agents/sidebar/ArchiveOutline').then(
      (module) => module.ArchiveOutline,
    ),
  () => <Waiting name="archive">{null}</Waiting>,
);
