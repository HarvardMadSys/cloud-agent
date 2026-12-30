'use client';

import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand } from '@/lib/onDemand';

import { GroupOutline, Outlined } from '../../outlines';
import { hasSettings } from '../../serverName';
import type { ValueTabsProps } from './ValueTabs';

/** The tabs with settings, whose editor nobody needs who looks at the server's load. */
export const DeferredValueTabs = onDemand<ValueTabsProps>(
  () => import('./ValueTabs').then((module) => module.ValueTabs),
  ({ tab }, waiting) => {
    if (!hasSettings(tab)) return null;
    if (waiting.retry) return <PartWaiting {...waiting} />;
    return (
      <Outlined
        name="admin:server-values"
        loading
        label="Loading settings…"
        outline={<GroupOutline rows={3} row="h-[41px]" />}
      >
        {null}
      </Outlined>
    );
  },
);
