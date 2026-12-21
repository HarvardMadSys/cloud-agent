'use client';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { type AdminSectionKey } from '@/components/features/admin/adminSections';
import { AdminQueueNotice } from './AdminQueueNotice';
import { AdminSetupNotice } from './AdminSetupNotice';

export { adminSectionAt } from '@/components/features/admin/adminSections';

/**
 * What every admin page shows under its header: the tab's title for the
 * section the page belongs to, and the console's notices. The sections
 * themselves are listed in the sidebar (`AdminSidebar`), which marks the
 * current one from the address. `notFound` is an admin address that matches no
 * page. `setupNotice` shows the notice of missing settings; Settings lists
 * them itself, and a page shown before admin access is confirmed cannot read
 * them. `queueNotice` shows the notice of turns that are not starting, which
 * reads the queue: such a page cannot read that either.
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
      {queueNotice && <AdminQueueNotice />}
      {setupNotice && <AdminSetupNotice />}
    </>
  );
}
