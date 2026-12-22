'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { type AdminSectionKey } from '@/components/features/admin/adminSections';
import { AtFoot } from './AdminNoticePlace';
import { AdminQueueNotice } from './AdminQueueNotice';
import { AdminSetupNotice } from './AdminSetupNotice';

/**
 * Next shows its own "page not found", outside the admin layout, for an unmatched admin address;
 * this shows `admin/not-found.tsx` inside it.
 */
export function AdminNavigation({
  current,
  setupNotice = current !== 'settings',
  queueNotice = true,
}: {
  current: AdminSectionKey;
  setupNotice?: boolean;
  queueNotice?: boolean;
}) {
  const section = current === 'runs' ? 'activity' : current;
  useDocumentTitle({ key: `pageTitle.admin.${section}` });
  return (
    <>
      {queueNotice && (
        <AtFoot>
          <AdminQueueNotice />
        </AtFoot>
      )}
      {setupNotice && (
        <AtFoot>
          <AdminSetupNotice />
        </AtFoot>
      )}
    </>
  );
}
