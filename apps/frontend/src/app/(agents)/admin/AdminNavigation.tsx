'use client';

import { type AdminSectionKey } from '@/components/features/admin/adminSections';
import { AtFoot } from './AdminNoticePlace';
import { AdminQueueNotice } from './AdminQueueNotice';
import { AdminSetupNotice } from './AdminSetupNotice';
import { useAdminTitle } from './useAdminTitle';

/**
 * Next shows its own "page not found", outside the admin layout, for an unmatched admin address;
 * this shows `admin/not-found.tsx` inside it.
 */
export function AdminNavigation({ current }: { current: AdminSectionKey }) {
  useAdminTitle(current);
  return (
    <>
      <AtFoot>
        <AdminQueueNotice />
      </AtFoot>
      {current !== 'settings' && (
        <AtFoot>
          <AdminSetupNotice />
        </AtFoot>
      )}
    </>
  );
}
