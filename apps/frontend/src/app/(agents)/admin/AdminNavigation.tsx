'use client';

import { type AdminSectionKey } from '@/components/features/admin/adminSections';
import { AtFoot } from './AdminNoticePlace';
import { AdminQueueNotice } from './AdminQueueNotice';
import { AdminSetupNotice } from './AdminSetupNotice';
import { useAdminTitle } from './useAdminTitle';

/** The Overview has a line of its own for each, and Settings marks what is not set up. */
const SAID_ON_PAGE: Partial<Record<AdminSectionKey, ('queue' | 'setup')[]>> = {
  overview: ['queue', 'setup'],
  settings: ['setup'],
};

/**
 * Next shows its own "page not found", outside the admin layout, for an unmatched admin address;
 * this shows `admin/not-found.tsx` inside it.
 */
export function AdminNavigation({ current }: { current: AdminSectionKey }) {
  useAdminTitle(current);
  const said = SAID_ON_PAGE[current] ?? [];
  return (
    <>
      {!said.includes('queue') && (
        <AtFoot>
          <AdminQueueNotice />
        </AtFoot>
      )}
      {!said.includes('setup') && (
        <AtFoot>
          <AdminSetupNotice />
        </AtFoot>
      )}
    </>
  );
}
