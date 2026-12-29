'use client';

import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import type { AdminSectionKey } from '@/components/features/admin/adminSections';

/**
 * Names an admin page in the browser's tab. In a file of its own: every page of the app loads the
 * code that uses it, and must not load the console's notices with it.
 */
export function useAdminTitle(current: AdminSectionKey): void {
  useDocumentTitle({ key: `pageTitle.admin.${current === 'runs' ? 'activity' : current}` });
}
