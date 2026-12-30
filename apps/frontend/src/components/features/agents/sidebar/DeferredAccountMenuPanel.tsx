'use client';

import type { ComponentProps } from 'react';
import { onDemand } from '@/lib/onDemand';

type Panel = typeof import('./AccountMenuPanel');

/** Everything in the account menu. Its button opens it once this is there. */
export const DeferredAccountMenuPanel = onDemand<ComponentProps<Panel['AccountMenuPanel']>>(
  async () => (await import('./AccountMenuPanel')).AccountMenuPanel,
  () => null,
);
