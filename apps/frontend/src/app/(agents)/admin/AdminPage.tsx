'use client';

import type { ReactNode } from 'react';

import type { AdminSectionKey } from '@/components/features/admin/adminSections';
import { useAdminDictionary } from '@/components/providers/LocaleProvider';

import { ADMIN_COLUMN } from './adminColumn';
import { AdminNavigation } from './AdminNavigation';
import { PAGE_STACK } from './console';

/**
 * A page of the console: its `PageHeader`, then its blocks, one under another.
 *
 * It is no scroll box: the app's main column scrolls, and what sticks on a page sticks to that.
 */
export function AdminPage({
  section,
  page,
  translated = false,
  children,
}: {
  /** Names the browser's tab and brings the console's notices; a page without one does neither. */
  section?: AdminSectionKey;
  /**
   * The page's own name in the browser's tab, for one of several in a section. The page of a person,
   * a team or a message says only which kind it is, since the browser's history keeps the name.
   */
  page?: string;
  /** The page is in the administrator's language; the others are in English. */
  translated?: boolean;
  children: ReactNode;
}) {
  useAdminDictionary();
  return (
    <div lang={translated ? undefined : 'en'} className="min-w-0 flex-1">
      <section className={`${ADMIN_COLUMN} ${PAGE_STACK}`}>
        {section && <AdminNavigation current={section} page={page} />}
        {children}
      </section>
    </div>
  );
}
