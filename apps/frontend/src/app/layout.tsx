import type { Metadata } from 'next';
import localFont from 'next/font/local';
import { cookies, headers } from 'next/headers';

import '../styles/globals.css';
import { Providers } from '@/components/providers';
import { agentApiBase } from '@/config/env';
import { readRuntimeSiteConfig } from '@/config/site.server';
import { maySendSession } from '@/lib/auth/sessionCookie';
import { LOCALE_COOKIE, LOCALE_HTML_LANG, requestLocale, type Locale } from '@/lib/i18n/locales';
import { signedOutStrings } from '@/lib/i18n/signedOutStrings.server';
import { themeBootScript } from '@/lib/theme';

// `/login` and `/teams/join` sit outside the `(agents)` group because they run before there is a
// session, so they must not be behind the shell's `ProtectedRoute`.
//
// The deployment's identity is resolved per request (`readRuntimeSiteConfig()` awaits
// `connection()`), so it is never frozen into the image at build time.
//
// A request with no session cookie cannot be signed in, so its home page is rendered here, in the
// language of the browser's stored choice or `Accept-Language`. One that may be signed in waits for
// the browser to read the session, and leaves the language to it.

// Its fallback is size-adjusted, so the text does not move when the font arrives.
const inter = localFont({
  src: '../styles/fonts/inter-latin-wght-normal.woff2',
  weight: '100 900',
  style: 'normal',
  display: 'swap',
  variable: '--font-inter',
});

export async function generateMetadata(): Promise<Metadata> {
  const site = await readRuntimeSiteConfig();
  return {
    title: site.branding.appName,
    description: 'Run coding agents in sandboxed containers against your repositories.',
  };
}

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const site = await readRuntimeSiteConfig();
  const cookieStore = await cookies();
  const sessionCookie = maySendSession(cookieStore, agentApiBase);
  let locale: Locale | undefined;
  if (!sessionCookie) {
    const acceptLanguage = (await headers()).get('accept-language');
    locale = requestLocale(cookieStore.get(LOCALE_COOKIE)?.value, acceptLanguage);
  }

  return (
    // The boot script changes this element's class and `color-scheme` before React hydrates, so its
    // own attributes are expected to differ.
    <html
      lang={LOCALE_HTML_LANG[locale ?? 'en']}
      className={`h-full ${inter.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* Runs before first paint, so a dark-mode load does not flash light. */}
        <script dangerouslySetInnerHTML={{ __html: themeBootScript() }} />
      </head>
      <body className="flex min-h-screen flex-col bg-surface-muted font-sans text-foreground antialiased">
        <Providers
          siteConfig={site}
          sessionCookie={sessionCookie}
          locale={locale}
          strings={locale && signedOutStrings(locale)}
        >
          {children}
        </Providers>
      </body>
    </html>
  );
}
