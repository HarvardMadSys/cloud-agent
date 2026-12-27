'use client';

import { useState, type ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./PromptRewrite').PromptRewrite>;

const Rewrite = onDemand<Props>(
  () => import('./PromptRewrite').then((module) => module.PromptRewrite),
  (_, waiting) => <PartWaiting {...waiting} />,
);

/** Load on first open and keep the original draft available for Revert across toggles. */
export function DeferredPromptRewrite({ open, ...props }: Props & { open: boolean }) {
  const [opened, setOpened] = useState(open);
  if (open && !opened) setOpened(true);
  return open || opened ? <Rewrite {...props} /> : null;
}
