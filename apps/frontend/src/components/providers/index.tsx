'use client';

// The TanStack Query cache is one module value (`@/lib/query/appQueryClient`), so it needs no
// provider here.

import { useEffect } from 'react';
import type { RuntimeSiteConfig } from '@/config/site';
import { followTouchKeyboard } from '@/lib/windowEdges';
import { AccountLocaleSync } from './AccountLocaleSync';
import { AuthProvider } from './AuthProvider';
import { LocaleProvider } from './LocaleProvider';
import { ThemeProvider } from './ThemeProvider';
import { useRequestFacts, type RequestFacts } from './requestFacts';
import { ToastProvider } from './ToastProvider';
import { SiteConfigProvider } from './SiteConfigProvider';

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
          <AuthProvider sessionCookie={sessionCookie} initialUser={user}>
            {children}
            <AccountLocaleSync />
            <ToastProvider />
          </AuthProvider>
        </LocaleProvider>
      </ThemeProvider>
    </SiteConfigProvider>
  );
}

export { useAuth, useSignedInAccount } from './AuthProvider';
export { useLocale, useT } from './LocaleProvider';
export { useTheme } from './ThemeProvider';
