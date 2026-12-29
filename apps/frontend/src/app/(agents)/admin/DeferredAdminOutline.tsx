'use client';

import { onDemand } from '@/lib/onDemand';

/** The outline of an admin page. Only an administrator downloads it. */
export const DeferredAdminOutline = onDemand<{ path: string }>(
  () => import('./AdminOutline').then((module) => module.AdminOutline),
  () => null,
);
