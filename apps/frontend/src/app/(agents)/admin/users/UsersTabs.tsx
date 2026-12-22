'use client';

// Admin → Users holds two views of the same people: one row per account, and
// one row per team. Each is its own address, so a link opens either directly.
// A view's own tools (People's account tools menu) sit on the same row.

import Link from 'next/link';
import type { ReactNode } from 'react';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';

const VIEWS: { key: 'people' | 'teams'; label: TranslationKey; href: string }[] = [
  { key: 'people', label: 'adminAccounts.view.people', href: '/admin/users' },
  { key: 'teams', label: 'adminAccounts.view.teams', href: '/admin/users/teams' },
];

export function UsersTabs({
  current,
  children,
}: {
  current: (typeof VIEWS)[number]['key'];
  /** The view's own tools, shown at the end of the row. */
  children?: ReactNode;
}) {
  const { locale, t } = useLocale();
  // The tabs are in the console's language, also on the English-only Teams page.
  return (
    <div className="mt-4 flex flex-wrap items-center justify-between gap-2">
      <nav
        lang={LOCALE_HTML_LANG[locale]}
        aria-label={t('adminAccounts.views')}
        className="inline-flex gap-1 rounded-lg border border-border bg-surface-muted p-0.5"
      >
        {VIEWS.map((view) => (
          <Link
            key={view.key}
            href={view.href}
            aria-current={view.key === current ? 'page' : undefined}
            className={`ui-focus-ring inline-flex min-h-8 items-center rounded-md px-3 py-1 text-[13px] font-medium transition-colors ${
              view.key === current
                ? 'bg-surface text-foreground shadow-subtle'
                : 'text-secondary hover:bg-surface-hover hover:text-foreground'
            }`}
          >
            {t(view.label)}
          </Link>
        ))}
      </nav>
      {children}
    </div>
  );
}
