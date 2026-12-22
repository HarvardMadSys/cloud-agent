'use client';

import Link from 'next/link';

import { useDocumentTitle } from '@/components/DocumentTitle';
import { useT } from '@/components/providers/LocaleProvider';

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
