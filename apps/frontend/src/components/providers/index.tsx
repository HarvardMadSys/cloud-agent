'use client';

// Recreated from the source repo's provider stack, minus `QueryProvider`. The
// TanStack Query cache is one module value (`@/lib/query/appQueryClient`) that
// its hooks name, cleared with the account resources when the session changes,
// so it needs no provider here (#808).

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
  /** Whether the request for this page may have carried a session cookie. */
  sessionCookie?: boolean;
  /** The language the server rendered the page in, where it could tell. */
  locale?: Locale;
  /** That language's strings for the signed-out views, unless it is English. */
  strings?: Partial<Dictionary>;
  children: React.ReactNode;
}) {
  return (
    <SiteConfigProvider config={siteConfig}>
      {/* Theme wraps the toaster because `react-hot-toast` is styled with a
          JS palette rather than classes, so it has to read the resolved
          scheme from context. */}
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
