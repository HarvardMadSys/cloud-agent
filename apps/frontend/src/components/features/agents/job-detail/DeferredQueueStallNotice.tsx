'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';
import { WaitingLine } from './WaitingLine';

type Props = ComponentProps<typeof import('./QueueStallNotice').QueueStallNotice>;

/**
 * The reason and its texts, which few turns need. Until they are here the line stays plain, with a
 * retry once they failed to load.
 */
export const DeferredQueueStallNotice = onDemand<Props>(
  () => import('./QueueStallNotice').then((module) => module.QueueStallNotice),
  (_, waiting) => (
    <>
      <PlainLine />
      {waiting.retry && <PartWaiting {...waiting} />}
    </>
  ),
);

function PlainLine() {
  const t = useT();
  return <WaitingLine>{t('jobPage.waitingToStart')}</WaitingLine>;
}
