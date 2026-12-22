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

// The root document.
//
// The moved agent shell (`(agents)/layout.tsx`) is a *nested* layout: it is the
// same file the source repo mounted under /agents, and it renders a sidebar and
// a header, not an `<html>` document. Rather than graft `<html>`/`<body>` into
// it — an edit to a moved file, and one that would make its own test render a
// document inside a `<div>` — the shell keeps its shape inside the `(agents)`
// route group, and this file provides the document around it. Route groups do
// not appear in URLs, so `/`, `/[jobId]`, `/archived`, `/connected` and
// `/settings/...` are the routes this app serves.
//
// `/login` sits outside the group on purpose: it runs before there is a
// session, so it must not be behind the shell's `ProtectedRoute`. (`/callback`
// used to live here for the same reason; the code exchange moved into the
// control plane, so this app no longer has one.)
//
// This is the one place that resolves the deployment's identity, and it does so
// per request — `readRuntimeSiteConfig()` awaits `connection()`. The result
// feeds both the document's metadata and the provider tree, so the title in the
// tab and the name in the header can never disagree, and neither can be frozen
// into the image at build time.
//
// It also tells the provider tree whether this request carried a session
// cookie. A visitor with none cannot be signed in, so the home page shows its
// signed-out view without waiting for the browser's read of the session
// (`ProtectedRoute`); a browser that holds one waits for the read as before,
// and never sees the signed-out view first.
//
// For a request with no session cookie it also reads the language the page will
// be shown in (`requestLocale`): the browser's stored choice, which it sends as
// a cookie, else its `Accept-Language`. The signed-out home page is then
// rendered here, in that language, rather than only once the browser has run
// (#1678). A request that may be signed in leaves the language to the browser,
// as before: its page waits for the session read in any case.

// The interface font, served by the app itself. Tailwind's `font-sans` names
// Inter first, but nothing shipped it, so a reader without Inter installed saw
// the system font and its different widths and weights. One variable file
// covers every weight; it is preloaded, and its fallback is size-adjusted so
// the text does not move when it arrives.
const inter = localFont({
  src: '../styles/fonts/inter-latin-wght-normal.woff2',
  weight: '100 900',
  style: 'normal',
  display: 'swap',
  variable: '--font-inter',
  fallback: ['system-ui', 'Arial'],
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
    // `suppressHydrationWarning` is load-bearing, not noise suppression: the
    // boot script below deliberately mutates this element's class and
    // `color-scheme` before React hydrates, so server and client markup are
    // *expected* to differ here. It applies to this element's own attributes
    // only, not to the tree beneath it.
    <html
      lang={LOCALE_HTML_LANG[locale ?? 'en']}
      className={`h-full ${inter.variable}`}
      suppressHydrationWarning
    >
      <head>
        {/* Runs before first paint. Without it every load renders light and
            then flips, which for a dark-mode user is a full-screen white
            flash on every navigation into the app. The script is static: no
            deployment configuration is interpolated into it. */}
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
