'use client';

// The TanStack Query cache is one module value (`@/lib/query/appQueryClient`), so it needs no
// provider here.

import { useEffect } from 'react';
import type { RuntimeSiteConfig } from '@/config/site';
import { clearSideChatDrafts } from '@/components/features/agents/conversation/sideChatStorage';
import { clearAccountDrafts, clearTabDrafts } from '@/components/features/auth/accountDrafts';
import { clearAccountResources } from '@/components/features/profile/accountResource';
import { AccountLocaleSync } from '@/components/providers/AccountLocaleSync';
import { AuthProvider } from '@/components/providers/AuthProvider';
import { LocaleProvider } from '@/components/providers/LocaleProvider';
import { useRequestFacts, type RequestFacts } from '@/components/providers/requestFacts';
import { SiteConfigProvider } from '@/components/providers/SiteConfigProvider';
import { ThemeProvider } from '@/components/providers/ThemeProvider';
import { ToastProvider } from '@/components/providers/ToastProvider';
import { clearAnnouncementDraft } from '@/lib/announcementDraft';
import { followTouchKeyboard } from '@/lib/windowEdges';

/**
 * The composer's drafts stay, and what was typed about servers: the account may sign in again and
 * send them.
 */
function clearDraftsOfExpired(accountId?: string) {
  clearSideChatDrafts(accountId);
  clearAnnouncementDraft(accountId);
}

export function Providers({
  siteConfig,
  children,
  ...facts
}: RequestFacts & {
  siteConfig: RuntimeSiteConfig;
  children: React.ReactNode;
}) {
  const { sessionCookie, user, locale, strings } = useRequestFacts(facts);
  useEffect(followTouchKeyboard, []);
  return (
    <SiteConfigProvider config={siteConfig}>
      <ThemeProvider>
        <LocaleProvider initialLocale={locale} strings={strings} frameOnly={user !== undefined}>
          <AuthProvider
            sessionCookie={sessionCookie}
            initialUser={user}
            onSessionChange={clearAccountResources}
            onExpired={clearDraftsOfExpired}
            onSignOut={clearAccountDrafts}
            onSignOutElsewhere={clearTabDrafts}
          >
            {children}
            <AccountLocaleSync />
            <ToastProvider />
          </AuthProvider>
        </LocaleProvider>
      </ThemeProvider>
    </SiteConfigProvider>
  );
}
