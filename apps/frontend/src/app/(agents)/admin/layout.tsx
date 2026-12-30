'use client';

import { useEffect } from 'react';

import { AdminSidebar } from '@/components/features/admin/AdminSidebar';
import { DeferredAdminSidebar } from '@/components/features/admin/DeferredAdminSidebar';
import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useAdminDictionary, useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { emptyAdminAnswers } from './adminKept';
import { AdminNoticePlace } from './AdminNoticePlace';
import { AdminOutline } from './AdminOutline';
import { AdminReads, forgetAdminReads } from './adminReads';
import { DeferredAdminOutline } from './DeferredAdminOutline';
import { AdminSearch } from './palette/AdminSearch';
import { AdminRequired } from './shared';
import { usePreloadedAdminPages } from './usePreloadedAdminPages';
import '@/lib/i18n/dictionaries/accountAdmin';

// The console brings what the app's shell draws around it, so that opened by its address it waits
// for no second download, and the sidebar is there with the page.
DeferredAdminSidebar.provide(AdminSidebar);
DeferredAdminOutline.provide(AdminOutline);

/** Mounted with the pages, so nothing is read ahead for someone who may not see them. */
function PreloadedPages() {
  usePreloadedAdminPages();
  return null;
}

/** The admin console's one access check: the pages under it do not ask again. */
export default function AdminLayout({ children }: { children: React.ReactNode }) {
  const { state } = useAuth();
  // The console's English-only parts mark themselves `lang="en"`.
  const lang = LOCALE_HTML_LANG[useLocale().locale];
  useAdminDictionary();
  const refused = !state.loading && !hasAgentPermission(state.user?.agent_access, 'agent.admin');
  useEffect(() => {
    if (!refused) return;
    forgetAdminReads();
    emptyAdminAnswers();
  }, [refused]);
  // Withhold admin pages while access is checked, including during a refresh that still holds the
  // previous account's permissions.
  if (state.loading) return null;
  if (refused) {
    return (
      <div lang={lang}>
        <AdminRequired />
      </div>
    );
  }
  return (
    <div lang={lang} className="admin-canvas flex min-h-full min-w-0 flex-col">
      <AdminReads />
      <PreloadedPages />
      <AdminSearch />
      <AdminNoticePlace>{children}</AdminNoticePlace>
    </div>
  );
}
