'use client';

import {
  SectionSidebar,
  type SectionSidebarProps,
} from '@/components/features/agents/sidebar/SectionSidebar';
import { useT } from '@/components/providers';
import { PartWaiting } from '@/components/ui/PartWaiting';
import { onDemand, type Waiting } from '@/lib/onDemand';

/** The sidebar without its sections: the way back and the account menu, where they stay. */
function Frame({ collapsed, waiting, ...shell }: SectionSidebarProps & { waiting: Waiting }) {
  const t = useT();
  if (collapsed) return null;
  return (
    <SectionSidebar
      {...shell}
      label={t('nav.admin')}
      resizeLabel={t('nav.resizeAdminSections')}
      current={null}
    >
      {waiting.failed || waiting.retry ? <PartWaiting {...waiting} /> : null}
    </SectionSidebar>
  );
}

/**
 * The admin sections in the sidebar. Only an administrator downloads them: ahead of time from any
 * page, or with an admin page itself (`admin/layout.tsx`).
 */
export const DeferredAdminSidebar = onDemand<SectionSidebarProps>(
  () => import('./AdminSidebar').then((module) => module.AdminSidebar),
  (props, waiting) => <Frame {...props} waiting={waiting} />,
);
