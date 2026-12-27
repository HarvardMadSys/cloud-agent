'use client';

import { useState, type ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./PromptRewrite').PromptRewrite>;

const Rewrite = onDemand<Props>(
  () => import('./PromptRewrite').then((module) => module.PromptRewrite),
  // Reserve both control rows while loading so the popover makes room above a phone keyboard.
  (_, waiting) => (
    <div className="flow-root min-h-16 px-3 [@media(pointer:coarse)]:min-h-24">
      <PartWaiting {...waiting} />
    </div>
  ),
);

/** Load on first open and keep the original draft available for Revert across toggles. */
export function DeferredPromptRewrite({ open, ...props }: Props & { open: boolean }) {
  const [opened, setOpened] = useState(open);
  if (open && !opened) setOpened(true);
  return open || opened ? <Rewrite {...props} /> : null;
}
