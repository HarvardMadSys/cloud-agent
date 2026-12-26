'use client';

import { useEffect } from 'react';

import { useAuth } from '@/components/providers';
import { hasAgentPermission } from '@/components/providers/AuthProvider';
import { useAdminDictionary, useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import { emptyAdminAnswers } from './adminKept';
import { AdminNoticePlace } from './AdminNoticePlace';
import { AdminReads, forgetAdminReads } from './adminReads';
import { AdminRequired } from './shared';
import { usePreloadedAdminPages } from './usePreloadedAdminPages';
import '@/lib/i18n/dictionaries/accountAdmin';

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
      <AdminNoticePlace>{children}</AdminNoticePlace>
    </div>
  );
}
