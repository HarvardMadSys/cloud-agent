'use client';

import Link from 'next/link';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { useT } from '@/components/providers/LocaleProvider';

/**
 * What an address that matches no page shows: one under a page, such as
 * `/settings/models/extra`, or a route's own `notFound()`.
 *
 * Next's default was a bare English "404: This page could not be found." with
 * no way back into the app. This renders inside the root layout, so the theme
 * and the reader's language are in place, and it links to the Agents home.
 * Next still answers 404.
 */
export default function NotFound() {
  const t = useT();
  useDocumentTitle({ key: 'notFound.title' });
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-3 px-4 py-16 text-center">
      <h1 className="text-xl font-semibold text-foreground">{t('notFound.title')}</h1>
      <p className="max-w-md text-sm text-secondary">{t('notFound.body')}</p>
      <Link href="/" className="ui-button ui-button-secondary inline-flex min-h-11 items-center">
        {t('notFound.home')}
      </Link>
    </main>
  );
}
