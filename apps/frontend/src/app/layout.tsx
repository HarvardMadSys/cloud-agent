import type { Metadata, Viewport } from 'next';
import localFont from 'next/font/local';
import { cookies, headers } from 'next/headers';

import '../design/globals.css';
import { Providers } from '@/components/providers';
import { agentApiBase } from '@/config/env';
import { readRequestSession } from '@/config/session.server';
import { readRuntimeSiteConfig } from '@/config/site.server';
import { bootScript } from '@/lib/bootScript';
import { LOCALE_COOKIE, LOCALE_HTML_LANG, requestLocale } from '@/lib/i18n/locales';
import { openingStrings } from '@/lib/i18n/openingStrings.server';
import { signedOutStrings } from '@/lib/i18n/signedOutStrings.server';

// `/login` and `/teams/join` sit outside the `(agents)` group because they run before there is a
// session, so they must not be behind the shell's `ProtectedRoute`.
//
// The deployment's identity is resolved per request (`readRuntimeSiteConfig()` awaits
// `connection()`), so it is never frozen into the image at build time.
//
// So is the session. A request that is not signed in gets the home page in its HTML, and one that
// is gets the frame of the app, each in the language of the browser's stored choice, the account's
// or `Accept-Language`. When the server cannot tell in time, the page waits for the browser to read
// the session, and leaves the language to it.

// Its fallback is size-adjusted, so the text does not move when the font arrives.
const inter = localFont({
  src: '../design/fonts/inter-latin-wght-normal.woff2',
  weight: '100 900',
  style: 'normal',
  display: 'swap',
  variable: '--font-inter',
});

export const viewport: Viewport = {
  // The page reaches the screen's edges, and keeps clear of what covers them (`--ui-safe-*`).
  viewportFit: 'cover',
  // A touch keyboard makes the window smaller. lib/windowEdges.ts is for a Safari before 27.3.
  interactiveWidget: 'resizes-content',
};

export async function generateMetadata(): Promise<Metadata> {
  const site = await readRuntimeSiteConfig();
  return {
    title: site.branding.appName,
    description: 'Run coding agents in sandboxed containers against your repositories.',
  };
}

export default async function RootLayout({ children }: { children: React.ReactNode }) {
  const cookieStore = await cookies();
  const [site, session] = await Promise.all([
    readRuntimeSiteConfig(),
    readRequestSession(cookieStore, agentApiBase),
  ]);
  const user = session?.signedIn ? session.user : undefined;
  const accepted = (await headers()).get('accept-language');
  const chosen = cookieStore.get(LOCALE_COOKIE)?.value;
  const locale = session ? requestLocale(chosen, accepted, user?.identity?.locale) : undefined;
  const strings = locale && (user ? openingStrings(locale) : signedOutStrings(locale));

  return (
    // The boot script changes this element's attributes before React hydrates, so they are expected
    // to differ.
    <html
      lang={LOCALE_HTML_LANG[locale ?? 'en']}
      className={`h-full ${inter.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* Runs before first paint, so a dark-mode load does not flash light and the task list
            opens at its own width. */}
        <script dangerouslySetInnerHTML={{ __html: bootScript() }} />
      </head>
      <body className="flex min-h-dvh flex-col bg-surface-muted font-sans text-foreground antialiased">
        <Providers
          siteConfig={site}
          sessionCookie={session?.signedIn !== false}
          user={user}
          locale={locale}
          strings={strings}
        >
          {children}
        </Providers>
      </body>
    </html>
  );
}
