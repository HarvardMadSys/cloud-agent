'use client';

// Admin → Users holds two views of the same people: one row per account, and
// one row per team. Each is its own address, so a link opens either directly.
// They are underlined tabs under the page head, which holds a view's own tools.

import Link from 'next/link';
import { useLocale } from '@/components/providers/LocaleProvider';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';
import { VIEW_TAB, VIEW_TABS } from '../console';

const VIEWS: { key: 'people' | 'teams'; label: TranslationKey; href: string }[] = [
  { key: 'people', label: 'adminAccounts.view.people', href: '/admin/users' },
  { key: 'teams', label: 'adminAccounts.view.teams', href: '/admin/users/teams' },
];

export function UsersTabs({ current }: { current: (typeof VIEWS)[number]['key'] }) {
  const { locale, t } = useLocale();
  // The tabs are in the console's language, also on the English-only Teams page.
  return (
    <nav
      lang={LOCALE_HTML_LANG[locale]}
      aria-label={t('adminAccounts.views')}
      className={VIEW_TABS}
    >
      {VIEWS.map((view) => (
        <Link
          key={view.key}
          href={view.href}
          prefetch
          aria-current={view.key === current ? 'page' : undefined}
          className={`ui-focus-ring rounded-sm ${VIEW_TAB}`}
        >
          {t(view.label)}
        </Link>
      ))}
    </nav>
  );
}
