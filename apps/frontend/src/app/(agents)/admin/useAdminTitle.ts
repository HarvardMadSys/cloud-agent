'use client';

import { useT } from '@/components/providers/LocaleProvider';
import { useDocumentTitle } from '@/components/ui/DocumentTitle';
import type { AdminSectionKey } from '@/components/features/admin/adminSections';

/**
 * Names an admin page in the browser's tab: its section, after its own name where it is one of
 * several. In a file of its own: every page of the app loads the code that uses it, and must not
 * load the console's notices with it.
 */
export function useAdminTitle(current: AdminSectionKey, page?: string): void {
  const section = useT()(`pageTitle.admin.${current === 'runs' ? 'activity' : current}`);
  useDocumentTitle(page ? `${page} · ${section}` : section);
}
