'use client';

import type { ComponentProps } from 'react';
import { onDemand } from '@/lib/onDemand';

type Props = ComponentProps<typeof import('./McpSessionPanel').McpSessionPanel>;

/** The per-tool permissions, for the dialog that a menu item or a button opens. */
export const DeferredMcpSessionPanel = onDemand<Props>(
  () => import('./McpSessionPanel').then((module) => module.McpSessionPanel),
  () => (
    <p role="status" className="mt-6 text-sm text-gray-500 dark:text-gray-400">
      Loading servers…
    </p>
  ),
);
