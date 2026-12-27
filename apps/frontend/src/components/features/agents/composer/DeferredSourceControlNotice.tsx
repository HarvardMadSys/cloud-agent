'use client';

import type { ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, useLoadWhen } from '@/lib/onDemand';
import type { SourceControlNotice } from './SourceControlNotice';

const Notice = onDemand<ComponentProps<typeof SourceControlNotice>>(
  () => import('./SourceControlNotice').then((module) => module.SourceControlNotice),
  (_, waiting) => (waiting.retry ? <PartWaiting {...waiting} /> : null),
);

/** The notice of what GitHub still needs, once there is one to `show`. */
export function DeferredSourceControlNotice({
  show,
  ...props
}: ComponentProps<typeof SourceControlNotice> & { show: boolean }) {
  // Read beside the config that asks for the notice, so that it does not move the box later.
  useLoadWhen(true, Notice);
  // Another notice in its place is another button, which must not keep the focus of the first.
  const kind = props.locked ? 'service' : props.unreachable ? 'github' : 'repositories';
  return show ? <Notice key={kind} {...props} /> : null;
}
