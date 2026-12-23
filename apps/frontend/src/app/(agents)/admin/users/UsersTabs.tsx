'use client';

// Admin → Users holds two views of the same people: one row per account, and
// one row per team. Each is its own address, so a link opens either directly.
// They are underlined tabs under the page head, which holds a view's own tools.

import { useLocale } from '@/components/providers/LocaleProvider';
import { TabStrip } from '@/components/ui/TabStrip';
import { LOCALE_HTML_LANG } from '@/lib/i18n/locales';
import type { TranslationKey } from '@/lib/i18n/translate';

const VIEWS: { value: 'people' | 'teams'; label: TranslationKey; href: string }[] = [
  { value: 'people', label: 'adminAccounts.view.people', href: '/admin/users' },
  { value: 'teams', label: 'adminAccounts.view.teams', href: '/admin/users/teams' },
];

export function UsersTabs({ current }: { current: (typeof VIEWS)[number]['value'] }) {
  const { locale, t } = useLocale();
  // The tabs are in the console's language, also on the English-only Teams page.
  return (
    <TabStrip
      kind="link"
      lang={LOCALE_HTML_LANG[locale]}
      label={t('adminAccounts.views')}
      items={VIEWS.map((view) => ({ ...view, label: t(view.label) }))}
      current={current}
    />
  );
}
