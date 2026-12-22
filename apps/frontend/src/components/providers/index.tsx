'use client';

// The TanStack Query cache is one module value (`@/lib/query/appQueryClient`), so it needs no
// provider here.

import type { RuntimeSiteConfig } from '@/config/site';
import type { Locale } from '@/lib/i18n/locales';
import type { Dictionary } from '@/lib/i18n/translate';
import { AccountLocaleSync } from './AccountLocaleSync';
import { AuthProvider } from './AuthProvider';
import { LocaleProvider } from './LocaleProvider';
import { ThemeProvider } from './ThemeProvider';
import { ToastProvider } from './ToastProvider';
import { SiteConfigProvider } from './SiteConfigProvider';

export function Providers({
  siteConfig,
  sessionCookie,
  locale,
  strings,
  children,
}: {
  siteConfig: RuntimeSiteConfig;
  sessionCookie?: boolean;
  locale?: Locale;
  strings?: Partial<Dictionary>;
  children: React.ReactNode;
}) {
  return (
    <SiteConfigProvider config={siteConfig}>
      <ThemeProvider>
        <LocaleProvider initialLocale={locale} strings={strings}>
          <AuthProvider sessionCookie={sessionCookie}>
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
