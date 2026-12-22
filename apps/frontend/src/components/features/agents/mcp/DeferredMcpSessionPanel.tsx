'use client';

import type { ComponentProps } from 'react';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./McpSessionPanel').McpSessionPanel>;

/** The per-tool permissions, for the dialog that a menu item or a button opens. */
export const DeferredMcpSessionPanel = onDemand<Props>(
  () => import('./McpSessionPanel').then((module) => module.McpSessionPanel),
  (_, waiting) => <PartWaiting {...waiting} />,
);
