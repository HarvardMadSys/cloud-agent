'use client';

import type { ComponentProps } from 'react';
import { useT } from '@/components/providers';
import { onDemand } from '@/lib/onDemand';
import { WaitingLine } from './WaitingLine';

type Props = ComponentProps<typeof import('./QueueStallNotice').QueueStallNotice>;

/** The reason and its texts, which few turns need. Until they are here the line stays plain. */
export const DeferredQueueStallNotice = onDemand<Props>(
  () => import('./QueueStallNotice').then((module) => module.QueueStallNotice),
  () => <PlainLine />,
);

function PlainLine() {
  const t = useT();
  return <WaitingLine>{t('jobPage.waitingToStart')}</WaitingLine>;
}
