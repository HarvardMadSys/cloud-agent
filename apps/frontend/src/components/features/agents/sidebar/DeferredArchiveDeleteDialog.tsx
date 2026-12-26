'use client';

import type { ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./ArchiveControls').ArchiveDeleteDialog>;

/** Permanent-delete confirmation, kept out of the app shell until a row asks for it. */
export const DeferredArchiveDeleteDialog = onDemand<Props>(
  () => import('./ArchiveControls').then((module) => module.ArchiveDeleteDialog),
  (_, waiting) => <PartWaiting {...waiting} />,
);
